"""抓取台股歷史多月營收與官方白話備註（v2.0：t21sc03 為主，OpenAPI t187ap05 為最新單月補漏）。"""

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
    clean_note_text,
    is_common_stock_code,
    load_gz_json,
    normalize_row_keys,
    now_tw,
    now_tw_iso,
    roc_ym_to_ad_ym,
    to_float_opt,
)

TWSE_OPENAPI_REV = "https://openapi.twse.com.tw/v1/opendata/t187ap05_L"
TPEX_OPENAPI_REV = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap05_O"


class _RevTableParser(HTMLParser):
    """快速解析 mopsov t21sc03 HTML（cp950 解碼後）。"""

    def __init__(self) -> None:
        super().__init__()
        self._in_tr = False
        self._in_cell = False
        self._row: list[str] = []
        self._cell: list[str] = []
        self.rows: list[list[str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "tr":
            self._in_tr = True
            self._row = []
        elif tag in ("td", "th") and self._in_tr:
            self._in_cell = True
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self._in_cell:
            self._in_cell = False
            self._row.append(re.sub(r"\s+", " ", "".join(self._cell)).strip())
        elif tag == "tr" and self._in_tr:
            self._in_tr = False
            if self._row:
                self.rows.append(self._row)

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._cell.append(data)


def parse_t21sc03_html(html_text: str) -> dict[str, list[Any]]:
    """解析單一市場 t21sc03_{roc}_{mo}.html（無 _0/_1 後綴，含本國/KY/創新板）。

    注意：表頭因合併欄位僅 10 欄，但資料列共 11 欄，索引 10 即為官方「備註」欄。
    回傳 {code: [rev_k, mom, yoy, cum_rev_k, cum_yoy, note]}。
    """
    parser = _RevTableParser()
    parser.feed(html_text)
    out: dict[str, list[Any]] = {}
    for r in parser.rows:
        if len(r) < 10:
            continue
        code = r[0].strip()
        if not is_common_stock_code(code):
            continue
        rev_k = to_float_opt(r[2])
        mom = to_float_opt(r[5])
        yoy = to_float_opt(r[6])
        cum_rev_k = to_float_opt(r[7])
        cum_yoy = to_float_opt(r[9])
        note = clean_note_text(r[10]) if len(r) >= 11 else ""
        if rev_k is None and cum_rev_k is None:
            continue
        out[code] = [
            round(rev_k, 0) if rev_k is not None else None,
            round(mom, 2) if mom is not None else None,
            round(yoy, 2) if yoy is not None else None,
            round(cum_rev_k, 0) if cum_rev_k is not None else None,
            round(cum_yoy, 2) if cum_yoy is not None else None,
            note,
        ]
    return out


def parse_openapi_revenue_rows(rows: Any) -> dict[str, dict[str, list[Any]]]:
    """解析 t187ap05_L 或 mopsfin_t187ap05_O 最新單月營收，回傳 {ym: {code: [...]}}。"""
    out: dict[str, dict[str, list[Any]]] = {}
    if not isinstance(rows, list):
        return out
    for raw in rows:
        if not isinstance(raw, dict):
            continue
        r = normalize_row_keys(raw)
        code = str(r.get("公司代號") or "").strip()
        if not is_common_stock_code(code):
            continue
        ym = roc_ym_to_ad_ym(r.get("資料年月"))
        if not ym:
            continue
        rev_k = to_float_opt(r.get("營業收入-當月營收"))
        mom = to_float_opt(r.get("營業收入-上月比較增減(%)"))
        yoy = to_float_opt(r.get("營業收入-去年同月增減(%)"))
        cum_rev_k = to_float_opt(r.get("累計營業收入-當月累計營收"))
        cum_yoy = to_float_opt(r.get("累計營業收入-前期比較增減(%)"))
        note = clean_note_text(r.get("備註"))
        if rev_k is None and cum_rev_k is None:
            continue
        out.setdefault(ym, {})[code] = [
            round(rev_k, 0) if rev_k is not None else None,
            round(mom, 2) if mom is not None else None,
            round(yoy, 2) if yoy is not None else None,
            round(cum_rev_k, 0) if cum_rev_k is not None else None,
            round(cum_yoy, 2) if cum_yoy is not None else None,
            note,
        ]
    return out


def iter_target_months(months_count: int, ref_dt: datetime | None = None) -> list[tuple[int, int]]:
    """產生目標西元 (year, month) 清單（由最新往回數，排除尚未截止的當月）。"""
    dt = ref_dt or now_tw()
    # 每月 10 日後上月營收才公告；若在 10 日前，先以上上月為最新完整月，仍保留上月以防提早公告
    y, m = dt.year, dt.month - 1
    if m <= 0:
        y -= 1
        m = 12
    result: list[tuple[int, int]] = []
    for _ in range(months_count):
        result.append((y, m))
        m -= 1
        if m <= 0:
            y -= 1
            m = 12
    return list(reversed(result))


def fetch_month_mops(client: HttpClient, year: int, month: int) -> tuple[dict[str, list[Any]], int, int]:
    """抓指定年月上市與上櫃 t21sc03（嚴禁加 _0/_1 後綴）。"""
    roc_yr = year - 1911
    merged: dict[str, list[Any]] = {}
    sii_cnt = 0
    otc_cnt = 0
    for market in ("sii", "otc"):
        url = f"https://mopsov.twse.com.tw/nas/t21/{market}/t21sc03_{roc_yr}_{month}.html"
        raw = client.get_bytes(url)
        text = raw.decode("cp950", errors="replace")
        parsed = parse_t21sc03_html(text)
        if market == "sii":
            sii_cnt = len(parsed)
        else:
            otc_cnt = len(parsed)
        merged.update(parsed)
    return merged, sii_cnt, otc_cnt


def main() -> int:
    ap = argparse.ArgumentParser(description="抓取台股歷史多月營收與備註")
    ap.add_argument("--months", type=int, default=48, help="回補月數（預設 48）")
    ap.add_argument("--incremental", action="store_true", help="增量模式：僅重抓最新 2 月與缺漏月")
    ap.add_argument("--max-minutes", type=float, default=12.0, help="單次執行時間上限（分鐘）")
    ap.add_argument("--out", default="data/raw/revenues_monthly.json.gz", help="輸出 gzip JSON 路徑")
    ap.add_argument("--min-delay", type=float, default=1.5)
    ap.add_argument("--max-delay", type=float, default=2.2)
    args = ap.parse_args()

    out_path = Path(args.out)
    existing = load_gz_json(out_path, default={}) or {}
    months_map: dict[str, dict[str, list[Any]]] = dict(existing.get("months") or {})

    target = iter_target_months(args.months)
    latest_two = {f"{y:04d}-{m:02d}" for y, m in target[-2:]}

    todo: list[tuple[int, int]] = []
    for y, m in target:
        ym = f"{y:04d}-{m:02d}"
        if args.incremental:
            cur_len = len(months_map.get(ym) or {})
            if ym in latest_two or cur_len < 1200:
                todo.append((y, m))
        else:
            todo.append((y, m))

    print(f"[rev] 目標 {len(target)} 個月，本次預計抓取 {len(todo)} 個月（已有 {len(months_map)} 個月）")
    client = HttpClient(timeout=30, min_delay=args.min_delay, max_delay=args.max_delay)
    t_start = time.monotonic()
    max_sec = args.max_minutes * 60.0
    ok_months = 0
    failed_months = 0

    for idx, (y, m) in enumerate(todo, 1):
        if time.monotonic() - t_start >= max_sec:
            print(f"[rev] 已達 --max-minutes={args.max_minutes}，保存檢查點後安全停止")
            break
        ym = f"{y:04d}-{m:02d}"
        try:
            data, sii_cnt, otc_cnt = fetch_month_mops(client, y, m)
            prev_cnt = len(months_map.get(ym) or {})
            if sii_cnt >= 500 and otc_cnt >= 400:
                months_map[ym] = data
                ok_months += 1
                print(f"  [{idx}/{len(todo)}] {ym}: OK sii={sii_cnt} otc={otc_cnt} total={len(data)}")
            elif prev_cnt == 0 and len(data) > 0:
                months_map[ym] = data
                ok_months += 1
                print(f"  [{idx}/{len(todo)}] {ym}: PARTIAL sii={sii_cnt} otc={otc_cnt} (新月份先存)")
            else:
                failed_months += 1
                print(f"  [{idx}/{len(todo)}] {ym}: SKIP 筆數不足 sii={sii_cnt} otc={otc_cnt}（保留舊快取 {prev_cnt}）")
        except Exception as exc:
            failed_months += 1
            print(f"  [{idx}/{len(todo)}] {ym}: ERR {exc}（保留舊快取）")

        if idx % 10 == 0:
            atomic_write_gz_json(
                out_path,
                {"schema_version": 1, "updated_at": now_tw_iso(), "months": dict(sorted(months_map.items()))},
            )

    # OpenAPI 最新單月補漏／校驗（不覆蓋已有完整備註之 t21sc03 資料）
    for label, url in (("TWSE t187ap05_L", TWSE_OPENAPI_REV), ("TPEx mopsfin_t187ap05_O", TPEX_OPENAPI_REV)):
        try:
            rows = client.get_json(url, timeout=30)
            by_ym = parse_openapi_revenue_rows(rows)
            for ym, cmap in by_ym.items():
                bucket = months_map.setdefault(ym, {})
                filled = 0
                for code, arr in cmap.items():
                    if code not in bucket:
                        bucket[code] = arr
                        filled += 1
                    elif not bucket[code][5] and arr[5]:
                        bucket[code][5] = arr[5]
                print(f"  [OpenAPI {label}] {ym}: total={len(cmap)} 補漏={filled}")
        except Exception as exc:
            print(f"  [OpenAPI {label}] WARN: {exc}")

    # 僅保存最新 max(args.months + 2, 60) 個月避免無限膨脹
    sorted_keys = sorted(months_map.keys())
    keep_limit = max(args.months + 2, 60)
    if len(sorted_keys) > keep_limit:
        for old_k in sorted_keys[:-keep_limit]:
            months_map.pop(old_k, None)

    payload = {
        "schema_version": 1,
        "updated_at": now_tw_iso(),
        "months": dict(sorted(months_map.items())),
    }
    gz_size = atomic_write_gz_json(out_path, payload)
    print(
        f"[rev] 完成：ok={ok_months} fail={failed_months} 總月數={len(payload['months'])} "
        f"檔案={out_path} ({gz_size / 1024:.1f} KB gz)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
