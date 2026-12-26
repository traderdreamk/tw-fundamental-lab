"""共用工具、官方產業代碼表、HTTP 重試與原子寫入模組（tw-fundamental-lab v1.0）。"""

from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
import random
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

TZ_TW = timezone(timedelta(hours=8))

# 對齊 tw-stock-screener 與 TWSE/TPEx 官方產業別代碼（01–38）
INDUSTRY_MAP: dict[str, str] = {
    "01": "水泥工業",
    "02": "食品工業",
    "03": "塑膠工業",
    "04": "紡織纖維",
    "05": "電機機械",
    "06": "電器電纜",
    "07": "化學生技醫療",
    "08": "玻璃陶瓷",
    "09": "造紙工業",
    "10": "鋼鐵工業",
    "11": "橡膠工業",
    "12": "汽車工業",
    "13": "電子工業",
    "14": "建材營造業",
    "15": "航運業",
    "16": "觀光餐旅",
    "17": "金融保險業",
    "18": "貿易百貨業",
    "19": "綜合",
    "20": "其他業",
    "21": "化學工業",
    "22": "生技醫療業",
    "23": "油電燃氣業",
    "24": "半導體業",
    "25": "電腦及週邊設備業",
    "26": "光電業",
    "27": "通信網路業",
    "28": "電子零組件業",
    "29": "電子通路業",
    "30": "資訊服務業",
    "31": "其他電子業",
    "32": "文化創意業",
    "33": "農業科技業",
    "34": "電子商務",
    "35": "綠能環保",
    "36": "數位雲端",
    "37": "運動休閒",
    "38": "居家生活",
}

INDUSTRY_NAME_TO_CODE: dict[str, str] = {v: k for k, v in INDUSTRY_MAP.items()}
FINANCIAL_INDUSTRY_CODES: frozenset[str] = frozenset({"17"})
PB_FORCED_INDUSTRY_CODES: frozenset[str] = frozenset({"17", "14"})

COMMON_STOCK_RE = re.compile(r"^\d{4}$")

DEFAULT_HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.7",
}

NULL_TOKENS: frozenset[str] = frozenset(
    {"", "-", "--", "---", "N/A", "n/a", "NA", "null", "None", "無", "不適用", "—", "–"}
)


def now_tw() -> datetime:
    return datetime.now(TZ_TW)


def now_tw_iso() -> str:
    return now_tw().replace(microsecond=0).isoformat()


def is_common_stock_code(code: Any) -> bool:
    """僅保留一般上市櫃普通股（4 碼數字且排除 00xx ETF/ETN）。"""
    s = str(code or "").strip()
    return bool(COMMON_STOCK_RE.match(s)) and not s.startswith("00")


def normalize_row_keys(row: dict[str, Any]) -> dict[str, Any]:
    """移除 TWSE/TPEx JSON 鍵名頭尾空白（如 '主旨 '、'選任時持股 '）。"""
    return {str(k).strip(): v for k, v in row.items()}


def normalize_industry_code(raw: Any) -> str:
    s = str(raw or "").strip()
    if not s:
        return "20"
    if s.isdigit():
        c = s.zfill(2)
        return c if c in INDUSTRY_MAP else "20"
    if s in INDUSTRY_NAME_TO_CODE:
        return INDUSTRY_NAME_TO_CODE[s]
    # 部分簡稱模糊對應
    for name, code in INDUSTRY_NAME_TO_CODE.items():
        if s in name or name in s:
            return code
    return "20"


def to_float_opt(val: Any) -> float | None:
    """安全轉換數值；支援逗號、% 與會計括號負數 '(1.23)'；拒絕 NaN/Inf。"""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        f = float(val)
        return f if math.isfinite(f) else None
    s = str(val).strip()
    if s in NULL_TOKENS:
        return None
    s = s.replace(",", "").replace("%", "").replace("\u3000", "").replace(" ", "")
    if not s or s in NULL_TOKENS:
        return None
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg = True
        s = s[1:-1].strip()
    elif s.startswith("（") and s.endswith("）"):
        neg = True
        s = s[1:-1].strip()
    if s.startswith("+"):
        s = s[1:]
    try:
        f = float(s)
    except ValueError:
        return None
    if not math.isfinite(f):
        return None
    return -f if neg else f


