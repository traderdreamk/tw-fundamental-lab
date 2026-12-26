"""動態活躍動能股深度資產負債（存貨／應收／合約負債流動+非流動）與真 CapEx 現金流補齊腳本（v2.0）。

端點（已實測 HTTP 200）：
- POST https://mopsov.twse.com.tw/mops/web/ajax_t164sb03（資產負債明細，單次含本期／去年底／去年同期）
- POST https://mopsov.twse.com.tw/mops/web/ajax_t164sb05（現金流量明細，取得不動產廠房及設備 CapEx）
限流鐵律：嚴格單執行緒 + 1.6~2.1s 禮貌間隔 + timeout=30s + --max-minutes 檢查點續傳 + 補滿自動煞車。
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
import time
from datetime import date, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from common import (
    FINANCIAL_INDUSTRY_CODES,
    HttpClient,
    atomic_write_gz_if_changed,
    is_common_stock_code,
    load_gz_json,
    load_json,
    now_tw,
    now_tw_iso,
    to_float_opt,
)
from fetch_financials import iter_target_quarters

MOPS_BASE = "https://mopsov.twse.com.tw/mops/web"
DEFAULT_PRIORITY_CODES = (
    "2330,3661,8996,3017,6588,4576,2530,6274,3491,3167,3105,3037,3324,3653,6805"
)


class _SimpleTableParser(HTMLParser):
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
            self._row.append(re.sub(r"\s+", "", "".join(self._cell)))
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


def _roc_date_to_qk(label: str) -> str:
    """將 '115年09月30日' 或 '115年01月01日至115年09月30日' 轉為 '2026-Q3'。"""
    matches = re.findall(r"(\d{2,3})年(\d{1,2})月(\d{1,2})日", label)
    if not matches:
        return ""
    ry, mo, _day = matches[-1]  # 若為起迄區間，取結束日
    ad_y = int(ry) + 1911
    m = int(mo)
    if m <= 3:
        q = 1
    elif m <= 6:
        q = 2
    elif m <= 9:
        q = 3
    else:
        q = 4
    return f"{ad_y:04d}-Q{q}"


def _prev_quarter(qk: str) -> tuple[int, int]:
    y, q = int(qk[:4]), int(qk[6])
    if q == 1:
        return (y - 1, 4)
    return (y, q - 1)


def parse_t164sb03_html(html_text: str) -> dict[str, Any] | None:
    """解析 MOPS ajax_t164sb03 資產負債明細表（仟元）。

    同時回傳多個比較期間（例：115Q3、114Q4、114Q3），並加總「合約負債－流動」＋「合約負債－非流動」。
    若為金控子公司選擇頁則回傳 None。
    """
    if not html_text or ("會計項目" not in html_text):
        return None
    parser = _SimpleTableParser()
    parser.feed(html_text)
    if not parser.tables:
        return None
    main_tbl = max(parser.tables, key=len)
    if len(main_tbl) < 10:
        return None
    # 排除金控子公司清單表
    if main_tbl[0] and main_tbl[0][0] == "公司代號":
        return None

    qks: list[str] = []
    amt_cols: list[int] = []
    for r in main_tbl[:5]:
        if r and "會計項目" in r[0]:
            qks = [_roc_date_to_qk(c) for c in r[1:] if _roc_date_to_qk(c)]
        elif r and any(c == "金額" for c in r):
            amt_cols = [i for i, c in enumerate(r) if c == "金額"]
            break
    if not qks:
        return None
    if not amt_cols or len(amt_cols) < len(qks):
        amt_cols = [1 + 2 * i for i in range(len(qks))]
    col_pairs = list(zip(qks, amt_cols))

    periods: dict[str, dict[str, Any]] = {
        qk: {
            "inv": None,
            "ar": None,
            "ar_rel": 0.0,
            "cl_c": 0.0,
            "cl_nc": 0.0,
            "cl_tot": 0.0,
            "has_cl_line": False,
            "cash": None,
        }
        for qk, _ci in col_pairs
    }

    for r in main_tbl:
        if len(r) < 2:
            continue
        k = r[0].strip()
        if not k:
            continue

        def _val(ci: int) -> float | None:
            return to_float_opt(r[ci]) if ci < len(r) else None

        if k in ("存貨", "存貨合計") or (k == "存貨淨額"):
            for qk, ci in col_pairs:
                if periods[qk]["inv"] is None:
                    v = _val(ci)
                    if v is not None:
                        periods[qk]["inv"] = round(v, 0)
        elif k == "應收帳款淨額" or (k == "應收帳款"):
            for qk, ci in col_pairs:
                if periods[qk]["ar"] is None or k == "應收帳款淨額":
                    v = _val(ci)
                    if v is not None:
                        periods[qk]["ar"] = round(v, 0)
        elif "應收帳款" in k and "關係人" in k and "淨額" in k:
            for qk, ci in col_pairs:
                v = _val(ci)
                if v is not None:
                    periods[qk]["ar_rel"] = round(v, 0)
        elif "合約負債" in k and "非流動" not in k and "合計" not in k:
            for qk, ci in col_pairs:
                v = _val(ci)
                if v is not None:
                    periods[qk]["cl_c"] = round(v, 0)
                    periods[qk]["has_cl_line"] = True
        elif "合約負債" in k and "非流動" in k and "合計" not in k:
            for qk, ci in col_pairs:
                v = _val(ci)
                if v is not None:
                    periods[qk]["cl_nc"] = round(v, 0)
                    periods[qk]["has_cl_line"] = True
        elif k == "現金及約當現金":
            for qk, ci in col_pairs:
                if periods[qk]["cash"] is None:
                    v = _val(ci)
                    if v is not None:
                        periods[qk]["cash"] = round(v, 0)

    for p in periods.values():
        p["cl_tot"] = round((p["cl_c"] or 0.0) + (p["cl_nc"] or 0.0), 0)

    return {"periods": periods}


def parse_t164sb05_html(html_text: str) -> dict[str, Any] | None:
    """解析 MOPS ajax_t164sb05 現金流量明細表（YTD 累計，仟元），擷取精準 CapEx。"""
    if not html_text or ("會計項目" not in html_text):
        return None
    parser = _SimpleTableParser()
    parser.feed(html_text)
    if not parser.tables:
        return None
    main_tbl = max(parser.tables, key=len)
    if len(main_tbl) < 10:
        return None
    if main_tbl[0] and main_tbl[0][0] == "公司代號":
        return None

    qks: list[str] = []
    amt_cols: list[int] = []
    for r in main_tbl[:4]:
        if r and "會計項目" in r[0]:
            qks = [_roc_date_to_qk(c) for c in r[1:] if _roc_date_to_qk(c)]
        elif r and any(c == "金額" for c in r):
            amt_cols = [i for i, c in enumerate(r) if c == "金額"]
            break
    if not qks:
        return None
    if not amt_cols or len(amt_cols) < len(qks):
        amt_cols = [1 + i for i in range(len(qks))]
    col_pairs = list(zip(qks, amt_cols))

    periods: dict[str, dict[str, Any]] = {
        qk: {"ocf_ytd": None, "capex_ytd": None, "icf_ytd": None}
        for qk, _ci in col_pairs
    }
    for r in main_tbl:
        if len(r) < 2:
            continue
        k = r[0].strip()

        def _val(ci: int) -> float | None:
            return to_float_opt(r[ci]) if ci < len(r) else None

        if k.startswith("營業活動之淨現金流入"):
            for qk, ci in col_pairs:
                v = _val(ci)
                if v is not None:
                    periods[qk]["ocf_ytd"] = round(v, 0)
        elif k in ("取得不動產、廠房及設備", "購置不動產、廠房及設備") or ("取得不動產、廠房及設備" in k and "預付" not in k):
            for qk, ci in col_pairs:
                if periods[qk]["capex_ytd"] is None:
                    v = _val(ci)
                    if v is not None:
                        periods[qk]["capex_ytd"] = round(v, 0)
        elif k.startswith("投資活動之淨現金流入"):
            for qk, ci in col_pairs:
                v = _val(ci)
                if v is not None:
                    periods[qk]["icf_ytd"] = round(v, 0)

    return {"periods": periods}


def _composite_score(row: dict[str, Any]) -> float:
    rs = row["rs"] if row.get("rs") is not None else 45
    y3 = max(-50.0, min(150.0, float(row["y3"]) if row.get("y3") is not None else 0.0))
    ry = max(-50.0, min(150.0, float(row["ry"]) if row.get("ry") is not None else 0.0))
    hi = int(row.get("hi") or 0)
    hi_b = 15 if hi >= 24 else 10 if hi >= 12 else 5 if hi >= 6 else 0
    rd = int(row.get("rd") or 0)
    rd_b = 10 if rd == 1 else -5 if rd == -1 else 0
    vd_b = 12 if row.get("vd") == 1 else 0
    red_p = 18 if (row.get("bm") or 0) > 0 else 0
    return rs * 0.55 + y3 * 0.22 + ry * 0.15 + hi_b + rd_b + vd_b - red_p


def build_active_pool(
    index_path: Path,
    self_eps_path: Path,
    screener_dir: Path | None,
    lab_dir: Path | None,
    priority_codes: list[str],
    meta_path: Path | None = None,
) -> list[str]:
    """建置約 ~417 檔動態活躍動能股池（排除金融業 17 與 00xx/91xx）。

    條件：
      (RS >= 75 且日成交額 >= 1 億)
      OR (近 14 日曾漲停 >= 9.5% 且日成交額 >= 0.5 億)
      OR 真業績綜合前 200
      OR 成交額前 150
      OR 近 45 日自結 EPS 名單
    """
    idx_obj = load_json(index_path, default={}) or {}
    cols = idx_obj.get("cols") or []
    rows = [dict(zip(cols, r)) for r in (idx_obj.get("rows") or [])]
    non_fin = {r["c"] for r in rows if is_common_stock_code(r.get("c")) and r.get("i") not in FINANCIAL_INDUSTRY_CODES}
    if not non_fin and meta_path and meta_path.exists():
        meta = (load_gz_json(meta_path, default={}) or {}).get("stocks") or {}
        non_fin = {c for c, v in meta.items() if is_common_stock_code(c) and v.get("ind_code") not in FINANCIAL_INDUSTRY_CODES}

    turn_map: dict[str, float] = {}
    rs_map: dict[str, int] = {}
    if screener_dir and (screener_dir / "data" / "stocks.json").exists():
        sj = load_json(screener_dir / "data" / "stocks.json", default={}) or {}
        for s in sj.get("stocks") or []:
            c = str(s.get("code") or "").strip()
            if c in non_fin:
                turn_map[c] = float(s.get("turnover") or 0.0)
                if s.get("rsRating") is not None:
                    rs_map[c] = int(s["rsRating"])

    # 讀取 tw-backtest-lab 近 2 個月日 K 找近 14 日曾漲停股
    lu_14d: set[str] = set()
    if lab_dir and (lab_dir / "data" / "history").exists():
        gz_files = sorted(p for p in (lab_dir / "data" / "history").glob("*.json.gz") if p.name[:4].isdigit())[-2:]
        ref_dt_str = str(idx_obj.get("trade_date") or now_tw().strftime("%Y-%m-%d"))
        cutoff_14d = (date.fromisoformat(ref_dt_str) - timedelta(days=14)).isoformat()
        prev_c: dict[str, float] = {}
        for p in gz_files:
            try:
                with gzip.open(p, "rt", encoding="utf-8") as f:
                    ho = json.load(f)
                hcols = ho.get("cols") or []
                ic, icl = hcols.index("code"), hcols.index("c")
                for d_str in sorted((ho.get("days") or {}).keys()):
                    for row in ho["days"][d_str]:
                        c = str(row[ic]).strip()
                        cl = row[icl]
                        if cl and cl > 0:
                            if c in non_fin and c in prev_c and prev_c[c] > 0 and d_str >= cutoff_14d:
                                if (float(cl) / prev_c[c] - 1.0) >= 0.095:
                                    lu_14d.add(c)
                            prev_c[c] = float(cl)
            except Exception:
                continue

    rs75_1yi = {c for c in non_fin if rs_map.get(c, 0) >= 75 and turn_map.get(c, 0.0) >= 1.0}
    lu14_50m = {c for c in lu_14d if turn_map.get(c, 0.0) >= 0.5}
    sg200 = {
        r["c"]
        for r in sorted((r for r in rows if r.get("vd") == 1 and r.get("c") in non_fin), key=_composite_score, reverse=True)[:200]
    }
    turn150 = set(sorted(turn_map.keys(), key=lambda c: turn_map.get(c, 0.0), reverse=True)[:150])

    se_obj = load_gz_json(self_eps_path, default={}) or {}
    se_codes = {
        str(it.get("code") or "").strip()
        for it in (se_obj.get("items") or [])
        if str(it.get("code") or "").strip() in non_fin
    }

    union_set = (rs75_1yi | lu14_50m | sg200 | turn150 | se_codes) & non_fin

    # 排序：指定代表股 → 自結 EPS → 依成交額與 RS 降冪
    seen: set[str] = set()
    ordered: list[str] = []

    def _push(c: str) -> None:
        if c in non_fin and c not in seen:
            seen.add(c)
            ordered.append(c)

    for c in priority_codes:
        _push(c.strip())
    for c in sorted(se_codes, key=lambda x: (turn_map.get(x, 0.0), rs_map.get(x, 0)), reverse=True):
        _push(c)
    for c in sorted(union_set, key=lambda x: (turn_map.get(x, 0.0), rs_map.get(x, 0)), reverse=True):
        _push(c)
    return ordered


def _post_mops_single(client: HttpClient, endpoint: str, code: str, roc_year: int, season: int) -> str:
    return client.post_text(
        f"{MOPS_BASE}/{endpoint}",
        {
            "encodeURIComponent": "1",
            "step": "1",
            "firstin": "1",
            "off": "1",
            "keyword4": "",
            "code1": "",
            "TYPEK2": "",
            "checkbtn": "",
            "queryName": "co_id",
            "inpuType": "co_id",
            "TYPEK": "all",
            "isnew": "false",
            "co_id": code,
            "year": str(roc_year),
            "season": f"{season:02d}",
        },
        referer=f"{MOPS_BASE}/{endpoint.replace('ajax_', '')}",
    )


def main() -> int:
    ap = argparse.ArgumentParser(description="分批補齊活躍動能股存貨／合約負債／CapEx（ajax_t164sb03/05）")
    ap.add_argument("--max-minutes", type=float, default=10.0)
    ap.add_argument("--limit", type=int, default=0, help="單次最多抓幾檔（0=不限，只看時間）")
    ap.add_argument("--index", default="data/fundamental_index.json")
    ap.add_argument("--self-eps", default="data/raw/self_reported_eps.json.gz")
    ap.add_argument("--fin-raw", default="data/raw/financials_quarterly.json.gz")
    ap.add_argument("--meta", default="data/raw/company_meta.json.gz")
    ap.add_argument("--screener-dir", default="", help="tw-stock-screener 本地目錄（唯讀）")
    ap.add_argument("--lab-dir", default="", help="tw-backtest-lab 本地目錄（唯讀）")
    ap.add_argument("--priority-codes", default=DEFAULT_PRIORITY_CODES)
    ap.add_argument("--out", default="data/raw/deep_bs_cache.json.gz")
    ap.add_argument("--min-delay", type=float, default=1.6)
    ap.add_argument("--max-delay", type=float, default=2.1)
    args = ap.parse_args()

    # 決定最新財報季與前季
    fin_obj = load_gz_json(args.fin_raw, default={}) or {}
    fin_qs = sorted((fin_obj.get("quarters") or {}).keys())
    if fin_qs:
        latest_qk = fin_qs[-1]
        ly, lq = int(latest_qk[:4]), int(latest_qk[6])
    else:
        ly, lq = iter_target_quarters(1)[-1]
        latest_qk = f"{ly:04d}-Q{lq}"
    py, pq = _prev_quarter(latest_qk)
    prev_qk = f"{py:04d}-Q{pq}"

    out_path = Path(args.out)
    existing = load_gz_json(out_path, default={}) or {}
    stocks_cache: dict[str, dict[str, Any]] = dict(existing.get("stocks") or {})

    sc_dir = Path(args.screener_dir) if args.screener_dir else None
    lb_dir = Path(args.lab_dir) if args.lab_dir else None
    prio_list = [c.strip() for c in args.priority_codes.split(",") if c.strip()]
    pool = build_active_pool(
        Path(args.index),
        Path(args.self_eps),
        sc_dir,
        lb_dir,
        prio_list,
        meta_path=Path(args.meta),
    )

    today_str = now_tw().strftime("%Y-%m-%d")

    def _needs(code: str) -> tuple[bool, bool, bool]:
        rec = stocks_cache.get(code) or {}
        if rec.get("skip_qk") == latest_qk:
            return (False, False, False)
        bs_m = rec.get("bs") or {}
        cf_m = rec.get("cf") or {}
        need_bs_cur = latest_qk not in bs_m
        need_bs_prev = prev_qk not in bs_m
        need_cf_cur = latest_qk not in cf_m
        return (need_bs_cur, need_bs_prev, need_cf_cur)

    queue = [c for c in pool if any(_needs(c))]
    if not queue:
        print(f"[deep_bs] Active pool complete ({len(pool)} stocks for {latest_qk}) — 自動煞車")
        return 0
    if args.limit > 0:
        queue = queue[: args.limit]

    print(
        f"[deep_bs] 目標季={latest_qk} (前季={prev_qk}) | 活躍池={len(pool)} 檔 | "
        f"已完整={len(pool) - len([c for c in pool if any(_needs(c))])} | 本次待補={len(queue)} 檔（限時 {args.max_minutes} 分鐘）"
    )
    client = HttpClient(timeout=30, min_delay=args.min_delay, max_delay=args.max_delay, max_retries=2)
    t_start = time.monotonic()
    max_sec = args.max_minutes * 60.0
    fetched_stocks = 0
    reqs_made = 0
    err_cnt = 0
    dirty = False

    def _save() -> int:
        payload = {
            "schema_version": 2,
            "updated_at": now_tw_iso(),
            "latest_qk": latest_qk,
            "stocks": stocks_cache,
        }
        _w, sz = atomic_write_gz_if_changed(out_path, payload)
        return sz

    for idx, code in enumerate(queue, 1):
        if time.monotonic() - t_start >= max_sec:
            print(f"[deep_bs] 已達 --max-minutes={args.max_minutes}，保存檢查點後結束")
            break
        need_bs_cur, need_bs_prev, need_cf_cur = _needs(code)
        rec = stocks_cache.setdefault(code, {"bs": {}, "cf": {}, "updated": today_str})
        bs_map: dict[str, Any] = dict(rec.get("bs") or {})
        cf_map: dict[str, Any] = dict(rec.get("cf") or {})
        updated_any = False

        try:
            if need_bs_cur:
                html_cur = _post_mops_single(client, "ajax_t164sb03", code, ly - 1911, lq)
                reqs_made += 1
                p_cur = parse_t164sb03_html(html_cur)
                if p_cur and p_cur["periods"]:
                    bs_map.update(p_cur["periods"])
                    updated_any = True
                elif "公司代號" in html_cur and "會計項目" not in html_cur:
                    # 金控選擇頁，當季略過
                    rec["skip_qk"] = latest_qk
                    dirty = True
                    continue

            if need_bs_prev and time.monotonic() - t_start < max_sec:
                html_prev = _post_mops_single(client, "ajax_t164sb03", code, py - 1911, pq)
                reqs_made += 1
                p_prev = parse_t164sb03_html(html_prev)
                if p_prev and p_prev["periods"]:
                    # 只補齊尚未存在之期別（不覆蓋最新季數值）
                    for qk_p, pv in p_prev["periods"].items():
                        bs_map.setdefault(qk_p, pv)
                    updated_any = True

            if need_cf_cur and time.monotonic() - t_start < max_sec:
                html_cf = _post_mops_single(client, "ajax_t164sb05", code, ly - 1911, lq)
                reqs_made += 1
                p_cf = parse_t164sb05_html(html_cf)
                if p_cf and p_cf["periods"]:
                    cf_map.update(p_cf["periods"])
                    updated_any = True

            if updated_any:
                # 僅保留最近 6 個期別控制快取體積
                bs_keep = dict(sorted(bs_map.items())[-6:])
                cf_keep = dict(sorted(cf_map.items())[-6:])
                rec["bs"] = bs_keep
                rec["cf"] = cf_keep
                rec["updated"] = today_str
                fetched_stocks += 1
                dirty = True
        except Exception as exc:
            err_cnt += 1
            if err_cnt <= 6:
                print(f"  [{code}] ERR: {exc}")
            if err_cnt >= 12:
                print("[deep_bs] 連續錯誤過多，提早保存檢查點並停止")
                break

        if dirty and idx % 15 == 0:
            sz = _save()
            dirty = False
            print(f"  進度 {idx}/{len(queue)}（成功={fetched_stocks}, req={reqs_made}, err={err_cnt}, {sz/1024:.1f}KB gz）")

    if dirty or not out_path.exists():
        sz = _save()
        print(
            f"[deep_bs] 完成：本次更新={fetched_stocks} 檔 | req={reqs_made} | err={err_cnt} | "
            f"總快取={len(stocks_cache)} 檔 ({sz/1024:.1f} KB gz)"
        )
    else:
        print(f"[deep_bs] 無新增內容（err={err_cnt}），保留原檔")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
