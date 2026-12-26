"""抓取公司基本資料、董監設質、內部人轉讓、法說會 PDF、注意股自結 EPS 與每日官方 PE/PB。"""

from __future__ import annotations

import argparse
import re
import sys
import time
from datetime import datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from common import (
    INDUSTRY_MAP,
    HttpClient,
    atomic_write_gz_json,
    clean_note_text,
    is_common_stock_code,
    load_gz_json,
    normalize_industry_code,
    normalize_row_keys,
    now_tw,
    now_tw_iso,
    parse_par_value,
    roc_to_ad_date,
    safe_web_url,
    to_float_opt,
    to_int_opt,
)

# 官方 API 端點（均於 Phase 1 實測 HTTP 200）
URL_TWSE_PROFILE = "https://openapi.twse.com.tw/v1/opendata/t187ap03_L"
URL_TPEX_PROFILE = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O"
URL_TWSE_PLEDGE = "https://openapi.twse.com.tw/v1/opendata/t187ap11_L"
URL_TPEX_PLEDGE = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap11_O"
URL_TWSE_TRANSFER = "https://openapi.twse.com.tw/v1/opendata/t187ap12_L"
URL_TPEX_TRANSFER = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap12_O"
URL_TWSE_NEWS = "https://openapi.twse.com.tw/v1/opendata/t187ap04_L"
URL_TPEX_NEWS = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap04_O"
URL_TWSE_VAL_ALL = "https://openapi.twse.com.tw/v1/exchangeReport/BWIBBU_ALL"
URL_TPEX_VAL_ALL = "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_peratio_analysis"
MOPS_BASE = "https://mopsov.twse.com.tw/mops/web"
MOPS_PDF_PREFIX = "https://mopsov.twse.com.tw/nas/STR/"

# 內部人申報轉讓：非真實倒貨之方式（信託／贈與等）自動過濾
NON_SELL_METHODS = ("信託", "贈與", "繼承", "保留運用", "洽特定人", "公開募集", "標借")
MARKET_SELL_KEYWORDS = ("一般交易", "鉅額", "盤後定價", "盤中")


def parse_company_profiles(twse_rows: Any, tpex_rows: Any) -> dict[str, dict[str, Any]]:
    """合併上市 t187ap03_L（中文鍵）與上櫃 mopsfin_t187ap03_O（全英文鍵）。"""
    out: dict[str, dict[str, Any]] = {}
    if isinstance(twse_rows, list):
        for raw in twse_rows:
            if not isinstance(raw, dict):
                continue
            r = normalize_row_keys(raw)
            code = str(r.get("公司代號") or "").strip()
            if not is_common_stock_code(code):
                continue
            ind_code = normalize_industry_code(r.get("產業別"))
            par_val, is_flex, par_label = parse_par_value(r.get("普通股每股面額"))
            out[code] = {
                "code": code,
                "name": str(r.get("公司簡稱") or "").strip(),
                "full_name": str(r.get("公司名稱") or "").strip(),
                "market": "TWSE",
                "ind_code": ind_code,
                "ind_name": INDUSTRY_MAP.get(ind_code, "其他業"),
                "par_val": par_val,
                "par_label": par_label,
                "is_flex_par": is_flex,
                "paid_in_cap": to_int_opt(r.get("實收資本額")) or 0,
                "issue_shares": to_int_opt(r.get("已發行普通股數或TDR原股發行股數")) or 0,
                "pref_shares": to_int_opt(r.get("特別股")) or 0,
                "priv_shares": to_int_opt(r.get("私募股數")) or 0,
                "web_url": safe_web_url(r.get("網址")),
                "listing_date": roc_to_ad_date(r.get("上市日期")),
            }

    if isinstance(tpex_rows, list):
        for raw in tpex_rows:
            if not isinstance(raw, dict):
                continue
            r = normalize_row_keys(raw)
            code = str(r.get("SecuritiesCompanyCode") or "").strip()
            if not is_common_stock_code(code):
                continue
            ind_code = normalize_industry_code(r.get("SecuritiesIndustryCode"))
            par_val, is_flex, par_label = parse_par_value(r.get("ParValueOfCommonStock"))
            out[code] = {
                "code": code,
                "name": str(r.get("CompanyAbbreviation") or "").strip(),
                "full_name": str(r.get("CompanyName") or "").strip(),
                "market": "TPEx",
                "ind_code": ind_code,
                "ind_name": INDUSTRY_MAP.get(ind_code, "其他業"),
                "par_val": par_val,
                "par_label": par_label,
                "is_flex_par": is_flex,
                "paid_in_cap": to_int_opt(r.get("Paidin.Capital.NTDollars")) or 0,
                "issue_shares": to_int_opt(r.get("IssueShares")) or 0,
                "pref_shares": to_int_opt(r.get("PreferredStock.shares")) or 0,
                "priv_shares": to_int_opt(r.get("PrivateStock.shares")) or 0,
                "web_url": safe_web_url(r.get("WebAddress")),
                "listing_date": roc_to_ad_date(r.get("DateOfListing")),
            }
    return out


