"""抓取公司基本資料、董監設質、內部人轉讓、法說會 PDF、注意股自結 EPS、5年股利、CB/現增與每日官方 PE/PB（v2.0）。"""

from __future__ import annotations

import argparse
import csv
import html as html_lib
import io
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
    atomic_write_gz_if_changed,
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

# 官方 API 端點（均已於 2026-12-26 實測 HTTP 200）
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
# v2.0 新增：上市最新董事會股利預告（嚴禁使用停更於 2021 年之 mopsfin_t187ap39_O / t187ap39_L！）
URL_TWSE_DIV = "https://openapi.twse.com.tw/v1/opendata/t187ap45_L"
# v2.0 新增：全台流通可轉債（CB）發行資料與每日收盤市價 CSV、公開申購現增與撥券日
URL_TPEX_CB = "https://www.tpex.org.tw/openapi/v1/bond_ISSBD5_data"
URL_TPEX_CB_CSV_TMPL = "https://www.tpex.org.tw/storage/bond_zone/tradeinfo/cb/{year}/{ym}/RSta0113.{ymd}-C.csv"
URL_TWSE_PUBLIC_FORM = "https://www.twse.com.tw/rwd/zh/announcement/publicForm"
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


def _fold_wrapped_table_lines(lines: list[str]) -> list[str]:
    """折疊 MOPS 公告中跨行斷裂之科目名稱（專治 6614 / 6590 / 3558 排版）。"""
    num_re = re.compile(r"(?:[(\（]-?\d[\d,]*(?:\.\d+)?[)\）]%?|[-+]?\d[\d,]*(?:\.\d+)?%?)")
    unit_clean_re = re.compile(r"[(\（]\s*(?:百萬(?:元)?|仟元|千元|元|註\d*)\s*[)\）]")

    def _has_data_num(s: str) -> bool:
        stripped = unit_clean_re.sub("", s)
        return bool(num_re.search(stripped))

    def _is_sep(s: str) -> bool:
        return not s or set(s).issubset({"-", "=", "─", "－", " ", "　", "—"})

    label_start_re = re.compile(r"^(?:營業|稅前|稅後|歸屬|本期|每股|稅後每股)")
    label_cont_re = re.compile(r"^(?:收入|淨利|純益|損益|母公司|業主|盈餘|[(\（]?(?:百萬|元|註))")
    label_only_re = re.compile(
        r"^(?:營業收入|稅前(?:淨利|純益|損益)|歸屬(?:於)?母公司|業主(?:淨利|純益|損益)|"
        r"稅後(?:淨利|純益|純益淨利)|本期(?:淨利|純益)|(?:稅後)?每股(?:盈餘|純益))"
    )

    folded: list[str] = []
    i = 0
    n = len(lines)
    while i < n:
        cur = lines[i].strip()
        if _is_sep(cur):
            i += 1
            continue

        # Case A (如 6614): 行首為科目殘片且右側已有數字，後續 1–2 行是無數字之科目續行
        if label_start_re.match(cur) and _has_data_num(cur):
            m_lead = re.match(r"^([^\d+\-(\（]+)(.*)$", cur)
            if m_lead:
                prefix, rest = m_lead.group(1).strip(), m_lead.group(2).strip()
                j = i + 1
                conts: list[str] = []
                while j < n and len(conts) < 2:
                    nxt = lines[j].strip()
                    if _is_sep(nxt) or _has_data_num(nxt):
                        break
                    if label_cont_re.match(nxt) and len(nxt) <= 20:
                        conts.append(nxt)
                        j += 1
                    else:
                        break
                if conts:
                    folded.append(f"{prefix}{''.join(conts)} {rest}")
                    i = j
                    continue

        # Case B (如 6590 / 3558): 本行僅科目名稱無數字，下一行（或下兩行）才出現 (百萬元) 與數字
        if label_only_re.match(cur) and not _has_data_num(cur):
            parts = [cur]
            j = i + 1
            merged_num = False
            while j < n and (j - i) <= 3:
                nxt = lines[j].strip()
                if _is_sep(nxt):
                    j += 1
                    continue
                if _has_data_num(nxt):
                    parts.append(nxt)
                    j += 1
                    merged_num = True
                    break
                if label_cont_re.match(nxt) and len(nxt) <= 20:
                    parts.append(nxt)
                    j += 1
                else:
                    break
            if merged_num:
                folded.append(" ".join(parts))
                i = j
                continue

        folded.append(cur)
        i += 1
    return folded


