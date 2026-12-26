"""量化基本面翻譯引擎與靜態分層資料產生器（tw-fundamental-lab v1.1）。

功能：
1. 單季財報金額相減拆解 + 自動偵測跨分割/面額變更/巨量配股（絕不產生假虧損 EPS）。
2. 零前視偏差台灣法定財報公告遞延日（Q1->5/15、Q2->8/14、Q3->11/14、Q4->3/31、營收->次月10日）。
3. 點時市值法 4 年每週 PE / PB / PSR 估值河流 + 自動尺規切換與 4 色溫度計。
4. 白話定性引擎（真業績助攻 / 轉機翻揚 / 穩健一般 / 高檔鈍化 / 純籌碼空氣局）。
5. 四盞白話排雷燈（真金白銀現金流/跑道、本業純度、董監設質與內部人賣股、財務壓力與週轉）。
6. 嚴格體積硬紅線：index < 450 KB、每桶 < 150 KB、alerts < 120 KB、api < 50 KB、無 NaN/Inf。
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import statistics
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from common import (
    FINANCIAL_INDUSTRY_CODES,
    INDUSTRY_MAP,
    PB_FORCED_INDUSTRY_CODES,
    atomic_write_if_changed,
    bucket_id_for_code,
    is_common_stock_code,
    load_gz_json,
    load_json,
    now_tw_iso,
    sanitize_finite,
)

# 體積硬紅線（raw UTF-8 bytes）
LIMIT_INDEX_BYTES = 450 * 1024
LIMIT_BUCKET_BYTES = 150 * 1024
LIMIT_ALERTS_BYTES = 120 * 1024
LIMIT_API_BYTES = 50 * 1024

NUM_BUCKETS = 200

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
) -> tuple[list[str], dict[str, dict[str, float]], dict[str, list[tuple[str, float]]], dict[str, tuple[str, float]]]:
    """讀取 tw-backtest-lab 近 50 個月壓縮日 K 與 corp_actions.json。

    回傳：
    - week_dates: 排序之每週最後交易日清單 YYYY-MM-DD
    - weekly_closes: {code: {date: raw_close}}
    - split_factors: {code: [(date, share_multiplier), ...]}
      （share_multiplier > 1 代表拆股/配股；< 1 代表減資換股）
    - latest_close: {code: (date, close)}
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
) -> dict[str, Any]:
    """計算點時市值法 4 年每週 PE / PB / PSR 河流與自動尺規切換。"""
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
        eff_sh = _effective_shares_at(d_str, q_rec, split_list, effective_shares_now)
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

    # 計算當前最新估值（使用最新已公告財報與最新股價/流通普通股數）
    cur_mcap_k = (cur_close * effective_shares_now / 1000.0) if (cur_close and effective_shares_now > 0) else 0.0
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
        "bands": {
            "PE": _band_stats(pe_hist) if len(pe_hist) >= 26 else None,
            "PB": _band_stats(pb_hist) if len(pb_hist) >= 26 else None,
            "PSR": _band_stats(psr_hist) if len(psr_hist) >= 26 else None,
        },
        "points": points,
    }


# ---------------------------------------------------------------------------
# 月營收動能指標計算
# ---------------------------------------------------------------------------

def compute_revenue_metrics(rev_by_ym: dict[str, list[Any]]) -> dict[str, Any]:
    """計算最新月 YoY/MoM、近 3 月均 YoY、近 12 月均 YoY、加速度與創幾月新高。"""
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

    yoy_3m_vals = [rev_by_ym[k][2] for k in yms[-3:] if rev_by_ym[k][2] is not None]
    yoy_12m_vals = [rev_by_ym[k][2] for k in yms[-12:] if rev_by_ym[k][2] is not None]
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


# ---------------------------------------------------------------------------
# 注意股單月自結 EPS 驚喜度分類（v1.1）
# ---------------------------------------------------------------------------