def to_int_opt(val: Any) -> int | None:
    f = to_float_opt(val)
    if f is None:
        return None
    return int(round(f))


def parse_par_value(raw: Any) -> tuple[float, bool, str]:
    """解析每股面額字串，回傳 (面額數值, 是否非10元彈性面額, 顯示標籤)。

    例：
    - '新台幣                 10.0000元' -> (10.0, False, '10元')
    - '新台幣                  1.0000元' -> (1.0, True, '1元')
    - '新台幣                  0.5000元' -> (0.5, True, '0.5元')
    - '美元                  0.0010元'   -> (0.001, True, '美元0.001元')
    - '無面額'                             -> (0.0, True, '無面額')
    """
    s = re.sub(r"\s+", " ", str(raw or "")).strip()
    if not s or s in NULL_TOKENS:
        return (10.0, False, "10元")
    if "無面額" in s:
        return (0.0, True, "無面額")
    m = re.search(r"(\d+(?:\.\d+)?)", s)
    if not m:
        return (10.0, False, s)
    val = float(m.group(1))
    is_usd = "美元" in s or "USD" in s.upper() or "美金" in s
    is_flex = is_usd or abs(val - 10.0) > 1e-4
    # 格式化乾淨數字（去除多餘尾零）
    num_str = f"{val:g}"
    if is_usd:
        label = f"美元{num_str}元"
    elif "新台幣" in s or "元" in s:
        label = f"{num_str}元"
    else:
        label = f"{num_str}元"
    return (val, is_flex, label)


def roc_to_ad_date(roc_str: Any) -> str:
    """民國日期轉西元 YYYY-MM-DD（支援 1151224 或 115/12/24）。"""
    s = str(roc_str or "").strip()
    if not s:
        return ""
    if "/" in s or "-" in s:
        parts = re.split(r"[/-]", s)
        if len(parts) == 3 and all(p.isdigit() for p in parts):
            yr = int(parts[0])
            if yr < 1911:
                yr += 1911
            return f"{yr:04d}-{int(parts[1]):02d}-{int(parts[2]):02d}"
    digits = re.sub(r"\D", "", s)
    if len(digits) == 7:
        yr = int(digits[:3]) + 1911
        return f"{yr:04d}-{int(digits[3:5]):02d}-{int(digits[5:7]):02d}"
    if len(digits) == 6:
        yr = int(digits[:2]) + 1911
        return f"{yr:04d}-{int(digits[2:4]):02d}-{int(digits[4:6]):02d}"
    if len(digits) == 8:
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"
    return ""


def roc_ym_to_ad_ym(roc_ym: Any) -> str:
    """民國年月（如 '11511'）轉西元 'YYYY-MM'（如 '2026-11'）。"""
    digits = re.sub(r"\D", "", str(roc_ym or ""))
    if len(digits) == 5:
        return f"{int(digits[:3]) + 1911:04d}-{int(digits[3:5]):02d}"
    if len(digits) == 4:
        return f"{int(digits[:2]) + 1911:04d}-{int(digits[2:4]):02d}"
    if len(digits) == 6 and digits.startswith("20"):
        return f"{digits[:4]}-{digits[4:6]}"
    return ""


def clean_note_text(raw: Any) -> str:
    s = re.sub(r"\s+", " ", str(raw or "")).strip()
    if s in NULL_TOKENS:
        return ""
    return s


def safe_web_url(raw: Any) -> str:
    s = str(raw or "").strip()
    if not s or s in NULL_TOKENS:
        return ""
    if s.startswith(("http://", "https://")):
        return s
    if re.match(r"^[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}(/.*)?$", s):
        return f"https://{s}"
    return ""


def _json_dumps(obj: Any, compact: bool = True) -> bytes:
    kwargs: dict[str, Any] = {"ensure_ascii": False, "allow_nan": False}
    if compact:
        kwargs["separators"] = (",", ":")
    else:
        kwargs["indent"] = 2
    return json.dumps(obj, **kwargs).encode("utf-8")


def atomic_write_json(path: str | Path, obj: Any, compact: bool = True) -> int:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    data = _json_dumps(obj, compact=compact)
    tmp = p.with_suffix(p.suffix + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, p)
    return len(data)