def _extract_period_and_span(block: str, fallback_ym: str = "") -> tuple[str, str, int]:
    """自表格區段解析 (period_raw, period_norm, span_months)。

    span_months:
      1 = 單月自結（×3.0 換算單季）
      2 = 雙月累計（×1.5 換算單季）
      3 = 單季自結（×1.0 直接比對）
    """
    # 1. 優先比對雙月區間（115年10~11月 / 115年12月~116年1月 / 115/10~11 / 115/12~116/1）
    m_bi_zh = re.search(
        r"(\d{2,3})\s*年\s*(\d{1,2})\s*月?\s*[~～至\-]\s*(?:(\d{2,3})\s*年\s*)?(\d{1,2})\s*月",
        block,
    )
    if m_bi_zh:
        y1, m1, y2, m2 = m_bi_zh.group(1), int(m_bi_zh.group(2)), m_bi_zh.group(3), int(m_bi_zh.group(4))
        if 1 <= m1 <= 12 and 1 <= m2 <= 12 and (m1 != m2 or (y2 and y2 != y1)):
            if y2 and y2 != y1:
                return (f"{y1}年{m1}月~{y2}年{m2}月", f"{y1}-{m1:02d}~{y2}-{m2:02d}", 2)
            return (f"{y1}年{m1}~{m2}月", f"{y1}-{m1:02d}-{m2:02d}", 2)
    m_bi_sl = re.search(
        r"(?<!\d)(\d{2,3})/(\d{1,2})\s*[~～至\-]\s*(?:(\d{2,3})/)?(\d{1,2})(?!\s*/\s*\d)",
        block,
    )
    if m_bi_sl:
        y1, m1, y2, m2 = m_bi_sl.group(1), int(m_bi_sl.group(2)), m_bi_sl.group(3), int(m_bi_sl.group(4))
        if 1 <= m1 <= 12 and 1 <= m2 <= 12 and (m1 != m2 or (y2 and y2 != y1)):
            if y2 and y2 != y1:
                return (f"{y1}/{m1}~{y2}/{m2}", f"{y1}-{m1:02d}~{y2}-{m2:02d}", 2)
            return (f"{y1}/{m1}~{m2}", f"{y1}-{m1:02d}-{m2:02d}", 2)

    # 2. 單月（支援 115年11月 及裸字串 115/11，負向環視排除 115/12/24 日期）
    m_mo_zh = re.search(r"(\d{2,3})\s*年\s*(\d{1,2})\s*月", block)
    if m_mo_zh:
        y, mo = m_mo_zh.group(1), int(m_mo_zh.group(2))
        if 1 <= mo <= 12:
            return (f"{y}年{mo}月", f"{y}-{mo:02d}", 1)
    m_mo_sl = re.search(r"(?<!\d)(\d{2,3})/(\d{1,2})(?!\s*/\s*\d|\d)", block)
    if m_mo_sl:
        y, mo = m_mo_sl.group(1), int(m_mo_sl.group(2))
        if 1 <= mo <= 12:
            return (f"{y}/{mo:02d}", f"{y}-{mo:02d}", 1)

    # 3. 單季自結（115年第4季 / 115Q4 / 115年第四季）
    q_cn_map = {"1": 1, "2": 2, "3": 3, "4": 4, "一": 1, "二": 2, "三": 3, "四": 4}
    m_q = re.search(r"(\d{2,3})\s*年?\s*(?:第\s*([1-4一二三四])\s*季|[Qq]([1-4]))", block)
    if m_q:
        y = m_q.group(1)
        q_num = q_cn_map[m_q.group(2) or m_q.group(3)]
        return (f"{y}年第{q_num}季", f"{y}-Q{q_num}", 3)

    if re.search(r"最近二個?月|兩個月|雙月", block):
        return (fallback_ym, fallback_ym, 2)
    return (fallback_ym, fallback_ym, 1)


