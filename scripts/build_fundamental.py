"""量化基本面翻譯引擎與靜態分層資料產生器（tw-fundamental-lab v2.1）。

功能：
1. 單季財報金額相減拆解 + 自動偵測跨分割/面額變更/巨量配股 + 面額變更過渡期股本鎖定（修 6870/7734）。
2. 零前視偏差台灣法定財報公告遞延日（Q1->5/15、Q2->8/14、Q3->11/14、Q4->3/31、營收->次月10日）。
3. 點時市值法 4 年每週 PE / PB / PSR 估值河流 + 白話參考股價區間（含 4 道防失真紅線）。
4. v2.1 菁英標竿分級 elite_leader（四道門檻）、4 類產業存貨 vs 合約負債防呆矩陣＆真 FCF。
5. v2.1 CB 三重動態雷達（消化率／除權息校準防呆／130% 連續交易日贖回警戒）、5 年股利穩定度、自結 EPS 跨季誠信兌現率。
6. 嚴格體積硬紅線：index < 450 KB、307 質數桶每桶 < 120 KB、alerts < 120 KB、api v2.0 < 50 KB（嚴守 5 欄向下相容）、無 NaN/Inf。
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import re
import statistics
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from common import (
    FINANCIAL_INDUSTRY_CODES,
    INDUSTRY_MAP,
    NUM_BUCKETS as DEFAULT_NUM_BUCKETS,
    PB_FORCED_INDUSTRY_CODES,
    atomic_write_gz_if_changed,
    atomic_write_if_changed,
    bucket_id_for_code,
    is_common_stock_code,
    load_gz_json,
    load_json,
    load_subthemes_spec,
    now_tw,
    now_tw_iso,
    sanitize_finite,
)

# 體積硬紅線（raw UTF-8 bytes）
LIMIT_INDEX_BYTES = 450 * 1024
LIMIT_BUCKET_BYTES = 120 * 1024
LIMIT_ALERTS_BYTES = 120 * 1024
LIMIT_API_BYTES = 50 * 1024

NUM_BUCKETS = DEFAULT_NUM_BUCKETS  # 307 質數桶

VERDICT_CODE_TO_INT: dict[str, int] = {
    "strong_growth": 1,
    "turnaround": 2,
    "steady": 3,
    "maturing": 4,
    "chip_air": 5,
}
VERDICT_LABEL: dict[str, str] = {
    "strong_growth": "🔥 真業績助攻",
    "turnaround": "🌱 轉機翻揚",
    "steady": "⚖️ 穩健一般",
    "maturing": "⚡ 高檔鈍化",
    "chip_air": "💨 純籌碼空氣局",
}
VAL_MODE_SHORT: dict[str, str] = {"PE": "P", "PB": "B", "PSR": "S"}


# ---------------------------------------------------------------------------
# 零前視偏差法定財報公告遞延日
# ---------------------------------------------------------------------------

def latest_disclosed_quarter(date_str: str) -> tuple[int, int]:
    """回傳於 date_str 當日依台灣法規已應公布的最新財報季 (ad_year, quarter)。

    Q1 → 5/15、Q2 → 8/14、Q3 → 11/14、Q4 → 次年 3/31。
    """
    y = int(date_str[:4])
    m = int(date_str[5:7])
    d = int(date_str[8:10])
    if (m, d) >= (11, 14):
        return (y, 3)
    if (m, d) >= (8, 14):
        return (y, 2)
    if (m, d) >= (5, 15):
        return (y, 1)
    if (m, d) >= (3, 31):
        return (y - 1, 4)
    return (y - 1, 3)


def latest_disclosed_rev_ym(date_str: str) -> str:
    """回傳於 date_str 當日已過每月 10 日公告截止之最新月營收 'YYYY-MM'。"""
    y = int(date_str[:4])
    m = int(date_str[5:7])
    d = int(date_str[8:10])
    back = 1 if d >= 10 else 2
    m -= back
    while m <= 0:
        y -= 1
        m += 12
    return f"{y:04d}-{m:02d}"


def quarter_end_date(year: int, quarter: int) -> str:
    end_md = {1: "03-31", 2: "06-30", 3: "09-30", 4: "12-31"}[quarter]
    return f"{year:04d}-{end_md}"


def parse_q_key(qk: str) -> tuple[int, int]:
    return (int(qk[:4]), int(qk[6]))


def fmt_q_key(year: int, q: int) -> str:
    return f"{year:04d}-Q{q}"


def short_q_key(qk: str) -> str:
    return f"{qk[2:4]}Q{qk[6]}"


def _diff_opt(cur: float | None, prev: float | None) -> float | None:
    if cur is None or prev is None:
        return None
    return cur - prev


def _ratio_pct(num: float | None, den: float | None, ndigits: int = 2) -> float | None:
    if num is None or den is None or den <= 0:
        return None
    v = num / den * 100.0
    if not math.isfinite(v) or abs(v) > 9999.0:
        return None
    return round(v, ndigits)


def _is_consecutive_q(prev_qk: str, cur_qk: str) -> bool:
    py, pq = parse_q_key(prev_qk)
    cy, cq = parse_q_key(cur_qk)
    if cy == py and cq == pq + 1:
        return True
    if cy == py + 1 and pq == 4 and cq == 1:
        return True
    return False


# ---------------------------------------------------------------------------
# 單季財報金額相減拆解 + 分割／彈性面額／巨量配股防護
# ---------------------------------------------------------------------------

def decumulate_stock_quarters(
    is_by_q: dict[str, list[Any]],
    bs_by_q: dict[str, list[Any]],
    cf_by_q: dict[str, list[Any]],
    effective_shares_now: int,
    is_financial: bool,
) -> dict[str, Any]:
    """將 YTD 累計三表精準拆成單季，徹底防範面額分割／配股假虧損。

    輸入陣列格式：
      is_by_q[qk] = [rev, gp, op, non_op, pretax, ni, ni_parent, eps, is_fin_tbl]
      bs_by_q[qk] = [ca, nca, assets, cl, ncl, liab, cap, eq_parent, eq_total, treasury_sh, bvps]
      cf_by_q[qk] = [ocf, icf, fcf_fin, cash_end]
    """
    all_qks = sorted(set(is_by_q.keys()) | set(bs_by_q.keys()) | set(cf_by_q.keys()))
    if not all_qks:
        return {"quarters": [], "by_key": {}, "split_detected": False, "latest_ttm": {}}

    # 第一輪：偵測跨季或相對最新流通股數是否出現 >25% 股數跳變（分割/面額變更/巨量配股）
    implied_shares_by_q: dict[str, float] = {}
    for qk in all_qks:
        bs_r = bs_by_q.get(qk)
        is_r = is_by_q.get(qk)
        sh_est: float | None = None
        if bs_r and bs_r[7] and bs_r[10] and bs_r[7] > 0 and bs_r[10] > 0:
            sh_est = (bs_r[7] * 1000.0) / bs_r[10]
        elif is_r and is_r[6] is not None and is_r[7] is not None and abs(is_r[7]) >= 0.05:
            if (is_r[6] > 0 and is_r[7] > 0) or (is_r[6] < 0 and is_r[7] < 0):
                sh_est = (is_r[6] * 1000.0) / is_r[7]
        if sh_est and sh_est > 100_000:
            implied_shares_by_q[qk] = sh_est

    split_quarters: set[str] = set()
    split_detected = False
    prev_sh: float | None = None
    for qk in all_qks:
        cur_sh = implied_shares_by_q.get(qk)
        # 比較 IS 的 ni_parent/eps 推算股數 vs BS 股數或最新股數
        is_r = is_by_q.get(qk)
        if is_r and is_r[6] is not None and is_r[7] is not None and abs(is_r[7]) >= 0.1:
            if (is_r[6] > 0 and is_r[7] > 0) or (is_r[6] < 0 and is_r[7] < 0):
                is_sh = (is_r[6] * 1000.0) / is_r[7]
                if effective_shares_now > 0:
                    ratio_now = is_sh / effective_shares_now
                    if ratio_now > 1.25 or ratio_now < 0.80:
                        split_quarters.add(qk)
                        split_detected = True
        if cur_sh and prev_sh:
            ratio = cur_sh / prev_sh
            if ratio > 1.25 or ratio < 0.80:
                split_quarters.add(qk)
                split_detected = True
        if cur_sh:
            prev_sh = cur_sh

    # 若當年某季偵測到分割，整年 EPS 改用金額除以最新股數計算
    split_years = {qk[:4] for qk in split_quarters}

    sq_list: list[dict[str, Any]] = []
    by_key: dict[str, dict[str, Any]] = {}

    for qk in all_qks:
        y, q = parse_q_key(qk)
        is_r = is_by_q.get(qk)
        bs_r = bs_by_q.get(qk)
        cf_r = cf_by_q.get(qk)
        prev_qk = fmt_q_key(y, q - 1) if q > 1 else None
        prev_is = is_by_q.get(prev_qk) if prev_qk else None
        prev_cf = cf_by_q.get(prev_qk) if prev_qk else None

        fin_flag = is_financial or bool(is_r and is_r[8] == 1)

        def _sq_flow(cur_arr: list[Any] | None, prev_arr: list[Any] | None, idx: int) -> float | None:
            if not cur_arr or cur_arr[idx] is None:
                return None
            if q == 1:
                return float(cur_arr[idx])
            if not prev_arr or prev_arr[idx] is None:
                return None
            return float(cur_arr[idx]) - float(prev_arr[idx])

        rev_sq = _sq_flow(is_r, prev_is, 0)
        gp_sq = None if fin_flag else _sq_flow(is_r, prev_is, 1)
        op_sq = None if fin_flag else _sq_flow(is_r, prev_is, 2)
        non_op_sq = _sq_flow(is_r, prev_is, 3)
        pretax_sq = _sq_flow(is_r, prev_is, 4)
        ni_sq = _sq_flow(is_r, prev_is, 5)
        ni_p_sq = _sq_flow(is_r, prev_is, 6)
        ocf_sq = _sq_flow(cf_r, prev_cf, 0)
        icf_sq = _sq_flow(cf_r, prev_cf, 1)

        # 單季 EPS：絕對優先避開跨分割 YTD EPS 直接相減！
        eps_sq: float | None = None
        eps_restated = False
        if (qk[:4] in split_years or split_detected) and effective_shares_now > 0 and ni_p_sq is not None:
            # 只有當該季本身與當下股數差異 > 25% 或跨分割年度時才改用最新股數還原
            if qk[:4] in split_years or qk in split_quarters:
                eps_sq = round((ni_p_sq * 1000.0) / effective_shares_now, 2)
                eps_restated = True
        if eps_sq is None and is_r and is_r[7] is not None:
            if q == 1:
                eps_sq = round(float(is_r[7]), 2)
            elif prev_is and prev_is[7] is not None:
                # 若同季跨分割但未標到年度，用股數比二次防護
                eps_diff = float(is_r[7]) - float(prev_is[7])
                if ni_p_sq is not None and effective_shares_now > 0:
                    est_eps = (ni_p_sq * 1000.0) / effective_shares_now
                    if abs(eps_diff) > 1.0 and abs(est_eps) > 0.05 and (
                        (eps_diff < 0 < est_eps) or (est_eps < 0 < eps_diff) or abs(eps_diff / est_eps) > 1.5
                    ):
                        eps_sq = round(est_eps, 2)
                        eps_restated = True
                        split_detected = True
                    else:
                        eps_sq = round(eps_diff, 2)
                else:
                    eps_sq = round(eps_diff, 2)

        gm = None if fin_flag else _ratio_pct(gp_sq, rev_sq)
        om = None if fin_flag else _ratio_pct(op_sq, rev_sq)
        nm = None if fin_flag else _ratio_pct(ni_sq, rev_sq)

        # BS 衍生指標
        assets = bs_r[2] if bs_r else None
        liab = bs_r[5] if bs_r else None
        cl = bs_r[3] if bs_r else None
        ca = bs_r[0] if bs_r else None
        eq_p = bs_r[7] if bs_r else None
        treasury_sh = int(bs_r[9]) if (bs_r and bs_r[9]) else 0
        bvps = bs_r[10] if bs_r else None
        debt_r = _ratio_pct(liab, assets)
        curr_r = _ratio_pct(ca, cl)
        cash_end = cf_r[3] if cf_r else None

        rec = {
            "qk": qk,
            "q": short_q_key(qk),
            "rev": sanitize_finite(rev_sq, 0),
            "gp": sanitize_finite(gp_sq, 0),
            "op": sanitize_finite(op_sq, 0),
            "non_op": sanitize_finite(non_op_sq, 0),
            "pretax": sanitize_finite(pretax_sq, 0),
            "ni": sanitize_finite(ni_sq, 0),
            "ni_p": sanitize_finite(ni_p_sq, 0),
            "eps": sanitize_finite(eps_sq, 2),
            "eps_restated": eps_restated,
            "gm": gm,
            "om": om,
            "nm": nm,
            "ocf": sanitize_finite(ocf_sq, 0),
            "icf": sanitize_finite(icf_sq, 0),
            "cash_end": sanitize_finite(cash_end, 0),
            "assets": sanitize_finite(assets, 0),
            "liab": sanitize_finite(liab, 0),
            "eq_p": sanitize_finite(eq_p, 0),
            "treasury_sh": treasury_sh,
            "bvps": sanitize_finite(bvps, 2),
            "debt_r": debt_r,
            "curr_r": curr_r,
            "bs_sh": implied_shares_by_q.get(qk),
            "is_fin": fin_flag,
        }
        sq_list.append(rec)
        by_key[qk] = rec

    # 計算每一季當下的 TTM 指標（供零前視偏差歷史估值河流使用）
    for i, rec in enumerate(sq_list):
        if i >= 3:
            win = sq_list[i - 3 : i + 1]
            consec = all(_is_consecutive_q(win[j]["qk"], win[j + 1]["qk"]) for j in range(3))
        else:
            consec = False
            win = []
        if consec:
            def _sum_opt(field: str) -> float | None:
                vals = [w[field] for w in win]
                return sum(vals) if all(v is not None for v in vals) else None
            rec["ttm_rev"] = sanitize_finite(_sum_opt("rev"), 0)
            rec["ttm_op"] = sanitize_finite(_sum_opt("op"), 0)
            rec["ttm_pretax"] = sanitize_finite(_sum_opt("pretax"), 0)
            rec["ttm_ni"] = sanitize_finite(_sum_opt("ni"), 0)
            rec["ttm_ni_p"] = sanitize_finite(_sum_opt("ni_p"), 0)
            rec["ttm_ocf"] = sanitize_finite(_sum_opt("ocf"), 0)
            rec["ttm_icf"] = sanitize_finite(_sum_opt("icf"), 0)
            rec["ttm_eps"] = sanitize_finite(_sum_opt("eps"), 2)
            rec["profit_q_cnt"] = sum(1 for w in win if (w["ni_p"] is not None and w["ni_p"] > 0))
            rec["neg_ocf_streak_2"] = bool(
                len(win) >= 2 and win[-1]["ocf"] is not None and win[-2]["ocf"] is not None
                and win[-1]["ocf"] < 0 and win[-2]["ocf"] < 0
            )
            # 若發生分割，TTM EPS 直接用最新流通股數反推更精準
            if split_detected and effective_shares_now > 0 and rec["ttm_ni_p"] is not None and i == len(sq_list) - 1:
                rec["ttm_eps"] = round((rec["ttm_ni_p"] * 1000.0) / effective_shares_now, 2)
        else:
            rec["ttm_rev"] = None
            rec["ttm_op"] = None
            rec["ttm_pretax"] = None
            rec["ttm_ni"] = None
            rec["ttm_ni_p"] = None
            rec["ttm_ocf"] = None
            rec["ttm_icf"] = None
            rec["ttm_eps"] = None
            rec["profit_q_cnt"] = 0
            rec["neg_ocf_streak_2"] = False

    return {
        "quarters": sq_list,
        "by_key": by_key,
        "split_detected": split_detected,
        "latest_ttm": sq_list[-1] if sq_list else {},
    }


# ---------------------------------------------------------------------------
# 歷史股價與分割/配股/減資事件載入（唯讀 tw-backtest-lab）
# ---------------------------------------------------------------------------

def load_lab_weekly_and_splits(
    lab_dir: Path,
    months_back: int = 50,
    recent_daily_out: dict[str, list[tuple[str, float]]] | None = None,
) -> tuple[list[str], dict[str, dict[str, float]], dict[str, list[tuple[str, float]]], dict[str, tuple[str, float]]]:
    """讀取 tw-backtest-lab 近 50 個月壓縮日 K 與 corp_actions.json。

    回傳：
    - week_dates: 排序之每週最後交易日清單 YYYY-MM-DD
    - weekly_closes: {code: {date: raw_close}}
    - split_factors: {code: [(date, share_multiplier), ...]}
      （share_multiplier > 1 代表拆股/配股；< 1 代表減資換股）
    - latest_close: {code: (date, close)}
    若傳入 recent_daily_out，則同步填入各股最近 60 個交易日 (date, close) 供 CB 130% 強制贖回雷達計算。
    """
    hist_dir = lab_dir / "data" / "history"
    gz_files = sorted(p for p in hist_dir.glob("*.json.gz") if p.name[:4].isdigit())
    if len(gz_files) > months_back:
        gz_files = gz_files[-months_back:]

    day_week_last: dict[tuple[int, int], str] = {}
    all_day_closes: dict[str, list[tuple[str, float]]] = {}
    latest_close: dict[str, tuple[str, float]] = {}

    for p in gz_files:
        try:
            with gzip.open(p, "rt", encoding="utf-8") as f:
                obj = json.load(f)
        except Exception as exc:
            print(f"[lab] WARN 無法讀取 {p.name}: {exc}")
            continue
        cols = obj.get("cols") or []
        try:
            idx_code = cols.index("code")
            idx_c = cols.index("c")
        except ValueError:
            continue
        days = obj.get("days") or {}
        for d_str in sorted(days.keys()):
            dt = date.fromisoformat(d_str)
            wk = dt.isocalendar()[:2]
            if wk not in day_week_last or d_str > day_week_last[wk]:
                day_week_last[wk] = d_str
            for row in days[d_str]:
                code = str(row[idx_code]).strip()
                if not is_common_stock_code(code):
                    continue
                c_val = row[idx_c]
                if c_val is None or c_val <= 0:
                    continue
                cf = float(c_val)
                all_day_closes.setdefault(code, []).append((d_str, cf))
                prev_lc = latest_close.get(code)
                if prev_lc is None or d_str >= prev_lc[0]:
                    latest_close[code] = (d_str, cf)

    week_dates = sorted(set(day_week_last.values()))
    week_date_set = set(week_dates)

    # 讀取 corp_actions.json（配股 / 減資）
    ca_events: dict[str, dict[str, float]] = {}
    ca_path = lab_dir / "data" / "corp_actions.json"
    if ca_path.exists():
        ca = load_json(ca_path, default={}) or {}
        for ev in ca.get("events") or []:
            code = str(ev.get("code") or "").strip()
            if not is_common_stock_code(code):
                continue
            d_str = str(ev.get("date") or "")
            if not d_str:
                continue
            etype = ev.get("type")
            stock_div = float(ev.get("stock_div") or 0.0)
            ex_ratio = float(ev.get("exchange_ratio") or 1.0)
            if etype == "capital_reduction" and ex_ratio > 0 and abs(ex_ratio - 1.0) > 0.01:
                ca_events.setdefault(code, {})[d_str] = ex_ratio
            elif stock_div > 0.02:  # corp_actions.json 中 stock_div 為「每股配股比率」（例 0.1 = 配 10%，3.157 = 1 股配 3.157 股）
                ca_events.setdefault(code, {})[d_str] = 1.0 + stock_div

    # 從日 K 建立每週收盤 + 自動偵測未收錄於 corp_actions 之「變更面額拆股」（單日跳空 > ±15%）
    weekly_closes: dict[str, dict[str, float]] = {}
    split_factors: dict[str, list[tuple[str, float]]] = {}
    for code, pts in all_day_closes.items():
        if recent_daily_out is not None:
            recent_daily_out[code] = pts[-60:]
        w_map: dict[str, float] = {}
        ev_map = dict(ca_events.get(code) or {})
        prev_d, prev_c = "", 0.0
        for d_str, c_val in pts:
            if d_str in week_date_set:
                w_map[d_str] = c_val
            if prev_c > 0 and c_val > 0 and d_str not in ev_map:
                chg = c_val / prev_c - 1.0
                if abs(chg) > 0.15:
                    # 僅當前後交易日跳空非常大（如面額 1拆10、1拆20、反向併股或漏抓減資）才修正
                    # 排除剛上市前 5 日無漲跌幅限制（蜜月期）
                    ratio = prev_c / c_val
                    if ratio >= 1.35 or ratio <= 0.72:
                        # 確認前一日不是首日（檢查已走超過 5 個交易日）
                        if prev_d and d_str > pts[min(4, len(pts) - 1)][0]:
                            ev_map[d_str] = round(ratio, 4)
            prev_d, prev_c = d_str, c_val
        weekly_closes[code] = w_map
        if ev_map:
            split_factors[code] = sorted(ev_map.items())

    return week_dates, weekly_closes, split_factors, latest_close


# ---------------------------------------------------------------------------
# 估值河流計算 + 自動尺規切換 + 4 色溫度計
# ---------------------------------------------------------------------------

def _percentile_rank(values: list[float], cur: float) -> int:
    if not values:
        return 50
    le = sum(1 for v in values if v <= cur)
    return int(round(max(0.0, min(100.0, (le / len(values)) * 100.0))))


def _band_stats(values: list[float]) -> dict[str, float] | None:
    if not values:
        return None
    s = sorted(values)
    n = len(s)

    def _pct(p: float) -> float:
        idx = (n - 1) * p
        lo = int(math.floor(idx))
        hi = int(math.ceil(idx))
        if lo == hi:
            return round(s[lo], 2)
        return round(s[lo] + (s[hi] - s[lo]) * (idx - lo), 2)

    return {"p25": _pct(0.25), "p50": _pct(0.50), "p75": _pct(0.75), "p90": _pct(0.90)}


def _zone_label(pctile: int | None) -> str:
    if pctile is None:
        return "掛牌尚短，暫無歷史位階"
    if pctile < 25:
        return "便宜區"
    if pctile < 75:
        return "合理區"
    if pctile < 90:
        return "偏熱區"
    return "高檔警戒"


def _effective_shares_at(
    target_date: str,
    q_rec: dict[str, Any],
    split_list: list[tuple[str, float]],
    fallback_shares: int,
) -> float:
    base_sh = q_rec.get("bs_sh") or float(fallback_shares or 0)
    if base_sh <= 0:
        return 0.0
    y, q = parse_q_key(q_rec["qk"])
    q_end = quarter_end_date(y, q)
    mult = 1.0
    for ev_d, factor in split_list:
        if q_end < ev_d <= target_date:
            mult *= factor
    return base_sh * mult


def _bvps_at(
    target_date: str,
    q_rec: dict[str, Any],
    split_list: list[tuple[str, float]],
) -> float | None:
    bvps = q_rec.get("bvps")
    if bvps is None or bvps <= 0:
        return None
    y, q = parse_q_key(q_rec["qk"])
    q_end = quarter_end_date(y, q)
    mult = 1.0
    for ev_d, factor in split_list:
        if q_end < ev_d <= target_date:
            mult *= factor
    return bvps / mult if mult > 0 else bvps


def resolve_valuation_shares(
    eff_shares_now: int,
    latest_q: dict[str, Any],
    split_list: list[tuple[str, float]],
) -> tuple[int, bool]:
    """面額變更過渡期防失真：若 t187ap03 股數已放大 >=1.5x（或 <=0.67x）但最新季末後尚未出現跳空換股，
    暫時沿用最新財報推算股數 bs_sh，根治 6870 騰雲／7734 印能科技 4 倍假市值 Bug！
    """
    bs_sh = latest_q.get("bs_sh") if latest_q else None
    qk = latest_q.get("qk") if latest_q else ""
    if eff_shares_now > 0 and bs_sh and bs_sh > 0 and qk:
        ratio = eff_shares_now / float(bs_sh)
        if ratio >= 1.5 or ratio <= 0.67:
            q_end = quarter_end_date(*parse_q_key(qk))
            has_post_q_jump = any(
                ev_d > q_end and (fac >= 1.35 or fac <= 0.72)
                for ev_d, fac in (split_list or [])
            )
            if not has_post_q_jump:
                return int(round(bs_sh)), True
    return eff_shares_now, False


def compute_ref_price_band(
    river: dict[str, Any],
    cur_close: float | None,
    latest_q: dict[str, Any],
    ind_code: str,
    par_val: float = 10.0,
    par_transition_locked: bool = False,
) -> dict[str, Any] | None:
    """依自身 4 年有效歷史河流倍數換算「白話參考股價區間」，嚴守 4 道防失真紅線。"""
    mode = river.get("mode") or "PE"
    hw = int(river.get("hist_weeks") or 0)
    bands = (river.get("bands") or {}).get(mode)
    cur_mult = river.get("cur")
    if hw < 26 or not bands or not cur_close or cur_close <= 0 or not cur_mult or cur_mult <= 0:
        return None

    # 與 cur_mult 採完全一致之點時口徑分母
    denom = float(cur_close) / float(cur_mult)
    if denom <= 0 or not math.isfinite(denom):
        return None

    # 紅線 1：PE 模式下若面額還原 TTM EPS < 0.5 元，封鎖 PE 參考價避免分母極微暴走
    if mode == "PE":
        ttm_eps = latest_q.get("ttm_eps")
        if ttm_eps is None or ttm_eps <= 0:
            return None
        eps_eq10 = ttm_eps * (10.0 / par_val) if (par_val and par_val > 0) else ttm_eps
        if eps_eq10 < 0.5:
            return None

    def _round_px(v: float) -> float:
        return round(v, 1) if abs(v) < 100 else round(v, 0)

    p25 = _round_px(float(bands["p25"]) * denom)
    p50 = _round_px(float(bands["p50"]) * denom)
    p75 = _round_px(float(bands["p75"]) * denom)
    p90 = _round_px(float(bands["p90"]) * denom)
    to_p50 = round((p50 / cur_close - 1.0) * 100.0, 1)
    to_p90 = round((p90 / cur_close - 1.0) * 100.0, 1)

    # 紅線 2 & 3：研發型生技淨值失真提醒／歷史估值中樞劇烈切換警示（如 8932）
    warn = ""
    ttm_rev_k = river.get("ttm_rev_k")
    if ind_code == "22" and mode == "PB" and (ttm_rev_k is None or ttm_rev_k < 300_000):
        warn = "研發型生技淨值不反映新藥價值"
    elif (
        par_transition_locked
        or to_p50 > 120.0
        or (float(bands["p25"]) > 0 and float(bands["p90"]) / float(bands["p25"]) > 4.0)
    ):
        warn = "歷史估值中樞曾劇烈切換，僅供相對位階輔助"

    return {
        "m": mode,
        "p25": p25,
        "p50": p50,
        "p75": p75,
        "p90": p90,
        "u50": to_p50,
        "u90": to_p90,
        "w": warn,
    }


def build_valuation_river(
    code: str,
    ind_code: str,
    week_dates: list[str],
    w_closes: dict[str, float],
    split_list: list[tuple[str, float]],
    sq_by_key: dict[str, dict[str, Any]],
    latest_q: dict[str, Any],
    rev_by_ym: dict[str, list[Any]],
    cur_close: float | None,
    effective_shares_now: int,
    official_pe: float | None = None,
    official_pb: float | None = None,
    par_transition_locked: bool | None = None,
) -> dict[str, Any]:
    """計算點時市值法 4 年每週 PE / PB / PSR 河流與自動尺規切換（含面額過渡期防護）。"""
    if par_transition_locked is None:
        val_shares_now, ptl = resolve_valuation_shares(effective_shares_now, latest_q, split_list)
    else:
        val_shares_now, ptl = effective_shares_now, par_transition_locked

    sorted_qks = sorted(sq_by_key.keys())
    sorted_yms = sorted(rev_by_ym.keys())

    # 預先計算各月份之 TTM 12 個月累計營收（仟元）
    ttm_rev_by_ym: dict[str, float] = {}
    for i, ym in enumerate(sorted_yms):
        if i >= 11:
            win_yms = sorted_yms[i - 11 : i + 1]
            # 確認 12 個月連續
            y0, m0 = int(win_yms[0][:4]), int(win_yms[0][5:7])
            y1, m1 = int(win_yms[-1][:4]), int(win_yms[-1][5:7])
            if (y1 - y0) * 12 + (m1 - m0) == 11:
                vals = [rev_by_ym[k][0] for k in win_yms]
                if all(v is not None for v in vals):
                    s = sum(vals)
                    if s > 0:
                        ttm_rev_by_ym[ym] = float(s)

    def _find_q(disclosed_qk_str: str) -> dict[str, Any] | None:
        cand = None
        for qk in sorted_qks:
            if qk <= disclosed_qk_str:
                cand = sq_by_key[qk]
            else:
                break
        return cand

    def _find_ttm_rev(disclosed_ym: str) -> float | None:
        cand = None
        for ym in sorted_yms:
            if ym <= disclosed_ym and ym in ttm_rev_by_ym:
                cand = ttm_rev_by_ym[ym]
            elif ym > disclosed_ym:
                break
        return cand

    points: list[list[Any]] = []
    pe_hist: list[float] = []
    pb_hist: list[float] = []
    psr_hist: list[float] = []

    for idx, d_str in enumerate(week_dates):
        px = w_closes.get(d_str)
        if px is None or px <= 0:
            continue
        dy, dq = latest_disclosed_quarter(d_str)
        q_rec = _find_q(fmt_q_key(dy, dq))
        if not q_rec:
            continue
        eff_sh = _effective_shares_at(d_str, q_rec, split_list, val_shares_now)
        mcap_k = (px * eff_sh / 1000.0) if eff_sh > 0 else 0.0

        pe_v: float | None = None
        ttm_nip = q_rec.get("ttm_ni_p")
        if mcap_k > 0 and ttm_nip is not None and ttm_nip > 0:
            r = mcap_k / ttm_nip
            if 0 < r <= 120:
                pe_v = round(r, 2)
                pe_hist.append(pe_v)

        pb_v: float | None = None
        bvps_adj = _bvps_at(d_str, q_rec, split_list)
        if bvps_adj is not None and bvps_adj > 0:
            r = px / bvps_adj
            if 0 < r <= 50:
                pb_v = round(r, 2)
                pb_hist.append(pb_v)

        psr_v: float | None = None
        rev_ym_d = latest_disclosed_rev_ym(d_str)
        ttm_r = _find_ttm_rev(rev_ym_d)
        if mcap_k > 0 and ttm_r is not None and ttm_r > 0:
            r = mcap_k / ttm_r
            if 0 < r <= 50:
                psr_v = round(r, 2)
                psr_hist.append(psr_v)

        points.append([idx, round(px, 2), pe_v, pb_v, psr_v])

    # 計算當前最新估值（使用已鎖定防過渡期失真之 val_shares_now）
    cur_mcap_k = (cur_close * val_shares_now / 1000.0) if (cur_close and val_shares_now > 0) else 0.0
    cur_mcap_yi = round(cur_mcap_k / 100_000.0, 2) if cur_mcap_k > 0 else None

    cur_pe: float | None = None
    cur_nip = latest_q.get("ttm_ni_p")
    if cur_mcap_k > 0 and cur_nip is not None and cur_nip > 0:
        r = cur_mcap_k / cur_nip
        if 0 < r <= 500:
            cur_pe = round(r, 2)
    elif official_pe is not None and official_pe > 0:
        cur_pe = round(official_pe, 2)

    cur_pb: float | None = None
    cur_bvps = latest_q.get("bvps")
    if cur_close and cur_bvps is not None and cur_bvps > 0:
        cur_pb = round(cur_close / cur_bvps, 2)
    elif official_pb is not None and official_pb > 0:
        cur_pb = round(official_pb, 2)

    latest_ttm_rev_k = _find_ttm_rev(sorted_yms[-1]) if sorted_yms else None
    cur_psr: float | None = None
    if cur_mcap_k > 0 and latest_ttm_rev_k is not None and latest_ttm_rev_k > 0:
        cur_psr = round(cur_mcap_k / latest_ttm_rev_k, 2)

    # 自動尺規切換（1. 金融/營建->PB  2. 穩定獲利3x~65x->PE  3. 虧轉盈/高成長>=3億->PSR  4. 微營收虧損->PB）
    profit_q_cnt = int(latest_q.get("profit_q_cnt") or 0)
    switch_reason = ""
    if ind_code in PB_FORCED_INDUSTRY_CODES:
        mode = "PB"
        switch_reason = "金融／營建業適用資產淨值比，系統已自動切換為 PB 尺規。"
    elif profit_q_cnt >= 3 and cur_nip is not None and cur_nip > 0 and cur_pe is not None and 3.0 <= cur_pe <= 65.0:
        mode = "PE"
        switch_reason = "近 4 季穩定獲利且 PE 落在常態區間，採用本益比（PE）河流尺規。"
    elif latest_ttm_rev_k is not None and latest_ttm_rev_k >= 300_000:
        mode = "PSR"
        if cur_nip is None or cur_nip <= 0:
            switch_reason = "目前尚處虧損階段（PE 無意義），已自動改用股價營收比（PSR）尺規。"
        elif cur_pe is not None and cur_pe > 65.0:
            switch_reason = f"剛轉盈或高成長（PE 達 {cur_pe:.1f}x 易失真），已自動改用股價營收比（PSR）尺規。"
        else:
            switch_reason = "近 4 季獲利尚不穩定，已自動改用股價營收比（PSR）尺規。"
    else:
        mode = "PB"
        switch_reason = "虧損且年營收未滿 3 億元（如研發型生技），已自動改用 PB 淨值比尺規並請留意現金跑道。"

    if ptl:
        switch_reason += "（面額變更過渡期已鎖定舊股本防失真）"

    hist_map = {"PE": pe_hist, "PB": pb_hist, "PSR": psr_hist}
    cur_map = {"PE": cur_pe, "PB": cur_pb, "PSR": cur_psr}
    chosen_hist = hist_map[mode]
    chosen_cur = cur_map[mode]

    # 有效週點 < 26 週時誠實標示暫無歷史位階
    if len(chosen_hist) >= 26 and chosen_cur is not None:
        pctile = _percentile_rank(chosen_hist, chosen_cur)
        bands = _band_stats(chosen_hist)
    else:
        pctile = None
        bands = _band_stats(chosen_hist) if chosen_hist else None

    return {
        "mode": mode,
        "cur": chosen_cur,
        "cur_pe": cur_pe,
        "cur_pb": cur_pb,
        "cur_psr": cur_psr,
        "off_pe": sanitize_finite(official_pe, 2),
        "off_pb": sanitize_finite(official_pb, 2),
        "mcap_yi": cur_mcap_yi,
        "ttm_rev_k": sanitize_finite(latest_ttm_rev_k, 0),
        "pctile": pctile,
        "zone": _zone_label(pctile),
        "switch_reason": switch_reason,
        "hist_weeks": len(chosen_hist),
        "ptl": 1 if ptl else 0,
        "bands": {
            "PE": _band_stats(pe_hist) if len(pe_hist) >= 26 else None,
            "PB": _band_stats(pb_hist) if len(pb_hist) >= 26 else None,
            "PSR": _band_stats(psr_hist) if len(psr_hist) >= 26 else None,
        },
        "points": points,
    }


def _prev_ym_str(ym: str) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    m -= 1
    if m <= 0:
        y -= 1
        m = 12
    return f"{y:04d}-{m:02d}"


def _clamp_yoy(v: float) -> float:
    return max(-100.0, min(300.0, float(v)))


def compute_revenue_metrics(rev_by_ym: dict[str, list[Any]]) -> dict[str, Any]:
    """計算最新月 YoY/MoM、近 3/12 月夾限均 YoY（防單月基期綁架）、加速度與創幾月新高。"""
    yms = sorted(rev_by_ym.keys())
    if not yms:
        return {
            "ym": "", "rev_k": None, "mom": None, "yoy": None, "cum_yoy": None,
            "yoy_3m": None, "yoy_12m": None, "accel": None, "hi_months": 0,
            "latest_note": "", "has_note": 0, "notes_12m": [], "series_48m": [],
        }
    latest_ym = yms[-1]
    lat = rev_by_ym[latest_ym]
    lat_rev = lat[0]
    lat_mom = lat[1]
    lat_yoy = lat[2]
    lat_cum_yoy = lat[4]
    lat_note = str(lat[5] or "").strip()

    yoy_3m_vals = [_clamp_yoy(rev_by_ym[k][2]) for k in yms[-3:] if rev_by_ym[k][2] is not None]
    yoy_12m_vals = [_clamp_yoy(rev_by_ym[k][2]) for k in yms[-12:] if rev_by_ym[k][2] is not None]
    yoy_3m = round(sum(yoy_3m_vals) / len(yoy_3m_vals), 2) if yoy_3m_vals else None
    yoy_12m = round(sum(yoy_12m_vals) / len(yoy_12m_vals), 2) if yoy_12m_vals else None
    accel = round(yoy_3m - yoy_12m, 2) if (yoy_3m is not None and yoy_12m is not None) else None

    # 創幾個月新高（不含當月，從前 1 個月往回比）
    hi_months = 0
    if lat_rev is not None and lat_rev > 0:
        for prev_ym in reversed(yms[:-1]):
            pv = rev_by_ym[prev_ym][0]
            if pv is not None and lat_rev > pv:
                hi_months += 1
            else:
                break

    # 近 12 個月非空白官方備註（最新在前）
    notes_12m: list[list[str]] = []
    for ym in reversed(yms[-12:]):
        n_txt = str(rev_by_ym[ym][5] or "").strip()
        if n_txt:
            notes_12m.append([ym[2:].replace("-", ""), n_txt[:160]])

    # 壓縮 48 月序列：[ym_int(YYMM), rev_k, yoy, mom]
    series_48m: list[list[Any]] = []
    for ym in yms[-48:]:
        r = rev_by_ym[ym]
        ym_int = int(ym[2:4] + ym[5:7])
        series_48m.append([ym_int, r[0], r[2], r[1]])

    return {
        "ym": latest_ym,
        "rev_k": lat_rev,
        "mom": lat_mom,
        "yoy": lat_yoy,
        "cum_yoy": lat_cum_yoy,
        "yoy_3m": yoy_3m,
        "yoy_12m": yoy_12m,
        "accel": accel,
        "hi_months": hi_months,
        "latest_note": lat_note,
        "has_note": 1 if lat_note else 0,
        "notes_12m": notes_12m,
        "series_48m": series_48m,
    }


def compute_seasonality(rev_by_ym: dict[str, list[Any]], ind_code: str) -> dict[str, Any]:
    """以既有 48 月營收計算 3–4 年同月份歷史 MoM 中位數淡旺季體檢（Zero-Crawl）。"""
    if not rev_by_ym:
        return {"s": 0, "tag": "資料不足", "med": None, "d": None, "n": 0, "cny": 0}
    yms = sorted(rev_by_ym.keys())
    latest_ym = yms[-1]
    target_mo = int(latest_ym[5:7])
    cny = 1 if target_mo in (1, 2) else 0
    if ind_code == "14":
        return {"s": 0, "tag": "營建交屋不適用", "med": None, "d": None, "n": 0, "cny": cny}
    lat_rev = rev_by_ym[latest_ym][0]
    lat_mom = rev_by_ym[latest_ym][1]
    if lat_rev is None or lat_rev < 30_000 or lat_mom is None:
        return {"s": 0, "tag": "低基期不適用", "med": None, "d": None, "n": 0, "cny": cny}

    hist_moms: list[float] = []
    for ym in yms[:-1]:
        if int(ym[5:7]) != target_mo:
            continue
        r = rev_by_ym[ym]
        rk, mv = r[0], r[1]
        if rk is None or rk < 30_000 or mv is None or abs(mv) > 150.0:
            continue
        hist_moms.append(float(mv))
    if len(hist_moms) < 3:
        return {"s": 0, "tag": "樣本不足", "med": None, "d": None, "n": len(hist_moms), "cny": cny}

    hist_med = round(statistics.median(hist_moms), 1)
    delta = round(float(lat_mom) - hist_med, 1)
    if hist_med < 0 and lat_mom > 0 and delta >= 10.0:
        s_code, tag = 1, "🔥 淡季不淡"
    elif lat_mom > 0 and delta >= 15.0:
        s_code, tag = 1, "⚡ 超季節強攻"
    elif hist_med > 0 and lat_mom < 0 and delta <= -10.0:
        s_code, tag = 2, "⚠️ 旺季不旺"
    elif lat_mom < 0 and delta <= -15.0:
        s_code, tag = 2, "📉 弱於季節"
    else:
        s_code, tag = 0, "⚖️ 符合季節常態"
    return {
        "s": s_code,
        "tag": tag,
        "med": hist_med,
        "d": delta,
        "n": len(hist_moms),
        "cny": cny,
    }


# ---------------------------------------------------------------------------
# 注意股自結 EPS 跨期校驗與驚喜度分類（v2.0）
# ---------------------------------------------------------------------------

def cross_check_self_eps_span(
    item: dict[str, Any],
    rev_by_ym: dict[str, list[Any]],
) -> dict[str, Any]:
    """官方月營收交叉校驗：防單月誤標雙月累計（rev_m / 官方單月 ∈ [1.7, 2.3] 且逼近雙月合計 ±15%）。"""
    out = dict(item)
    span_m = int(out.get("span_months") or 1)
    out["span_months"] = span_m
    out["span_label"] = out.get("span_label") or {1: "單月", 2: "雙月累計", 3: "單季自結"}.get(span_m, "單月")
    rev_m = out.get("rev_m")
    pnorm = str(out.get("period_norm") or "").strip()
    ad_ym = ""
    if "-" in pnorm:
        parts = pnorm.split("-", 1)
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            yr_n = int(parts[0])
            mo_n = int(parts[1])
            if 1 <= mo_n <= 12:
                ad_y = yr_n + 1911 if yr_n < 1911 else yr_n
                ad_ym = f"{ad_y:04d}-{mo_n:02d}"
    if span_m == 1 and rev_m is not None and rev_m > 0 and ad_ym and ad_ym in rev_by_ym:
        off_k = rev_by_ym[ad_ym][0]
        prev_ym = _prev_ym_str(ad_ym)
        prev_k = rev_by_ym[prev_ym][0] if prev_ym in rev_by_ym else None
        if off_k and off_k > 0:
            off_m = off_k / 1000.0
            ratio1 = rev_m / off_m
            if 1.7 <= ratio1 <= 2.3 and prev_k and prev_k > 0:
                sum2_m = (off_k + prev_k) / 1000.0
                if 0.85 <= (rev_m / sum2_m) <= 1.15:
                    out["span_months"] = 2
                    out["span_label"] = "雙月累計(營收校驗)"
                    print(
                        f"  [cross-check] {out.get('code')} {pnorm}({ad_ym}) rev={rev_m}M ≈ "
                        f"官方雙月({sum2_m:.1f}M) → 自動升級 span_months=2"
                    )
    return out


def classify_self_eps_surprise(
    self_eps: float | None,
    last_q_eps: float | None,
    span_months: int = 1,
) -> tuple[str, float | None]:
    """依 span_months（1=×3, 2=×1.5, 3=×1）精準比對上季還原 EPS 產出驚喜標籤。"""
    if self_eps is None:
        return ("", None)
    sm = int(span_months or 1)
    mult = 3.0 if sm == 1 else (1.5 if sm == 2 else 1.0)
    lbl = "單月" if sm == 1 else ("雙月" if sm == 2 else "單季")
    est_q = round(self_eps * mult, 2)
    if self_eps <= 0:
        if last_q_eps is not None and last_q_eps > 0:
            return ("🚨 由盈轉虧小心見光死", est_q)
        return (f"⚠️ {lbl}自結虧損", est_q)
    if sm == 1 and last_q_eps is not None and last_q_eps > 0 and self_eps >= last_q_eps * 0.7:
        return ("🚀 單月爆表（1月抵上季！）", est_q)
    if sm == 2 and last_q_eps is not None and last_q_eps > 0 and self_eps >= last_q_eps * 1.15:
        return ("🚀 雙月爆表（2月超上季！）", est_q)
    if last_q_eps is not None and last_q_eps > 0 and est_q >= last_q_eps * 1.25:
        return ("🔥 優於上季節奏", est_q)
    if last_q_eps is not None and last_q_eps <= 0 and self_eps > 0:
        return (f"🌱 {lbl}自結轉盈", est_q)
    if last_q_eps is not None and last_q_eps > 0 and est_q < last_q_eps * 0.55:
        return ("📉 低於上季節奏", est_q)
    return ("⚖️ 符合上季水準", est_q)


def surprise_to_api_code(tag: str) -> int:
    """API v2.0 fl bits 4..5：0=無, 1=爆表/優於/轉盈, 2=符合, 3=低於/虧損/見光死。"""
    if not tag:
        return 0
    if any(k in tag for k in ("爆表", "優於", "轉盈")):
        return 1
    if any(k in tag for k in ("低於", "虧損", "見光死")):
        return 3
    return 2


# ---------------------------------------------------------------------------
# 注意股自結 EPS 跨季誠信兌現率（v2.1：輕量歷史快照＋正式季報回填比對）
# ---------------------------------------------------------------------------

def self_eps_period_to_qk(period_norm: str, period: str = "") -> str:
    """將自結期間（如 '115-11'、'2026-11'、'115-Q3'、'115年第3季'）對應至西元財報季度 'YYYY-QN'。"""
    cn_q = {"一": 1, "二": 2, "三": 3, "四": 4}
    for raw in (period_norm, period):
        s = str(raw or "").strip()
        if not s:
            continue
        # 跨年雙月累計（如 115-12~116-01 / 115年12月~116年1月）橫跨兩年度與兩季，不可硬塞單季對帳
        if "~" in s or "～" in s:
            years_found = {int(x) for x in re.findall(r"(?<!\d)(\d{2,4})(?=[-年/])", s)}
            if len(years_found) >= 2:
                return ""
        m_q = re.search(r"(\d{2,4})[-年/\s]*(?:Q([1-4])|第([1-4一二三四])季)", s, re.I)
        if m_q:
            yr = int(m_q.group(1))
            if yr < 1911:
                yr += 1911
            q_tok = m_q.group(2) or m_q.group(3)
            q_num = int(q_tok) if q_tok.isdigit() else cn_q[q_tok]
            return f"{yr:04d}-Q{q_num}"
        m_ym = re.search(r"(\d{2,4})[-年/\s]+(\d{1,2})", s)
        if m_ym:
            yr = int(m_ym.group(1))
            mo = int(m_ym.group(2))
            if 1 <= mo <= 12:
                if yr < 1911:
                    yr += 1911
                q = (mo - 1) // 3 + 1
                return f"{yr:04d}-Q{q}"
    return ""


def update_self_eps_history(
    existing_stocks: dict[str, list[dict[str, Any]]],
    seps_checked_all: list[dict[str, Any]],
    max_per_stock: int = 4,
) -> dict[str, list[dict[str, Any]]]:
    """維護輕量歷史自結快照（單檔僅保留最近 4 筆已解析之自結期間、推算單季 EPS 與對應季度）。"""
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for code, recs in (existing_stocks or {}).items():
        if not is_common_stock_code(code) or not isinstance(recs, list):
            continue
        slot = out.setdefault(code, {})
        for r in recs:
            if not isinstance(r, dict):
                continue
            p_key = str(r.get("p") or "").strip()
            qk = str(r.get("qk") or "").strip()
            if p_key and qk and r.get("est_q") is not None:
                slot[p_key] = {
                    "p": p_key,
                    "qk": qk,
                    "sm": int(r.get("sm") or 1),
                    "eps": sanitize_finite(r.get("eps"), 2),
                    "est_q": sanitize_finite(r.get("est_q"), 2),
                    "d": str(r.get("d") or ""),
                }

    for item in seps_checked_all or []:
        code = str(item.get("code") or "").strip()
        if not is_common_stock_code(code):
            continue
        eps_v = item.get("eps")
        if eps_v is None:
            continue
        p_norm = str(item.get("period_norm") or item.get("period") or "").strip()
        qk = self_eps_period_to_qk(p_norm, str(item.get("period") or ""))
        if not p_norm or not qk:
            continue
        sm = int(item.get("span_months") or 1)
        mult = 3.0 if sm == 1 else (1.5 if sm == 2 else 1.0)
        est_q = sanitize_finite(float(eps_v) * mult, 2)
        if est_q is None:
            continue
        d_str = str(item.get("date") or "")
        slot = out.setdefault(code, {})
        prev = slot.get(p_norm)
        if prev is None or d_str >= prev.get("d", "") or item.get("is_update"):
            slot[p_norm] = {
                "p": p_norm,
                "qk": qk,
                "sm": sm,
                "eps": sanitize_finite(eps_v, 2),
                "est_q": est_q,
                "d": d_str,
            }

    trimmed: dict[str, list[dict[str, Any]]] = {}
    for code, by_p in sorted(out.items()):
        ordered = sorted(by_p.values(), key=lambda x: (x["qk"], x["p"], x["d"]), reverse=True)[:max_per_stock]
        if ordered:
            trimmed[code] = ordered
    return trimmed


def evaluate_self_eps_integrity(
    history_records: list[dict[str, Any]] | None,
    sq_by_key: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    """以正式季報（ajax_t163sb04）回填比對歷史自結推算單季 EPS，計算跨季誠信兌現率。

    規則：
    - 誤差在 ±15% 內（或正式高於自結）→ ✅ 自結誠信高
    - 正式季報低於自結推算逾 25% → ⚠️ 歷史自結曾灌水／業外撐場
    - 若尚無可比對之歷史已開獎季度（或僅落在 15%～25% 灰色地帶）→ 回傳 None 保持靜默。
    """
    if not history_records or not sq_by_key:
        return None
    matched: list[dict[str, Any]] = []
    seen_qks: set[str] = set()
    for rec in history_records:
        qk = str(rec.get("qk") or "")
        if not qk or qk in seen_qks:
            continue
        q_row = sq_by_key.get(qk)
        if not q_row:
            continue
        act = q_row.get("eps")
        est = rec.get("est_q")
        if act is None or est is None:
            continue
        act_f, est_f = float(act), float(est)
        seen_qks.add(qk)
        status = 0
        if est_f > 0:
            shortfall = (est_f - act_f) / est_f
            if act_f >= est_f or shortfall <= 0.15:
                status = 1
            elif shortfall > 0.25:
                status = -1
        elif est_f < 0:
            if act_f >= est_f:
                status = 1
            elif act_f < est_f * 1.25:
                status = -1
        else:
            if act_f >= -0.05:
                status = 1
            elif act_f < -0.10:
                status = -1
        matched.append({
            "qk": qk,
            "est": round(est_f, 2),
            "act": round(act_f, 2),
            "s": status,
        })

    if not matched:
        return None
    bad = next((m for m in matched if m["s"] == -1), None)
    if bad:
        return {
            "s": -1,
            "tag": "⚠️ 歷史自結曾灌水／業外撐場",
            "qk": short_q_key(bad["qk"]),
            "est": bad["est"],
            "act": bad["act"],
            "n": len(matched),
        }
    good = next((m for m in matched if m["s"] == 1), None)
    if good:
        return {
            "s": 1,
            "tag": "✅ 自結誠信高",
            "qk": short_q_key(good["qk"]),
            "est": good["est"],
            "act": good["act"],
            "n": len(matched),
        }
    return None


# ---------------------------------------------------------------------------
# 深度資產負債四類產業防呆矩陣（v2.1）、5Y 股利、CB 三重雷達、跨站 Pulse
# ---------------------------------------------------------------------------

CLASS_A_IND_CODES: frozenset[str] = frozenset({"14", "30", "36", "05"})
CLASS_D_IND_CODES: frozenset[str] = frozenset({"15", "16", "18", "19", "20", "23", "29", "32", "34", "35"})
CLASS_A_BIZ_KEYWORDS: tuple[str, ...] = (
    "自動化設備", "半導體設備", "製程設備", "檢測設備", "客製化設備", "精密設備",
    "量測系統", "自動化系統", "廠務工程", "無塵室", "機電工程", "統包工程",
    "工程承攬", "工程規劃", "系統整合", "系統開發", "資訊軟體", "雲端", "SaaS",
    "重電", "變壓器",
)


def classify_deep_bs_industry(ind_code: str, biz: str = "", name: str = "") -> str:
    """四類產業存貨／合約負債分流矩陣（優先官方產業別，輔以 main_business 關鍵字）。

    - C 類：金融／金控／銀行／壽險／證券（不適用存貨／合約負債模型）
    - A 類：接單預收型（設備／自動化／系統整合／軟體／重電工程／營建）
    - D 類：通路／消費／一般服務（改以年報週轉天數與真 FCF 為主）
    - B 類：製造／IC 設計／電子零組件（存貨 YoY − 近季營收 YoY 剪刀差模型）
    """
    ic = str(ind_code or "20").strip()
    nm = str(name or "").strip()
    bz = str(biz or "").strip()
    if ic in FINANCIAL_INDUSTRY_CODES or nm.endswith(("金控", "商業銀行", "銀行", "人壽", "產險", "證券")):
        return "C"
    if ic in CLASS_A_IND_CODES:
        return "A"
    if bz and ic not in {"24", "28", "29", "18", "16"} and any(kw in bz for kw in CLASS_A_BIZ_KEYWORDS):
        return "A"
    if ic in CLASS_D_IND_CODES:
        return "D"
    return "B"


def evaluate_deep_bs(
    code: str,
    ind_code: str,
    latest_qk: str,
    prev_qk: str,
    deep_cache_stocks: dict[str, dict[str, Any]],
    latest_q_rev_k: float | None,
    yoy_3m: float | None,
    lat_yoy: float | None,
    *,
    biz: str = "",
    name: str = "",
    sq_by_key: dict[str, dict[str, Any]] | None = None,
    latest_annual: list[Any] | None = None,
) -> dict[str, Any] | None:
    """v2.1 四類產業防呆矩陣：依產業分流評估存貨／合約負債與真自由現金流 FCF = OCF - |CapEx|。"""
    cls_type = classify_deep_bs_industry(ind_code, biz=biz, name=name)
    if cls_type == "C":
        return {
            "c": 0,
            "cls": "C",
            "qk": latest_qk,
            "l": "🏦 金融業不適用存貨／合約負債模型",
            "inv": None,
            "ar": None,
            "cl": None,
            "iq": None,
            "iy": None,
            "cq": None,
            "cy": None,
            "cp": None,
            "cfk": "",
            "ocf": None,
            "cap": None,
            "fcf": None,
            "d": "金融／金控／銀行／壽險／證券業因放款與保單結構特殊，不適用製造業存貨與合約負債模型，不亮任何假燈。",
        }

    rec = deep_cache_stocks.get(code)
    if not rec:
        return None
    bs_map = rec.get("bs") or {}
    cf_map = rec.get("cf") or {}
    if not bs_map:
        return None
    qk = latest_qk if latest_qk in bs_map else max(bs_map.keys())
    cur = bs_map.get(qk)
    if not cur:
        return None
    y_num, q_num = parse_q_key(qk)
    pqk = prev_qk if (qk == latest_qk and prev_qk in bs_map) else fmt_q_key(y_num - 1 if q_num == 1 else y_num, 4 if q_num == 1 else q_num - 1)
    yqk = fmt_q_key(y_num - 1, q_num)
    prv = bs_map.get(pqk)
    ypr = bs_map.get(yqk)

    def _yi(v: float | None) -> float | None:
        return round(float(v) / 100_000.0, 2) if v is not None else None

    def _pct_chg(a: float | None, b: float | None) -> float | None:
        if a is None or b is None or b <= 0:
            return None
        return round((float(a) / float(b) - 1.0) * 100.0, 1)

    inv_cur = cur.get("inv")
    ar_cur = (cur.get("ar") or 0.0) + (cur.get("ar_rel") or 0.0) if (cur.get("ar") is not None or cur.get("ar_rel")) else None
    cl_cur = cur.get("cl_tot")
    if cl_cur is None:
        cl_cur = (cur.get("cl_c") or 0.0) + (cur.get("cl_nc") or 0.0)
    has_cl = bool(cur.get("has_cl_line") or (cl_cur and cl_cur > 0))

    inv_qoq = _pct_chg(inv_cur, prv.get("inv") if prv else None)
    inv_yoy = _pct_chg(inv_cur, ypr.get("inv") if ypr else None)
    cl_qoq = _pct_chg(cl_cur, prv.get("cl_tot") if prv else None) if has_cl else None
    cl_yoy = _pct_chg(cl_cur, ypr.get("cl_tot") if ypr else None) if has_cl else None
    cl_pct = round(float(cl_cur) / float(latest_q_rev_k) * 100.0, 1) if (has_cl and cl_cur and latest_q_rev_k and latest_q_rev_k > 0) else None

    # 現金流量表明細（YTD 累計）
    cf_qk = qk if qk in cf_map else (max(cf_map.keys()) if cf_map else "")
    cf_cur = cf_map.get(cf_qk) if cf_qk else None
    ocf_ytd = cf_cur.get("ocf_ytd") if cf_cur else None
    capex_ytd = abs(float(cf_cur["capex_ytd"])) if (cf_cur and cf_cur.get("capex_ytd") is not None) else None
    fcf_ytd = round(float(ocf_ytd) - capex_ytd, 0) if (ocf_ytd is not None and capex_ytd is not None) else None

    ar_days = latest_annual[3] if (latest_annual and len(latest_annual) > 3) else None
    inv_days = latest_annual[4] if (latest_annual and len(latest_annual) > 4) else None

    gap_cur: float | None = None
    gap_prev: float | None = None
    rev_yoy_used: float | None = None
    mild_warn = 0

    if cls_type == "A":
        # A 類（接單預收型：設備／自動化／系統整合／軟體／重電工程／營建）
        is_bull = bool(
            (cl_pct is not None and cl_pct >= 10.0 and ((cl_qoq is not None and cl_qoq >= 20.0) or (cl_yoy is not None and cl_yoy >= 25.0)))
            or (cl_pct is not None and cl_pct >= 5.0 and ((cl_qoq is not None and cl_qoq >= 50.0) or (cl_yoy is not None and cl_yoy >= 50.0)))
            or (cl_pct is not None and cl_pct >= 5.0 and cl_qoq is not None and cl_qoq >= 15.0 and cl_yoy is not None and cl_yoy >= 20.0)
        )
        inv_high = (inv_qoq is not None and inv_qoq >= 20.0) or (inv_yoy is not None and inv_yoy >= 35.0)
        cl_drop_warn = bool(cl_pct is not None and cl_pct >= 10.0 and cl_qoq is not None and cl_qoq <= -15.0)
        if ind_code == "14":
            # 營建股存貨（待售房地／在建工程）豁免製造業庫存塞車紅燈
            if is_bull:
                d_code = 1
                d_label = "📦 預售合約負債強"
                parts = [f"合約負債佔季營收 {cl_pct:.1f}%"]
                if cl_qoq is not None:
                    parts.append(f"季增 {cl_qoq:+.1f}%")
                if cl_yoy is not None:
                    parts.append(f"年增 {cl_yoy:+.1f}%")
                d_desc = "、".join(parts) + "（營建待售房地／在建工程豁免製造業庫存塞車紅燈）。"
            else:
                d_code = 2
                d_label = "🏗️ 營建存貨豁免塞貨燈"
                d_desc = "營建股存貨屬待售房地／在建工程，豁免製造業庫存塞車紅燈，請搭配預售合約負債與交屋認列時程判讀。"
        elif is_bull:
            d_code = 1
            d_label = "📦 真接單備貨"
            parts = [f"合約負債（流+非流）佔季營收 {cl_pct:.1f}%"]
            if cl_qoq is not None:
                parts.append(f"季增 {cl_qoq:+.1f}%")
            if cl_yoy is not None:
                parts.append(f"年增 {cl_yoy:+.1f}%")
            d_desc = "、".join(parts) + "，屬接單預收型在手訂單驅動備貨。"
        elif inv_high and cl_drop_warn:
            d_code = 3
            d_label = "⚠️ 預收退潮且存貨升"
            d_desc = f"接單型企業存貨攀升但合約負債季減 {cl_qoq:+.1f}%，留意新接單動能轉弱。"
        else:
            d_code = 2
            d_label = "⚖️ 接單與存貨平穩"
            d_desc = "接單預收型企業之合約負債與存貨未見異常爆量或退潮訊號。"
    elif cls_type == "D":
        # D 類（通路／消費／一般服務）：改以年報週轉天數與真 FCF 為主，不硬套合約負債接單燈
        d_code = 2
        d_label = "🏪 通路／服務體質（週轉＋FCF）"
        bits = []
        if inv_days is not None:
            bits.append(f"年報銷貨 {inv_days:.0f} 天")
        if ar_days is not None:
            bits.append(f"收現 {ar_days:.0f} 天")
        fcf_yi_v = _yi(fcf_ytd)
        if fcf_yi_v is not None:
            bits.append(f"YTD 真 FCF {fcf_yi_v:+.2f} 億")
        tail = "、".join(bits)
        d_desc = f"通路／消費／一般服務業不硬套合約負債接單燈，改看年報週轉與真 FCF{('（' + tail + '）') if tail else ''}。"
    else:
        # B 類（製造／IC 設計／電子零組件）：存貨 YoY − 近季營收 YoY 剪刀差模型
        gaps: list[dict[str, Any]] = []
        for q_i in sorted(bs_map.keys()):
            yi, qi = parse_q_key(q_i)
            y_prev_k = fmt_q_key(yi - 1, qi)
            if y_prev_k not in bs_map:
                continue
            iy_i = _pct_chg(bs_map[q_i].get("inv"), bs_map[y_prev_k].get("inv"))
            if iy_i is None:
                continue
            ry_i: float | None = None
            if sq_by_key and q_i in sq_by_key and y_prev_k in sq_by_key:
                ry_i = _pct_chg(sq_by_key[q_i].get("rev"), sq_by_key[y_prev_k].get("rev"))
            if ry_i is None and q_i == qk:
                ry_i = yoy_3m if yoy_3m is not None else lat_yoy
            if ry_i is None:
                continue
            gaps.append({"qk": q_i, "iy": iy_i, "ry": round(float(ry_i), 1), "gap": round(iy_i - float(ry_i), 1)})

        if len(gaps) >= 2:
            g_prev_obj, g_cur_obj = gaps[-2], gaps[-1]
            gap_prev = g_prev_obj["gap"]
            gap_cur = g_cur_obj["gap"]
            rev_yoy_used = g_cur_obj["ry"]
            if gap_cur > 25.0 and gap_prev > 0.0 and gap_cur > gap_prev:
                d_code = 3
                d_label = "⚠️ 庫存塞車警戒"
                d_desc = (
                    f"製造／IC 剪刀差（存貨YoY−營收YoY）連續 2 季惡化："
                    f"{short_q_key(g_prev_obj['qk'])} {gap_prev:+.1f}% → {short_q_key(g_cur_obj['qk'])} {gap_cur:+.1f}%（逾 +25%），留意庫存去化壓力。"
                )
            elif g_cur_obj["iy"] > 0.0 and rev_yoy_used >= 15.0 and gap_cur <= 15.0:
                d_code = 1
                d_label = "📦 積極備料衝出貨"
                d_desc = (
                    f"存貨年增 {g_cur_obj['iy']:+.1f}% 但近季營收同步高成長 {rev_yoy_used:+.1f}%"
                    f"（剪刀差 {gap_cur:+.1f}% ≤ +15%），屬積極備料衝出貨。"
                )
            else:
                d_code = 2
                d_label = "⚖️ 存貨與出貨平穩"
                d_desc = (
                    f"最新季存貨年增 {g_cur_obj['iy']:+.1f}%、營收年增 {rev_yoy_used:+.1f}%"
                    f"（剪刀差 {gap_cur:+.1f}%），未觸發連續 2 季庫存塞車警戒。"
                )
        elif len(gaps) == 1:
            g_cur_obj = gaps[0]
            gap_cur = g_cur_obj["gap"]
            rev_yoy_used = g_cur_obj["ry"]
            if gap_cur > 35.0:
                d_code = 2
                mild_warn = 1
                d_label = "🟡 存貨增速偏高（僅1季YoY）"
                d_desc = (
                    f"快取目前僅 {short_q_key(g_cur_obj['qk'])} 單季可算年增，剪刀差達 {gap_cur:+.1f}%（> +35%），"
                    "降為溫和黃燈提醒，待下季財報續驗。"
                )
            elif g_cur_obj["iy"] > 0.0 and rev_yoy_used >= 15.0 and gap_cur <= 15.0:
                d_code = 1
                d_label = "📦 積極備料衝出貨"
                d_desc = (
                    f"存貨年增 {g_cur_obj['iy']:+.1f}% 且營收同步高成長 {rev_yoy_used:+.1f}%"
                    f"（剪刀差 {gap_cur:+.1f}% ≤ +15%），屬積極備料衝出貨。"
                )
            else:
                d_code = 2
                d_label = "⚖️ 存貨與出貨平穩"
                d_desc = f"單季存貨年增 {g_cur_obj['iy']:+.1f}%、營收年增 {rev_yoy_used:+.1f}%（剪刀差 {gap_cur:+.1f}%）。"
        else:
            # 快取無去年同期可供 YoY 比對時的相容回退（保底不報錯）
            inv_high = inv_qoq is not None and inv_qoq >= 20.0
            rev_weak = bool(yoy_3m is not None and yoy_3m < 5.0 and (lat_yoy is None or lat_yoy < 0.0))
            if inv_high and rev_weak:
                d_code = 3
                d_label = "⚠️ 庫存塞車警戒"
                d_desc = f"存貨季增 {inv_qoq:+.1f}% 且營收動能偏弱（近3月YoY {yoy_3m:+.1f}%）。"
            elif inv_qoq is not None and inv_qoq > 0.0 and yoy_3m is not None and yoy_3m >= 15.0 and inv_qoq <= yoy_3m + 15.0:
                d_code = 1
                d_label = "📦 積極備料衝出貨"
                d_desc = f"存貨季增 {inv_qoq:+.1f}% 搭配近 3 月營收年增 {yoy_3m:+.1f}%，屬積極備料衝出貨。"
            else:
                d_code = 2
                d_label = "⚖️ 存貨與出貨平穩"
                d_desc = "存貨與出貨節奏未見異常塞車訊號。"

    out_obj: dict[str, Any] = {
        "c": d_code,
        "cls": cls_type,
        "qk": qk,
        "l": d_label,
        "inv": _yi(inv_cur),
        "ar": _yi(ar_cur),
        "cl": _yi(cl_cur) if has_cl else None,
        "iq": inv_qoq,
        "iy": inv_yoy,
        "cq": cl_qoq,
        "cy": cl_yoy,
        "cp": cl_pct,
        "cfk": cf_qk,
        "ocf": _yi(ocf_ytd),
        "cap": _yi(capex_ytd),
        "fcf": _yi(fcf_ytd),
        "d": d_desc,
    }
    if gap_cur is not None:
        out_obj["gap"] = gap_cur
    if gap_prev is not None:
        out_obj["pgap"] = gap_prev
    if rev_yoy_used is not None:
        out_obj["ry"] = rev_yoy_used
    if mild_warn:
        out_obj["w"] = 1
    if cls_type == "D":
        if inv_days is not None:
            out_obj["id"] = round(float(inv_days), 0)
        if ar_days is not None:
            out_obj["ad"] = round(float(ar_days), 0)
    return out_obj


def build_dividends_summary(
    code: str,
    par_val: float,
    div_by_code_yr: dict[str, dict[int, list[Any]]],
    board_div_by_code: dict[str, dict[str, Any]],
    ca_div_by_code_yr: dict[str, dict[int, list[float]]],
    annual_eps_by_yr: dict[int, float],
) -> dict[str, Any] | None:
    """整合近 5 年現金/股票股利、連續配息年數與配息率（stock_div 嚴格乘 par_val 防失真）。"""
    merged: dict[int, dict[str, Any]] = {}
    par_eff = float(par_val) if (par_val and par_val > 0) else 10.0

    # 1. 本地 corp_actions.json 補齊歷史除權息（stock_div 為每股配股比例，需乘以面額 par_val）
    for yr, vals in (ca_div_by_code_yr.get(code) or {}).items():
        cash_v = round(float(vals[0]), 2)
        stock_v = round(float(vals[1]) * par_eff, 2)
        if cash_v > 0 or stock_v > 0:
            merged[yr] = {"c": cash_v, "s": stock_v, "ex": ""}

    # 2. 官方 MOPS ajax_t108sb27 覆蓋（精度與除權息日最高）
    for yr, arr in (div_by_code_yr.get(code) or {}).items():
        cash_v, stock_v, ex_d = round(float(arr[0]), 2), round(float(arr[1]), 2), str(arr[2] or "")
        if cash_v > 0 or stock_v > 0:
            merged[yr] = {"c": cash_v, "s": stock_v, "ex": ex_d}

    # 3. 上市董事會最新預告 t187ap45_L
    bd = board_div_by_code.get(code)
    if bd:
        b_yr = int(bd.get("year") or 0)
        if b_yr >= 2024 and b_yr not in merged:
            merged[b_yr] = {
                "c": round(float(bd.get("cash") or 0.0), 2),
                "s": round(float(bd.get("stock") or 0.0), 2),
                "ex": str(bd.get("board_date") or ""),
                "pre": 1,
            }

    if not merged:
        return None

    cur_year = now_tw().year
    keep_yrs = sorted(yr for yr in merged.keys() if yr <= cur_year + 1)[-5:]
    if not keep_yrs:
        return None
    rows = []
    for yr in reversed(keep_yrs):
        v = merged[yr]
        eps_prev = annual_eps_by_yr.get(yr - 1)
        tot_div = v["c"] + v["s"]
        payout = round(tot_div / eps_prev * 100.0, 0) if (eps_prev is not None and eps_prev > 0 and tot_div > 0) else None
        if payout is not None and payout > 300:
            payout = 300
        rows.append([yr, v["c"], v["s"], int(payout) if payout is not None else None, v["ex"][2:].replace("-", "") if v["ex"] else ""])

    # 計算連續配息年數（自今年或去年起連續有發放）
    start_yr = cur_year if cur_year in merged else (cur_year - 1)
    streak = 0
    for y in range(start_yr, start_yr - 10, -1):
        v = merged.get(y)
        if v and (v["c"] > 0 or v["s"] > 0):
            streak += 1
        else:
            break

    latest_payout = rows[0][3] if rows else None
    return {
        "st": streak,
        "po": latest_payout,
        "y5": rows,
    }


def compute_cb_130_streak(
    daily_closes: list[tuple[str, float]] | None,
    conv_px: float | None,
    conv_start: str,
    ref_date_str: str,
) -> int:
    """實算發行滿 3 個月（ref_dt >= conv_start）流通 CB 最近連續幾個交易日收盤價 >= 轉換價 × 1.30。"""
    if not daily_closes or not conv_px or conv_px <= 0 or not conv_start or len(conv_start) != 10:
        return 0
    try:
        ref_dt = date.fromisoformat(ref_date_str)
        start_dt = date.fromisoformat(conv_start)
    except ValueError:
        return 0
    if ref_dt < start_dt:
        return 0
    thresh = float(conv_px) * 1.30
    streak = 0
    for d_str, close_v in reversed(daily_closes):
        if d_str > ref_date_str:
            continue
        if d_str < conv_start:
            break
        if close_v >= thresh:
            streak += 1
        else:
            break
    return streak


def check_cb_ex_div_calibration(
    conv_px: float | None,
    chg_date: str,
    ex_div_events: list[dict[str, Any]] | None,
    ref_date_str: str,
) -> tuple[bool, float | None, str]:
    """除權息轉換價防呆：若近 30 日內剛除權息且理論除息轉換價與原欄位落差 > 3%，標記「除權息轉換價校準中」。"""
    if not conv_px or conv_px <= 0 or not ex_div_events:
        return False, None, ""
    try:
        ref_dt = date.fromisoformat(ref_date_str)
    except ValueError:
        return False, None, ""
    best_gap = 0.0
    best_theo: float | None = None
    best_d = ""
    for ev in ex_div_events:
        ev_d = str(ev.get("date") or "")
        if len(ev_d) != 10:
            continue
        try:
            ev_dt = date.fromisoformat(ev_d)
        except ValueError:
            continue
        days_ago = (ref_dt - ev_dt).days
        if not (0 <= days_ago <= 30):
            continue
        if chg_date and len(chg_date) == 10 and chg_date >= ev_d:
            continue
        pre_c = float(ev.get("pre_close") or 0.0)
        cash_d = float(ev.get("cash_div") or 0.0)
        stock_d = float(ev.get("stock_div") or 0.0)
        ref_p = float(ev.get("ref_price") or 0.0)
        if pre_c <= 0 or (cash_d <= 0 and stock_d <= 0):
            continue
        if ref_p > 0 and ref_p < pre_c:
            ratio = ref_p / pre_c
        else:
            ratio = (pre_c - cash_d) / (pre_c * (1.0 + stock_d))
        if ratio <= 0 or ratio >= 1.5:
            continue
        theo = float(conv_px) * ratio
        gap_pct = abs(theo - float(conv_px)) / float(conv_px) * 100.0
        if gap_pct > 3.0 and gap_pct > best_gap:
            best_gap = gap_pct
            best_theo = round(theo, 2)
            best_d = ev_d
    if best_theo is not None:
        return True, best_theo, best_d
    return False, None, ""


def evaluate_dilution(
    code: str,
    px: float | None,
    mcap_yi: float | None,
    ref_date_str: str,
    cbs_by_code: dict[str, list[dict[str, Any]]],
    spos_by_code: dict[str, list[dict[str, Any]]],
    *,
    daily_closes: list[tuple[str, float]] | None = None,
    recent_ex_divs: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """v2.1 CB 三重動態雷達（消化率／除權息轉換價防呆／130% 強制贖回連續天數）與近期現金增資撥券警報。"""
    cbs = cbs_by_code.get(code) or []
    spos = spos_by_code.get(code) or []
    if not cbs and not spos:
        return None

    ref_dt = date.fromisoformat(ref_date_str)
    cb_items = []
    cb_yi_tot = 0.0
    cb_hot = False
    cb_heavy = False
    cb_ex_any = False
    max_streak_130 = 0
    max_r130 = 0
    all_digested = bool(cbs)
    min_rem_pct: float | None = None
    non_digested_arb = False

    for cb in sorted(cbs, key=lambda x: float(x.get("out_yi") or 0.0), reverse=True):
        out_yi = float(cb.get("out_yi") or 0.0)
        issue_yi = float(cb.get("issue_yi") or 0.0)
        cb_yi_tot += out_yi
        conv_px = cb.get("conv_px")
        cb_px = cb.get("cb_px")
        conv_start = str(cb.get("conv_start") or "")
        chg_date = str(cb.get("chg_date") or "")
        dil_one = (out_yi / float(mcap_yi) * 100.0) if (mcap_yi and mcap_yi > 0) else 0.0
        window_open = bool(conv_start and conv_start <= ref_date_str)

        # 1. 已轉換消化率：(發行總額 - 尚餘流通餘額) / 發行總額
        conv_pct: float | None = None
        rem_pct: float | None = None
        if issue_yi > 0:
            conv_pct = round(max(0.0, min(100.0, (issue_yi - out_yi) / issue_yi * 100.0)), 1)
            rem_pct = round(max(0.0, min(100.0, 100.0 - conv_pct)), 1)
            if min_rem_pct is None or rem_pct < min_rem_pct:
                min_rem_pct = rem_pct
        digested = bool(conv_pct is not None and conv_pct > 70.0)
        if not digested:
            all_digested = False

        # 2. 除權息轉換價防呆（近 30 日除權息落差 > 3%）
        ex_cal, _theo_cpx, _ex_d = check_cb_ex_div_calibration(conv_px, chg_date, recent_ex_divs, ref_date_str)
        if ex_cal:
            cb_ex_any = True

        # 3. 130% 強制贖回雷達（發行滿 3 個月：ref_dt >= conv_start）
        streak_130 = compute_cb_130_streak(daily_closes, conv_px, conv_start, ref_date_str)
        if streak_130 > max_streak_130:
            max_streak_130 = streak_130
        r130_one = 2 if streak_130 >= 30 else (1 if streak_130 >= 15 else 0)
        if r130_one > max_r130:
            max_r130 = r130_one

        in_arb = bool(
            window_open
            and (
                (cb_px is not None and cb_px >= 115.0)
                or (not ex_cal and px is not None and conv_px is not None and conv_px > 0 and px >= conv_px * 1.05)
            )
        )
        heavy_one = bool(in_arb and not digested and rem_pct is not None and rem_pct > 50.0)
        # 若已轉換 > 70% 則降級賣壓警告；高套利且餘額 > 50% 則升級為倒貨重壓
        if digested:
            hot = False
        elif heavy_one:
            hot = True
            cb_heavy = True
        else:
            hot = bool(in_arb and dil_one >= 3.0)
        if in_arb and not digested:
            non_digested_arb = True
        if hot:
            cb_hot = True

        cb_flags = (
            (1 if digested else 0)
            | (2 if heavy_one else 0)
            | (4 if ex_cal else 0)
            | (8 if r130_one == 1 else 0)
            | (16 if r130_one == 2 else 0)
        )
        if len(cb_items) < 3:
            cb_items.append([
                cb.get("bond_code", ""),
                round(out_yi, 2),
                round(float(conv_px), 2) if conv_px else None,
                round(float(cb_px), 2) if cb_px else None,
                conv_start[2:].replace("-", "") if conv_start else "",
                1 if hot else 0,
                round(issue_yi, 2) if issue_yi > 0 else None,
                conv_pct,
                streak_130,
                cb_flags,
            ])

    cb_dil_pct = round(cb_yi_tot / float(mcap_yi) * 100.0, 1) if (mcap_yi and mcap_yi > 0 and cb_yi_tot > 0) else None

    # 若整體 CB 餘額達市值 3% 以上且有未完全消化之高轉換 CB，亦標記為 cb_hot
    if not cb_hot and cb_dil_pct is not None and cb_dil_pct >= 3.0 and non_digested_arb:
        cb_hot = True

    # 組合精簡白話 CB 雷達結論（優先序：130%觸發 > 倒貨重壓 > 逼近130% > 除權息校準 > 大多已轉換）
    cb_note = ""
    if cbs:
        if max_r130 == 2:
            cb_note = "🚨 觸發 130% 強制贖回警戒（留意逼轉賣壓）"
        elif cb_heavy:
            cb_note = "💣 潛在轉換倒貨重壓"
        elif max_r130 == 1:
            cb_note = f"⚡ 逼近 130% 贖回條款（已連 {max_streak_130}/30 日）"
        elif cb_ex_any:
            cb_note = "除權息轉換價校準中"
        elif all_digested and min_rem_pct is not None:
            cb_note = f"CB 大多已轉換（餘額剩 {min_rem_pct:.0f}%）"

    spo_items = []
    for sp in spos:
        src = sp.get("source")
        target_d = sp.get("allot_date") if src == "publicForm" else (sp.get("record_date") or "")
        if not target_d or len(target_d) != 10:
            continue
        try:
            td = date.fromisoformat(target_d)
        except ValueError:
            continue
        days_left = (td - ref_dt).days
        if src == "publicForm":
            if not (-5 <= days_left <= 30):
                continue
        else:
            if not (-15 <= days_left <= 45):
                continue
        sub_px = sp.get("price")
        disc_pct = round((float(sub_px) / float(px) - 1.0) * 100.0, 1) if (sub_px and px and px > 0) else None
        spo_items.append({
            "t": "公" if src == "publicForm" else "原",
            "d": target_d,
            "days": days_left,
            "p": round(float(sub_px), 2) if sub_px else None,
            "disc": disc_pct,
            "sh": int(sp.get("shares") or 0),
            "amt": round(float(sp.get("amount_yi") or 0.0), 2),
        })
    spo_items.sort(key=lambda x: abs(x["days"]))
    spo_items = spo_items[:2]

    if not cb_items and not spo_items:
        return None
    res: dict[str, Any] = {
        "cb": cb_items,
        "cby": round(cb_yi_tot, 2),
        "cbd": cb_dil_pct,
        "cbh": 1 if cb_hot else 0,
        "cb_heavy": 1 if cb_heavy else 0,
        "cb_ex": 1 if cb_ex_any else 0,
        "s130": max_streak_130,
        "r130": max_r130,
        "spo": spo_items,
        "sph": 1 if spo_items else 0,
    }
    if cb_note:
        res["cb_note"] = cb_note
    return res


def load_macro_pulse_data(pulse_dir: Path | None) -> tuple[dict[str, Any] | None, dict[str, dict[str, Any]], dict[str, list[str]], dict[str, dict[str, Any]], str]:
    """唯讀載入 tw-macro-pulse v2.0 市場水溫、25 條次題材 RRG 與明日純隔日沖高危名單。"""
    spec = load_subthemes_spec(pulse_dir)
    pulse_banner: dict[str, Any] | None = None
    pulse_date = ""
    pulse_sub_map: dict[str, dict[str, Any]] = {}
    dump_watch_map: dict[str, dict[str, Any]] = {}

    if pulse_dir and pulse_dir.exists():
        api_obj = load_json(pulse_dir / "data" / "api" / "market_pulse_api.json", default=None)
        if isinstance(api_obj, dict) and api_obj:
            pulse_date = str(api_obj.get("trade_date") or "")
            sc = api_obj.get("temperature") if api_obj.get("temperature") is not None else api_obj.get("market_score")
            stage_lbl = str(api_obj.get("stage_label") or "")
            lab_rg = str(api_obj.get("lab_regime_zh") or "")
            rg = f"{stage_lbl}·{lab_rg}" if (stage_lbl and lab_rg) else (stage_lbl or str(api_obj.get("regime_label") or ""))
            sent = api_obj.get("sentiment") or {}
            br = api_obj.get("breadth") or {}
            lu_v = sent.get("lu") if sent.get("lu") is not None else br.get("limit_up")
            ld_v = sent.get("ld") if sent.get("ld") is not None else br.get("limit_down")
            ma20_v = br.get("pct_ma20") if br.get("pct_ma20") is not None else br.get("above_ma20_pct")
            pulse_banner = {
                "d": pulse_date,
                "sc": sanitize_finite(sc, 1),
                "rg": rg,
                "lu": lu_v,
                "ld": ld_v,
                "ma20": sanitize_finite(ma20_v, 1),
            }
        sum_obj = load_json(pulse_dir / "data" / "pulse_summary.json", default=None)
        if isinstance(sum_obj, dict) and sum_obj:
            if not pulse_date:
                pulse_date = str(sum_obj.get("trade_date") or "")
            for st in (sum_obj.get("subthemes") or []):
                if isinstance(st, dict) and st.get("id"):
                    pulse_sub_map[str(st["id"])] = st
            vip = sum_obj.get("vip") or {}
            for dw in (vip.get("dump_watchlist") or []):
                if isinstance(dw, dict) and dw.get("code"):
                    c = str(dw["code"]).strip()
                    if is_common_stock_code(c):
                        net_v = dw.get("dt_pure_net_yi")
                        if net_v is None:
                            net_v = dw.get("dt_net_yi") if dw.get("dt_net_yi") is not None else dw.get("pure_dt_yi")
                        rat_v = dw.get("dt_pure_share_pct")
                        if rat_v is None:
                            rat_v = dw.get("dt_share_pct") if dw.get("dt_share_pct") is not None else dw.get("dt_ratio_pct")
                        dump_watch_map[c] = {
                            "net": sanitize_finite(net_v, 2),
                            "rat": sanitize_finite(rat_v, 1),
                            "rsn": str(dw.get("risk_label") or dw.get("reason") or dw.get("tag") or "純隔日沖高危")[:40],
                        }

    sub_meta: dict[str, dict[str, Any]] = {}
    stock_to_subs: dict[str, list[str]] = defaultdict(list)
    for tid, tname, tdesc, members in spec:
        p_info = pulse_sub_map.get(tid) or {}
        s5_obj = p_info.get("short5")
        s20_obj = p_info.get("swing20")
        s5 = (s5_obj.get("quad") or s5_obj.get("quadrant") or "") if isinstance(s5_obj, dict) else (p_info.get("short5_q") or "")
        s20 = (s20_obj.get("quad") or s20_obj.get("quadrant") or "") if isinstance(s20_obj, dict) else (p_info.get("swing20_q") or "")
        chip_lbl = str(p_info.get("chip_tag_label") or p_info.get("chip_label") or "")[:24]
        valid_members = [c for c in members if is_common_stock_code(c)]
        sub_meta[tid] = {
            "id": tid,
            "name": tname,
            "desc": tdesc,
            "members": valid_members,
            "s5": str(s5).lower(),
            "s20": str(s20).lower(),
            "chip": chip_lbl,
        }
        for c in valid_members:
            if tid not in stock_to_subs[c]:
                stock_to_subs[c].append(tid)
    return pulse_banner, sub_meta, dict(stock_to_subs), dump_watch_map, pulse_date


# ---------------------------------------------------------------------------
# 四盞白話排雷燈
# ---------------------------------------------------------------------------

def evaluate_risk_lights(
    ind_code: str,
    name: str,
    latest_q: dict[str, Any],
    sq_list: list[dict[str, Any]],
    latest_annual: list[Any] | None,
    pledge_info: dict[str, Any] | None,
    recent_sell_lots_14d: float,
    par_val: float = 10.0,
) -> dict[str, Any]:
    """評估 4 盞白話財報與治理排雷燈 + 緊湊風險 bitmask。

    bitmask:
      bit 0 (1): 現金流紅燈
      bit 1 (2): 本業純度紅燈
      bit 2 (4): 董監高設質紅燈（>=50%）
      bit 3 (8): 近 14 天內部人一般/鉅額賣股 >= 500 張
      bit 4 (16): 財務壓力紅燈（高負債低流動比 or 淨值破面額）
    """
    is_fin = ind_code in FINANCIAL_INDUSTRY_CODES
    is_construction = ind_code == "14"
    is_holding = is_fin or name.endswith("投控") or name.endswith("金控") or name.endswith("金")

    # 燈 1：真金白銀現金流 / 虧損現金跑道
    ttm_ocf = latest_q.get("ttm_ocf")
    ttm_ni = latest_q.get("ttm_ni")
    cash_end = latest_q.get("cash_end")
    curr_r_early = latest_q.get("curr_r")
    ocf_ratio: float | None = None
    cash_runway_q: float | None = None
    if is_fin:
        cash_light = {"s": "na", "label": "金融業不適用", "val": None, "desc": "金融業因放款與保單現金流結構特殊，不以營業現金流判讀地雷。"}
    elif ttm_ni is not None and ttm_ni > 0 and ttm_ocf is not None:
        ocf_ratio = round(ttm_ocf / ttm_ni * 100.0, 1)
        neg_streak = bool(latest_q.get("neg_ocf_streak_2"))
        if ocf_ratio < 0 or neg_streak:
            cash_light = {
                "s": "red",
                "label": "帳賺錢、現金流出",
                "val": ocf_ratio,
                "desc": f"近 4 季現金含金量僅 {ocf_ratio:.0f}%（或連 2 季營業現金流為負），小心帳面獲利未收回或大幅墊資。",
            }
        elif ocf_ratio < 70:
            cash_light = {
                "s": "yellow",
                "label": "現金回收偏慢",
                "val": ocf_ratio,
                "desc": f"近 4 季現金含金量 {ocf_ratio:.0f}%（低於 70%），建議留意是否因擴產備貨或應收帳款拉長。",
            }
        else:
            cash_light = {
                "s": "green",
                "label": "真金白銀入帳",
                "val": ocf_ratio,
                "desc": f"近 4 季現金含金量 {ocf_ratio:.0f}%，賺的錢扎實收進公司帳戶。",
            }
    elif ttm_ni is not None and ttm_ni <= 0 and ttm_ocf is not None and ttm_ocf < 0 and cash_end is not None:
        avg_burn = abs(ttm_ocf) / 4.0
        cash_runway_q = round(cash_end / avg_burn, 1) if avg_burn > 0 else 99.9
        if cash_runway_q < 4.0:
            cash_light = {
                "s": "red",
                "label": f"現金跑道僅 {cash_runway_q:.1f} 季",
                "val": cash_runway_q,
                "desc": f"帳上現金撐不到 1 年（約 {cash_runway_q:.1f} 季），需高度警戒現增或發債稀釋股本。",
            }
        elif cash_runway_q < 8.0:
            cash_light = {
                "s": "yellow",
                "label": f"現金跑道 {cash_runway_q:.1f} 季",
                "val": cash_runway_q,
                "desc": f"目前仍在燒錢，帳上現金約可維持 {cash_runway_q:.1f} 季（1–2 年）。",
            }
        else:
            cash_light = {
                "s": "green",
                "label": f"現金儲備 {cash_runway_q:.1f} 季",
                "val": cash_runway_q,
                "desc": f"雖帳面虧損，但現金水位充足（約可維持 {cash_runway_q:.1f} 季）。",
            }
    else:
        cash_light = {"s": "green" if (ttm_ocf or 0) > 0 else "yellow", "label": "待觀察", "val": None, "desc": "近 4 季現金流量資料尚待累積或為帳虧現金回流狀態。"}
        if ttm_ocf is not None and ttm_ocf > 0 and (ttm_ni or 0) <= 0:
            cash_light = {"s": "green", "label": "帳虧但現金回流", "val": None, "desc": "帳面雖虧損，但近 4 季本業營業現金流仍為正值，財務較有緩衝。"}

    # 建材營造業（14）蓋案期間購地墊款屬產業常態：僅於虧損且流動比<120%或現金跑道<2季時亮紅燈
    if is_construction and cash_light["s"] == "red":
        severe_con_risk = (
            (ttm_ni is not None and ttm_ni <= 0)
            and (
                (curr_r_early is not None and curr_r_early < 120.0)
                or (cash_runway_q is not None and cash_runway_q < 2.0)
            )
        )
        if not severe_con_risk:
            cash_light = {
                "s": "yellow",
                "label": "營建交屋週期波動",
                "val": ocf_ratio if ocf_ratio is not None else cash_runway_q,
                "desc": "營建交屋週期現金波動（蓋案期墊款購地與施工屬產業常態，需搭配流動比率與交屋進度判讀）。",
            }

    # 燈 2：本業純度（防賣地/處分/匯兌灌水）
    ttm_op = latest_q.get("ttm_op")
    ttm_pt = latest_q.get("ttm_pretax")
    op_purity: float | None = None
    if is_holding:
        purity_light = {"s": "na", "label": "金控/投控不適用", "val": None, "desc": "金融保險與控股架構多以業外投資收益為本業，免計純度紅燈。"}
    elif ttm_op is not None and ttm_pt is not None and ttm_pt > 0:
        op_purity = round(ttm_op / ttm_pt * 100.0, 1)
        if ttm_op <= 0 or op_purity < 40.0:
            purity_light = {
                "s": "red",
                "label": "疑似業外灌水",
                "val": op_purity,
                "desc": f"近 4 季本業營業利益僅佔稅前淨利 {op_purity:.0f}%，小心是賣地、處分資產或匯兌一次性獲利。",
            }
        elif op_purity < 75.0:
            purity_light = {
                "s": "yellow",
                "label": "部分靠業外助攻",
                "val": op_purity,
                "desc": f"本業佔稅前淨利 {op_purity:.0f}%，有約 {max(0, 100 - op_purity):.0f}% 來自業外收益。",
            }
        else:
            purity_light = {
                "s": "green",
                "label": "本業純度紮實",
                "val": op_purity,
                "desc": f"近 4 季本業利益佔稅前淨利 {op_purity:.0f}%，獲利主要靠真實本業。",
            }
    elif ttm_op is not None and ttm_op < 0:
        purity_light = {"s": "yellow", "label": "本業尚未轉盈", "val": None, "desc": "近 4 季本業營業利益仍為負值，尚未靠本業賺錢。"}
    else:
        purity_light = {"s": "na", "label": "資料不足", "val": None, "desc": "近 4 季損益資料尚不完整。"}

    # 燈 3：董監設質 & 內部人賣股
    pledge_pct = float((pledge_info or {}).get("pledge_pct") or 0.0)
    dir_pct = (pledge_info or {}).get("dir_pct")
    insider_sell_flag = recent_sell_lots_14d >= 500.0
    if pledge_pct >= 50.0:
        gov_s = "red"
        gov_lbl = f"高設質 {pledge_pct:.0f}%"
        gov_desc = f"全體董監股票質押比高達 {pledge_pct:.1f}%（≥50%），股價跌深時須防斷頭賣壓。"
    elif pledge_pct >= 25.0:
        gov_s = "yellow"
        gov_lbl = f"中度設質 {pledge_pct:.0f}%"
        gov_desc = f"董監設質比 {pledge_pct:.1f}%，屬中等水準。"
    else:
        gov_s = "green"
        gov_lbl = f"低設質 {pledge_pct:.0f}%"
        gov_desc = f"董監設質比僅 {pledge_pct:.1f}%，籌碼質押風險低。"
    if insider_sell_flag:
        gov_desc += f" ⚠️ 近 14 天內部人申報市場賣股達 {recent_sell_lots_14d:,.0f} 張！"
    gov_light = {
        "s": gov_s,
        "label": gov_lbl,
        "val": round(pledge_pct, 1),
        "dir_pct": dir_pct,
        "sell_lots_14d": round(recent_sell_lots_14d, 1),
        "insider_sell": insider_sell_flag,
        "desc": gov_desc,
    }

    # 燈 4：財務壓力 & 年報週轉體質（破面額警示須依實際面額 par_val 判定，無面額股跳過）
    debt_r = latest_q.get("debt_r")
    curr_r = latest_q.get("curr_r")
    bvps = latest_q.get("bvps")
    ar_days = latest_annual[3] if (latest_annual and len(latest_annual) > 3) else None
    inv_days = latest_annual[4] if (latest_annual and len(latest_annual) > 4) else None
    par_threshold = float(par_val) if (par_val is not None and par_val > 0) else 0.0
    below_par = bool(bvps is not None and par_threshold > 0 and bvps < par_threshold)
    if is_fin:
        if below_par:
            pressure_light = {"s": "red", "label": f"淨值 {bvps:.1f} 破面額", "val": bvps, "desc": f"每股淨值跌破面額 {par_threshold:g} 元，留意信用交易資格風險。"}
        else:
            pressure_light = {"s": "na", "label": "金融負債豁免", "val": debt_r, "desc": "金融保險業存款與保單屬營運負債，不套用一般製造業負債比紅燈。"}
    else:
        if below_par:
            p_s, p_lbl = "red", f"淨值 {bvps:.1f} 破面額"
            p_desc = f"每股淨值僅 {bvps:.2f} 元（低於面額 {par_threshold:g} 元），恐面臨暫停融資券甚至全額交割風險。"
        elif debt_r is not None and curr_r is not None and debt_r > 70.0 and curr_r < 120.0:
            p_s, p_lbl = "red", f"高負債低流動"
            p_desc = f"負債比 {debt_r:.1f}% 且流動比僅 {curr_r:.0f}%，短期償債壓力偏高。"
        elif (debt_r is not None and debt_r > 60.0) or (curr_r is not None and curr_r < 120.0):
            p_s, p_lbl = "yellow", "槓桿稍偏高"
            p_desc = f"負債比 {debt_r or 0:.1f}%、流動比 {curr_r or 0:.0f}%，屬中等財務槓桿。"
        else:
            p_s, p_lbl = "green", "財務結構穩健"
            p_desc = f"負債比 {debt_r or 0:.1f}%、流動比 {curr_r or 0:.0f}%、淨值 {bvps or 0:.1f} 元，短債壓力低。"
        if inv_days is not None and ar_days is not None:
            p_desc += f"（年報均銷貨 {inv_days:.0f} 天／收現 {ar_days:.0f} 天）"
        pressure_light = {"s": p_s, "label": p_lbl, "val": debt_r, "curr_r": curr_r, "bvps": bvps, "ar_days": ar_days, "inv_days": inv_days, "desc": p_desc}

    bitmask = 0
    if cash_light["s"] == "red":
        bitmask |= 1
    if purity_light["s"] == "red":
        bitmask |= 2
    if gov_light["s"] == "red":
        bitmask |= 4
    if insider_sell_flag:
        bitmask |= 8
    if pressure_light["s"] == "red":
        bitmask |= 16

    return {
        "cash": cash_light,
        "purity": purity_light,
        "gov": gov_light,
        "pressure": pressure_light,
        "bitmask": bitmask,
        "ocf_ratio": ocf_ratio,
        "cash_runway_q": cash_runway_q,
        "op_purity": op_purity,
        "pledge_pct": round(pledge_pct, 1),
        "insider_sell": insider_sell_flag,
    }


# ---------------------------------------------------------------------------
# 白話定性引擎（v2.0 嚴格校準：營建最新月成長、獲利底線、毛利/營益率文字拆分、高檔警戒）
# ---------------------------------------------------------------------------

def classify_verdict(
    rev_m: dict[str, Any],
    sq_list: list[dict[str, Any]],
    latest_q: dict[str, Any],
    river: dict[str, Any],
    recent_self_eps: list[dict[str, Any]],
    ind_code: str = "20",
    name: str = "",
    risks: dict[str, Any] | None = None,
    par_val: float = 10.0,
) -> tuple[str, list[str]]:
    """依據月營收加速度、單季三率/獲利、排雷紅燈與自結 EPS 給出白話定性與 3 句理由（v2.0）。"""
    yoy_3m = rev_m.get("yoy_3m")
    lat_yoy = rev_m.get("yoy")
    cum_yoy = rev_m.get("cum_yoy")
    lat_rev_k = rev_m.get("rev_k")
    accel = rev_m.get("accel")
    hi_m = int(rev_m.get("hi_months") or 0)
    ttm_nip = latest_q.get("ttm_ni_p")
    ttm_op = latest_q.get("ttm_op")
    ttm_eps = latest_q.get("ttm_eps")
    lat_q_nip = latest_q.get("ni_p") if latest_q.get("ni_p") is not None else (sq_list[-1].get("ni_p") if sq_list else None)
    pctile = river.get("pctile")

    is_construction = ind_code == "14"
    is_holding = (ind_code in FINANCIAL_INDUSTRY_CODES) or name.endswith(("投控", "金控", "金"))

    # 拆分毛利率季增 gm_up 與營益率季增 om_up（修復 78 檔文案自相矛盾 Bug）
    gm_up = False
    om_up = False
    margin_down_2 = False
    if len(sq_list) >= 2:
        q_cur, q_prev = sq_list[-1], sq_list[-2]
        if q_cur.get("gm") is not None and q_prev.get("gm") is not None and q_cur["gm"] > q_prev["gm"]:
            gm_up = True
        if q_cur.get("om") is not None and q_prev.get("om") is not None and q_cur["om"] > q_prev["om"]:
            om_up = True
    margin_up = gm_up or om_up
    if len(sq_list) >= 3:
        a, b, c = sq_list[-3], sq_list[-2], sq_list[-1]
        gm_d = a.get("gm") is not None and b.get("gm") is not None and c.get("gm") is not None and c["gm"] < b["gm"] < a["gm"]
        om_d = a.get("om") is not None and b.get("om") is not None and c.get("om") is not None and c["om"] < b["om"] < a["om"]
        margin_down_2 = bool(gm_d or om_d)

    # 虧轉盈 / 連 2 季虧損大幅收斂 / 單季虧損收斂
    recent4 = sq_list[-4:]
    had_loss_4q = any((x.get("ni_p") is not None and x["ni_p"] < 0) for x in recent4)
    turned_profit = bool(
        had_loss_4q and sq_list and sq_list[-1].get("ni_p") is not None and sq_list[-1]["ni_p"] > 0
    )
    narrow_loss = False
    loss_narrowed_1q = False
    if len(sq_list) >= 2:
        p_ni, c_ni = sq_list[-2].get("ni_p"), sq_list[-1].get("ni_p")
        if p_ni is not None and c_ni is not None and p_ni < 0 and c_ni < 0 and abs(c_ni) < abs(p_ni):
            loss_narrowed_1q = True
    if len(sq_list) >= 3:
        n0, n1, n2 = sq_list[-3].get("ni_p"), sq_list[-2].get("ni_p"), sq_list[-1].get("ni_p")
        if n0 is not None and n1 is not None and n2 is not None and n0 < 0 and n1 < 0 and n2 < 0:
            if abs(n1) < abs(n0) * 0.7 and abs(n2) < abs(n1) * 0.7:
                narrow_loss = True
    self_eps_pos = any((s.get("eps") is not None and s["eps"] > 0) for s in recent_self_eps)
    self_turnaround = bool(self_eps_pos and (ttm_nip is None or ttm_nip <= 0))
    rev_improving = bool(
        (lat_yoy is not None and lat_yoy > 0)
        or (accel is not None and accel > 0)
        or (len(rev_m["series_48m"]) >= 2 and (rev_m["series_48m"][-1][2] or -999) > 0 and (rev_m["series_48m"][-2][2] or -999) > 0)
    )

    # 計算排雷紅燈數與業外灌水紅燈
    red_cnt = 0
    pur_red = False
    if risks:
        for k in ("cash", "purity", "gov", "pressure"):
            if (risks.get(k) or {}).get("s") == "red":
                red_cnt += 1
        if (risks.get("gov") or {}).get("insider_sell") and (risks.get("gov") or {}).get("s") != "red":
            red_cnt += 1
        pur_red = bool((risks.get("bitmask", 0) & 2) or (risks.get("purity") or {}).get("s") == "red")

    reasons: list[str] = []
    # 1. 🔥 真業績助攻（v2.0 嚴格硬門檻：獲利底線＋實質 EPS/營益率底線＋營建最新月≥0＋無重大紅燈）
    eps_eq10 = (ttm_eps * (10.0 / par_val)) if (ttm_eps is not None and par_val and par_val > 0) else ttm_eps
    cur_om = sq_list[-1].get("om") if sq_list else latest_q.get("om")
    substantive_profit_ok = (
        (eps_eq10 is not None and eps_eq10 >= 0.5)
        or (not is_holding and cur_om is not None and cur_om >= 3.0)
    )
    profit_ok = (
        (ttm_nip is not None and ttm_nip > 0)
        and (lat_q_nip is not None and lat_q_nip > 0)
        and (is_holding or (ttm_op is not None and ttm_op > 0))
        and substantive_profit_ok
    )
    rev_size_ok = lat_rev_k is not None and lat_rev_k >= 50_000
    if is_construction:
        rev_grow_ok = (
            (cum_yoy is not None and cum_yoy >= 25.0)
            and (yoy_3m is not None and yoy_3m >= 20.0)
            and (lat_yoy is not None and lat_yoy >= 0.0)
            and (ttm_nip is not None and ttm_nip > 0)
        )
    else:
        rev_grow_ok = (
            (yoy_3m is not None and yoy_3m >= 20.0 and lat_yoy is not None and lat_yoy >= 10.0 and cum_yoy is not None and cum_yoy > 0.0)
            or (hi_m >= 12 and lat_yoy is not None and lat_yoy >= 15.0 and cum_yoy is not None and cum_yoy > 0.0)
        )
    mom_or_margin_ok = ((accel is not None and accel > 0) or hi_m >= 12) or margin_up

    if profit_ok and rev_size_ok and rev_grow_ok and mom_or_margin_ok:
        if red_cnt >= 2 or pur_red:
            if pur_red:
                reasons.append("雖營收高成長但亮「疑似業外灌水」紅燈，降階留意風險")
            else:
                reasons.append("雖營收高成長但觸發多項財報/質押紅燈，降階留意風險")
            if yoy_3m is not None:
                reasons.append(f"近 3 月平均營收年增 {yoy_3m:+.1f}%，但建議先釐清紅燈原因再決定部位")
            if latest_q.get("ttm_eps") is not None:
                reasons.append(f"近 4 季還原 EPS 合計 {latest_q['ttm_eps']:.2f} 元")
            return "steady", reasons[:3]
        if yoy_3m is not None:
            reasons.append(f"近 3 月平均營收年增 {yoy_3m:+.1f}%（最新月 {lat_yoy:+.1f}%）" if lat_yoy is not None else f"近 3 月均營收年增 {yoy_3m:+.1f}%")
        if hi_m >= 12:
            reasons.append(f"最新單月營收創近 {hi_m} 個月新高，且累計營收維持正成長")
        elif accel is not None and accel > 0:
            reasons.append(f"營收成長明顯加速（近 3 月比近 12 月高出 {accel:+.1f}%）")
        if gm_up and sq_list and sq_list[-1].get("gm") is not None:
            reasons.append(f"最新單季毛利率 {sq_list[-1]['gm']:.1f}% 較前季擴張，且本業與近 4 季皆獲利")
        elif om_up and sq_list and sq_list[-1].get("om") is not None:
            reasons.append(f"最新單季營業利益率 {sq_list[-1]['om']:.1f}% 較前季擴張（費用控管轉佳），且本業與近 4 季皆獲利")
        elif is_holding:
            reasons.append("近 4 季與最新單季皆維持獲利，業績底氣紮實")
        else:
            reasons.append("近 4 季本業營業利益與最新單季皆賺錢，非空氣局題材")
        if pctile is not None and pctile >= 90:
            warn_txt = f"⚠️ 估值高檔警戒（位階 {pctile}%），業績強但勿追高"
            if len(reasons) >= 3:
                reasons = reasons[:2] + [warn_txt]
            else:
                reasons.append(warn_txt)
        return "strong_growth", reasons[:3]

    # 2. 🌱 轉機翻揚（含虧損股營收暴衝 >=30% 且虧損收斂或自結轉盈）
    is_losing_now = (ttm_nip is not None and ttm_nip <= 0) or (lat_q_nip is not None and lat_q_nip <= 0)
    surge_loss_turnaround = bool(
        is_losing_now
        and yoy_3m is not None and yoy_3m >= 30.0
        and (turned_profit or loss_narrowed_1q or self_eps_pos)
    )
    if ((turned_profit or narrow_loss) and rev_improving) or self_turnaround or surge_loss_turnaround:
        if turned_profit:
            reasons.append(f"過去 4 季曾虧損，最新單季已順利由虧轉盈（EPS {sq_list[-1].get('eps')} 元）")
        elif narrow_loss:
            reasons.append("連續 2 季虧損幅度收斂超過 30%，最壞時期可能已過")
        elif surge_loss_turnaround and yoy_3m is not None:
            reasons.append(f"雖近 4 季仍虧損，但近 3 月營收暴衝 {yoy_3m:+.1f}% 且虧損收斂，屬轉機觀察股")
        if self_turnaround:
            s0 = recent_self_eps[0]
            reasons.append(f"注意股速報顯示 {s0['period']} {s0.get('span_label', '單月')}自結 EPS 已轉正為 {s0['eps']} 元")
        if lat_yoy is not None and len(reasons) < 3:
            reasons.append(f"最新月營收年增 {lat_yoy:+.1f}%，轉機題材開始反映在數字上")
        reasons.append("剛轉盈時本益比易失真，建議搭配 PSR 營收倍率與動能操作")
        return "turnaround", reasons[:3]

    # 3. ⚡ 高檔鈍化
    if ttm_nip is not None and ttm_nip > 0 and pctile is not None and pctile > 80 and (
        (yoy_3m is not None and yoy_3m < 5.0) or margin_down_2
    ):
        reasons.append(f"公司仍穩定獲利，但估值溫度計已衝至 {pctile}% 歷史高檔區")
        if yoy_3m is not None and yoy_3m < 5.0:
            reasons.append(f"近 3 月平均營收年增放緩至 {yoy_3m:+.1f}%，成長動能趨緩")
        if margin_down_2:
            reasons.append("毛利率或營益率連續 2 季下滑，留意高估值修正壓力")
        return "maturing", reasons[:3]

    # 4. 💨 純籌碼空氣局
    cur_ni_neg = bool(latest_q.get("ni_p") is not None and latest_q["ni_p"] < 0)
    cur_op_neg = bool(latest_q.get("op") is not None and latest_q["op"] < 0)
    if (yoy_3m is not None and yoy_3m < 0.0) and (cur_ni_neg or cur_op_neg) and not self_eps_pos:
        reasons.append(f"近 3 月平均營收年減 {yoy_3m:.1f}%，業績尚未出現復甦跡象")
        reasons.append("最新單季仍處虧損或本業營業利益為負")
        reasons.append("若短線大漲鎖停，多屬純題材與籌碼推動，務必嚴守移動停損")
        return "chip_air", reasons[:3]

    # 5. ⚖️ 穩健一般
    if yoy_3m is not None:
        if yoy_3m < -10.0:
            reasons.append(f"近 3 月平均營收年減 {yoy_3m:.1f}%（若為金融／景氣股留意基期與投資收益波動）")
        elif is_losing_now and yoy_3m >= 20.0:
            reasons.append(f"近 3 月營收年增 {yoy_3m:+.1f}%，但目前尚未穩定獲利（不列入真業績助攻）")
        elif yoy_3m >= 20.0:
            reasons.append(f"近 3 月平均營收年增 {yoy_3m:+.1f}%，成長趨勢維持正值")
        else:
            reasons.append(f"近 3 月平均營收年增 {yoy_3m:+.1f}%，處於平穩區間")
    if latest_q.get("ttm_eps") is not None:
        reasons.append(f"近 4 季還原 EPS 合計 {latest_q['ttm_eps']:.2f} 元")
    if river.get("pctile") is not None:
        z_txt = f"（{river['zone']}）" if river.get("zone") else ""
        reasons.append(f"目前估值位階約 {river['pctile']}%{z_txt}，未見極端泡沫或爆發")
    if not reasons:
        reasons.append("財報與營收資料尚在累積中，建議搭配籌碼與價量結構綜合判讀。")
    return "steady", reasons[:3]


def evaluate_elite_leader(
    verdict: str,
    rev_m: dict[str, Any],
    sq_by_key: dict[str, dict[str, Any]],
    latest_q: dict[str, Any],
    risks: dict[str, Any] | None,
    dil: dict[str, Any] | None,
) -> bool:
    """v2.1 菁英分級 elite_leader（👑 業績主升段標竿）：嚴格四道門檻純本地運算。

    - 條件 A：符合現行 strong_growth（已排除虧損、本業虧損、營建單月崩跌、微利股）。
    - 條件 B（營收加速度）：最新月營收 YoY >= 25% 且（近 3 月均 YoY > 近 12 月均 YoY 或創近 12 月新高）。
    - 條件 C（三率驗證）：最新一季毛利率 YoY >= 0 或營益率 YoY >= 0，且營益率 YoY >= -2.0 個百分點。
    - 條件 D（排雷乾淨）：4 盞排雷燈皆無紅燈（bitmask == 0），且未觸發 CB 高轉換倒貨重壓或近 14 日現增撥券高危。
    """
    # 條件 A
    if verdict != "strong_growth":
        return False

    # 條件 B（營收加速度）
    lat_yoy = rev_m.get("yoy")
    yoy_3m = rev_m.get("yoy_3m")
    yoy_12m = rev_m.get("yoy_12m")
    hi_m = int(rev_m.get("hi_months") or 0)
    if lat_yoy is None or float(lat_yoy) < 25.0:
        return False
    accel_ok = (yoy_3m is not None and yoy_12m is not None and float(yoy_3m) > float(yoy_12m)) or (hi_m >= 12)
    if not accel_ok:
        return False

    # 條件 C（三率驗證：同季年增比對，防流血衝營收）
    qk = str((latest_q or {}).get("qk") or "")
    if not qk or len(qk) < 7:
        return False
    y_num, q_num = parse_q_key(qk)
    prev_y_q = (sq_by_key or {}).get(fmt_q_key(y_num - 1, q_num))
    if not prev_y_q:
        return False
    om_cur = latest_q.get("om")
    om_py = prev_y_q.get("om")
    if om_cur is None or om_py is None:
        return False
    om_yoy = round(float(om_cur) - float(om_py), 2)
    if om_yoy < -2.0:
        return False
    gm_cur = latest_q.get("gm")
    gm_py = prev_y_q.get("gm")
    gm_yoy = round(float(gm_cur) - float(gm_py), 2) if (gm_cur is not None and gm_py is not None) else None
    if not ((gm_yoy is not None and gm_yoy >= 0.0) or om_yoy >= 0.0):
        return False

    # 條件 D（排雷乾淨：4 燈零紅燈、無 CB 倒貨重壓、無近 14 日現增高危）
    if risks and int(risks.get("bitmask") or 0) != 0:
        return False
    if dil:
        if dil.get("cb_heavy"):
            return False
        for sp in (dil.get("spo") or []):
            days_v = sp.get("days")
            if days_v is not None and -2 <= int(days_v) <= 14:
                return False
    return True


# ---------------------------------------------------------------------------
# 主建置流程（v2.1）
# ---------------------------------------------------------------------------

def _load_corp_action_divs(lab_dir: Path) -> dict[str, dict[int, list[float]]]:
    """讀取 tw-backtest-lab/data/corp_actions.json 除權息紀錄（年度加總，支援季配/半年配）。"""
    out: dict[str, dict[int, list[float]]] = {}
    ca_path = lab_dir / "data" / "corp_actions.json"
    if not ca_path.exists():
        return out
    obj = load_json(ca_path, default={}) or {}
    events = obj.get("events") if isinstance(obj, dict) else (obj if isinstance(obj, list) else [])
    for ev in events or []:
        if not isinstance(ev, dict) or ev.get("type") != "ex_dividend":
            continue
        code = str(ev.get("code") or "").strip()
        d_str = str(ev.get("date") or "").strip()
        if not is_common_stock_code(code) or len(d_str) < 4:
            continue
        try:
            yr = int(d_str[:4])
        except ValueError:
            continue
        c_div = float(ev.get("cash_div") or 0.0)
        s_div = float(ev.get("stock_div") or 0.0)
        if c_div <= 0 and s_div <= 0:
            continue
        slot = out.setdefault(code, {}).setdefault(yr, [0.0, 0.0])
        slot[0] += c_div
        slot[1] += s_div
    return out


def _load_recent_ex_div_events(
    lab_dir: Path,
    ref_date_str: str,
    window_days: int = 30,
) -> dict[str, list[dict[str, Any]]]:
    """讀取近 window_days 日內之除權息事件（供 CB 除權息轉換價防呆使用）。"""
    out: dict[str, list[dict[str, Any]]] = defaultdict(list)
    ca_path = lab_dir / "data" / "corp_actions.json"
    if not ca_path.exists() or len(ref_date_str) != 10:
        return {}
    try:
        ref_dt = date.fromisoformat(ref_date_str)
    except ValueError:
        return {}
    obj = load_json(ca_path, default={}) or {}
    events = obj.get("events") if isinstance(obj, dict) else (obj if isinstance(obj, list) else [])
    for ev in events or []:
        if not isinstance(ev, dict) or ev.get("type") != "ex_dividend":
            continue
        code = str(ev.get("code") or "").strip()
        d_str = str(ev.get("date") or "").strip()
        if not is_common_stock_code(code) or len(d_str) != 10:
            continue
        try:
            ev_dt = date.fromisoformat(d_str)
        except ValueError:
            continue
        days_ago = (ref_dt - ev_dt).days
        if 0 <= days_ago <= window_days:
            out[code].append(ev)
    return dict(out)


def build_all(
    raw_dir: Path,
    lab_dir: Path,
    screener_dir: Path | None,
    out_dir: Path,
    update_buckets: str = "always",
    pulse_dir: Path | None = None,
) -> dict[str, Any]:
    meta_map = (load_gz_json(raw_dir / "company_meta.json.gz", default={}) or {}).get("stocks") or {}
    rev_months = (load_gz_json(raw_dir / "revenues_monthly.json.gz", default={}) or {}).get("months") or {}
    fin_quarters = (load_gz_json(raw_dir / "financials_quarterly.json.gz", default={}) or {}).get("quarters") or {}
    ann_years = (load_gz_json(raw_dir / "annual_ratios.json.gz", default={}) or {}).get("years") or {}
    pledge_payload = load_gz_json(raw_dir / "director_pledges.json.gz", default={}) or {}
    pledge_map = pledge_payload.get("stocks") or {}
    transfers = (load_gz_json(raw_dir / "insider_transfers.json.gz", default={}) or {}).get("items") or []
    confs = (load_gz_json(raw_dir / "conferences.json.gz", default={}) or {}).get("items") or []
    self_eps_all = (load_gz_json(raw_dir / "self_reported_eps.json.gz", default={}) or {}).get("items") or []
    daily_val = load_gz_json(raw_dir / "daily_valuation.json.gz", default={}) or {}
    daily_val_stocks = daily_val.get("stocks") or {}
    biz_profiles = (load_gz_json(raw_dir / "biz_profiles.json.gz", default={}) or {}).get("profiles") or {}

    # v2.0 / v2.1 新資料層（皆容錯允許尚未補齊或檔案不存在）
    deep_bs_payload = load_gz_json(raw_dir / "deep_bs_cache.json.gz", default={}) or {}
    deep_cache_stocks: dict[str, dict[str, Any]] = deep_bs_payload.get("stocks") or {}
    div_payload = load_gz_json(raw_dir / "dividends_5y.json.gz", default={}) or {}
    cb_spo_payload = load_gz_json(raw_dir / "cb_and_spo.json.gz", default={}) or {}

    # 整理 5 年股利（t108sb27 + t187ap45_L + corp_actions.json）
    div_by_code_yr: dict[str, dict[int, list[Any]]] = {}
    for yr_str, rows in (div_payload.get("by_year") or {}).items():
        try:
            yr_int = int(yr_str)
        except ValueError:
            continue
        for item in rows or []:
            c = str(item.get("code") or "").strip()
            if not is_common_stock_code(c):
                continue
            slot = div_by_code_yr.setdefault(c, {}).setdefault(yr_int, [0.0, 0.0, ""])
            slot[0] += float(item.get("cash") or 0.0)
            slot[1] += float(item.get("stock") or 0.0)
            ex_d = str(item.get("ex_date") or "")
            if ex_d > slot[2]:
                slot[2] = ex_d
    board_div_by_code: dict[str, dict[str, Any]] = {}
    for bd in (div_payload.get("board_twse") or []):
        c = str(bd.get("code") or "").strip()
        if not is_common_stock_code(c):
            continue
        prev = board_div_by_code.get(c)
        if prev is None or int(bd.get("year") or 0) >= int(prev.get("year") or 0):
            board_div_by_code[c] = bd
    ca_div_by_code_yr = _load_corp_action_divs(lab_dir)

    # 整理流通 CB 與近期現金增資
    cbs_by_code: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for cb in (cb_spo_payload.get("cbs") or []):
        c = str(cb.get("code") or "").strip()
        if is_common_stock_code(c):
            cbs_by_code[c].append(cb)
    spos_by_code: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for sp in (cb_spo_payload.get("spos") or []) + (cb_spo_payload.get("spos_t108") or []):
        c = str(sp.get("code") or "").strip()
        if is_common_stock_code(c):
            spos_by_code[c].append(sp)

    # 唯讀整合 tw-macro-pulse（水溫 + 25 次題材 + 明日純隔日沖高危名單）
    pulse_banner, sub_meta, stock_to_subs, dump_watch_map, pulse_date = load_macro_pulse_data(pulse_dir)

    # 選股主站唯讀即時股價/漲跌幅/RS
    screener_map: dict[str, dict[str, Any]] = {}
    screener_date = ""
    trade_date = daily_val.get("twse_date") or daily_val.get("tpex_date") or ""
    if screener_dir and (screener_dir / "data" / "stocks.json").exists():
        sj = load_json(screener_dir / "data" / "stocks.json", default={}) or {}
        screener_date = str(sj.get("trade_date") or "")
        trade_date = screener_date or trade_date
        for s in sj.get("stocks") or []:
            c = str(s.get("code") or "").strip()
            if is_common_stock_code(c):
                screener_map[c] = s

    # 整理個股維度的月營收與季報字典
    rev_by_code: dict[str, dict[str, list[Any]]] = {}
    for ym, cmap in rev_months.items():
        for code, arr in cmap.items():
            if is_common_stock_code(code):
                rev_by_code.setdefault(code, {})[ym] = arr

    is_by_code: dict[str, dict[str, list[Any]]] = {}
    bs_by_code: dict[str, dict[str, list[Any]]] = {}
    cf_by_code: dict[str, dict[str, list[Any]]] = {}
    for qk, bundle in fin_quarters.items():
        for code, arr in (bundle.get("is") or {}).items():
            if is_common_stock_code(code):
                is_by_code.setdefault(code, {})[qk] = arr
        for code, arr in (bundle.get("bs") or {}).items():
            if is_common_stock_code(code):
                bs_by_code.setdefault(code, {})[qk] = arr
        for code, arr in (bundle.get("cf") or {}).items():
            if is_common_stock_code(code):
                cf_by_code.setdefault(code, {})[qk] = arr

    ann_by_code: dict[str, list[list[Any]]] = {}
    latest_ann_by_code: dict[str, list[Any]] = {}
    for yr in sorted(ann_years.keys()):
        for code, arr in (ann_years[yr] or {}).items():
            if is_common_stock_code(code):
                ann_by_code.setdefault(code, []).append([int(yr), *arr])
                latest_ann_by_code[code] = arr

    # 近 14 天市場賣股合計（排除信託/贈與）
    ref_date_str = trade_date or now_tw_iso()[:10]
    ref_dt = date.fromisoformat(ref_date_str)
    cutoff_14d = (ref_dt - timedelta(days=14)).isoformat()
    sell_lots_14d: dict[str, float] = {}
    transfers_by_code: dict[str, list[dict[str, Any]]] = {}
    for tr in transfers:
        c = tr.get("code")
        if not is_common_stock_code(c):
            continue
        transfers_by_code.setdefault(c, []).append(tr)
        if tr.get("is_sell") and (tr.get("date") or "") >= cutoff_14d:
            sell_lots_14d[c] = sell_lots_14d.get(c, 0.0) + float(tr.get("lots") or 0.0)

    confs_by_code: dict[str, list[dict[str, Any]]] = {}
    recent_conf_cutoff = (ref_dt - timedelta(days=30)).isoformat()
    recent_conf_codes: set[str] = set()
    for cf in confs:
        c = cf.get("code")
        if not is_common_stock_code(c):
            continue
        confs_by_code.setdefault(c, []).append(cf)
        if (cf.get("date") or "") >= recent_conf_cutoff:
            recent_conf_codes.add(c)

    # 官方月營收交叉校驗自結 EPS span_months（1→2）＋ 累積輕量歷史自結快照檔（v2.1）
    seps_checked_all: list[dict[str, Any]] = []
    seps_by_code: dict[str, list[dict[str, Any]]] = {}
    for se in self_eps_all:
        c = se.get("code")
        if is_common_stock_code(c):
            checked = cross_check_self_eps_span(se, rev_by_code.get(c) or {})
            seps_checked_all.append(checked)
            seps_by_code.setdefault(c, []).append(checked)

    se_hist_path = raw_dir / "self_eps_history.json.gz"
    se_hist_existing = (load_gz_json(se_hist_path, default={}) or {}).get("stocks") or {}
    se_hist_stocks = update_self_eps_history(se_hist_existing, seps_checked_all, max_per_stock=4)
    if se_hist_stocks:
        atomic_write_gz_if_changed(
            se_hist_path,
            {"schema_version": 1, "updated_at": now_tw_iso(), "stocks": se_hist_stocks},
        )

    # 讀取 tw-backtest-lab 4+ 年每週股價、近 60 日日 K（供 CB 130% 連續天數）與分割/除權息事件
    print("[build] 載入 tw-backtest-lab 歷史日 K 與 corp_actions.json...")
    recent_daily_closes: dict[str, list[tuple[str, float]]] = {}
    week_dates, weekly_closes, split_factors, lab_latest = load_lab_weekly_and_splits(
        lab_dir, months_back=50, recent_daily_out=recent_daily_closes,
    )
    lab_date = week_dates[-1] if week_dates else ""
    recent_ex_div_by_code = _load_recent_ex_div_events(lab_dir, ref_date_str, window_days=30)
    print(f"[build] 已載入 {len(week_dates)} 週（{week_dates[0] if week_dates else '-'} ~ {lab_date or '-'}），涵蓋 {len(weekly_closes)} 檔")

    # 上游資料新鮮度檢核（落後超過 4 天寫出警告）
    today_dt = now_tw().date()
    stale_sources: list[str] = []
    for label, d_s in (("screener", screener_date), ("lab", lab_date), ("pulse", pulse_date)):
        if d_s and len(d_s) == 10:
            try:
                lag = (today_dt - date.fromisoformat(d_s)).days
                if lag > 4:
                    stale_sources.append(f"{label}({d_s}, 落後{lag}天)")
            except ValueError:
                pass
    if stale_sources:
        print(f"[freshness] WARN 上游資料落後超過 4 天：{', '.join(stale_sources)}")
    freshness = {
        "sc": screener_date,
        "lb": lab_date,
        "pl": pulse_date,
        "cb": str(cb_spo_payload.get("cb_price_date") or ""),
        "stale": stale_sources,
    }

    # 股票宇宙：排除 00* ETF 與 91xx TDR
    all_codes = sorted(c for c in meta_map.keys() if is_common_stock_code(c))
    if not all_codes:
        all_codes = sorted(c for c in (set(rev_by_code) | set(is_by_code)) if is_common_stock_code(c))

    latest_rev_ym_global = max(rev_months.keys()) if rev_months else ""
    latest_q_global = max(fin_quarters.keys()) if fin_quarters else ""
    prev_q_global = ""
    if latest_q_global:
        ly_g, lq_g = parse_q_key(latest_q_global)
        prev_q_global = fmt_q_key(ly_g - 1 if lq_g == 1 else ly_g, 4 if lq_g == 1 else lq_g - 1)

    # 第一階段：逐檔計算核心基本面指標
    records: dict[str, dict[str, Any]] = {}
    ind_peers: dict[str, list[dict[str, Any]]] = {}
    active_cb_hot_feed: list[dict[str, Any]] = []
    upcoming_spo_feed: list[dict[str, Any]] = []

    for code in all_codes:
        meta = meta_map.get(code) or {}
        sc = screener_map.get(code) or {}
        dv = daily_val_stocks.get(code) or {}
        name = meta.get("name") or sc.get("name") or code
        market = meta.get("market") or sc.get("market") or "TWSE"
        ind_code = meta.get("ind_code") or "20"
        ind_name = INDUSTRY_MAP.get(ind_code, "其他業")
        is_fin = ind_code in FINANCIAL_INDUSTRY_CODES
        is_flex_par = bool(meta.get("is_flex_par"))
        par_val = float(meta.get("par_val", 10.0) if meta.get("par_val") is not None else 10.0)
        par_label = meta.get("par_label", "10元")
        issue_shares = int(meta.get("issue_shares") or 0)
        biz_txt = (biz_profiles.get(code) or {}).get("biz") or ""

        # 最新收盤價優先序：screener -> BWIBBU_d -> lab latest
        cur_close = sc.get("close") or dv.get("close") or (lab_latest.get(code)[1] if code in lab_latest else None)
        chg_pct = sc.get("changePct")
        rs_rating = sc.get("rsRating")

        # 取得最新季庫藏股數以計算流通普通股數
        code_bs = bs_by_code.get(code) or {}
        code_is = is_by_code.get(code) or {}
        code_cf = cf_by_code.get(code) or {}
        treasury_now = 0
        if code_bs:
            lat_bs_r = code_bs[max(code_bs.keys())]
            treasury_now = int(lat_bs_r[9] or 0)
        eff_shares_now = max(0, issue_shares - treasury_now)
        code_splits = split_factors.get(code) or []

        decum = decumulate_stock_quarters(code_is, code_bs, code_cf, eff_shares_now, is_fin)
        val_shares_now, ptl = resolve_valuation_shares(eff_shares_now, decum["latest_ttm"], code_splits)
        if ptl and val_shares_now != eff_shares_now:
            # 面額變更過渡期鎖定舊股本後重算拆解，確保單季/TTM EPS 與市值尺度一致
            decum = decumulate_stock_quarters(code_is, code_bs, code_cf, val_shares_now, is_fin)
        sq_list = decum["quarters"]
        latest_q = decum["latest_ttm"]

        code_revs = rev_by_code.get(code) or {}
        rev_m = compute_revenue_metrics(code_revs)
        seas = compute_seasonality(code_revs, ind_code)

        river = build_valuation_river(
            code,
            ind_code,
            week_dates,
            weekly_closes.get(code) or {},
            code_splits,
            decum["by_key"],
            latest_q,
            code_revs,
            cur_close,
            val_shares_now,
            official_pe=dv.get("pe") or sc.get("pe"),
            official_pb=dv.get("pb") or sc.get("pb"),
            par_transition_locked=ptl,
        )
        ref_band = compute_ref_price_band(
            river,
            cur_close,
            latest_q,
            ind_code,
            par_val=par_val,
            par_transition_locked=ptl,
        )
        risks = evaluate_risk_lights(
            ind_code,
            name,
            latest_q,
            sq_list,
            latest_ann_by_code.get(code),
            pledge_map.get(code),
            sell_lots_14d.get(code, 0.0),
            par_val=par_val,
        )
        seps_raw_list = seps_by_code.get(code) or []
        last_q_eps_val = sq_list[-1].get("eps") if sq_list else None
        last_q_key_val = sq_list[-1].get("q", "") if sq_list else ""
        seps_list: list[dict[str, Any]] = []
        for s_item in seps_raw_list:
            sm = int(s_item.get("span_months") or 1)
            s_tag, est_q = classify_self_eps_surprise(s_item.get("eps"), last_q_eps_val, span_months=sm)
            seps_list.append({
                **s_item,
                "est_q_eps": sanitize_finite(est_q, 2),
                "last_q_eps": sanitize_finite(last_q_eps_val, 2),
                "last_q_key": last_q_key_val,
                "surprise_tag": s_tag,
            })
        ss_api_code = surprise_to_api_code(seps_list[0]["surprise_tag"]) if seps_list else 0
        sei = evaluate_self_eps_integrity(se_hist_stocks.get(code), decum["by_key"])

        verdict, reasons = classify_verdict(
            rev_m,
            sq_list,
            latest_q,
            river,
            seps_list,
            ind_code=ind_code,
            name=name,
            risks=risks,
            par_val=par_val,
        )

        # v2.1 四類產業防呆矩陣（含金融業 C 類免責標示與營建豁免）
        latest_q_rev = sq_list[-1].get("rev") if sq_list else None
        dbs = evaluate_deep_bs(
            code,
            ind_code,
            latest_q_global,
            prev_q_global,
            deep_cache_stocks,
            latest_q_rev,
            rev_m.get("yoy_3m"),
            rev_m.get("yoy"),
            biz=biz_txt,
            name=name,
            sq_by_key=decum["by_key"],
            latest_annual=latest_ann_by_code.get(code),
        )

        # v2.0 5 年股利配息穩定度（年度還原 EPS 由季報加總或 TTM 推估）
        ann_eps_by_yr: dict[int, float] = {}
        q_eps_groups: dict[int, list[float]] = defaultdict(list)
        for q_rec in sq_list:
            if q_rec.get("eps") is not None:
                q_eps_groups[int(q_rec["qk"][:4])].append(float(q_rec["eps"]))
        for y_k, vals in q_eps_groups.items():
            if len(vals) == 4:
                ann_eps_by_yr[y_k] = round(sum(vals), 2)
        div_sum = build_dividends_summary(code, par_val, div_by_code_yr, board_div_by_code, ca_div_by_code_yr, ann_eps_by_yr)

        # v2.1 CB 三重動態雷達（消化率／除權息防呆／130% 強制贖回）與近期現增撥券警報
        dil = evaluate_dilution(
            code,
            cur_close,
            river.get("mcap_yi"),
            ref_date_str,
            cbs_by_code,
            spos_by_code,
            daily_closes=recent_daily_closes.get(code),
            recent_ex_divs=recent_ex_div_by_code.get(code),
        )
        if dil:
            if dil["cbh"] or dil.get("r130", 0) >= 1:
                def _cb_prio(x: list[Any]) -> tuple[int, int, int, float]:
                    fl_v = int(x[9]) if len(x) > 9 else 0
                    return (
                        1 if (fl_v & 16) else 0,
                        1 if (fl_v & 2) else 0,
                        1 if (fl_v & 8) else (1 if x[5] == 1 else 0),
                        float(x[1] or 0.0),
                    )
                top_cb = max(dil["cb"], key=_cb_prio)
                active_cb_hot_feed.append({
                    "c": code,
                    "n": name,
                    "bc": top_cb[0],
                    "yi": dil["cby"],
                    "dil": dil["cbd"],
                    "cpx": top_cb[2],
                    "mpx": top_cb[3],
                    "px": sanitize_finite(cur_close, 2),
                    "vd": VERDICT_CODE_TO_INT[verdict],
                    "cpct": top_cb[7] if len(top_cb) > 7 else None,
                    "s130": dil.get("s130", 0),
                    "r130": dil.get("r130", 0),
                    "hvy": dil.get("cb_heavy", 0),
                    "ex": dil.get("cb_ex", 0),
                    "note": dil.get("cb_note", ""),
                })
            for sp_it in dil["spo"]:
                upcoming_spo_feed.append({
                    "c": code,
                    "n": name,
                    "t": sp_it["t"],
                    "d": sp_it["d"],
                    "days": sp_it["days"],
                    "p": sp_it["p"],
                    "disc": sp_it["disc"],
                    "amt": sp_it["amt"],
                    "sh": sp_it["sh"],
                    "vd": VERDICT_CODE_TO_INT[verdict],
                })

        # v2.1 菁英標竿分級（四道門檻：strong_growth + 營收加速度 + 三率驗證 + 排雷乾淨）
        is_elite = evaluate_elite_leader(verdict, rev_m, decum["by_key"], latest_q, risks, dil)

        # 精準化 UI 分割/大配股還原徽章
        major_split_badge = bool(is_flex_par or ptl)
        if not major_split_badge and week_dates:
            w_start = week_dates[0]
            for ev_d, fac in code_splits:
                if ev_d >= w_start and (fac >= 1.20 or fac <= 0.80):
                    major_split_badge = True
                    break
        if not major_split_badge and code_bs:
            prev_cap: float | None = None
            for qk in sorted(code_bs.keys())[-16:]:
                cap_v = code_bs[qk][6]
                if cap_v is not None and cap_v > 0:
                    if prev_cap is not None and (cap_v / prev_cap > 1.20 or cap_v / prev_cap < 0.80):
                        major_split_badge = True
                        break
                    prev_cap = float(cap_v)

        rates_dir = 0
        if not is_fin and len(sq_list) >= 2:
            a, b = sq_list[-2], sq_list[-1]
            if all(a.get(k) is not None and b.get(k) is not None for k in ("gm", "om", "nm")):
                if b["gm"] > a["gm"] and b["om"] > a["om"] and b["nm"] > a["nm"]:
                    rates_dir = 1
                elif b["gm"] < a["gm"] and b["om"] < a["om"] and b["nm"] < a["nm"]:
                    rates_dir = -1

        dl_flag = (
            (1 if (dil and dil["cbh"]) else 0)
            | (2 if (dil and dil["sph"]) else 0)
            | (4 if (dil and dil["cby"] > 0 and not dil["cbh"]) else 0)
            | (8 if (dil and dil.get("cb_heavy")) else 0)
            | (16 if (dil and dil.get("r130", 0) >= 1) else 0)
        )
        rec = {
            "code": code,
            "name": name,
            "market": market,
            "mkt_s": "L" if market == "TWSE" else "O",
            "ind_code": ind_code,
            "ind_name": ind_name,
            "par_val": par_val,
            "par_label": par_label,
            "is_flex_par": is_flex_par,
            "major_split_badge": major_split_badge,
            "eff_shares": val_shares_now,
            "web_url": meta.get("web_url") or "",
            "biz": biz_txt,
            "close": sanitize_finite(cur_close, 2),
            "chg_pct": sanitize_finite(chg_pct, 2),
            "rs": int(rs_rating) if rs_rating is not None else None,
            "mcap_yi": river["mcap_yi"],
            "rev_m": rev_m,
            "seas": seas,
            "decum": decum,
            "latest_q": latest_q,
            "rates_dir": rates_dir,
            "river": river,
            "ref": ref_band,
            "risks": risks,
            "verdict": verdict,
            "verdict_i": VERDICT_CODE_TO_INT[verdict],
            "elite_leader": is_elite,
            "reasons": reasons,
            "seps": seps_list[:4],
            "sei": sei,
            "ss_code": ss_api_code,
            "dbs": dbs,
            "div": div_sum,
            "dil": dil,
            "dl_flag": dl_flag,
            "ths": stock_to_subs.get(code) or [],
            "dtw": dump_watch_map.get(code),
            "confs": (confs_by_code.get(code) or [])[:4],
            "transfers": (transfers_by_code.get(code) or [])[:5],
            "has_conf_recent": 1 if code in recent_conf_codes else 0,
            "annual": (ann_by_code.get(code) or [])[-4:],
            "pledge_info": pledge_map.get(code) or {},
        }
        records[code] = rec
        ind_peers.setdefault(ind_code, []).append(rec)

    # 第二階段：35 官方產業同業中位數 ＋ 25 細分動能次題材同業中位數
    ind_summary: dict[str, dict[str, Any]] = {}
    for ic, members in ind_peers.items():
        gms = [m["latest_q"]["gm"] for m in members if m["latest_q"].get("gm") is not None]
        y3s = [m["rev_m"]["yoy_3m"] for m in members if m["rev_m"].get("yoy_3m") is not None]
        pes = [m["river"]["cur_pe"] for m in members if m["river"].get("cur_pe") is not None and 0 < m["river"]["cur_pe"] <= 100]
        pbs = [m["river"]["cur_pb"] for m in members if m["river"].get("cur_pb") is not None and 0 < m["river"]["cur_pb"] <= 30]
        leaders = sorted(
            (m for m in members if m.get("mcap_yi") is not None),
            key=lambda x: x["mcap_yi"],
            reverse=True,
        )[:3]
        ind_summary[ic] = {
            "id": ic,
            "name": INDUSTRY_MAP.get(ic, "其他業"),
            "cnt": len(members),
            "med_gm": round(statistics.median(gms), 1) if gms else None,
            "med_yoy3m": round(statistics.median(y3s), 1) if y3s else None,
            "med_pe": round(statistics.median(pes), 1) if pes else None,
            "med_pb": round(statistics.median(pbs), 1) if pbs else None,
            "leaders": [[l["code"], l["name"], l["mcap_yi"], l["latest_q"].get("gm"), l["rev_m"].get("yoy_3m")] for l in leaders],
        }

    sub_summary: dict[str, dict[str, Any]] = {}
    for tid, sinfo in sub_meta.items():
        mem_recs = [records[c] for c in sinfo["members"] if c in records]
        gms = [m["latest_q"]["gm"] for m in mem_recs if m["latest_q"].get("gm") is not None]
        y3s = [m["rev_m"]["yoy_3m"] for m in mem_recs if m["rev_m"].get("yoy_3m") is not None]
        pes = [m["river"]["cur_pe"] for m in mem_recs if m["river"].get("cur_pe") is not None and 0 < m["river"]["cur_pe"] <= 100]
        top_mems = sorted(mem_recs, key=lambda x: (x["rs"] or 0, x["mcap_yi"] or 0), reverse=True)[:6]
        sub_summary[tid] = {
            "id": tid,
            "name": sinfo["name"],
            "desc": sinfo["desc"][:48],
            "s5": sinfo["s5"],
            "s20": sinfo["s20"],
            "chip": sinfo["chip"],
            "cnt": len(mem_recs),
            "med_gm": round(statistics.median(gms), 1) if gms else None,
            "med_yoy3m": round(statistics.median(y3s), 1) if y3s else None,
            "med_pe": round(statistics.median(pes), 1) if pes else None,
            "peers": [[m["code"], m["name"], m["verdict_i"], m["latest_q"].get("gm"), m["rev_m"].get("yoy_3m"), m["river"]["pctile"]] for m in top_mems],
        }

    # 第三階段：首頁欄式索引 data/fundamental_index.json（嚴格 < 450 KB raw；新增極簡短鍵 el）
    idx_cols = [
        "c", "n", "m", "i", "fx", "px", "chg", "mc", "rs",
        "vd", "ry", "rm", "y3", "acc", "hi", "nt",
        "gm", "om", "nm", "rd", "eps",
        "vm", "vn", "vp", "bm", "pl", "se", "cf",
        "ss", "db", "dl", "el",
    ]
    idx_rows: list[list[Any]] = []
    verdict_counts = {k: 0 for k in VERDICT_CODE_TO_INT}
    elite_cnt = 0
    deep_bs_cnt = 0
    cb_cnt = 0
    cb_heavy_cnt = 0
    cb_130_cnt = 0
    spo_cnt = 0
    for code in all_codes:
        r = records[code]
        verdict_counts[r["verdict"]] += 1
        if r["elite_leader"]:
            elite_cnt += 1
        db_code = r["dbs"]["c"] if r["dbs"] else 0
        if db_code:
            deep_bs_cnt += 1
        if r["dil"] and r["dil"]["cby"] > 0:
            cb_cnt += 1
        if r["dil"] and r["dil"].get("cb_heavy"):
            cb_heavy_cnt += 1
        if r["dil"] and r["dil"].get("r130", 0) >= 1:
            cb_130_cnt += 1
        if r["dil"] and r["dil"]["sph"]:
            spo_cnt += 1
        lq = r["latest_q"]
        rm = r["rev_m"]
        rv = r["river"]
        idx_rows.append([
            r["code"],
            r["name"],
            r["mkt_s"],
            r["ind_code"],
            1 if r["is_flex_par"] else 0,
            r["close"],
            r["chg_pct"],
            r["mcap_yi"],
            r["rs"],
            r["verdict_i"],
            sanitize_finite(rm["yoy"], 1),
            sanitize_finite(rm["mom"], 1),
            sanitize_finite(rm["yoy_3m"], 1),
            sanitize_finite(rm["accel"], 1),
            rm["hi_months"],
            rm["has_note"],
            sanitize_finite(lq.get("gm"), 1),
            sanitize_finite(lq.get("om"), 1),
            sanitize_finite(lq.get("nm"), 1),
            r["rates_dir"],
            sanitize_finite(lq.get("ttm_eps"), 2),
            VAL_MODE_SHORT[rv["mode"]],
            sanitize_finite(rv["cur"], 2),
            rv["pctile"],
            r["risks"]["bitmask"],
            sanitize_finite(r["risks"]["pledge_pct"], 1),
            1 if r["seps"] else 0,
            r["has_conf_recent"],
            r["ss_code"],
            db_code,
            r["dl_flag"],
            1 if r["elite_leader"] else 0,
        ])

    rev_notes_preview = {
        c: records[c]["rev_m"]["latest_note"][:65]
        for c in all_codes
        if records[c]["rev_m"]["hi_months"] >= 6 and records[c]["rev_m"]["latest_note"]
    }
    idx_subthemes = [
        {"id": tid, "n": v["name"], "s5": v["s5"], "s20": v["s20"], "c": v["cnt"]}
        for tid, v in sub_summary.items()
    ]

    index_payload = {
        "schema_version": 2,
        "num_buckets": NUM_BUCKETS,
        "updated_at": now_tw_iso(),
        "trade_date": trade_date,
        "rev_ym": latest_rev_ym_global,
        "fin_period": latest_q_global,
        "stock_count": len(all_codes),
        "biz_filled": sum(1 for c in all_codes if records[c]["biz"]),
        "pledge_ym": pledge_payload.get("ym") or "",
        "freshness": freshness,
        "pulse_banner": pulse_banner,
        "subthemes": idx_subthemes,
        "stats": {
            **verdict_counts,
            "elite_leader": elite_cnt,
            "self_eps_cnt": len(seps_checked_all),
            "insider_sell_cnt": sum(1 for t in transfers if t.get("is_sell")),
            "high_pledge_cnt": sum(1 for c in all_codes if records[c]["risks"]["pledge_pct"] >= 50),
            "conf_recent_cnt": len(recent_conf_codes),
            "deep_bs_cnt": deep_bs_cnt,
            "deep_bs_bull_cnt": sum(1 for c in all_codes if records[c]["dbs"] and records[c]["dbs"]["c"] == 1),
            "deep_bs_red_cnt": sum(1 for c in all_codes if records[c]["dbs"] and records[c]["dbs"]["c"] == 3),
            "cb_cnt": cb_cnt,
            "cb_hot_cnt": len(active_cb_hot_feed),
            "cb_heavy_cnt": cb_heavy_cnt,
            "cb_130_cnt": cb_130_cnt,
            "spo_cnt": spo_cnt,
        },
        "industries": sorted(
            ({"id": k, "name": v["name"], "cnt": v["cnt"]} for k, v in ind_summary.items()),
            key=lambda x: x["id"],
        ),
        "rev_notes": rev_notes_preview,
        "cols": idx_cols,
        "rows": idx_rows,
    }
    # 體積保護：若 rev_notes_preview 過大則逐級收緊
    for min_hi, max_len in ((12, 42), (24, 34), (36, 26), (999, 0)):
        idx_bytes = len(json.dumps(index_payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8"))
        if idx_bytes < LIMIT_INDEX_BYTES:
            break
        index_payload["rev_notes"] = {
            c: records[c]["rev_m"]["latest_note"][:max_len]
            for c in all_codes
            if max_len > 0 and records[c]["rev_m"]["hi_months"] >= min_hi and records[c]["rev_m"]["latest_note"]
        }
    index_written, index_size = atomic_write_if_changed(out_dir / "fundamental_index.json", index_payload)
    assert index_size < LIMIT_INDEX_BYTES, f"fundamental_index.json 超過 450 KB: {index_size}"

    # 第四階段：跨站唯讀 API v2.0 data/api/fundamental_api.json（100% 向下相容前 5 欄，嚴格 < 50 KB）
    ruler_digit = {"PE": 0, "PB": 1, "PSR": 2}
    api_s: dict[str, list[Any]] = {}
    for code in all_codes:
        r = records[code]
        vm_code = r["verdict_i"] * 10 + ruler_digit[r["river"]["mode"]]
        vp = r["river"]["pctile"]
        ry = int(round(r["rev_m"]["yoy"])) if r["rev_m"]["yoy"] is not None else None
        if ry is not None:
            ry = max(-999, min(9999, ry))
        db_bits = (r["dbs"]["c"] if r["dbs"] else 0) & 0x3
        cb_bit = 4 if (r["dil"] and r["dil"]["cby"] > 0) else 0
        spo_bit = 8 if (r["dil"] and r["dil"]["sph"]) else 0
        ss_bits = (r["ss_code"] & 0x3) << 4
        seas_bits = (r["seas"]["s"] & 0x3) << 6
        fl = db_bits | cb_bit | spo_bit | ss_bits | seas_bits
        api_s[code] = [vm_code, vp, r["risks"]["bitmask"], ry, fl]
    api_payload = {
        "schema_version": 2,
        "updated_at": now_tw_iso(),
        "trade_date": trade_date,
        "rev_ym": latest_rev_ym_global,
        "fin_period": latest_q_global,
        "encoding": "vm=verdict*10+ruler; rm=bitmask(1=cash,2=purity,4=pledge,8=sell,16=pressure); fl=db(0..1:1=bull,2=ok,3=stuff)|cb(4)|spo(8)|seps(4..5:1=beat,2=ok,3=miss)|seas(6..7:1=hi,2=lo)",
        "cols": ["vm", "vp", "rm", "ry", "fl"],
        "s": api_s,
    }
    api_written, api_size = atomic_write_if_changed(out_dir / "api" / "fundamental_api.json", api_payload)
    assert api_size < LIMIT_API_BYTES, f"fundamental_api.json 超過 50 KB: {api_size}"

    # 第五階段：速報動態檔 v2.1 data/alerts_feed.json（< 120 KB raw）
    conf_feed = []
    conf_cut_lo = (ref_dt - timedelta(days=30)).isoformat()
    conf_cut_hi = (ref_dt + timedelta(days=45)).isoformat()
    for cf in confs:
        d = cf.get("date") or ""
        if conf_cut_lo <= d <= conf_cut_hi:
            c = cf["code"]
            rec_c = records.get(c)
            conf_feed.append({
                "c": c,
                "n": cf.get("name") or (rec_c["name"] if rec_c else c),
                "d": d,
                "t": cf.get("time", ""),
                "topic": (cf.get("topic") or "")[:90],
                "pdf": cf.get("pdf_url", ""),
                "vid": cf.get("video_url", ""),
                "ir": cf.get("ir_url", ""),
                "vd": rec_c["verdict_i"] if rec_c else 3,
                "bm": rec_c["risks"]["bitmask"] if rec_c else 0,
            })
    conf_feed.sort(key=lambda x: (1 if x["d"] >= ref_date_str else 0, x["d"], 1 if x["pdf"] else 0), reverse=True)
    conf_feed = conf_feed[:140]

    sell_feed = [
        {
            "d": t["date"],
            "c": t["code"],
            "n": t.get("name") or (records[t["code"]]["name"] if t["code"] in records else t["code"]),
            "role": t.get("role", ""),
            "person": t.get("person", ""),
            "method": t.get("method", ""),
            "lots": t.get("lots", 0),
            "period": t.get("period", ""),
            "vd": records[t["code"]]["verdict_i"] if t["code"] in records else 3,
        }
        for t in transfers
        if t.get("is_sell")
    ][:100]

    seps_feed = []
    for s in seps_checked_all[:100]:
        c = s["code"]
        rc = records.get(c)
        last_q_eps_v = None
        last_q_key_v = ""
        if rc and rc["decum"]["quarters"]:
            last_q_eps_v = rc["decum"]["quarters"][-1].get("eps")
            last_q_key_v = rc["decum"]["quarters"][-1].get("q", "")
        sm = int(s.get("span_months") or 1)
        s_tag, est_q = classify_self_eps_surprise(s.get("eps"), last_q_eps_v, span_months=sm)
        se_entry: dict[str, Any] = {
            **s,
            "est_q_eps": sanitize_finite(est_q, 2),
            "last_q_eps": sanitize_finite(last_q_eps_v, 2),
            "last_q_key": last_q_key_v,
            "surprise_tag": s_tag,
            "vd": rc["verdict_i"] if rc else 3,
            "bm": rc["risks"]["bitmask"] if rc else 0,
            "ind": rc["ind_code"] if rc else "20",
        }
        if rc and rc.get("sei"):
            se_entry["sei"] = rc["sei"]
        seps_feed.append(se_entry)

    active_cb_hot_feed.sort(
        key=lambda x: (x.get("r130", 0), x.get("hvy", 0), x["dil"] or 0, x["yi"] or 0),
        reverse=True,
    )
    upcoming_spo_feed.sort(key=lambda x: (0 if x["days"] >= 0 else 1, abs(x["days"])))

    alerts_payload = {
        "schema_version": 2,
        "updated_at": now_tw_iso(),
        "trade_date": trade_date,
        "self_eps": seps_feed,
        "insider_sells": sell_feed,
        "conferences": conf_feed,
        "upcoming_spo": upcoming_spo_feed[:35],
        "active_cb_hot": active_cb_hot_feed[:45],
    }
    while True:
        al_sz = len(json.dumps(alerts_payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8"))
        if al_sz < LIMIT_ALERTS_BYTES:
            break
        if len(alerts_payload["conferences"]) > 40:
            alerts_payload["conferences"] = alerts_payload["conferences"][:-20]
        elif len(alerts_payload["insider_sells"]) > 40:
            alerts_payload["insider_sells"] = alerts_payload["insider_sells"][:-20]
        else:
            alerts_payload["self_eps"] = alerts_payload["self_eps"][:-10]
            if len(alerts_payload["self_eps"]) <= 20:
                break
    alerts_written, alerts_size = atomic_write_if_changed(out_dir / "alerts_feed.json", alerts_payload)
    assert alerts_size < LIMIT_ALERTS_BYTES, f"alerts_feed.json 超過 120 KB: {alerts_size}"

    # 第六階段：307 個質數分桶 data/buckets/{000..306}.json（單桶嚴格 < 120 KB raw）
    def _compact_num(x: Any) -> Any:
        if isinstance(x, float):
            if not math.isfinite(x):
                return None
            if x.is_integer():
                return int(x)
            return x
        return x

    buckets_written = 0
    max_bucket_size = 0
    total_bucket_bytes = 0
    removed_stray = 0
    if update_buckets == "always":
        river_dates_short = [d[2:].replace("-", "") for d in week_dates]
        grouped: dict[int, dict[str, dict[str, Any]]] = {i: {} for i in range(NUM_BUCKETS)}
        for code in all_codes:
            r = records[code]
            bid = bucket_id_for_code(code, NUM_BUCKETS)
            sq_compact = [
                [
                    q["q"],
                    _compact_num(q["rev"]),
                    _compact_num(round(q["gm"], 1) if q["gm"] is not None else None),
                    _compact_num(round(q["om"], 1) if q["om"] is not None else None),
                    _compact_num(round(q["nm"], 1) if q["nm"] is not None else None),
                    _compact_num(q["eps"]),
                    _compact_num(q["ocf"]),
                    _compact_num(q["icf"]),
                    _compact_num(q["bvps"]),
                    _compact_num(round(q["debt_r"], 1) if q["debt_r"] is not None else None),
                    _compact_num(round(q["curr_r"], 0) if q["curr_r"] is not None else None),
                    1 if q["eps_restated"] else 0,
                ]
                for q in r["decum"]["quarters"][-16:]
            ]
            raw_pts = r["river"]["points"][-214:]
            sampled = raw_pts[::2]
            if raw_pts and (not sampled or sampled[-1][0] != raw_pts[-1][0]):
                sampled.append(raw_pts[-1])
            river_pts_col = [
                [p[0] for p in sampled],
                [_compact_num(round(p[2], 1)) if p[2] is not None else None for p in sampled],
                [_compact_num(round(p[3], 1)) if p[3] is not None else None for p in sampled],
                [_compact_num(round(p[4], 1)) if p[4] is not None else None for p in sampled],
            ]
            rev_compact = [
                [rv[0], _compact_num(rv[1]), _compact_num(round(rv[2], 1) if rv[2] is not None else None), _compact_num(round(rv[3], 1) if rv[3] is not None else None)]
                for rv in r["rev_m"]["series_48m"]
            ]
            rn_compact = [[ym_s, txt[:110]] for ym_s, txt in r["rev_m"]["notes_12m"][:5]]
            item_obj: dict[str, Any] = {
                "c": code,
                "n": r["name"],
                "m": r["market"],
                "ic": r["ind_code"],
                "in": r["ind_name"],
                "par": _compact_num(r["par_val"]),
                "par_l": r["par_label"],
                "fx": 1 if r["is_flex_par"] else 0,
                "sh": r["eff_shares"],
                "mc": _compact_num(r["mcap_yi"]),
                "px": _compact_num(r["close"]),
                "chg": _compact_num(r["chg_pct"]),
                "rs": r["rs"],
                "web": r["web_url"],
                "biz": r["biz"][:160],
                "vd": r["verdict"],
                "vd_l": VERDICT_LABEL[r["verdict"]],
                "rsn": r["reasons"],
                "spl": 1 if r["major_split_badge"] else 0,
                "rev": rev_compact,
                "rn": rn_compact,
                "seas": r["seas"],
                "rm": {
                    "ym": r["rev_m"]["ym"],
                    "yoy": _compact_num(r["rev_m"]["yoy"]),
                    "mom": _compact_num(r["rev_m"]["mom"]),
                    "y3": _compact_num(r["rev_m"]["yoy_3m"]),
                    "y12": _compact_num(r["rev_m"]["yoy_12m"]),
                    "acc": _compact_num(r["rev_m"]["accel"]),
                    "hi": r["rev_m"]["hi_months"],
                    "cy": _compact_num(r["rev_m"]["cum_yoy"]),
                },
                "q": sq_compact,
                "q_ttm": {
                    "qk": r["latest_q"].get("qk", ""),
                    "eps": _compact_num(r["latest_q"].get("ttm_eps")),
                    "rev": _compact_num(r["latest_q"].get("ttm_rev")),
                    "op": _compact_num(r["latest_q"].get("ttm_op")),
                    "ni_p": _compact_num(r["latest_q"].get("ttm_ni_p")),
                    "ocf": _compact_num(r["latest_q"].get("ttm_ocf")),
                    "icf": _compact_num(r["latest_q"].get("ttm_icf")),
                    "bvps": _compact_num(r["latest_q"].get("bvps")),
                    "cash": _compact_num(r["latest_q"].get("cash_end")),
                    "gm": _compact_num(r["latest_q"].get("gm")),
                    "om": _compact_num(r["latest_q"].get("om")),
                    "nm": _compact_num(r["latest_q"].get("nm")),
                },
                "ann": r["annual"][-2:],
                "val": {
                    "mode": r["river"]["mode"],
                    "cur": _compact_num(r["river"]["cur"]),
                    "pe": _compact_num(r["river"]["cur_pe"]),
                    "pb": _compact_num(r["river"]["cur_pb"]),
                    "psr": _compact_num(r["river"]["cur_psr"]),
                    "ope": _compact_num(r["river"]["off_pe"]),
                    "opb": _compact_num(r["river"]["off_pb"]),
                    "pct": r["river"]["pctile"],
                    "zone": r["river"]["zone"],
                    "why": r["river"]["switch_reason"],
                    "hw": r["river"]["hist_weeks"],
                    "ptl": r["river"]["ptl"],
                    "b": r["river"]["bands"],
                    "ptsc": river_pts_col,
                },
                "rk": {
                    "bm": r["risks"]["bitmask"],
                    "cash": r["risks"]["cash"],
                    "pur": r["risks"]["purity"],
                    "gov": r["risks"]["gov"],
                    "pre": r["risks"]["pressure"],
                },
                "pl": r["pledge_info"],
                "tr": r["transfers"][:3],
                "cf": r["confs"][:3],
                "se": r["seps"][:3],
            }
            if r["elite_leader"]:
                item_obj["el"] = 1
            if r["sei"]:
                item_obj["sei"] = r["sei"]
            if r["ref"]:
                item_obj["ref"] = r["ref"]
            if r["dbs"]:
                dbs_obj = r["dbs"]
                if dbs_obj.get("cls") == "C":
                    item_obj["dbs"] = {
                        "c": 0,
                        "cls": "C",
                        "qk": dbs_obj.get("qk", ""),
                        "l": dbs_obj["l"],
                        "d": dbs_obj["d"],
                    }
                else:
                    item_obj["dbs"] = dbs_obj
            if r["div"]:
                item_obj["div"] = r["div"]
            if r["dil"]:
                item_obj["dil"] = r["dil"]
            if r["ths"]:
                item_obj["ths"] = r["ths"]
            if r["dtw"]:
                item_obj["dtw"] = r["dtw"]
            grouped[bid][code] = item_obj

        buckets_dir = out_dir / "buckets"
        buckets_dir.mkdir(parents=True, exist_ok=True)
        valid_names = {f"{i:03d}.json" for i in range(NUM_BUCKETS)}
        for bid in range(NUM_BUCKETS):
            used_ics = {v["ic"] for v in grouped[bid].values()}
            bucket_peers = {ic: ind_summary[ic] for ic in used_ics if ic in ind_summary}
            used_tids = {tid for v in grouped[bid].values() for tid in (v.get("ths") or [])}
            bucket_subs = {tid: sub_summary[tid] for tid in used_tids if tid in sub_summary}
            b_obj: dict[str, Any] = {
                "v": 2,
                "rd": river_dates_short,
                "peers": bucket_peers,
                "s": grouped[bid],
            }
            if bucket_subs:
                b_obj["subthemes"] = bucket_subs
            w_flag, b_sz = atomic_write_if_changed(buckets_dir / f"{bid:03d}.json", b_obj)
            if w_flag:
                buckets_written += 1
            total_bucket_bytes += b_sz
            if b_sz > max_bucket_size:
                max_bucket_size = b_sz
            assert b_sz < LIMIT_BUCKET_BYTES, f"bucket {bid:03d}.json 超過 120 KB: {b_sz}"

        # 自動清理舊分桶殘留（如 200 桶升級 307 桶後不會有殘留檔）
        for p in buckets_dir.glob("*.json"):
            if p.name not in valid_names:
                p.unlink()
                removed_stray += 1

    summary = {
        "stocks": len(all_codes),
        "num_buckets": NUM_BUCKETS,
        "index_bytes": index_size,
        "index_written": index_written,
        "api_bytes": api_size,
        "api_written": api_written,
        "alerts_bytes": alerts_size,
        "alerts_written": alerts_written,
        "buckets_written": buckets_written,
        "removed_stray_buckets": removed_stray,
        "max_bucket_bytes": max_bucket_size,
        "total_bucket_bytes": total_bucket_bytes,
        "strong_growth": verdict_counts["strong_growth"],
        "elite_leader": elite_cnt,
        "deep_bs_cnt": deep_bs_cnt,
        "cb_cnt": cb_cnt,
        "cb_heavy_cnt": cb_heavy_cnt,
        "cb_130_cnt": cb_130_cnt,
        "spo_cnt": spo_cnt,
    }
    print(
        f"[build] 完成 v2.1：{len(all_codes)} 檔 (strong_growth={verdict_counts['strong_growth']}, elite_leader={elite_cnt}, "
        f"dbs={deep_bs_cnt}, cb={cb_cnt}, cb_heavy={cb_heavy_cnt}, cb_130={cb_130_cnt}, spo={spo_cnt}) | "
        f"index={index_size/1024:.1f}KB (limit 450) | "
        f"api={api_size/1024:.1f}KB (limit 50) | "
        f"alerts={alerts_size/1024:.1f}KB (limit 120) | "
        f"{NUM_BUCKETS} buckets written={buckets_written} stray_del={removed_stray} max={max_bucket_size/1024:.1f}KB (limit 120) "
        f"total={total_bucket_bytes/1024/1024:.2f}MB"
    )
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description="建置 tw-fundamental-lab v2.1 靜態分層 JSON 資料檔")
    ap.add_argument("--raw-dir", default="data/raw")
    ap.add_argument("--lab-dir", default="/tmp/_ext/lab", help="tw-backtest-lab 本地目錄（唯讀）")
    ap.add_argument("--screener-dir", default="", help="tw-stock-screener 本地目錄（唯讀）")
    ap.add_argument("--pulse-dir", default="", help="tw-macro-pulse 本地目錄（唯讀）")
    ap.add_argument("--out-dir", default="data")
    ap.add_argument("--update-buckets", choices=("always", "never"), default="always")
    args = ap.parse_args()

    sc_dir = Path(args.screener_dir) if args.screener_dir else None
    pl_dir = Path(args.pulse_dir) if args.pulse_dir else None
    build_all(
        Path(args.raw_dir),
        Path(args.lab_dir),
        sc_dir,
        Path(args.out_dir),
        update_buckets=args.update_buckets,
        pulse_dir=pl_dir,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
