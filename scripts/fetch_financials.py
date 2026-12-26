"""抓取台股歷史多季三大財務報表（v2.0：t163sb04/05/20）與歷年財務分析週轉天數（t51sb02）。"""

from __future__ import annotations

import argparse
import re
import sys
import time
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from common import (
    HttpClient,
    atomic_write_gz_json,
    is_common_stock_code,
    load_gz_json,
    now_tw,
    now_tw_iso,
    to_float_opt,
)

MOPS_BASE = "https://mopsov.twse.com.tw/mops/web"


class _MultiTableParser(HTMLParser):
    """解析 MOPS 多產業子表 HTML（sii 含 6 張產業表，otc 含 2 張）。"""

    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._tbl: list[list[str]] | None = None
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self._depth += 1
            if self._depth == 1 or self._tbl is None:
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
            if self._row:
                self._tbl.append(self._row)
            self._row = None
        elif tag == "table":
            if self._tbl:
                self.tables.append(self._tbl)
            self._tbl = None
            self._depth = max(0, self._depth - 1)

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)


def _pick_col(d: dict[str, str], keys: tuple[str, ...]) -> float | None:
    for k in keys:
        if k in d:
            v = to_float_opt(d[k])
            if v is not None:
                return v
    return None


def _pick_col_prefix(d: dict[str, str], includes: tuple[str, ...]) -> float | None:
    for k, v in d.items():
        if all(tok in k for tok in includes):
            num = to_float_opt(v)
            if num is not None:
                return num
    return None


def parse_t163sb04_html(html_text: str) -> dict[str, list[Any]]:
    """解析綜合損益表（YTD 累計，仟元）。

    回傳 {code: [rev, gp, op, non_op, pretax, ni, ni_parent, eps, is_fin_tbl]}。
    地雷防護：無子公司之個股（如 6865）「歸屬於母公司業主淨利」為 '--'，必須 fallback 讀本期淨利。
    """
    parser = _MultiTableParser()
    parser.feed(html_text)
    out: dict[str, list[Any]] = {}
    for tbl in parser.tables:
        hdr: list[str] | None = None
        for r in tbl:
            if r and r[0] == "公司代號":
                hdr = r
                continue
            if not hdr or not r or not is_common_stock_code(r[0]):
                continue
            d = dict(zip(hdr, r))
            is_fin = 1 if ("利息淨收益" in d or "保險服務結果" in d) else 0
            rev = _pick_col(d, ("營業收入", "淨收益", "收益", "收入"))
            if rev is None and ("利息淨收益" in d or "利息以外淨收益" in d):
                n_int = to_float_opt(d.get("利息淨收益")) or 0.0
                n_oth = to_float_opt(d.get("利息以外淨收益")) or to_float_opt(d.get("利息以外淨損益")) or 0.0
                rev = n_int + n_oth
            gp = None if is_fin else _pick_col(d, ("營業毛利（毛損）淨額", "營業毛利（毛損）"))
            op = None if is_fin else _pick_col(d, ("營業利益（損失）", "營業利益"))
            non_op = _pick_col(d, ("營業外收入及支出", "營業外損益"))
            pretax = _pick_col(
                d,
                (
                    "稅前淨利（淨損）",
                    "繼續營業單位稅前損益",
                    "繼續營業單位稅前淨利（淨損）",
                    "繼續營業單位稅前純益（純損）",
                ),
            )
            ni = _pick_col(d, ("本期淨利（淨損）", "本期稅後淨利（淨損）", "繼續營業單位本期淨利（淨損）"))
            ni_parent = _pick_col(
                d, ("淨利（淨損）歸屬於母公司業主", "淨利（損）歸屬於母公司業主")
            )
            if ni_parent is None:
                ni_parent = ni
            eps = _pick_col(d, ("基本每股盈餘（元）", "基本每股盈餘"))
            out[r[0]] = [
                round(rev, 0) if rev is not None else None,
                round(gp, 0) if gp is not None else None,
                round(op, 0) if op is not None else None,
                round(non_op, 0) if non_op is not None else None,
                round(pretax, 0) if pretax is not None else None,
                round(ni, 0) if ni is not None else None,
                round(ni_parent, 0) if ni_parent is not None else None,
                round(eps, 2) if eps is not None else None,
                is_fin,
            ]
    return out