def atomic_write_if_changed(path: str | Path, obj: Any, compact: bool = True) -> tuple[bool, int]:
    """僅當新內容 SHA-256 與磁碟檔案不同時才原子寫入，避免無意義 Git 變更。"""
    p = Path(path)
    data = _json_dumps(obj, compact=compact)
    new_hash = hashlib.sha256(data).hexdigest()
    if p.exists():
        try:
            old_hash = hashlib.sha256(p.read_bytes()).hexdigest()
            if old_hash == new_hash:
                return False, len(data)
        except OSError:
            pass
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, p)
    return True, len(data)


def atomic_write_gz_json(path: str | Path, obj: Any, compresslevel: int = 6) -> int:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    raw = _json_dumps(obj, compact=True)
    gz = gzip.compress(raw, compresslevel=compresslevel)
    tmp = p.with_suffix(p.suffix + ".tmp")
    with open(tmp, "wb") as f:
        f.write(gz)
    os.replace(tmp, p)
    return len(gz)


def load_json(path: str | Path, default: Any = None) -> Any:
    p = Path(path)
    if not p.exists():
        return default
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)


def load_gz_json(path: str | Path, default: Any = None) -> Any:
    p = Path(path)
    if not p.exists():
        return default
    with gzip.open(p, "rt", encoding="utf-8") as f:
        return json.load(f)


def sanitize_finite(val: Any, ndigits: int | None = None) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f):
        return None
    return round(f, ndigits) if ndigits is not None else f


def bucket_id_for_code(code: str, num_buckets: int = 200) -> int:
    s = str(code or "").strip()
    if s.isdigit():
        return int(s) % num_buckets
    h = sum(ord(ch) for ch in s)
    return h % num_buckets


def bucket_filename(code: str, num_buckets: int = 200) -> str:
    return f"{bucket_id_for_code(code, num_buckets):03d}.json"


class HttpClient:
    """具備禮貌延遲（1.5–2.2s）、timeout=30s 與指數退避重試之共用 HTTP 用戶端。"""

    def __init__(
        self,
        timeout: int = 30,
        min_delay: float = 1.5,
        max_delay: float = 2.2,
        max_retries: int = 3,
    ) -> None:
        self.timeout = timeout
        self.min_delay = min_delay
        self.max_delay = max_delay
        self.max_retries = max_retries
        self.session = requests.Session()
        self.session.headers.update(DEFAULT_HEADERS)
        self._last_ts = 0.0

    def _polite_wait(self) -> None:
        if self._last_ts > 0 and self.max_delay > 0:
            target = random.uniform(self.min_delay, self.max_delay)
            elapsed = time.monotonic() - self._last_ts
            if elapsed < target:
                time.sleep(target - elapsed)
        self._last_ts = time.monotonic()

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        data: Any = None,
        params: dict[str, Any] | None = None,
        timeout: int | None = None,
        polite: bool = True,
    ) -> requests.Response:
        last_exc: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            if polite:
                self._polite_wait()
            try:
                resp = self.session.request(
                    method,
                    url,
                    headers=headers,
                    data=data,
                    params=params,
                    timeout=timeout or self.timeout,
                )
                self._last_ts = time.monotonic()
                if resp.status_code >= 500 or resp.status_code == 429:
                    last_exc = requests.HTTPError(
                        f"HTTP {resp.status_code} for {url}", response=resp
                    )
                    if attempt < self.max_retries:
                        backoff = (2 ** attempt) + random.uniform(0.3, 1.0)
                        time.sleep(backoff)
                        continue
                resp.raise_for_status()
                return resp
            except (requests.RequestException, OSError) as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    backoff = (2 ** attempt) + random.uniform(0.5, 1.5)
                    time.sleep(backoff)
        assert last_exc is not None
        raise last_exc

    def get_bytes(self, url: str, **kwargs: Any) -> bytes:
        return self.request("GET", url, **kwargs).content

    def get_json(self, url: str, **kwargs: Any) -> Any:
        resp = self.request("GET", url, **kwargs)
        resp.encoding = "utf-8"
        return resp.json()

    def post_text(
        self,
        url: str,
        data: dict[str, Any],
        *,
        referer: str | None = None,
        encoding: str = "utf-8",
        **kwargs: Any,
    ) -> str:
        hdrs = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": "https://mopsov.twse.com.tw",
        }
        if referer:
            hdrs["Referer"] = referer
        resp = self.request("POST", url, headers=hdrs, data=data, **kwargs)
        return resp.content.decode(encoding, errors="replace")
