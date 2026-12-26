"""分批補齊全市場公司「主要經營業務」白話說明（ajax_t05st03），支援檢查點與自動煞車。"""

from __future__ import annotations

import argparse
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from common import (
    HttpClient,
    atomic_write_gz_if_changed,
    is_common_stock_code,
    load_gz_json,
    load_json,
    now_tw,
    now_tw_iso,
)

MOPS_BASE = "https://mopsov.twse.com.tw/mops/web"


def parse_biz_profile_html(html_text: str) -> str:
    """自 MOPS ajax_t05st03 單股基本資料頁擷取「主要經營業務」純文字。"""
    m = re.search(r"主要經營業務.*?<td[^>]*>(.*?)</td>", html_text, re.S)
    if not m:
        return ""
    txt = re.sub(r"<br\s*/?>", " ", m.group(1), flags=re.I)
    txt = re.sub(r"<[^>]+>", "", txt)
    txt = txt.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt[:300]


def build_priority_queue(
    meta_codes: list[str],
    existing: dict[str, dict[str, Any]],
    priority_codes: list[str],
    screener_dir: Path | None,
    stale_days: int = 365,
    today_str: str = "",
) -> list[str]:
    """依優先序建立待抓清單：指定代表股 → 選股主站活躍強勢股 → 其餘普通股（支援空值 30 天冷卻）。"""
    ref_dt = now_tw()
    today = today_str or ref_dt.strftime("%Y-%m-%d")
    cutoff = (ref_dt - timedelta(days=stale_days)).strftime("%Y-%m-%d")

    def needs_fetch(code: str) -> bool:
        rec = existing.get(code)
        if not rec:
            return True
        if not rec.get("biz"):
            retry_after = str(rec.get("empty_retry_after") or "")
            if retry_after and retry_after > today:
                return False
            return True
        updated = str(rec.get("updated") or "")
        return bool(updated and updated < cutoff)

    seen: set[str] = set()
    queue: list[str] = []

    def push(code: str) -> None:
        c = str(code or "").strip()
        if not is_common_stock_code(c) or c in seen:
            return
        seen.add(c)
        if needs_fetch(c):
            queue.append(c)

    for c in priority_codes:
        push(c)

    if screener_dir and (screener_dir / "data" / "stocks.json").exists():
        try:
            sj = load_json(screener_dir / "data" / "stocks.json", default={}) or {}
            stocks = sj.get("stocks") or []
            ranked = sorted(
                (s for s in stocks if is_common_stock_code(s.get("code"))),
                key=lambda s: (
                    1 if s.get("isLimitUp") else 0,
                    float(s.get("turnover") or 0),
                    float(s.get("rsRating") or 0),
                ),
                reverse=True,
            )
            for s in ranked[:200]:
                push(str(s["code"]))
        except Exception as exc:
            print(f"[biz] WARN 讀取 screener 優先名單失敗: {exc}")

    for c in sorted(meta_codes):
        push(c)

    return queue


def main() -> int:
    ap = argparse.ArgumentParser(description="分批補齊公司主要經營業務（ajax_t05st03，v2.0）")
    ap.add_argument("--max-minutes", type=float, default=3.0)
    ap.add_argument("--limit", type=int, default=0, help="單次最多抓幾檔（0=不限，只看時間）")
    ap.add_argument("--screener-dir", default="", help="tw-stock-screener 本地目錄（唯讀）")
    ap.add_argument("--meta", default="data/raw/company_meta.json.gz")
    ap.add_argument("--priority-codes", default="2330,2881,6446,4174,6588,6865,4763,3661,5314")
    ap.add_argument("--out", default="data/raw/biz_profiles.json.gz")
    ap.add_argument("--min-delay", type=float, default=1.0)
    ap.add_argument("--max-delay", type=float, default=1.6)
    args = ap.parse_args()

    meta_payload = load_gz_json(args.meta, default={}) or {}
    meta_codes = list((meta_payload.get("stocks") or {}).keys())
    out_path = Path(args.out)
    existing_payload = load_gz_json(out_path, default={}) or {}
    profiles: dict[str, dict[str, Any]] = dict(existing_payload.get("profiles") or {})

    priority_list = [c.strip() for c in args.priority_codes.split(",") if c.strip()]
    screener_path = Path(args.screener_dir) if args.screener_dir else None
    queue = build_priority_queue(meta_codes, profiles, priority_list, screener_path)

    if not queue:
        print("[biz] All profiles complete — 無需更新，自動煞車")
        return 0

    if args.limit > 0:
        queue = queue[: args.limit]

    print(f"[biz] 已有 {len(profiles)} 檔，本次待補 {len(queue)} 檔（限時 {args.max_minutes} 分鐘）")
    client = HttpClient(timeout=20, min_delay=args.min_delay, max_delay=args.max_delay, max_retries=2)
    t_start = time.monotonic()
    max_sec = args.max_minutes * 60.0
    today_dt = now_tw()
    today_str = today_dt.strftime("%Y-%m-%d")
    cooldown_str = (today_dt + timedelta(days=30)).strftime("%Y-%m-%d")
    fetched = 0
    empty_cnt = 0
    err_cnt = 0
    dirty = False

    for idx, code in enumerate(queue, 1):
        if time.monotonic() - t_start >= max_sec:
            print(f"[biz] 已達 --max-minutes={args.max_minutes}，儲存檢查點後結束")
            break
        try:
            html = client.post_text(
                f"{MOPS_BASE}/ajax_t05st03",
                {
                    "encodeURIComponent": "1",
                    "step": "1",
                    "firstin": "1",
                    "off": "1",
                    "queryName": "co_id",
                    "inpuType": "co_id",
                    "TYPEK": "all",
                    "co_id": code,
                },
                referer=f"{MOPS_BASE}/t05st03",
            )
            biz = parse_biz_profile_html(html)
            if biz:
                profiles[code] = {"biz": biz, "updated": today_str}
                fetched += 1
                dirty = True
            else:
                # 確認為有效 HTML 回應但真的無「主要經營業務」時寫入 30 天冷卻，避免自動煞車失靈
                if len(html) > 500:
                    profiles[code] = {"biz": "", "updated": today_str, "empty_retry_after": cooldown_str}
                    dirty = True
                empty_cnt += 1
        except Exception as exc:
            err_cnt += 1
            if err_cnt <= 5:
                print(f"  [{code}] ERR: {exc}")
            if err_cnt >= 15:
                print("[biz] 連續錯誤過多，提早保存檢查點並停止")
                break

        if dirty and idx % 25 == 0:
            atomic_write_gz_if_changed(
                out_path,
                {"schema_version": 2, "updated_at": now_tw_iso(), "profiles": profiles},
            )
            dirty = False
            print(f"  進度 {idx}/{len(queue)}（成功={fetched}, 空冷卻={empty_cnt}）")

    if dirty or not out_path.exists():
        _w, gz_sz = atomic_write_gz_if_changed(
            out_path,
            {"schema_version": 2, "updated_at": now_tw_iso(), "profiles": profiles},
        )
        print(
            f"[biz] 完成：本次新增={fetched} 空冷卻={empty_cnt} 錯={err_cnt} "
            f"累積總數={len(profiles)}/{len(meta_codes)} ({gz_sz / 1024:.1f} KB gz)"
        )
    else:
        print(f"[biz] 無新增內容（空={empty_cnt} 錯={err_cnt}），保留原檔")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