def parse_t163sb05_html(html_text: str) -> dict[str, list[Any]]:
    """解析資產負債表（仟元）。

    回傳 {code: [ca, nca, assets, cl, ncl, liab, cap, eq_parent, eq_total, treasury_sh, bvps]}。
    """
    parser = _MultiTableParser()
    parser.feed(html_text)
    out: dict[str, list[Any]] = {}
    for tbl in parser.tables:
        hdr: list[str] | None = None
        for r in tbl:
            if r and r[0] == "公司代號":
                hdr = r
                continue
            if not hdr or not r or not is_common_stock_code(r[0]):
                continue
            d = dict(zip(hdr, r))
            ca = _pick_col(d, ("流動資產",))
            nca = _pick_col(d, ("非流動資產",))
            assets = _pick_col(d, ("資產總計", "資產總額"))
            cl = _pick_col(d, ("流動負債",))
            ncl = _pick_col(d, ("非流動負債",))
            liab = _pick_col(d, ("負債總計", "負債總額"))
            cap = _pick_col(d, ("股本",))
            eq_total = _pick_col(d, ("權益總計", "權益總額"))
            eq_parent = _pick_col(
                d,
                (
                    "歸屬於母公司業主之權益合計",
                    "歸屬於母公司業主權益合計",
                    "歸屬於母公司業主之權益",
                ),
            )
            if eq_parent is None:
                eq_parent = eq_total
            treasury_sh = _pick_col_prefix(d, ("母公司暨子公司", "庫藏股"))
            bvps = _pick_col(d, ("每股參考淨值",))
            out[r[0]] = [
                round(ca, 0) if ca is not None else None,
                round(nca, 0) if nca is not None else None,
                round(assets, 0) if assets is not None else None,
                round(cl, 0) if cl is not None else None,
                round(ncl, 0) if ncl is not None else None,
                round(liab, 0) if liab is not None else None,
                round(cap, 0) if cap is not None else None,
                round(eq_parent, 0) if eq_parent is not None else None,
                round(eq_total, 0) if eq_total is not None else None,
                int(round(treasury_sh)) if treasury_sh is not None else 0,
                round(bvps, 2) if bvps is not None else None,
            ]
    return out


def parse_t163sb20_html(html_text: str) -> dict[str, list[Any]]:
    """解析現金流量表（YTD 累計，仟元）。

    回傳 {code: [ocf, icf, fcf_fin, cash_end]}。
    """
    parser = _MultiTableParser()
    parser.feed(html_text)
    out: dict[str, list[Any]] = {}
    for tbl in parser.tables:
        hdr: list[str] | None = None
        for r in tbl:
            if r and r[0] == "公司代號":
                hdr = r
                continue
            if not hdr or not r or not is_common_stock_code(r[0]):
                continue
            d = dict(zip(hdr, r))
            ocf = _pick_col(d, ("營業活動之淨現金流入（流出）",))
            icf = _pick_col(d, ("投資活動之淨現金流入（流出）",))
            fcf_fin = _pick_col(d, ("籌資活動之淨現金流入（流出）",))
            cash_end = _pick_col(d, ("期末現金及約當現金餘額",))
            out[r[0]] = [
                round(ocf, 0) if ocf is not None else None,
                round(icf, 0) if icf is not None else None,
                round(fcf_fin, 0) if fcf_fin is not None else None,
                round(cash_end, 0) if cash_end is not None else None,
            ]
    return out


def parse_t51sb02_html(html_text: str) -> dict[str, list[Any]]:
    """解析年報財務分析彙總表（ifrs=Y）。

    回傳 {code: [debt_ratio, current_ratio, quick_ratio, ar_days, inv_days, roe]}。
    注意：官方 HTML 每隔數十列會重複表頭，需鎖定欄位位置解析。
    """
    parser = _MultiTableParser()
    parser.feed(html_text)
    out: dict[str, list[Any]] = {}
    # 固定欄位索引（相對公司代號起算）：
    # 0:代號 1:簡稱 2:負債佔資產比率(%) 3:長期資金 4:流動比率(%) 5:速動比率(%)
    # 6:利息保障 7:應收週轉 8:平均收現日數 9:存貨週轉 10:平均銷貨日數
    # 11:不動產週轉 12:總資產週轉 13:ROA 14:ROE
    for tbl in parser.tables:
        # 嘗試從第一個包含 '負債佔資產比率' 的列確認偏移
        col_map = {"debt": 2, "cr": 4, "qr": 5, "ar_days": 8, "inv_days": 10, "roe": 14}
        for r in tbl:
            if any("負債佔資產比率" in c for c in r):
                sub_cols = [c for c in r if c]
                # 排除群組表頭文字，確認子欄索引
                for idx_name, kw in (
                    ("debt", "負債佔資產比率"),
                    ("cr", "流動比率"),
                    ("qr", "速動比率"),
                    ("ar_days", "平均收現日數"),
                    ("inv_days", "平均銷貨日數"),
                    ("roe", "權益報酬率"),
                ):
                    for j, label in enumerate(sub_cols):
                        if kw in label:
                            col_map[idx_name] = j + 2  # +2 補齊 公司代號、公司簡稱
                            break
                break
        for r in tbl:
            if len(r) < 16 or not is_common_stock_code(r[0]):
                continue
            code = r[0]
            def _at(idx: int) -> float | None:
                return round(to_float_opt(r[idx]), 2) if 0 <= idx < len(r) and to_float_opt(r[idx]) is not None else None
            out[code] = [
                _at(col_map["debt"]),
                _at(col_map["cr"]),
                _at(col_map["qr"]),
                _at(col_map["ar_days"]),
                _at(col_map["inv_days"]),
                _at(col_map["roe"]),
            ]
    return out