def classify_self_eps_surprise(
    self_eps: float | None,
    last_q_eps: float | None,
) -> tuple[str, float | None]:
    """比對單月自結 EPS 與上季單季還原 EPS，產出 3 秒白話驚喜標籤。"""
    if self_eps is None:
        return ("", None)
    est_q = round(self_eps * 3.0, 2)
    if self_eps <= 0:
        if last_q_eps is not None and last_q_eps > 0:
            return ("🚨 由盈轉虧小心見光死", est_q)
        return ("⚠️ 單月自結虧損", est_q)
    if last_q_eps is not None and last_q_eps > 0 and self_eps >= last_q_eps * 0.7:
        return ("🚀 單月爆表（1月抵上季！）", est_q)
    if last_q_eps is not None and last_q_eps > 0 and self_eps * 3.0 >= last_q_eps * 1.25:
        return ("🔥 優於上季節奏", est_q)
    if last_q_eps is not None and last_q_eps <= 0 and self_eps > 0:
        return ("🌱 單月自結轉盈", est_q)
    if last_q_eps is not None and last_q_eps > 0 and self_eps * 3.0 < last_q_eps * 0.55:
        return ("📉 低於上季節奏", est_q)
    return ("⚖️ 符合上季水準", est_q)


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
# 白話定性引擎（真業績助攻 / 轉機翻揚 / 高檔鈍化 / 純籌碼空氣局 / 穩健一般）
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
) -> tuple[str, list[str]]:
    """依據月營收加速度、單季三率/獲利、排雷紅燈與自結 EPS 給出白話定性與 3 句理由（v1.1 嚴格校準）。"""
    yoy_3m = rev_m.get("yoy_3m")
    lat_yoy = rev_m.get("yoy")
    cum_yoy = rev_m.get("cum_yoy")
    lat_rev_k = rev_m.get("rev_k")
    accel = rev_m.get("accel")
    hi_m = int(rev_m.get("hi_months") or 0)
    ttm_nip = latest_q.get("ttm_ni_p")
    ttm_op = latest_q.get("ttm_op")
    lat_q_nip = latest_q.get("ni_p") if latest_q.get("ni_p") is not None else (sq_list[-1].get("ni_p") if sq_list else None)
    pctile = river.get("pctile")

    is_construction = ind_code == "14"
    is_holding = (ind_code in FINANCIAL_INDUSTRY_CODES) or name.endswith(("投控", "金控", "金"))

    # 近 2 季單季毛利/營益率是否季增或連 2 季下滑
    margin_up = False
    margin_down_2 = False
    if len(sq_list) >= 2:
        q_cur, q_prev = sq_list[-1], sq_list[-2]
        if (q_cur.get("gm") is not None and q_prev.get("gm") is not None and q_cur["gm"] > q_prev["gm"]) or (
            q_cur.get("om") is not None and q_prev.get("om") is not None and q_cur["om"] > q_prev["om"]
        ):
            margin_up = True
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
    # 1. 🔥 真業績助攻（v1.1 嚴格硬門檻：獲利底線＋實質營收規模與成長＋動能/毛利＋無重大紅燈）
    profit_ok = (
        (ttm_nip is not None and ttm_nip > 0)
        and (lat_q_nip is not None and lat_q_nip > 0)
        and (is_holding or (ttm_op is not None and ttm_op > 0))
    )
    rev_size_ok = lat_rev_k is not None and lat_rev_k >= 50_000
    if is_construction:
        rev_grow_ok = (
            (cum_yoy is not None and cum_yoy >= 25.0)
            and (yoy_3m is not None and yoy_3m >= 20.0)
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
        if margin_up and sq_list and sq_list[-1].get("gm") is not None:
            reasons.append(f"最新單季毛利率 {sq_list[-1]['gm']:.1f}% 較前季擴張，且本業與近 4 季皆獲利")
        elif is_holding:
            reasons.append("近 4 季與最新單季皆維持獲利，業績底氣紮實")
        else:
            reasons.append("近 4 季本業營業利益與最新單季皆賺錢，非空氣局題材")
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
            reasons.append(f"注意股速報顯示 {s0['period']} 單月自結 EPS 已轉正為 {s0['eps']} 元")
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
        reasons.append(f"目前估值位階約 {river['pctile']}%（{river['zone']}），未見極端泡沫或爆發")
    if not reasons:
        reasons.append("財報與營收資料尚在累積中，建議搭配籌碼與價量結構綜合判讀。")
    return "steady", reasons[:3]


# ---------------------------------------------------------------------------
# 主建置流程
# ---------------------------------------------------------------------------

def build_all(
    raw_dir: Path,
    lab_dir: Path,
    screener_dir: Path | None,
    out_dir: Path,
    update_buckets: str = "always",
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

    # 選股主站唯讀即時股價/漲跌幅/RS
    screener_map: dict[str, dict[str, Any]] = {}
    trade_date = daily_val.get("twse_date") or daily_val.get("tpex_date") or ""
    if screener_dir and (screener_dir / "data" / "stocks.json").exists():
        sj = load_json(screener_dir / "data" / "stocks.json", default={}) or {}
        trade_date = sj.get("trade_date") or trade_date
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

    seps_by_code: dict[str, list[dict[str, Any]]] = {}
    for se in self_eps_all:
        c = se.get("code")
        if is_common_stock_code(c):
            seps_by_code.setdefault(c, []).append(se)

    # 讀取 tw-backtest-lab 4+ 年每週股價與分割/減資事件
    print("[build] 載入 tw-backtest-lab 歷史日 K 與 corp_actions.json...")
    week_dates, weekly_closes, split_factors, lab_latest = load_lab_weekly_and_splits(lab_dir, months_back=50)
    print(f"[build] 已載入 {len(week_dates)} 週（{week_dates[0] if week_dates else '-'} ~ {week_dates[-1] if week_dates else '-'}），涵蓋 {len(weekly_closes)} 檔")

    # 股票宇宙：排除 00* ETF，取有基本資料或有財報營收之一般上市櫃股票
    all_codes = sorted(c for c in meta_map.keys() if is_common_stock_code(c))
    if not all_codes:
        all_codes = sorted(c for c in (set(rev_by_code) | set(is_by_code)) if is_common_stock_code(c))

    # 第一階段：逐檔計算核心基本面指標
    records: dict[str, dict[str, Any]] = {}
    ind_peers: dict[str, list[dict[str, Any]]] = {}
    latest_rev_ym_global = max(rev_months.keys()) if rev_months else ""
    latest_q_global = max(fin_quarters.keys()) if fin_quarters else ""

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
        par_val = meta.get("par_val", 10.0)
        par_label = meta.get("par_label", "10元")
        issue_shares = int(meta.get("issue_shares") or 0)

        # 最新收盤價優先序：screener -> BWIBBU_d -> lab latest
        cur_close = sc.get("close") or dv.get("close") or (lab_latest.get(code)[1] if code in lab_latest else None)
        chg_pct = sc.get("changePct")
        rs_rating = sc.get("rsRating")

        # 取得最新季庫藏股數以計算精準流通普通股數
        code_bs = bs_by_code.get(code) or {}
        treasury_now = 0
        if code_bs:
            lat_bs_r = code_bs[max(code_bs.keys())]
            treasury_now = int(lat_bs_r[9] or 0)
        eff_shares_now = max(0, issue_shares - treasury_now)

        decum = decumulate_stock_quarters(
            is_by_code.get(code) or {},
            code_bs,
            cf_by_code.get(code) or {},
            eff_shares_now,
            is_fin,
        )
        sq_list = decum["quarters"]
        latest_q = decum["latest_ttm"]

        rev_m = compute_revenue_metrics(rev_by_code.get(code) or {})
        river = build_valuation_river(
            code,
            ind_code,
            week_dates,
            weekly_closes.get(code) or {},
            split_factors.get(code) or [],
            decum["by_key"],
            latest_q,
            rev_by_code.get(code) or {},
            cur_close,
            eff_shares_now,
            official_pe=dv.get("pe") or sc.get("pe"),
            official_pb=dv.get("pb") or sc.get("pb"),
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
            s_tag, _est_q = classify_self_eps_surprise(s_item.get("eps"), last_q_eps_val)
            seps_list.append({
                **s_item,
                "last_q_eps": sanitize_finite(last_q_eps_val, 2),
                "last_q_key": last_q_key_val,
                "surprise_tag": s_tag,
            })

        verdict, reasons = classify_verdict(
            rev_m,
            sq_list,
            latest_q,
            river,
            seps_list,
            ind_code=ind_code,
            name=name,
            risks=risks,
        )

        # 精準化 UI 分割/大配股還原徽章（v1.1）：僅於彈性面額、近 16 季單季股本跳變 >20%、
        # 或近 4 年視窗內 split_factors 偵測到單次跳空分割/大配股/減資事件時顯示
        major_split_badge = bool(is_flex_par)
        if not major_split_badge and week_dates:
            w_start = week_dates[0]
            for ev_d, fac in (split_factors.get(code) or []):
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

        # 三率方向（最新 1 季 vs 前 1 季：1=三率三升, -1=三率三降, 0=分歧或無）
        rates_dir = 0
        if not is_fin and len(sq_list) >= 2:
            a, b = sq_list[-2], sq_list[-1]
            if all(a.get(k) is not None and b.get(k) is not None for k in ("gm", "om", "nm")):
                if b["gm"] > a["gm"] and b["om"] > a["om"] and b["nm"] > a["nm"]:
                    rates_dir = 1
                elif b["gm"] < a["gm"] and b["om"] < a["om"] and b["nm"] < a["nm"]:
                    rates_dir = -1

        biz_txt = (biz_profiles.get(code) or {}).get("biz") or ""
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
            "eff_shares": eff_shares_now,
            "web_url": meta.get("web_url") or "",
            "biz": biz_txt,
            "close": sanitize_finite(cur_close, 2),
            "chg_pct": sanitize_finite(chg_pct, 2),
            "rs": int(rs_rating) if rs_rating is not None else None,
            "mcap_yi": river["mcap_yi"],
            "rev_m": rev_m,
            "decum": decum,
            "latest_q": latest_q,
            "rates_dir": rates_dir,
            "river": river,
            "risks": risks,
            "verdict": verdict,
            "verdict_i": VERDICT_CODE_TO_INT[verdict],
            "reasons": reasons,
            "seps": seps_list[:4],
            "confs": (confs_by_code.get(code) or [])[:4],
            "transfers": (transfers_by_code.get(code) or [])[:5],
            "has_conf_recent": 1 if code in recent_conf_codes else 0,
            "annual": (ann_by_code.get(code) or [])[-4:],
            "pledge_info": pledge_map.get(code) or {},
        }
        records[code] = rec
        ind_peers.setdefault(ind_code, []).append(rec)

    # 第二階段：計算 35 產業同業中位數與市值前 3 大龍頭
    ind_summary: dict[str, dict[str, Any]] = {}
    for ic, members in ind_peers.items():
        gms = [m["latest_q"]["gm"] for m in members if m["latest_q"].get("gm") is not None]
        y3s = [m["rev_m"]["yoy_3m"] for m in members if m["rev_m"].get("yoy_3m") is not None]
        pes = [m["river"]["cur_pe"] for m in members if m["river"].get("cur_pe") is not None and 0 < m["river"]["cur_pe"] <= 100]
        pbs = [m["river"]["cur_pb"] for m in members if m["river"]["cur_pb"] is not None and 0 < m["river"]["cur_pb"] <= 30]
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

    # 第三階段：建置首頁欄式索引 data/fundamental_index.json（嚴格 < 450 KB raw）
    # 保持欄位緊湊以留足安全體積餘裕
    idx_cols = [
        "c", "n", "m", "i", "fx", "px", "chg", "mc", "rs",
        "vd", "ry", "rm", "y3", "acc", "hi", "nt",
        "gm", "om", "nm", "rd", "eps",
        "vm", "vn", "vp", "bm", "pl", "se", "cf",
    ]
    idx_rows: list[list[Any]] = []
    verdict_counts = {k: 0 for k in VERDICT_CODE_TO_INT}
    for code in all_codes:
        r = records[code]
        verdict_counts[r["verdict"]] += 1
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
        ])

    rev_notes_preview = {
        c: records[c]["rev_m"]["latest_note"][:70]
        for c in all_codes
        if records[c]["rev_m"]["hi_months"] >= 6 and records[c]["rev_m"]["latest_note"]
    }

    index_payload = {
        "schema_version": 1,
        "updated_at": now_tw_iso(),
        "trade_date": trade_date,
        "rev_ym": latest_rev_ym_global,
        "fin_period": latest_q_global,
        "stock_count": len(all_codes),
        "biz_filled": sum(1 for c in all_codes if records[c]["biz"]),
        "pledge_ym": pledge_payload.get("ym") or "",
        "stats": {
            **verdict_counts,
            "self_eps_cnt": len(self_eps_all),
            "insider_sell_cnt": sum(1 for t in transfers if t.get("is_sell")),
            "high_pledge_cnt": sum(1 for c in all_codes if records[c]["risks"]["pledge_pct"] >= 50),
            "conf_recent_cnt": len(recent_conf_codes),
        },
        "industries": sorted(
            ({"id": k, "name": v["name"], "cnt": v["cnt"]} for k, v in ind_summary.items()),
            key=lambda x: x["id"],
        ),
        "rev_notes": rev_notes_preview,
        "cols": idx_cols,
        "rows": idx_rows,
    }
    # 體積保護：若 rev_notes_preview 過大則優先保留創高 >= 12 個月者
    idx_bytes = len(json.dumps(index_payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8"))
    if idx_bytes >= LIMIT_INDEX_BYTES:
        index_payload["rev_notes"] = {
            c: records[c]["rev_m"]["latest_note"][:45]
            for c in all_codes
            if records[c]["rev_m"]["hi_months"] >= 12 and records[c]["rev_m"]["latest_note"]
        }
        idx_bytes = len(json.dumps(index_payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8"))
    if idx_bytes >= LIMIT_INDEX_BYTES:
        # 極端備援：縮減為創高 >= 24 個月
        index_payload["rev_notes"] = {
            c: records[c]["rev_m"]["latest_note"][:36]
            for c in all_codes
            if records[c]["rev_m"]["hi_months"] >= 24 and records[c]["rev_m"]["latest_note"]
        }
        idx_bytes = len(json.dumps(index_payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8"))
    index_written, index_size = atomic_write_if_changed(out_dir / "fundamental_index.json", index_payload)
    assert index_size < LIMIT_INDEX_BYTES, f"fundamental_index.json 超過 450 KB: {index_size}"

    # 第四階段：跨站唯讀生態系 API data/api/fundamental_api.json（嚴格 < 50 KB raw）
    # 極簡格式：{"v":1,"d":"2026-12-26","cols":["vd","vp","rm","ry"],"s":{"2330":[11,58,0,64]}}
    # 其中第 0 欄 = verdict_i*10 + ruler_code(0=PE,1=PB,2=PSR)，省下引號與字串體積確保 2000 檔 < 50 KB！
    ruler_digit = {"PE": 0, "PB": 1, "PSR": 2}
    api_s: dict[str, list[Any]] = {}
    for code in all_codes:
        r = records[code]
        vm_code = r["verdict_i"] * 10 + ruler_digit[r["river"]["mode"]]
        vp = r["river"]["pctile"]
        ry = int(round(r["rev_m"]["yoy"])) if r["rev_m"]["yoy"] is not None else None
        if ry is not None:
            ry = max(-999, min(9999, ry))
        api_s[code] = [vm_code, vp, r["risks"]["bitmask"], ry]
    api_payload = {
        "schema_version": 1,
        "updated_at": now_tw_iso(),
        "trade_date": trade_date,
        "rev_ym": latest_rev_ym_global,
        "fin_period": latest_q_global,
        "encoding": "vm=verdict*10+ruler(verdict:1=strong,2=turn,3=steady,4=maturing,5=air; ruler:0=PE,1=PB,2=PSR); rm=bitmask(1=cash,2=purity,4=pledge,8=insider_sell,16=pressure)",
        "cols": ["vm", "vp", "rm", "ry"],
        "s": api_s,
    }
    api_written, api_size = atomic_write_if_changed(out_dir / "api" / "fundamental_api.json", api_payload)
    assert api_size < LIMIT_API_BYTES, f"fundamental_api.json 超過 50 KB: {api_size}"

    # 第五階段：速報動態檔 data/alerts_feed.json（< 120 KB raw）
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
    # 優先保留有 PDF 的近期/未來法說會，控制在 180 筆內
    conf_feed.sort(key=lambda x: (1 if x["d"] >= ref_date_str else 0, x["d"], 1 if x["pdf"] else 0), reverse=True)
    conf_feed = conf_feed[:160]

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
    for s in self_eps_all[:100]:
        c = s["code"]
        rc = records.get(c)
        last_q_eps_v = None
        last_q_key_v = ""
        if rc and rc["decum"]["quarters"]:
            last_q_eps_v = rc["decum"]["quarters"][-1].get("eps")
            last_q_key_v = rc["decum"]["quarters"][-1].get("q", "")
        s_tag, _est_q = classify_self_eps_surprise(s.get("eps"), last_q_eps_v)
        seps_feed.append({
            **s,
            "last_q_eps": sanitize_finite(last_q_eps_v, 2),
            "last_q_key": last_q_key_v,
            "surprise_tag": s_tag,
            "vd": rc["verdict_i"] if rc else 3,
            "bm": rc["risks"]["bitmask"] if rc else 0,
            "ind": rc["ind_code"] if rc else "20",
        })

    alerts_payload = {
        "schema_version": 1,
        "updated_at": now_tw_iso(),
        "trade_date": trade_date,
        "self_eps": seps_feed,
        "insider_sells": sell_feed,
        "conferences": conf_feed,
    }
    # 若 alerts 超過 120 KB，逐次縮減法說會筆數
    while True:
        al_sz = len(json.dumps(alerts_payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8"))
        if al_sz < LIMIT_ALERTS_BYTES or len(alerts_payload["conferences"]) <= 40:
            break
        alerts_payload["conferences"] = alerts_payload["conferences"][:-20]
    alerts_written, alerts_size = atomic_write_if_changed(out_dir / "alerts_feed.json", alerts_payload)
    assert alerts_size < LIMIT_ALERTS_BYTES, f"alerts_feed.json 超過 120 KB: {alerts_size}"

    # 第六階段：200 個個股分桶 data/buckets/{000..199}.json（單桶嚴格 < 150 KB raw）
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
    if update_buckets == "always":
        # 每桶共用日期表（壓成 YYMMDD 節省約 1 KB/桶）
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
            # 河流圖繪圖點：百分位與區間帶仍以全部 ~214 週計算，繪圖序列改採每 2 週（保留最新點，約 107 點）並欄式壓縮，
            # 確保就算單桶擠入 21 檔且全數補滿主營業務後仍安全 < 150 KB raw！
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
            # 僅保留最近 5 則非空白官方備註（每則限 110 字）控制最擁擠分桶體積
            rn_compact = [[ym_s, txt[:110]] for ym_s, txt in r["rev_m"]["notes_12m"][:5]]
            grouped[bid][code] = {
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

        for bid in range(NUM_BUCKETS):
            used_ics = {v["ic"] for v in grouped[bid].values()}
            bucket_peers = {ic: ind_summary[ic] for ic in used_ics if ic in ind_summary}
            b_obj = {"v": 1, "rd": river_dates_short, "peers": bucket_peers, "s": grouped[bid]}
            w_flag, b_sz = atomic_write_if_changed(out_dir / "buckets" / f"{bid:03d}.json", b_obj)
            if w_flag:
                buckets_written += 1
            total_bucket_bytes += b_sz
            if b_sz > max_bucket_size:
                max_bucket_size = b_sz
            assert b_sz < LIMIT_BUCKET_BYTES, f"bucket {bid:03d}.json 超過 150 KB: {b_sz}"

    summary = {
        "stocks": len(all_codes),
        "index_bytes": index_size,
        "index_written": index_written,
        "api_bytes": api_size,
        "api_written": api_written,
        "alerts_bytes": alerts_size,
        "alerts_written": alerts_written,
        "buckets_written": buckets_written,
        "max_bucket_bytes": max_bucket_size,
        "total_bucket_bytes": total_bucket_bytes,
    }
    print(
        f"[build] 完成：{len(all_codes)} 檔 | "
        f"index={index_size/1024:.1f}KB (limit 450) | "
        f"api={api_size/1024:.1f}KB (limit 50) | "
        f"alerts={alerts_size/1024:.1f}KB (limit 120) | "
        f"buckets written={buckets_written} max={max_bucket_size/1024:.1f}KB (limit 150) "
        f"total={total_bucket_bytes/1024/1024:.2f}MB"
    )
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description="建置 tw-fundamental-lab 靜態分層 JSON 資料檔")
    ap.add_argument("--raw-dir", default="data/raw")
    ap.add_argument("--lab-dir", default="/tmp/_ext/lab", help="tw-backtest-lab 本地目錄（唯讀）")
    ap.add_argument("--screener-dir", default="", help="tw-stock-screener 本地目錄（唯讀）")
    ap.add_argument("--out-dir", default="data")
    ap.add_argument("--update-buckets", choices=("always", "never"), default="always")
    args = ap.parse_args()

    sc_dir = Path(args.screener_dir) if args.screener_dir else None
    build_all(
        Path(args.raw_dir),
        Path(args.lab_dir),
        sc_dir,
        Path(args.out_dir),
        update_buckets=args.update_buckets,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