def aggregate_director_pledges(
    rows_list: list[Any],
    meta_map: dict[str, dict[str, Any]],
) -> tuple[str, dict[str, dict[str, Any]]]:
    """自 t187ap11_L / mopsfin_t187ap11_O 彙總各公司全體董監持股與設質比。"""
    acc: dict[str, dict[str, Any]] = {}
    latest_ym = ""
    for rows in rows_list:
        if not isinstance(rows, list):
            continue
        for raw in rows:
            if not isinstance(raw, dict):
                continue
            r = normalize_row_keys(raw)
            code = str(r.get("公司代號") or "").strip()
            if not is_common_stock_code(code):
                continue
            ym_raw = str(r.get("資料年月") or "").strip()
            if ym_raw and ym_raw > latest_ym:
                latest_ym = ym_raw
            cur_sh = to_int_opt(r.get("目前持股")) or 0
            pledged = to_int_opt(r.get("設質股數")) or 0
            role = str(r.get("職稱") or "").strip()
            person = str(r.get("姓名") or "").strip()
            item = acc.setdefault(
                code,
                {
                    "dir_shares": 0,
                    "dir_pledged": 0,
                    "rows": 0,
                    "top_pledger": "",
                    "top_pledge_pct": 0.0,
                    "top_pledged_sh": 0,
                },
            )
            # 排除「之法人代表人」可能重複計入？實務上以個人與法人各自申報之設質股數為主，
            # 當職稱不含「利用他人」皆納入彙總；若單筆設質最高者紀錄供提示。
            item["dir_shares"] += max(cur_sh, 0)
            item["dir_pledged"] += max(pledged, 0)
            item["rows"] += 1
            if cur_sh > 0 and pledged > 0:
                p_pct = pledged / cur_sh * 100.0
                if pledged > item["top_pledged_sh"]:
                    item["top_pledged_sh"] = pledged
                    item["top_pledger"] = f"{role} {person}".strip()
                    item["top_pledge_pct"] = round(p_pct, 1)

    out: dict[str, dict[str, Any]] = {}
    for code, it in acc.items():
        sh = it["dir_shares"]
        pl = it["dir_pledged"]
        pledge_pct = round(pl / sh * 100.0, 2) if sh > 0 else 0.0
        issue_sh = (meta_map.get(code) or {}).get("issue_shares") or 0
        dir_pct = round(min(sh / issue_sh * 100.0, 100.0), 2) if issue_sh > 0 else None
        out[code] = {
            "dir_shares": sh,
            "dir_pledged": pl,
            "pledge_pct": min(pledge_pct, 100.0),
            "dir_pct": dir_pct,
            "top_pledger": it["top_pledger"] if pledge_pct >= 25.0 else "",
            "top_pledge_pct": it["top_pledge_pct"] if pledge_pct >= 25.0 else 0.0,
        }
    return latest_ym, out


def classify_transfer_is_sell(method: str) -> bool:
    """區分真實市場賣股 vs 信託／贈與等非賣壓申報。"""
    m = str(method or "").strip()
    if not m:
        return False
    if any(k in m for k in NON_SELL_METHODS):
        return False
    if any(k in m for k in MARKET_SELL_KEYWORDS):
        return True
    return False


def parse_insider_transfers(twse_rows: Any, tpex_rows: Any) -> list[dict[str, Any]]:
    """解析 t187ap12_L / mopsfin_t187ap12_O（相容 TWSE 申報人身分 / TPEx 申請人身分，濾空列）。"""
    out: list[dict[str, Any]] = []
    for market, rows in (("TWSE", twse_rows), ("TPEx", tpex_rows)):
        if not isinstance(rows, list):
            continue
        for raw in rows:
            if not isinstance(raw, dict):
                continue
            r = normalize_row_keys(raw)
            code = str(r.get("公司代號") or r.get("SecuritiesCompanyCode") or "").strip()
            if not is_common_stock_code(code):
                continue
            date_ad = roc_to_ad_date(r.get("出表日期") or r.get("Date"))
            name = str(r.get("公司名稱") or r.get("CompanyName") or "").strip()
            role = str(r.get("申報人身分") or r.get("申請人身分") or "").strip()
            person = str(r.get("姓名") or "").strip()
            method = str(r.get("預定轉讓方式及股數-轉讓方式") or "").strip()
            sh_own = to_int_opt(r.get("預定轉讓總股數-自有持股")) or 0
            sh_trust = to_int_opt(r.get("預定轉讓總股數-保留運用決定權信託股數")) or 0
            sh_alt = to_int_opt(r.get("預定轉讓方式及股數-轉讓股數")) or 0
            shares = (sh_own + sh_trust) if (sh_own + sh_trust) > 0 else sh_alt
            period = str(r.get("有效轉讓期間") or "").strip()
            is_sell = classify_transfer_is_sell(method)
            out.append(
                {
                    "date": date_ad,
                    "code": code,
                    "name": name,
                    "market": market,
                    "role": role,
                    "person": person,
                    "method": method,
                    "shares": shares,
                    "lots": round(shares / 1000.0, 1),
                    "period": period,
                    "is_sell": is_sell,
                }
            )
    return out