def parse_self_reported_eps(record: dict[str, Any]) -> dict[str, Any] | None:
    """自官方重訊原文（未截斷）四階段精準解析注意股單月／雙月累計／單季自結 EPS（v2.0）。

    防護重點：
    1. 橫式表判定擴充支援「最近一個月／最近一月／最近二個月」並列「最近一季」（修復 6614）。
    2. 直式表區段同時支援 (1)/(一)／（1）／（一）（修復 6274），優先序：單月自結 > 雙月累計 > 單季自結，
       絕不將「會計師查核／核閱」單季數字誤當自結。
    3. 期間正規化支援裸 115/11（修復 3491）、雙月 115年10~11月、單季 115年第4季，輸出 span_months (1/2/3)。
    4. 折疊跨行斷裂科目（修復 6614/6590/3558）並補配「稅後純益淨利」（修復 6148），
       橫式表嚴格校驗增減% 欄位，絕不誤抓第 3 欄 Q3 EPS。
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

    # 剝除固定表頭警語與第 5 點之後的附註
    table_body = body
    m_hdr = re.search(r"保障自身權益[)）]\s*[:：]", body)
    if m_hdr:
        table_body = body[m_hdr.end() :]
    else:
        m_hdr2 = re.search(r"4\.\s*財務業務資訊[\s\S]{0,260}?[:：]", body)
        if m_hdr2:
            table_body = body[m_hdr2.end() :]
    m_end = re.search(r"\n\s*5\.\s*有無", table_body)
    if m_end:
        table_body = table_body[: m_end.start()]
    if not re.search(r"每股(?:盈餘|純益)", table_body):
        return None

    # 階段 1：判斷是否為 TWSE 橫式並列多欄表（含「最近一個月 / 最近一月 / 最近二個月」並排「最近一季」）
    is_wide_twse = bool(re.search(r"最近(?:一|二|兩|2)?個?月[\s\S]{0,120}最近一季", table_body))
    span_months = 1
    mon_block = table_body

    if is_wide_twse:
        # 只從表頭區段抽取首欄（月／雙月）期間，避免抓到第二欄 Q3
        hdr_slice = table_body[:320]
        m_col1 = re.search(
            r"(最近(?:一|二|兩|2)?個?月[\s\S]{0,60}?)(?=最近一季|與去年同|科目|\n\s*={3,}|\n\s*營業|$)",
            hdr_slice,
        )
        period_src = m_col1.group(1) if m_col1 else hdr_slice
        if re.search(r"最近(?:二|兩|2)個?月|雙月", period_src):
            span_months = 2
        period_raw, period_norm, det_span = _extract_period_and_span(period_src, spoke_date[:7])
        if det_span == 2:
            span_months = 2
        elif det_span == 1:
            span_months = 1
        # 若表頭換行造成期間在下一行（如 6614: "期間 最近一個月 ...\n (115年11月) ..."），再補抓前 260 字第一個單月/雙月
        if not period_raw or period_raw == spoke_date[:7]:
            period_raw, period_norm, det_span2 = _extract_period_and_span(hdr_slice, spoke_date[:7])
            if det_span2 in (1, 2):
                span_months = det_span2
    else:
        # 階段 2：直式表（支援 (1)/(一)/(2)/(二)/(3)/(三)）依優先序選取自結區段
        sec_split = re.split(
            r"(?=(?:^|\n)\s*(?:\(\s*[123一二三]\s*\)|（\s*[123一二三]\s*）))",
            table_body,
        )
        candidates: list[tuple[int, int, str]] = []
        for idx_s, seg in enumerate(sec_split):
            if not re.search(r"每股(?:盈餘|純益)", seg):
                continue
            head = seg[:120]
            # 嚴禁把「會計師查核數 / 核閱數 / 最近四季累計」誤當自結
            is_audited = bool(re.search(r"會計師查核|核閱數|業經會計師|最近四季累計", head))
            is_self_marked = bool(re.search(r"自結|未經.*查核", head)) or ("自結" in title) or (idx_s <= 1 and not is_audited)
            if re.search(r"最近四季累計|^\s*[\(（]\s*[3三]\s*[\)）]", head):
                continue
            if re.search(r"最近二個?月|兩個月|雙月|\d{1,2}\s*[~～至\-]\s*\d{1,2}\s*月|\d{2,3}/\d{1,2}\s*[~～至\-]\s*\d{1,2}", head):
                if not is_audited:
                    candidates.append((2, 2, seg))
            elif re.search(r"單月|最近一個?月|[\(（]\s*[1一]\s*[\)）]", head):
                if not is_audited:
                    candidates.append((1, 1, seg))
            elif re.search(r"單季|最近一季", head):
                if is_self_marked and not is_audited:
                    candidates.append((3, 3, seg))
        if candidates:
            candidates.sort(key=lambda x: x[0])
            _prio, span_months, mon_block = candidates[0]
        else:
            # Fallback：若無編號但含單月／雙月／單季關鍵字
            m_sec = re.search(
                r"(?:單月|最近一個?月單月|最近二個?月|兩個月)([\s\S]{0,1200}?)(?=(?:\(\s*[2二]\s*\)|（\s*[2二]\s*）|單季|最近一季|最近四季|累計|$))",
                table_body,
            )
            if m_sec and re.search(r"每股(?:盈餘|純益)", m_sec.group(1)):
                mon_block = m_sec.group(0)
            elif re.search(r"最近一季[\s\S]{0,80}(?:自結|未經)", table_body) and not re.search(r"會計師查核|核閱", table_body[:200]):
                span_months = 3
            else:
                # 整段僅含查核/核閱單季表時放棄，絕不誤抓
                if re.search(r"會計師查核|核閱數", table_body[:240]) and not re.search(r"單月|最近一個?月|最近二個?月", table_body[:240]):
                    return None
        period_raw, period_norm, det_span = _extract_period_and_span(mon_block, spoke_date[:7])
        if det_span in (1, 2, 3):
            span_months = det_span

    span_label = {1: "單月", 2: "雙月累計", 3: "單季自結"}.get(span_months, "單月")

    def _parse_line_val_yoy(ln_text: str) -> tuple[float | None, float | None]:
        cleaned = re.sub(r"[(\（]\s*(?:註\d*|百萬(?:元)?|仟元|千元|元)\s*[)\）]", "", ln_text).replace("％", "%")
        tokens = re.findall(r"[(\（]-?\d[\d,]*(?:\.\d+)?[)\）]%?|[-+]?\d[\d,]*(?:\.\d+)?%?", cleaned)
        if not tokens:
            return None, None
        val = to_float_opt(tokens[0])
        yoy = None
        if is_wide_twse:
            # 橫式表強制第 2 欄為增減%，絕不讀取第 3 欄（Q3 數字）！
            if len(tokens) >= 2 and ("%" in tokens[1] or len(tokens) == 2):
                yoy = to_float_opt(tokens[1])
        else:
            if len(tokens) >= 3:
                yoy = to_float_opt(tokens[2])
            elif len(tokens) == 2 and "%" in tokens[1]:
                yoy = to_float_opt(tokens[1])
        return val, yoy

    # 階段 4：先折疊跨行斷裂科目再抽取數值
    skip_kws = ("保障自身權益", "可能無法直接比較", "財務業務資訊", "每股淨值", "每股股利", "加權平均", "核閱", "查核", "減資")
    raw_lines = [ln.strip() for ln in mon_block.splitlines()]
    lines = _fold_wrapped_table_lines(raw_lines)
    rev_m: float | None = None
    pretax_m: float | None = None
    ni_m: float | None = None
    eps_val: float | None = None
    eps_yoy: float | None = None

    for ln in lines:
        if not ln or any(k in ln for k in skip_kws):
            continue
        if eps_val is None and re.search(r"每股(?:盈餘|純益)", ln):
            v, y = _parse_line_val_yoy(ln)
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
        elif ni_m is None and re.search(r"(?:歸屬(?:於)?母公司(?:業主)?(?:之)?(?:淨利|純益|損益)?|稅後純益(?:淨利)?|稅後淨利|本期淨利|本期純益)", ln):
            v, _ = _parse_line_val_yoy(ln)
            if v is not None:
                ni_m = round(v, 2)

    if eps_val is None or abs(eps_val) > 200:
        return None

    return {
        "code": code,
        "name": name,
        "date": spoke_date,
        "time": spoke_time,
        "period": period_raw or spoke_date[:7],
        "period_norm": period_norm or spoke_date[:7],
        "span_months": span_months,
        "span_label": span_label,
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
    """依 (code, period_norm) 去重，保留發言時間較新者（並移除同日已修正之舊版 YYYY-MM 誤抓殘留）。"""
    cutoff = (now_tw() - timedelta(days=keep_days)).strftime("%Y-%m-%d")
    valid_roc_dates: set[tuple[str, str]] = set()
    for it in existing + incoming:
        if it and it.get("code") and it.get("date"):
            pn = str(it.get("period_norm") or "")
            if pn and not re.match(r"^20\d{2}-\d{2}$", pn):
                valid_roc_dates.add((it["code"], it["date"]))

    by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for item in existing + incoming:
        if not item or not item.get("code") or not item.get("date"):
            continue
        if item["date"] < cutoff:
            continue
        pn = str(item.get("period_norm") or item["date"][:7])
        if re.match(r"^20\d{2}-\d{2}$", pn) and (item["code"], item["date"]) in valid_roc_dates:
            continue
        key = (item["code"], pn)
        prev = by_key.get(key)
        cur_stamp = (
            item.get("date", ""),
            item.get("time", ""),
            1 if item.get("is_update") else 0,
            1 if item.get("ni_m") is not None else 0,
            1 if item.get("rev_m") is not None else 0,
        )
        if prev is None:
            by_key[key] = item
        else:
            prev_stamp = (
                prev.get("date", ""),
                prev.get("time", ""),
                1 if prev.get("is_update") else 0,
                1 if prev.get("ni_m") is not None else 0,
                1 if prev.get("rev_m") is not None else 0,
            )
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


class _AnyCellTableParser(HTMLParser):
    """擷取表格内所有 <td>/<th> 儲存格（供 ajax_t108sb27 使用）。"""

    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._tbl: list[list[str]] | None = None
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self._tbl = []
        elif tag == "tr" and self._tbl is not None:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self._cell is not None:
            txt = html_lib.unescape("".join(self._cell)).replace("\xa0", " ")
            self._row.append(re.sub(r"\s+", "", txt))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if any(self._row):
                self._tbl.append(self._row)
            self._row = None
        elif tag == "table" and self._tbl is not None:
            if self._tbl:
                self.tables.append(self._tbl)
            self._tbl = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)


def parse_t108sb27_html(html_text: str, roc_year: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """解析 MOPS ajax_t108sb27 除權息彙總表（同時產出股利與原股東現金增資紀錄）。

    實測 19 欄配置：
      0:代號 1:簡稱 2:股利所屬期間 3:基準日 4:盈餘配股 5:公積配股 6:除權日
      7:盈餘現金 8:公積現金 9:特別股現金 10:除息日 11:發放日
      12:現增股數 13:現增認股比(%) 14:現增認購價 15:參加分派總股數 16:公告日 17:時間 18:面額
    """
    parser = _AnyCellTableParser()
    parser.feed(html_text)
    if not parser.tables:
        return [], []
    big_tbl = max(parser.tables, key=len)
    div_rows: list[dict[str, Any]] = []
    spo_rows: list[dict[str, Any]] = []
    ad_year = roc_year + 1911

    for r in big_tbl:
        if len(r) < 18:
            continue
        code = r[0].strip()
        if not is_common_stock_code(code):
            continue
        name = r[1].strip()
        period_txt = r[2].strip()
        record_date = roc_to_ad_date(r[3])
        stock_earn = to_float_opt(r[4]) or 0.0
        stock_cap = to_float_opt(r[5]) or 0.0
        ex_right_date = roc_to_ad_date(r[6])
        cash_earn = to_float_opt(r[7]) or 0.0
        cash_cap = to_float_opt(r[8]) or 0.0
        ex_div_date = roc_to_ad_date(r[10])
        pay_date = roc_to_ad_date(r[11])
        spo_shares = to_int_opt(r[12]) or 0
        spo_ratio = to_float_opt(r[13])
        spo_price = to_float_opt(r[14])
        announce_date = roc_to_ad_date(r[16])
        par_val, _is_fx, _par_lbl = parse_par_value(r[18] if len(r) > 18 else "")

        cash_tot = round(cash_earn + cash_cap, 4)
        stock_tot = round(stock_earn + stock_cap, 4)
        # 股利歸屬除權息年份（ad_year）
        m_dy = re.match(r"^(\d{2,3})年", period_txt)
        earn_year = (int(m_dy.group(1)) + 1911) if m_dy else (ad_year - 1)
        if cash_tot > 0 or stock_tot > 0:
            div_rows.append(
                {
                    "code": code,
                    "name": name,
                    "year": ad_year,
                    "earn_year": earn_year,
                    "period": period_txt,
                    "cash": cash_tot,
                    "stock": stock_tot,
                    "par_val": par_val,
                    "ex_date": ex_div_date or ex_right_date or record_date,
                    "pay_date": pay_date,
                    "announce_date": announce_date,
                    "source": "t108sb27",
                }
            )
        if spo_shares > 0:
            spo_rows.append(
                {
                    "code": code,
                    "name": name,
                    "market_type": "原股東現增",
                    "record_date": record_date,
                    "allot_date": "",
                    "shares": spo_shares,
                    "ratio_pct": round(spo_ratio, 2) if spo_ratio is not None else None,
                    "price": round(spo_price, 2) if spo_price is not None else None,
                    "announce_date": announce_date,
                    "source": "t108sb27",
                }
            )
    return div_rows, spo_rows


def parse_t187ap45_twse(rows: Any) -> list[dict[str, Any]]:
    """解析 TWSE t187ap45_L 上市董事會股利決議預告（嚴禁改用停更之 t187ap39）。"""
    out: list[dict[str, Any]] = []
    if not isinstance(rows, list):
        return out
    for raw in rows:
        if not isinstance(raw, dict):
            continue
        r = normalize_row_keys(raw)
        code = str(r.get("公司代號") or "").strip()
        if not is_common_stock_code(code):
            continue
        yr_raw = to_int_opt(r.get("股利年度"))
        if not yr_raw:
            continue
        earn_year = yr_raw + 1911 if yr_raw < 1911 else yr_raw
        cash = round(
            (to_float_opt(r.get("股東配發-盈餘分配之現金股利(元/股)")) or 0.0)
            + (to_float_opt(r.get("股東配發-法定盈餘公積發放之現金(元/股)")) or 0.0)
            + (to_float_opt(r.get("股東配發-資本公積發放之現金(元/股)")) or 0.0),
            4,
        )
        stock = round(
            (to_float_opt(r.get("股東配發-盈餘轉增資配股(元/股)")) or 0.0)
            + (to_float_opt(r.get("股東配發-法定盈餘公積轉增資配股(元/股)")) or 0.0)
            + (to_float_opt(r.get("股東配發-資本公積轉增資配股(元/股)")) or 0.0),
            4,
        )
        if cash <= 0 and stock <= 0:
            continue
        board_date = roc_to_ad_date(r.get("董事會（擬議）股利分派日"))
        out.append(
            {
                "code": code,
                "name": str(r.get("公司名稱") or "").strip(),
                "earn_year": earn_year,
                "year": earn_year + 1,
                "period": str(r.get("股利所屬年(季)度") or "").strip(),
                "cash": cash,
                "stock": stock,
                "board_date": board_date,
                "status": str(r.get("決議（擬議）進度") or "").strip(),
                "source": "t187ap45_L",
            }
        )
    return out


def parse_tpex_cb_issuance(rows: Any, today_ymd: str = "") -> list[dict[str, Any]]:
    """解析 TPEx bond_ISSBD5_data 全台流通可轉債（防 TPEx 假 200 HTML 404）。"""
    if not isinstance(rows, list):
        return []
    ref_ymd = today_ymd or now_tw().strftime("%Y%m%d")
    out: list[dict[str, Any]] = []
    for raw in rows:
        if not isinstance(raw, dict):
            continue
        r = normalize_row_keys(raw)
        bc = str(r.get("BondCode") or "").strip()
        if len(bc) < 5 or not is_common_stock_code(bc[:4]):
            continue
        out_amt = to_float_opt(r.get("OutstandingAmount")) or 0.0
        iss_amt = to_float_opt(r.get("IssueAmount")) or 0.0
        mat = str(r.get("MaturityDate") or "").strip()
        if out_amt <= 0 or (mat and mat < ref_ymd):
            continue
        conv_px = to_float_opt(r.get("Conversion/ExchangePriceAtIssuance"))
        out.append(
            {
                "bond_code": bc,
                "code": bc[:4],
                "name": str(r.get("ShortName") or r.get("IssuerName") or "").strip(),
                "issue_yi": round(iss_amt / 1e8, 2),
                "out_yi": round(out_amt / 1e8, 2),
                "conv_px": round(conv_px, 2) if conv_px is not None else None,
                "conv_start": roc_to_ad_date(r.get("Conversion/ExchangePeriodStartDate")),
                "conv_end": roc_to_ad_date(r.get("Conversion/ExchangePeriodEndDate")),
                "maturity": roc_to_ad_date(mat),
                "chg_date": roc_to_ad_date(r.get("OutstandingChangeDate")),
                "cb_px": None,
            }
        )
    return out


def parse_tpex_cb_daily_csv(csv_text: str) -> tuple[str, dict[str, float]]:
    """解析 TPEx RSta0113 CB 每日行情 CSV（強制檢核 TITLE,/HEADER, 防假 200 HTML 404）。"""
    if not csv_text or "TITLE," not in csv_text or "HEADER," not in csv_text:
        return "", {}
    data_date = ""
    prices: dict[str, float] = {}
    reader = csv.reader(io.StringIO(csv_text))
    for row in reader:
        if not row:
            continue
        tag = row[0].strip()
        if tag == "DATADATE" and len(row) >= 2:
            m = re.search(r"(\d{2,3})年(\d{1,2})月(\d{1,2})日", row[1])
            if m:
                data_date = f"{int(m.group(1)) + 1911:04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
        elif tag == "BODY" and len(row) >= 14:
            bc = row[1].strip()
            if not bc or len(bc) < 5:
                continue
            close_px = to_float_opt(row[4])
            if close_px is None or close_px <= 0:
                close_px = to_float_opt(row[12])  # 均價
            if close_px is None or close_px <= 0:
                close_px = to_float_opt(row[13])  # 明日參價
            if close_px is not None and close_px > 0:
                prices[bc] = round(close_px, 2)
    return data_date, prices


def fetch_tpex_cb_daily_prices(client: HttpClient) -> tuple[str, dict[str, float]]:
    """回溯最多 7 個日曆日抓取最新 TPEx RSta0113 CB 每日市價 CSV（cp950 解碼）。"""
    dt_now = now_tw()
    for offset in range(8):
        d = dt_now - timedelta(days=offset)
        if d.weekday() >= 5:
            continue
        url = URL_TPEX_CB_CSV_TMPL.format(
            year=d.strftime("%Y"),
            ym=d.strftime("%Y%m"),
            ymd=d.strftime("%Y%m%d"),
        )
        try:
            raw = client.get_bytes(url, timeout=20, polite=(offset > 0))
            txt = raw.decode("cp950", errors="replace")
            if "TITLE," not in txt or "HEADER," not in txt:
                continue
            dd, pmap = parse_tpex_cb_daily_csv(txt)
            if pmap:
                return dd or d.strftime("%Y-%m-%d"), pmap
        except Exception:
            continue
    return "", {}


def parse_twse_public_form(obj: Any) -> list[dict[str, Any]]:
    """解析 TWSE publicForm 公開申購現金增資與撥券日（同時涵蓋上市＋上櫃增資）。"""
    if not isinstance(obj, dict) or obj.get("stat") != "OK":
        return []
    out: list[dict[str, Any]] = []
    for row in obj.get("data") or []:
        if not isinstance(row, list) or len(row) < 15:
            continue
        code = str(row[3] or "").strip()
        mkt_type = str(row[4] or "").strip()
        cancel_flag = str(row[17] if len(row) > 17 else "").strip()
        if not is_common_stock_code(code):
            continue
        if "增資" not in mkt_type or "取消" in cancel_flag:
            continue
        shares = to_int_opt(row[8]) or to_int_opt(row[7]) or 0
        price = to_float_opt(row[10]) or to_float_opt(row[9])
        amt = to_float_opt(row[14]) or 0.0
        out.append(
            {
                "code": code,
                "name": str(row[2] or "").strip(),
                "market_type": mkt_type,
                "draw_date": roc_to_ad_date(row[1]),
                "sub_start": roc_to_ad_date(row[5]),
                "sub_end": roc_to_ad_date(row[6]),
                "allot_date": roc_to_ad_date(row[11]),
                "shares": shares,
                "price": round(price, 2) if price is not None else None,
                "amount_yi": round(amt / 1e8, 2),
                "source": "publicForm",
            }
        )
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="抓取公司基本資料、董監設質、內部人轉讓、法說會、自結 EPS、5年股利與 CB/現增")
    ap.add_argument("--mode", choices=("daily", "weekly", "all"), default="all")
    ap.add_argument("--backfill-mops-days", type=int, default=0, help="回補最近 N 天 MOPS 注意股重訊原文")
    ap.add_argument("--backfill-transfers-days", type=int, default=0, help="回補最近 N 天 MOPS 內部人事前申報轉讓日報表")
    ap.add_argument("--backfill-div-years", type=int, default=0, help="回補最近 N 年 ajax_t108sb27 股利＋原股東現增（0=週更預設2年）")
    ap.add_argument("--data-dir", default="data/raw")
    args = ap.parse_args()

    raw_dir = Path(args.data_dir)
    raw_dir.mkdir(parents=True, exist_ok=True)
    client = HttpClient(timeout=30, min_delay=1.6, max_delay=2.2)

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
                atomic_write_gz_if_changed(
                    meta_path,
                    {"schema_version": 2, "updated_at": now_tw_iso(), "stocks": meta_map},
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
                atomic_write_gz_if_changed(
                    pledge_path,
                    {"schema_version": 2, "updated_at": now_tw_iso(), "ym": ym, "stocks": pledges},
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
                    html_t = client.post_text(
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
                    parsed_c = parse_conferences_html(html_t, mkt_label)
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
        atomic_write_gz_if_changed(
            conf_path,
            {"schema_version": 2, "updated_at": now_tw_iso(), "items": final_confs},
        )
        print(f"  OK 法說會累積 {len(final_confs)} 場")

        div_years_n = args.backfill_div_years if args.backfill_div_years > 0 else 2
        print(f"[corp] 3b. 抓取 5 年股利與原股東現增（ajax_t108sb27 最近 {div_years_n} 年 + t187ap45_L）...")
        div_path = raw_dir / "dividends_5y.json.gz"
        div_existing = load_gz_json(div_path, default={}) or {}
        by_year: dict[str, list[dict[str, Any]]] = dict(div_existing.get("by_year") or {})
        t108_spos_existing: list[dict[str, Any]] = list(div_existing.get("spos") or [])
        cur_roc = dt.year - 1911
        new_t108_spos: list[dict[str, Any]] = []
        for roc_y in range(cur_roc - div_years_n + 1, cur_roc + 1):
            yr_divs: list[dict[str, Any]] = []
            yr_spos: list[dict[str, Any]] = []
            ok_markets = 0
            for tk in ("sii", "otc"):
                try:
                    html_d = client.post_text(
                        f"{MOPS_BASE}/ajax_t108sb27",
                        {
                            "encodeURIComponent": "1",
                            "step": "1",
                            "firstin": "1",
                            "off": "1",
                            "TYPEK": tk,
                            "year": str(roc_y),
                            "isQuery": "Y",
                        },
                        referer=f"{MOPS_BASE}/t108sb27",
                    )
                    d_rows, s_rows = parse_t108sb27_html(html_d, roc_y)
                    yr_divs.extend(d_rows)
                    yr_spos.extend(s_rows)
                    if d_rows:
                        ok_markets += 1
                    print(f"  t108sb27 {roc_y} {tk}: div={len(d_rows)} spo={len(s_rows)}")
                except Exception as exc:
                    print(f"  t108sb27 {roc_y} {tk} ERR: {exc}")
            if ok_markets >= 1 and yr_divs:
                by_year[str(roc_y + 1911)] = yr_divs
            if yr_spos:
                new_t108_spos.extend(yr_spos)

        board_divs: list[dict[str, Any]] = list(div_existing.get("board_twse") or [])
        try:
            tw_div_raw = client.get_json(URL_TWSE_DIV, timeout=30)
            parsed_bd = parse_t187ap45_twse(tw_div_raw)
            if parsed_bd:
                board_divs = parsed_bd
                print(f"  OK TWSE t187ap45_L 董事會股利預告: {len(board_divs)} 筆")
        except Exception as exc:
            print(f"  ERR TWSE t187ap45_L: {exc}")

        # 合併保留近 180 天內的 t108sb27 原股東現增紀錄
        cutoff_spo = (dt - timedelta(days=180)).strftime("%Y-%m-%d")
        dedup_spo: dict[tuple[str, str, int], dict[str, Any]] = {}
        for sp in t108_spos_existing + new_t108_spos:
            rd_s = sp.get("record_date") or sp.get("announce_date") or ""
            if rd_s and rd_s < cutoff_spo:
                continue
            dedup_spo[(sp["code"], rd_s, int(sp.get("shares") or 0))] = sp
        final_t108_spos = sorted(dedup_spo.values(), key=lambda x: x.get("record_date") or "", reverse=True)
        # 保留最近 6 年
        keep_yrs = sorted(by_year.keys())[-6:]
        by_year = {k: by_year[k] for k in keep_yrs}
        atomic_write_gz_if_changed(
            div_path,
            {
                "schema_version": 2,
                "updated_at": now_tw_iso(),
                "by_year": by_year,
                "board_twse": board_divs,
                "spos": final_t108_spos,
            },
        )
        print(f"  OK dividends_5y 儲存年份={list(by_year.keys())} 原股東現增={len(final_t108_spos)} 筆")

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
            atomic_write_gz_if_changed(
                tr_path,
                {"schema_version": 2, "updated_at": now_tw_iso(), "items": final_tr},
            )
            sell_cnt = sum(1 for x in final_tr if x.get("is_sell"))
            print(f"  OK 內部人轉讓新增={len(new_tr)} 筆，近30日累積={len(final_tr)} 筆（賣股類={sell_cnt}）")
        else:
            print("  SKIP 無新舊內部人轉讓資料")

        print("[corp] 5. 抓取注意股自結 EPS 重訊（t187ap04_L / mopsfin_t187ap04_O）...")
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
        atomic_write_gz_if_changed(
            se_path,
            {"schema_version": 2, "updated_at": now_tw_iso(), "items": merged_se},
        )
        print(f"  OK 自結 EPS 累積 {len(merged_se)} 筆")

        print("[corp] 6. 抓取每日官方 PE/PB 對照（BWIBBU_d / peQryDate）...")
        val_path = raw_dir / "daily_valuation.json.gz"
        try:
            val_payload = fetch_daily_valuation(client)
            if len(val_payload["stocks"]) >= 1200:
                val_payload["schema_version"] = 2
                atomic_write_gz_if_changed(val_path, val_payload)
                print(
                    f"  OK 官方每日 PE/PB：{len(val_payload['stocks'])} 檔 "
                    f"(TWSE={val_payload['twse_date']}, TPEx={val_payload['tpex_date']})"
                )
            else:
                print(f"  SKIP 官方每日 PE/PB 筆數不足 {len(val_payload['stocks'])}")
        except Exception as exc:
            print(f"  ERR 官方每日 PE/PB: {exc}")

        print("[corp] 7. 抓取全台流通可轉債 CB + 市價 CSV + 公開申購現金增資（v2.0）...")
        cb_spo_path = raw_dir / "cb_and_spo.json.gz"
        cb_old = load_gz_json(cb_spo_path, default={}) or {}
        cb_list: list[dict[str, Any]] = list(cb_old.get("cbs") or [])
        cb_price_date = str(cb_old.get("cb_price_date") or "")
        spo_pub_list: list[dict[str, Any]] = list(cb_old.get("spos") or [])
        try:
            raw_cbs = client.get_json(URL_TPEX_CB, timeout=30)
            parsed_cbs = parse_tpex_cb_issuance(raw_cbs, now_tw().strftime("%Y%m%d"))
            if parsed_cbs:
                cb_list = parsed_cbs
                print(f"  OK bond_ISSBD5_data 流通 CB: {len(cb_list)} 檔")
            else:
                print("  SKIP bond_ISSBD5_data 無有效 JSON 清單，保留舊檔")
        except Exception as exc:
            print(f"  ERR bond_ISSBD5_data: {exc}")
        try:
            p_date, p_map = fetch_tpex_cb_daily_prices(client)
            if p_map:
                cb_price_date = p_date
                matched = 0
                for cb in cb_list:
                    px_v = p_map.get(cb["bond_code"])
                    if px_v is not None:
                        cb["cb_px"] = px_v
                        matched += 1
                print(f"  OK RSta0113 CB 市價 ({p_date}): {len(p_map)} 檔，對應 {matched} 檔")
            else:
                print("  SKIP RSta0113 未取得有效 CSV，保留舊市價")
        except Exception as exc:
            print(f"  ERR RSta0113: {exc}")
        try:
            yr_cur = now_tw().year
            new_pub: list[dict[str, Any]] = []
            for yy in (yr_cur,):
                pf_obj = client.get_json(f"{URL_TWSE_PUBLIC_FORM}?response=json&date={yy}", timeout=25)
                new_pub.extend(parse_twse_public_form(pf_obj))
            if new_pub:
                spo_pub_list = new_pub
                print(f"  OK TWSE publicForm 現金增資: {len(spo_pub_list)} 筆")
        except Exception as exc:
            print(f"  ERR TWSE publicForm: {exc}")
        # 併入來自 dividends_5y.json.gz 的原股東現增（若有）
        div_cur = load_gz_json(raw_dir / "dividends_5y.json.gz", default={}) or {}
        t108_spos = list(div_cur.get("spos") or [])
        atomic_write_gz_if_changed(
            cb_spo_path,
            {
                "schema_version": 2,
                "updated_at": now_tw_iso(),
                "cb_price_date": cb_price_date,
                "cbs": cb_list,
                "spos": spo_pub_list,
                "spos_t108": t108_spos,
            },
        )
        print(f"  OK cb_and_spo 儲存完成：CB={len(cb_list)} publicForm={len(spo_pub_list)} t108={len(t108_spos)}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