def iter_target_quarters(quarters_count: int, ref_dt: datetime | None = None) -> list[tuple[int, int]]:
    """依台灣法定公告期估算最新應已公布之財報季，由舊到新回傳 (ad_year, quarter)。"""
    dt = ref_dt or now_tw()
    y, m, d = dt.year, dt.month, dt.day
    if (m, d) >= (11, 15):
        cy, cq = y, 3
    elif (m, d) >= (8, 15):
        cy, cq = y, 2
    elif (m, d) >= (5, 16):
        cy, cq = y, 1
    elif (m, d) >= (4, 1):
        cy, cq = y - 1, 4
    else:
        cy, cq = y - 1, 3
    out: list[tuple[int, int]] = []
    for _ in range(quarters_count):
        out.append((cy, cq))
        cq -= 1
        if cq <= 0:
            cy -= 1
            cq = 4
    return list(reversed(out))


def _post_mops(client: HttpClient, endpoint: str, typek: str, roc_year: int, season: int) -> str:
    params = {
        "encodeURIComponent": "1",
        "step": "1",
        "firstin": "1",
        "off": "1",
        "isQuery": "Y",
        "TYPEK": typek,
        "year": str(roc_year),
        "season": f"{season:02d}",
    }
    return client.post_text(
        f"{MOPS_BASE}/{endpoint}",
        params,
        referer=f"{MOPS_BASE}/{endpoint.replace('ajax_', '')}",
    )