class _ConfTableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._in_tr = False
        self._in_td = False
        self._row: list[str] = []
        self._cell: list[str] = []
        self.rows: list[list[str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "tr":
            self._in_tr = True
            self._row = []
        elif tag == "td" and self._in_tr:
            self._in_td = True
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "td" and self._in_td:
            self._in_td = False
            self._row.append(re.sub(r"\s+", " ", "".join(self._cell)).strip())
        elif tag == "tr" and self._in_tr:
            self._in_tr = False
            if self._row:
                self.rows.append(self._row)

    def handle_data(self, data: str) -> None:
        if self._in_td:
            self._cell.append(data)


def parse_conferences_html(html_text: str, market: str) -> list[dict[str, Any]]:
    """解析 MOPS ajax_t100sb02_1 法說會一覽表與簡報 PDF 檔名。"""
    parser = _ConfTableParser()
    parser.feed(html_text)
    out: list[dict[str, Any]] = []
    for r in parser.rows:
        if len(r) < 7:
            continue
        code = r[0].strip()
        if not is_common_stock_code(code):
            continue
        name = r[1].strip()
        date_ad = roc_to_ad_date(r[2])
        if not date_ad:
            continue
        time_str = r[3].strip()
        topic = clean_note_text(r[5])
        joined_tail = " ".join(r[6:])
        pdf_m = re.search(r"([A-Za-z0-9_-]+M\d+\.pdf|[A-Za-z0-9_-]+\.pdf)", joined_tail, re.I)
        pdf_file = pdf_m.group(1) if pdf_m else ""
        # 優先取中文簡報檔（含 M）
        all_pdfs = re.findall(r"([A-Za-z0-9_-]+\.pdf)", joined_tail, re.I)
        cn_pdfs = [p for p in all_pdfs if "M" in p.upper()]
        if cn_pdfs:
            pdf_file = cn_pdfs[0]
        pdf_url = f"{MOPS_PDF_PREFIX}{pdf_file}" if pdf_file else ""
        vid_m = re.search(r"(https?://irconference\.twse\.com\.tw/[^\s'\"<>]+)", joined_tail, re.I)
        video_url = safe_web_url(vid_m.group(1)) if vid_m else ""
        ir_url = ""
        for cell in r[6:10]:
            u_m = re.search(r"(https?://[^\s'\"<>]+)", cell)
            if u_m and "irconference" not in u_m.group(1).lower():
                ir_url = safe_web_url(u_m.group(1))
                break
        out.append(
            {
                "code": code,
                "name": name,
                "market": market,
                "date": date_ad,
                "time": time_str,
                "topic": topic[:140],
                "pdf_file": pdf_file,
                "pdf_url": pdf_url,
                "video_url": video_url,
                "ir_url": ir_url,
            }
        )
    return out


def _extract_row_numbers(line: str) -> list[float]:
    """從文字行依序抽取數字，支援千分位、% 與會計括號負數 '(0.15)'。"""
    tokens = re.findall(r"[(\（]-?\d[\d,]*(?:\.\d+)?[)\）]%?|[-+]?\d[\d,]*(?:\.\d+)?%?", line)
    out: list[float] = []
    for tok in tokens:
        v = to_float_opt(tok)
        if v is not None:
            out.append(v)
    return out


def parse_self_reported_eps(record: dict[str, Any]) -> dict[str, Any] | None:
    """自官方重訊原文（未截斷）解析注意股單月/雙月自結 EPS 速報。

    防護重點：
    1. 排除僅公告「負債比率/流動比率/速動比率」之重訊（不含每股盈餘/純益）。
    2. 先剝除第 1–4 點固定警語（「1.事實發生日」、「4.財務業務資訊（...每股盈餘...）」），
       徹底杜絕誤抓事實發生日或「4.0」段號！
    3. 同時支援櫃買直式表（當月／去年同月／增減%）與證交所橫式表（最近一月／增減%／最近一季）。
    4. 支援「每股盈餘(元)」換行後數字在下一行之排版、會計括號負數 (0.15) -> -0.15 與彈性面額備註。
    """
    r = normalize_row_keys(record)
    title = clean_note_text(r.get("主旨") or r.get("Subject") or r.get("title"))
    body = str(r.get("說明") or r.get("Description") or r.get("body") or "")
    if not body:
        return None
    trigger_kw = ("注意交易資訊", "股價波動", "股價變動", "自結")
    if not any(k in title for k in trigger_kw):
        return None
    if not re.search(r"每股(?:盈餘|純益)", body):
        return None
    code = str(r.get("公司代號") or r.get("SecuritiesCompanyCode") or r.get("code") or "").strip()
    if not is_common_stock_code(code):
        return None
    name = str(r.get("公司名稱") or r.get("CompanyName") or r.get("name") or "").strip()
    spoke_date = roc_to_ad_date(r.get("發言日期") or r.get("date"))
    spoke_time = str(r.get("發言時間") or r.get("time") or "").strip()

    # 面額提示（例如 8932 智通* 2.5 元）
    par_note = ""
    pm = re.search(r"每股面額[^\d]{0,8}(\d+(?:\.\d+)?)\s*元?", body)
    if pm:
        p_num = float(pm.group(1))
        if abs(p_num - 10.0) > 1e-3:
            par_note = f"面額{p_num:g}元"

    # 剝除固定表頭警語（「保障自身權益）:」或「4.財務業務資訊...：」之後才是真正財報數據表）
    table_body = body
    m_hdr = re.search(r"保障自身權益[)）]\s*[:：]", body)
    if m_hdr:
        table_body = body[m_hdr.end() :]
    else:
        m_hdr2 = re.search(r"4\.\s*財務業務資訊[\s\S]{0,260}?[:：]", body)
        if m_hdr2:
            table_body = body[m_hdr2.end() :]
    # 截掉第 5 點之後的附註
    m_end = re.search(r"\n\s*5\.\s*有無", table_body)
    if m_end:
        table_body = table_body[: m_end.start()]

    if not re.search(r"每股(?:盈餘|純益)", table_body):
        return None

    # 判斷是否為 TWSE 橫式並列三欄表（月 | 季 | 四季累計）
    is_wide_twse = bool(re.search(r"最近一月[\s\S]{0,80}最近一季", table_body))

    mon_block = table_body
    if not is_wide_twse:
        m_sec = re.search(
            r"(?:\(1\)|（1）)?\s*(?:單月|最近一個?月單月|最近二個月)([\s\S]{0,1200}?)(?=(?:\(2\)|（2）|單季|最近一季|最近四季|累計))",
            table_body,
        )
        if m_sec and re.search(r"每股(?:盈餘|純益)", m_sec.group(1)):
            mon_block = m_sec.group(1)

    # 只從表格區段抽取期間（避免誤抓事實發生日）
    period_m = re.search(
        r"(\d{2,3}\s*年\s*\d{1,2}\s*(?:[~～至\-]\s*\d{1,2}\s*)?月|\(\s*\d{2,3}/\d{1,2}(?:\s*[~～\-]\s*\d{1,2})?\s*\))",
        mon_block,
    )
    period = re.sub(r"[\s()（）]", "", period_m.group(1)) if period_m else ""
    p_norm_m = re.search(r"(\d{2,3})\D+(\d{1,2}(?:[~～至\-]\d{1,2})?)", period)
    period_norm = f"{p_norm_m.group(1)}-{re.sub(r'[~～至]', '-', p_norm_m.group(2))}" if p_norm_m else period

    def _parse_line_val_yoy(ln_text: str) -> tuple[float | None, float | None]:
        cleaned = re.sub(r"\(\s*註\d*\s*\)|（\s*註\d*\s*）", "", ln_text)
        tokens = re.findall(r"[(\（]-?\d[\d,]*(?:\.\d+)?[)\）]%?|[-+]?\d[\d,]*(?:\.\d+)?%?", cleaned)
        if not tokens:
            return None, None
        val = to_float_opt(tokens[0])
        yoy = None
        if is_wide_twse:
            if len(tokens) >= 2 and "%" in tokens[1]:
                yoy = to_float_opt(tokens[1])
            elif len(tokens) >= 2 and len(tokens) <= 3:
                yoy = to_float_opt(tokens[1])
        else:
            if len(tokens) >= 3:
                yoy = to_float_opt(tokens[2])
            elif len(tokens) == 2 and "%" in tokens[1]:
                yoy = to_float_opt(tokens[1])
        return val, yoy

    skip_kws = ("保障自身權益", "可能無法直接比較", "財務業務資訊", "每股淨值", "每股股利", "加權平均", "核閱", "查核", "減資")
    lines = [ln.strip() for ln in mon_block.splitlines()]
    rev_m: float | None = None
    pretax_m: float | None = None
    ni_m: float | None = None
    eps_val: float | None = None
    eps_yoy: float | None = None

    for i, ln in enumerate(lines):
        if not ln or any(k in ln for k in skip_kws):
            continue
        if eps_val is None and re.search(r"每股(?:盈餘|純益)", ln):
            v, y = _parse_line_val_yoy(ln)
            if v is None:
                for j in range(i + 1, min(i + 4, len(lines))):
                    nxt = lines[j]
                    if nxt and not set(nxt).issubset({"-", "=", "─", " "}) and not nxt.startswith("("):
                        v, y = _parse_line_val_yoy(nxt)
                        if v is not None:
                            break
                    elif nxt and re.match(r"^\(\d", nxt):
                        v, y = _parse_line_val_yoy(nxt)
                        if v is not None:
                            break
            if v is not None:
                eps_val = round(v, 2)
                eps_yoy = round(y, 1) if y is not None else None
        elif rev_m is None and re.search(r"營業收入", ln):
            v, _ = _parse_line_val_yoy(ln)
            if v is not None:
                rev_m = round(v, 2)
        elif pretax_m is None and re.search(r"稅前(?:淨利|純益|損益)", ln):
            v, _ = _parse_line_val_yoy(ln)
            if v is not None:
                pretax_m = round(v, 2)
        elif ni_m is None and re.search(r"(?:歸屬(?:於)?母公司(?:業主)?(?:之)?(?:淨利|損益)?|稅後淨利|本期淨利)", ln):
            v, _ = _parse_line_val_yoy(ln)
            if v is None and i + 1 < len(lines) and "業主淨利" in lines[i + 1]:
                v, _ = _parse_line_val_yoy(lines[i + 1])
            if v is not None:
                ni_m = round(v, 2)

    if eps_val is None or abs(eps_val) > 200:
        return None

    return {
        "code": code,
        "name": name,
        "date": spoke_date,
        "time": spoke_time,
        "period": period or spoke_date[:7],
        "period_norm": period_norm or spoke_date[:7],
        "rev_m": rev_m,
        "pretax_m": pretax_m,
        "ni_m": ni_m,
        "eps": eps_val,
        "eps_yoy": eps_yoy,
        "par_note": par_note,
        "is_update": "補充" in title or "更正" in title,
    }


def merge_self_reported_eps(
    existing: list[dict[str, Any]],
    incoming: list[dict[str, Any]],
    keep_days: int = 45,
) -> list[dict[str, Any]]:
    """依 (code, period_norm) 去重，保留發言時間較新者（支援次日補充說明覆寫）。"""
    cutoff = (now_tw() - timedelta(days=keep_days)).strftime("%Y-%m-%d")
    by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for item in existing + incoming:
        if not item or not item.get("code") or not item.get("date"):
            continue
        if item["date"] < cutoff:
            continue
        key = (item["code"], item.get("period_norm") or item["date"][:7])
        prev = by_key.get(key)
        cur_stamp = (item.get("date", ""), item.get("time", ""), 1 if item.get("is_update") else 0)
        if prev is None:
            by_key[key] = item
        else:
            prev_stamp = (prev.get("date", ""), prev.get("time", ""), 1 if prev.get("is_update") else 0)
            if cur_stamp >= prev_stamp:
                by_key[key] = item
    return sorted(by_key.values(), key=lambda x: (x.get("date", ""), x.get("time", "")), reverse=True)


def _fetch_mops_t05st02_backfill(client: HttpClient, days: int) -> list[dict[str, Any]]:
    """選擇性回補近 N 天 MOPS 官方歷史重訊（取得未截斷原文供注意股自結 EPS 種子）。"""
    collected: list[dict[str, Any]] = []
    dt_now = now_tw()
    for offset in range(days):
        d = dt_now - timedelta(days=offset)
        if d.weekday() >= 5:  # 跳過週末減少無效請求
            continue
        roc_y = d.year - 1911
        try:
            list_html = client.post_text(
                f"{MOPS_BASE}/ajax_t05st02",
                {
                    "encodeURIComponent": "1",
                    "step": "1",
                    "step00": "0",
                    "firstin": "1",
                    "off": "1",
                    "TYPEK": "all",
                    "year": str(roc_y),
                    "month": f"{d.month:02d}",
                    "day": f"{d.day:02d}",
                },
                referer=f"{MOPS_BASE}/t05st02",
            )
        except Exception as exc:
            print(f"  [t05st02 backfill] {d:%Y-%m-%d} ERR: {exc}")
            continue
        # 尋找含「注意交易資訊 / 股價波動 / 股價變動」且含 <form> hidden inputs 的列
        trs = re.findall(r"<tr[^>]*class=['\"]?(?:even|odd)['\"]?[^>]*>(.*?)</tr>", list_html, re.S)
        day_hits = 0
        for tr in trs:
            if not re.search(r"注意交易資訊|股價波動|股價變動", tr):
                continue
            tds = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", x)).replace("&nbsp;", " ").strip() for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
            if len(tds) < 5 or not is_common_stock_code(tds[2]):
                continue
            # MOPS ajax_t05st02 已將完整未截斷公告內文直接嵌在列內 <input type='hidden' name='hXXXX' value='...'>！
            inputs = re.findall(r"<input[^>]+name=['\"]([^'\"]+)['\"][^>]+value=['\"]([^'\"]*)['\"]", tr, re.I)
            body = ""
            for _iname, ival in inputs:
                if "事實發生日" in ival or "每股盈餘" in ival or "每股純益" in ival:
                    body = ival.replace("&nbsp;", " ").replace("&#10;", "\n").replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
                    break
            if not body:
                continue
            rec = {
                "公司代號": tds[2],
                "公司名稱": tds[3],
                "發言日期": tds[0],
                "發言時間": tds[1],
                "主旨": tds[4],
                "說明": body,
            }
            parsed = parse_self_reported_eps(rec)
            if parsed:
                collected.append(parsed)
                day_hits += 1
        print(f"  [t05st02 backfill] {d:%Y-%m-%d}: parsed={day_hits}")
    return collected


def parse_t56sb12_html(html_text: str, market: str) -> list[dict[str, Any]]:
    """解析 MOPS ajax_t56sb12 每日上市/上櫃事前申報轉讓日報表（SY/OY）。

    註：ajax_t56sb12 首欄「異動情形」可能為 <th> 而非 <td>，故逐列同時擷取 <th>/<td> 並依日期欄位置對齊。
    """
    out: list[dict[str, Any]] = []
    for tr_html in re.findall(r"<tr[^>]*>(.*?)</tr>", html_text, re.S | re.I):
        raw_cells = re.findall(r"<(?:td|th)[^>]*>(.*?)</(?:td|th)>", tr_html, re.S | re.I)
        if len(raw_cells) < 16:
            continue
        r = [
            re.sub(r"\s+", " ", __import__("html").unescape(re.sub(r"<[^>]+>", "", c))).replace("\xa0", " ").strip()
            for c in raw_cells
        ]
        # 對齊日期欄位置：若首欄即民國日期代表無 <th> 異動欄，否則 offset=1
        if roc_to_ad_date(r[0]):
            status_txt = ""
            off = 0
        elif len(r) >= 17 and roc_to_ad_date(r[1]):
            status_txt = r[0]
            off = 1
        else:
            continue
        if "取消" in status_txt or "撤銷" in status_txt:
            continue
        code = r[off + 1].strip()
        if not is_common_stock_code(code):
            continue
        date_ad = roc_to_ad_date(r[off])
        if not date_ad:
            continue
        name = r[off + 2].strip()
        role = r[off + 3].strip()
        person = r[off + 4].strip()
        method = r[off + 5].strip()
        sh_alt = to_int_opt(r[off + 6]) or 0
        sh_own = to_int_opt(r[off + 11]) or 0
        sh_trust = to_int_opt(r[off + 12]) or 0
        shares = (sh_own + sh_trust) if (sh_own + sh_trust) > 0 else sh_alt
        period = re.sub(r"\s+", "", r[off + 15].strip())
        out.append(
            {
                "date": date_ad,
                "code": code,
                "name": name,
                "market": market,
                "role": role,
                "person": person,
                "method": method,
                "shares": shares,
                "lots": round(shares / 1000.0, 1),
                "period": period,
                "is_sell": classify_transfer_is_sell(method),
            }
        )
    return out


def _fetch_mops_t56sb12_backfill(client: HttpClient, days: int) -> list[dict[str, Any]]:
    """回補最近 N 日之 MOPS 事前申報轉讓日報表（跳過週末，上市 SY ＋ 上櫃 OY）。"""
    collected: list[dict[str, Any]] = []
    dt_now = now_tw()
    for offset in range(days):
        d = dt_now - timedelta(days=offset)
        if d.weekday() >= 5:
            continue
        roc_y = d.year - 1911
        day_total = 0
        day_sells = 0
        for rep, mkt_label in (("SY", "TWSE"), ("OY", "TPEx")):
            try:
                html = client.post_text(
                    f"{MOPS_BASE}/ajax_t56sb12",
                    {
                        "run": "",
                        "step": "2",
                        "year": str(roc_y),
                        "month": f"{d.month:02d}",
                        "day": f"{d.day:02d}",
                        "report": rep,
                        "firstin": "true",
                    },
                    referer=f"{MOPS_BASE}/t56sb12_q1" if rep == "SY" else f"{MOPS_BASE}/t56sb12_q2",
                )
                rows = parse_t56sb12_html(html, mkt_label)
                collected.extend(rows)
                day_total += len(rows)
                day_sells += sum(1 for x in rows if x.get("is_sell"))
            except Exception as exc:
                print(f"  [t56sb12 backfill] {d:%Y-%m-%d} {rep} ERR: {exc}")
        print(f"  [t56sb12 backfill] {d:%Y-%m-%d}: total={day_total}, market_sell={day_sells}")
    return collected


def fetch_daily_valuation(client: HttpClient) -> dict[str, Any]:
    """抓取 TWSE BWIBBU_d 與 TPEx peQryDate 最新交易日官方 PE/PB（自動回溯最多 5 日避開假日）。"""
    twse_date = ""
    twse_map: dict[str, dict[str, Any]] = {}
    dt_now = now_tw()
    for offset in range(6):
        d = dt_now - timedelta(days=offset)
        if d.weekday() >= 5:
            continue
        ymd = d.strftime("%Y%m%d")
        try:
            j = client.get_json(
                f"https://www.twse.com.tw/rwd/zh/afterTrading/BWIBBU_d?response=json&date={ymd}&selectType=ALL",
                polite=(offset > 0),
            )
            if j.get("stat") == "OK" and j.get("data"):
                twse_date = d.strftime("%Y-%m-%d")
                for row in j["data"]:
                    if len(row) < 8 or not is_common_stock_code(row[0]):
                        continue
                    twse_map[str(row[0]).strip()] = {
                        "close": to_float_opt(row[2]),
                        "yield": to_float_opt(row[3]),
                        "pe": to_float_opt(row[5]),
                        "pb": to_float_opt(row[6]),
                        "fin_q": str(row[7] or "").strip(),
                    }
                break
        except Exception:
            continue
    if not twse_map:
        try:
            rows = client.get_json(URL_TWSE_VAL_ALL)
            for raw in rows:
                r = normalize_row_keys(raw)
                code = str(r.get("Code") or "").strip()
                if not is_common_stock_code(code):
                    continue
                twse_date = twse_date or roc_to_ad_date(r.get("Date"))
                twse_map[code] = {
                    "close": None,
                    "yield": to_float_opt(r.get("DividendYield")),
                    "pe": to_float_opt(r.get("PEratio")),
                    "pb": to_float_opt(r.get("PBratio")),
                    "fin_q": "",
                }
        except Exception as exc:
            print(f"  [val] TWSE fallback ERR: {exc}")

    tpex_date = ""
    tpex_map: dict[str, dict[str, Any]] = {}
    for offset in range(6):
        d = dt_now - timedelta(days=offset)
        if d.weekday() >= 5:
            continue
        ymd = d.strftime("%Y/%m/%d")
        try:
            j = client.get_json(
                f"https://www.tpex.org.tw/www/zh-tw/afterTrading/peQryDate?date={ymd}&id=&response=json",
                polite=(offset > 0),
            )
            tables = j.get("tables") or []
            rows = j.get("data") or (tables[0].get("data") if tables else [])
            if rows:
                tpex_date = d.strftime("%Y-%m-%d")
                for row in rows:
                    if len(row) < 7 or not is_common_stock_code(row[0]):
                        continue
                    tpex_map[str(row[0]).strip()] = {
                        "close": None,
                        "yield": to_float_opt(row[5]),
                        "pe": to_float_opt(row[2]),
                        "pb": to_float_opt(row[6]),
                        "fin_q": str(row[7] or "").strip() if len(row) > 7 else "",
                    }
                break
        except Exception:
            continue
    if not tpex_map:
        try:
            rows = client.get_json(URL_TPEX_VAL_ALL)
            for raw in rows:
                r = normalize_row_keys(raw)
                code = str(r.get("SecuritiesCompanyCode") or "").strip()
                if not is_common_stock_code(code):
                    continue
                tpex_date = tpex_date or roc_to_ad_date(r.get("Date"))
                tpex_map[code] = {
                    "close": None,
                    "yield": to_float_opt(r.get("YieldRatio")),
                    "pe": to_float_opt(r.get("PriceEarningRatio")),
                    "pb": to_float_opt(r.get("PriceBookRatio")),
                    "fin_q": "",
                }
        except Exception as exc:
            print(f"  [val] TPEx fallback ERR: {exc}")

    merged = {**twse_map, **tpex_map}
    return {
        "schema_version": 1,
        "updated_at": now_tw_iso(),
        "twse_date": twse_date,
        "tpex_date": tpex_date,
        "stocks": merged,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="抓取公司基本資料、董監設質、內部人轉讓、法說會與自結 EPS")
    ap.add_argument("--mode", choices=("daily", "weekly", "all"), default="all")
    ap.add_argument("--backfill-mops-days", type=int, default=0, help="回補最近 N 天 MOPS 注意股重訊原文")
    ap.add_argument("--backfill-transfers-days", type=int, default=0, help="回補最近 N 天 MOPS 內部人事前申報轉讓日報表")
    ap.add_argument("--data-dir", default="data/raw")
    args = ap.parse_args()

    raw_dir = Path(args.data_dir)
    raw_dir.mkdir(parents=True, exist_ok=True)
    client = HttpClient(timeout=30, min_delay=1.5, max_delay=2.2)

    meta_path = raw_dir / "company_meta.json.gz"
    meta_existing = load_gz_json(meta_path, default={}) or {}
    meta_map: dict[str, dict[str, Any]] = dict(meta_existing.get("stocks") or {})

    if args.mode in ("weekly", "all"):
        print("[corp] 1. 抓取公司基本資料（t187ap03_L / mopsfin_t187ap03_O）...")
        try:
            tw_p = client.get_json(URL_TWSE_PROFILE, polite=False)
            tp_p = client.get_json(URL_TPEX_PROFILE)
            parsed_meta = parse_company_profiles(tw_p, tp_p)
            if len(parsed_meta) >= 1500:
                meta_map = parsed_meta
                flex_cnt = sum(1 for v in meta_map.values() if v.get("is_flex_par"))
                atomic_write_gz_json(
                    meta_path,
                    {"schema_version": 1, "updated_at": now_tw_iso(), "stocks": meta_map},
                )
                print(f"  OK 基本資料 {len(meta_map)} 檔（非10元彈性面額 {flex_cnt} 檔）")
            else:
                print(f"  SKIP 基本資料筆數異常 {len(parsed_meta)}，保留舊檔")
        except Exception as exc:
            print(f"  ERR 基本資料: {exc}")

        print("[corp] 2. 抓取董監持股與設質明細（t187ap11_L / mopsfin_t187ap11_O）...")
        pledge_path = raw_dir / "director_pledges.json.gz"
        try:
            tw_pl = client.get_json(URL_TWSE_PLEDGE, timeout=30)
            tp_pl = client.get_json(URL_TPEX_PLEDGE, timeout=45)
            ym, pledges = aggregate_director_pledges([tw_pl, tp_pl], meta_map)
            if len(pledges) >= 1400:
                atomic_write_gz_json(
                    pledge_path,
                    {"schema_version": 1, "updated_at": now_tw_iso(), "ym": ym, "stocks": pledges},
                )
                high_pl = sum(1 for v in pledges.values() if v["pledge_pct"] >= 50)
                print(f"  OK 董監設質 {len(pledges)} 檔（資料年月 {ym}，設質≥50% 共 {high_pl} 檔）")
            else:
                print(f"  SKIP 董監設質筆數異常 {len(pledges)}，保留舊檔")
        except Exception as exc:
            print(f"  ERR 董監設質: {exc}")

        print("[corp] 3. 抓取法說會一覽表與 PDF（ajax_t100sb02_1，近2月＋當月＋下月）...")
        conf_path = raw_dir / "conferences.json.gz"
        conf_existing = load_gz_json(conf_path, default={}) or {}
        conf_list: list[dict[str, Any]] = list(conf_existing.get("items") or [])
        dt = now_tw()
        months_to_fetch: list[tuple[int, int]] = []
        for delta in (-2, -1, 0, 1):
            y, m = dt.year, dt.month + delta
            while m <= 0:
                y -= 1
                m += 12
            while m > 12:
                y += 1
                m -= 12
            months_to_fetch.append((y, m))
        new_confs: list[dict[str, Any]] = []
        for y, m in months_to_fetch:
            roc_y = y - 1911
            for tk, mkt_label in (("sii", "TWSE"), ("otc", "TPEx")):
                try:
                    html = client.post_text(
                        f"{MOPS_BASE}/ajax_t100sb02_1",
                        {
                            "encodeURIComponent": "1",
                            "step": "1",
                            "firstin": "1",
                            "off": "1",
                            "TYPEK": tk,
                            "year": str(roc_y),
                            "month": f"{m:02d}",
                            "co_id": "",
                        },
                        referer=f"{MOPS_BASE}/t100sb02_1",
                    )
                    parsed_c = parse_conferences_html(html, mkt_label)
                    new_confs.extend(parsed_c)
                    print(f"  法說會 {y}-{m:02d} {tk}: {len(parsed_c)} 場")
                except Exception as exc:
                    print(f"  法說會 {y}-{m:02d} {tk} ERR: {exc}")
        cutoff_c = (dt - timedelta(days=180)).strftime("%Y-%m-%d")
        dedup_c: dict[tuple[str, str, str], dict[str, Any]] = {}
        for item in conf_list + new_confs:
            if not item.get("date") or item["date"] < cutoff_c:
                continue
            k = (item["code"], item["date"], item.get("time", ""))
            prev = dedup_c.get(k)
            if prev is None or (not prev.get("pdf_url") and item.get("pdf_url")):
                dedup_c[k] = item
        final_confs = sorted(dedup_c.values(), key=lambda x: (x["date"], x["code"]), reverse=True)
        atomic_write_gz_json(
            conf_path,
            {"schema_version": 1, "updated_at": now_tw_iso(), "items": final_confs},
        )
        print(f"  OK 法說會累積 {len(final_confs)} 場")

    if args.mode in ("daily", "all"):
        print("[corp] 4. 抓取每日內部人申報轉讓（t187ap12_L / mopsfin_t187ap12_O）...")
        tr_path = raw_dir / "insider_transfers.json.gz"
        tr_existing = load_gz_json(tr_path, default={}) or {}
        old_tr: list[dict[str, Any]] = list(tr_existing.get("items") or [])
        new_tr: list[dict[str, Any]] = []
        try:
            tw_tr = client.get_json(URL_TWSE_TRANSFER)
            tp_tr = client.get_json(URL_TPEX_TRANSFER)
            new_tr = parse_insider_transfers(tw_tr, tp_tr)
            print(f"  當日 OpenAPI 內部人轉讓: {len(new_tr)} 筆")
        except Exception as exc:
            print(f"  ERR 內部人轉讓 OpenAPI: {exc}")
        if args.backfill_transfers_days > 0:
            print(f"  執行近 {args.backfill_transfers_days} 天 MOPS ajax_t56sb12 申報轉讓回補...")
            new_tr.extend(_fetch_mops_t56sb12_backfill(client, args.backfill_transfers_days))
        if new_tr or old_tr:
            cutoff_t = (now_tw() - timedelta(days=30)).strftime("%Y-%m-%d")
            dedup_t: dict[tuple[Any, ...], dict[str, Any]] = {}
            for it in old_tr + new_tr:
                if not it.get("date") or it["date"] < cutoff_t:
                    continue
                k = (it["date"], it["code"], it.get("person", ""), it.get("method", ""), it.get("shares", 0))
                dedup_t[k] = it
            final_tr = sorted(dedup_t.values(), key=lambda x: (x["date"], x["code"]), reverse=True)
            atomic_write_gz_json(
                tr_path,
                {"schema_version": 1, "updated_at": now_tw_iso(), "items": final_tr},
            )
            sell_cnt = sum(1 for x in final_tr if x.get("is_sell"))
            print(f"  OK 內部人轉讓新增={len(new_tr)} 筆，近30日累積={len(final_tr)} 筆（賣股類={sell_cnt}）")
        else:
            print("  SKIP 無新舊內部人轉讓資料")

        print("[corp] 5. 抓取注意股單月自結 EPS 重訊（t187ap04_L / mopsfin_t187ap04_O）...")
        se_path = raw_dir / "self_reported_eps.json.gz"
        se_existing = load_gz_json(se_path, default={}) or {}
        old_se: list[dict[str, Any]] = list(se_existing.get("items") or [])
        new_se: list[dict[str, Any]] = []
        try:
            tw_n = client.get_json(URL_TWSE_NEWS)
            tp_n = client.get_json(URL_TPEX_NEWS)
            for src_rows in (tw_n, tp_n):
                if isinstance(src_rows, list):
                    for rec in src_rows:
                        if isinstance(rec, dict):
                            p = parse_self_reported_eps(rec)
                            if p:
                                new_se.append(p)
            print(f"  當日 OpenAPI 解析到自結 EPS: {len(new_se)} 筆")
        except Exception as exc:
            print(f"  ERR 每日重訊: {exc}")
        if args.backfill_mops_days > 0:
            print(f"  執行近 {args.backfill_mops_days} 天 MOPS ajax_t05st02 原文回補...")
            new_se.extend(_fetch_mops_t05st02_backfill(client, args.backfill_mops_days))
        merged_se = merge_self_reported_eps(old_se, new_se, keep_days=45)
        atomic_write_gz_json(
            se_path,
            {"schema_version": 1, "updated_at": now_tw_iso(), "items": merged_se},
        )
        print(f"  OK 自結 EPS 累積 {len(merged_se)} 筆")

        print("[corp] 6. 抓取每日官方 PE/PB 對照（BWIBBU_d / peQryDate）...")
        val_path = raw_dir / "daily_valuation.json.gz"
        try:
            val_payload = fetch_daily_valuation(client)
            if len(val_payload["stocks"]) >= 1200:
                atomic_write_gz_json(val_path, val_payload)
                print(
                    f"  OK 官方每日 PE/PB：{len(val_payload['stocks'])} 檔 "
                    f"(TWSE={val_payload['twse_date']}, TPEx={val_payload['tpex_date']})"
                )
            else:
                print(f"  SKIP 官方每日 PE/PB 筆數不足 {len(val_payload['stocks'])}")
        except Exception as exc:
            print(f"  ERR 官方每日 PE/PB: {exc}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