def fetch_quarter_bundle(client: HttpClient, year: int, quarter: int) -> dict[str, Any]:
    roc_yr = year - 1911
    res: dict[str, Any] = {"is": {}, "bs": {}, "cf": {}, "counts": {}}
    specs = (
        ("is", "ajax_t163sb04", parse_t163sb04_html),
        ("bs", "ajax_t163sb05", parse_t163sb05_html),
        ("cf", "ajax_t163sb20", parse_t163sb20_html),
    )
    for key, ep, fn in specs:
        merged: dict[str, list[Any]] = {}
        cnts: dict[str, int] = {}
        for typek in ("sii", "otc"):
            html = _post_mops(client, ep, typek, roc_yr, quarter)
            parsed = fn(html)
            cnts[typek] = len(parsed)
            merged.update(parsed)
        res[key] = merged
        res["counts"][key] = cnts
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description="抓取台股多季財報與年報財務分析")
    ap.add_argument("--quarters", type=int, default=20, help="回補季數（預設 20 = 5 年）")
    ap.add_argument("--annual-years", type=int, default=4, help="年報財務分析回補年數（預設 4）")
    ap.add_argument("--incremental", action="store_true", help="僅抓最新 2 季與缺漏季")
    ap.add_argument("--skip-annual", action="store_true", help="略過年報財務分析")
    ap.add_argument("--max-minutes", type=float, default=14.0)
    ap.add_argument("--out", default="data/raw/financials_quarterly.json.gz")
    ap.add_argument("--annual-out", default="data/raw/annual_ratios.json.gz")
    ap.add_argument("--min-delay", type=float, default=1.5)
    ap.add_argument("--max-delay", type=float, default=2.2)
    args = ap.parse_args()

    out_path = Path(args.out)
    existing = load_gz_json(out_path, default={}) or {}
    q_map: dict[str, dict[str, Any]] = dict(existing.get("quarters") or {})

    target_qs = iter_target_quarters(args.quarters)
    latest_two = {f"{y:04d}-Q{q}" for y, q in target_qs[-2:]}

    todo_qs: list[tuple[int, int]] = []
    for y, q in target_qs:
        qk = f"{y:04d}-Q{q}"
        cur = q_map.get(qk) or {}
        cur_is_cnt = len(cur.get("is") or {})
        cur_bs_cnt = len(cur.get("bs") or {})
        cur_cf_cnt = len(cur.get("cf") or {})
        if args.incremental:
            if qk in latest_two or min(cur_is_cnt, cur_bs_cnt, cur_cf_cnt) < 1200:
                todo_qs.append((y, q))
        else:
            todo_qs.append((y, q))

    print(f"[fin] 目標 {len(target_qs)} 季，本次預計抓取 {len(todo_qs)} 季（已有 {len(q_map)} 季）")
    client = HttpClient(timeout=30, min_delay=args.min_delay, max_delay=args.max_delay)
    t_start = time.monotonic()
    max_sec = args.max_minutes * 60.0

    ok_q = 0
    fail_q = 0
    for idx, (y, q) in enumerate(todo_qs, 1):
        if time.monotonic() - t_start >= max_sec:
            print(f"[fin] 已達 --max-minutes={args.max_minutes}，保存檢查點後安全停止")
            break
        qk = f"{y:04d}-Q{q}"
        try:
            bundle = fetch_quarter_bundle(client, y, q)
            prev = q_map.get(qk) or {"is": {}, "bs": {}, "cf": {}}
            updated = dict(prev)
            all_ok = True
            for k in ("is", "bs", "cf"):
                cnts = bundle["counts"][k]
                if cnts.get("sii", 0) >= 500 and cnts.get("otc", 0) >= 400:
                    updated[k] = bundle[k]
                elif len(prev.get(k) or {}) == 0 and len(bundle[k]) > 0:
                    updated[k] = bundle[k]
                else:
                    all_ok = False
                    print(f"    {qk} [{k}] 筆數異常 {cnts}，保留舊快取")
            q_map[qk] = updated
            if all_ok:
                ok_q += 1
            else:
                fail_q += 1
            print(
                f"  [{idx}/{len(todo_qs)}] {qk}: IS={len(updated['is'])} "
                f"BS={len(updated['bs'])} CF={len(updated['cf'])}"
            )
        except Exception as exc:
            fail_q += 1
            print(f"  [{idx}/{len(todo_qs)}] {qk}: ERR {exc}（保留舊快取）")

        if idx % 4 == 0:
            atomic_write_gz_json(
                out_path,
                {"schema_version": 1, "updated_at": now_tw_iso(), "quarters": dict(sorted(q_map.items()))},
            )

    gz_q = atomic_write_gz_json(
        out_path,
        {"schema_version": 1, "updated_at": now_tw_iso(), "quarters": dict(sorted(q_map.items()))},
    )
    print(f"[fin] 季報完成：ok={ok_q} fail={fail_q} 總季數={len(q_map)} ({gz_q / 1024:.1f} KB gz)")

    if not args.skip_annual:
        ann_path = Path(args.annual_out)
        ann_existing = load_gz_json(ann_path, default={}) or {}
        ann_years_map: dict[str, dict[str, list[Any]]] = dict(ann_existing.get("years") or {})
        dt = now_tw()
        latest_ann_yr = dt.year - 1 if (dt.month, dt.day) >= (4, 1) else dt.year - 2
        target_yrs = list(range(latest_ann_yr - args.annual_years + 1, latest_ann_yr + 1))
        for yr in target_yrs:
            yk = str(yr)
            if args.incremental and yr != latest_ann_yr and len(ann_years_map.get(yk) or {}) >= 1200:
                continue
            if time.monotonic() - t_start >= max_sec:
                print("[fin] 時間預算屆滿，略過剩餘年報")
                break
            roc_yr = yr - 1911
            merged: dict[str, list[Any]] = {}
            sii_n, otc_n = 0, 0
            try:
                for typek in ("sii", "otc"):
                    html = client.post_text(
                        f"{MOPS_BASE}/ajax_t51sb02",
                        {
                            "encodeURIComponent": "1",
                            "step": "1",
                            "firstin": "1",
                            "off": "1",
                            "isQuery": "Y",
                            "TYPEK": typek,
                            "year": str(roc_yr),
                            "ifrs": "Y",
                        },
                        referer=f"{MOPS_BASE}/t51sb02",
                    )
                    parsed = parse_t51sb02_html(html)
                    if typek == "sii":
                        sii_n = len(parsed)
                    else:
                        otc_n = len(parsed)
                    merged.update(parsed)
                if sii_n >= 500 and otc_n >= 400:
                    ann_years_map[yk] = merged
                    print(f"  [年報 t51sb02] {yr} (民國{roc_yr}): sii={sii_n} otc={otc_n}")
                else:
                    print(f"  [年報 t51sb02] {yr}: 筆數異常 sii={sii_n} otc={otc_n}，保留舊檔")
            except Exception as exc:
                print(f"  [年報 t51sb02] {yr}: ERR {exc}")
        gz_a = atomic_write_gz_json(
            ann_path,
            {"schema_version": 1, "updated_at": now_tw_iso(), "years": dict(sorted(ann_years_map.items()))},
        )
        print(f"[fin] 年報財務分析完成：年數={len(ann_years_map)} ({gz_a / 1024:.1f} KB gz)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
