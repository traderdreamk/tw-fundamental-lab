"""共用工具、官方產業代碼表、25 次題材對照、2026–2027 台灣休市表、HTTP 重試與原子寫入模組（tw-fundamental-lab v2.1）。"""

from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
import random
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

TZ_TW = timezone(timedelta(hours=8))
NUM_BUCKETS = 307  # 質數模數，打破 1000 週期碰撞，零空桶且單桶 < 120 KB

# 2026–2027 台股休市日（唯讀對齊 tw-macro-pulse v2.1；依證交所官方公告與 2026 實際開休市核對，不含純週末）
TW_MARKET_HOLIDAYS: frozenset[str] = frozenset({
    "2026-01-01",
    "2026-02-12", "2026-02-13", "2026-02-16", "2026-02-17", "2026-02-18", "2026-02-19", "2026-02-20",
    "2026-02-27",
    "2026-04-03", "2026-04-06", "2026-05-01",
    "2026-06-19", "2026-09-25", "2026-09-28", "2026-10-09", "2026-10-26", "2026-12-25",
    "2027-01-01",
    "2027-02-02", "2027-02-03",  # 無交易，僅辦理結算交割作業（2027-02-01 封關）
    "2027-02-04", "2027-02-05", "2027-02-08", "2027-02-09", "2027-02-10",  # 2027-02-11(四) 開紅盤
    "2027-03-01",
    "2027-04-02", "2027-04-05", "2027-04-30",
    "2027-06-09", "2027-09-15", "2027-09-28", "2027-10-11", "2027-10-25", "2027-12-24",
})

TW_HOLIDAY_NAMES: dict[str, str] = {
    "2026-01-01": "元旦開國紀念日",
    "2026-02-12": "春節休市（農曆年前）",
    "2026-02-13": "春節休市（農曆年前）",
    "2026-02-16": "春節連假（除夕）",
    "2026-02-17": "春節連假（初一）",
    "2026-02-18": "春節連假（初二）",
    "2026-02-19": "春節連假（初三）",
    "2026-02-20": "春節連假（初四）",
    "2026-02-27": "和平紀念日補假",
    "2026-04-03": "兒童節補假",
    "2026-04-06": "清明節補假",
    "2026-05-01": "勞動節休市",
    "2026-06-19": "端午節休市",
    "2026-09-25": "中秋節休市",
    "2026-09-28": "孔子誕辰紀念日（教師節）",
    "2026-10-09": "國慶日補假",
    "2026-10-26": "臺灣光復節補假",
    "2026-12-25": "行憲紀念日休市",
    "2027-01-01": "元旦開國紀念日",
    "2027-02-02": "春節休市（僅結算交割，2/1已封關）",
    "2027-02-03": "春節休市（僅結算交割）",
    "2027-02-04": "春節連假（小年夜）",
    "2027-02-05": "春節連假（除夕）",
    "2027-02-08": "春節連假（初三補假）",
    "2027-02-09": "春節連假（初四）",
    "2027-02-10": "春節連假（初五，2/11開紅盤）",
    "2027-03-01": "和平紀念日補假",
    "2027-04-02": "兒童節補假",
    "2027-04-05": "清明節休市",
    "2027-04-30": "勞動節補假",
    "2027-06-09": "端午節休市",
    "2027-09-15": "中秋節休市",
    "2027-09-28": "孔子誕辰紀念日（教師節）",
    "2027-10-11": "國慶日補假",
    "2027-10-25": "臺灣光復節休市",
    "2027-12-24": "行憲紀念日補假",
}


def is_tw_trading_day(d: date | str) -> bool:
    """判斷日期是否為台股開市交易日（排除週末與 2026–2027 TW_MARKET_HOLIDAYS）。"""
    dt = date.fromisoformat(d) if isinstance(d, str) else d
    return dt.weekday() < 5 and dt.isoformat() not in TW_MARKET_HOLIDAYS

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


# 25 條台股動能細分次題材唯讀對照表（對齊 tw-macro-pulse v2.0；非交易所官方分類）
SUBTHEMES_SPEC: list[tuple[str, str, str, list[str]]] = [
    ("th_cpo", "CPO 矽光子／光通訊", "光收發模組、磊晶、光纖陣列、高速交換器與封測",
     ["2330", "3711", "3363", "4979", "3163", "6442", "3081", "2455", "4971", "4991", "3105", "4908", "3234", "2345", "6451", "3265", "6257", "6223", "6515"]),
    ("th_cowos", "CoWoS 先進封裝設備", "濕製程、點膠植晶、檢測、廠務工程、封測與載板",
     ["2330", "3711", "3131", "3583", "6187", "6640", "5443", "2467", "8027", "6223", "2449", "6239", "6257", "3264", "2441", "2329", "2404", "6196", "3037", "3189", "8046"]),
    ("th_aisrv", "AI 伺服器／機櫃", "整機組裝代工、滑軌與 AI 機櫃機構件",
     ["2317", "2382", "3231", "6669", "2356", "2357", "4938", "2059", "8210", "3013"]),
    ("th_thermal", "AI 散熱／液冷", "水冷板、均熱片、CDU 分歧管與熱交換器",
     ["3017", "3324", "3653", "8996", "2486", "6805"]),
    ("th_bbu", "BBU 備援電池／電源", "AI 資料中心電池備援模組與高瓦數電源供應",
     ["6781", "3211", "4931", "3323", "6558", "3625", "6121", "5309", "2308", "2301"]),
    ("th_pcb", "PCB／CCL／ABF載板", "高階銅箔基板、伺服器多層板與 IC 載板",
     ["2383", "6213", "6274", "2368", "4958", "3037", "3189", "8046", "2313", "2355", "2367", "1303"]),
    ("th_robot", "AI 機器人／自動化", "3D 視覺、減速機、滾珠螺桿、協作手臂與工控",
     ["2359", "2049", "4576", "4583", "4585", "6188", "2464", "8374", "6215", "8234", "2395", "6166", "3019", "2374", "2233", "4571", "4540", "1597", "1504", "2308", "2317"]),
    ("th_leo", "低軌衛星／太空通訊", "衛星 PCB、毫米波元件、地面終端與射頻封測",
     ["2313", "3491", "6285", "2383", "6274", "3105", "2312", "2419", "5388", "4912", "6271", "6568", "2355", "2367", "2485", "3138", "4916", "3178"]),
    ("th_drone", "軍工／無人機", "航太製造、軍用無人機、光學影像與艦艇維修",
     ["2634", "8033", "2645", "3718", "2630", "5314", "7402", "3019", "2417", "4919", "2208"]),
    ("th_power", "重電／電力儲能", "變壓器、GIS 氣體絕緣開關與強韌電網概念",
     ["1519", "1513", "1503", "1514", "1504", "3708", "2371"]),
    ("th_mem", "記憶體族群", "DRAM、NOR/NAND Flash 與工控記憶體模組",
     ["2408", "2344", "2337", "3260", "8299", "4967", "5289", "8271", "8088", "2451", "5386", "8277"]),
    ("th_ship", "航運（貨櫃散裝航空）", "貨櫃三雄、散裝航運與航空客貨運指標",
     ["2603", "2609", "2615", "2606", "2607", "5608", "2646", "6757", "2601"]),
    ("th_fin", "13 家上市金控", "台灣 13 家上市金融控股（存股／權值資金流向）",
     ["2881", "2882", "2887", "2891", "2885", "2883", "2890", "2886", "2884", "2892", "2880", "5880", "2889"]),
    ("th_netcom", "網通／Wi-Fi 7", "800G 資料中心交換器、Wi-Fi 7 與寬頻 CPE",
     ["2345", "6285", "5388", "3596", "2332", "3704", "2419", "6426", "3380", "4906"]),
    ("th_security_sw", "資安軟體／雲端AI", "資安防禦、雲端 SaaS、數位支付與系統整合",
     ["7765", "6690", "6870", "6865", "6763", "5212", "3029", "6214", "2468", "2453", "6112", "5203", "6140"]),
    ("th_silicon_wafer", "矽晶圓／第三代半導體", "12 吋矽晶圓、SiC/GaN 化合物半導體與磊晶",
     ["6488", "5483", "3532", "6182", "3707", "3016", "2455", "3105", "8086"]),
    ("th_optics", "光學鏡頭／AI眼鏡", "手機車用鏡頭、AR/VR 光學與機器視覺感測",
     ["3008", "3406", "3019", "3504", "6209", "3428", "3630", "4976", "6789"]),
    ("th_ic_design", "IC 設計／矽智財IP", "高階 ASIC、IP 授權、高速傳輸與邊緣 AI 晶片",
     ["2454", "3661", "3443", "3035", "3529", "6533", "5274", "6643", "3034", "2379", "4966", "3227", "5269", "6531", "3588", "6138"]),
    ("th_spec_chem", "特用化學／半導體材料", "先進製程化學品、光阻、濕製程材料與特化",
     ["4772", "4749", "1773", "1727", "4755", "4770", "1717", "1711", "5234", "4768", "4722", "1722"]),
    ("th_biotech", "生技新藥／CDMO醫材", "新藥臨床授權、CDMO 代工與高階醫材",
     ["6446", "6472", "1795", "4743", "4174", "6547", "4162", "4123", "6589", "1784", "6838", "4105", "4147"]),
    ("th_machine_tool", "工具機／精密傳動", "線性滑軌、氣動元件、CNC 與工業機械",
     ["2049", "1590", "1597", "4540", "4526", "4533", "4510", "1540", "1583", "1528", "4576", "4562"]),
    ("th_const_asset", "營建／都更資產", "指標建商、廠辦營造與都更資產題材",
     ["2542", "2520", "2501", "2548", "5522", "2534", "2504", "5534", "2515", "2545"]),
    ("th_auto_ev", "車用電子／電動車鏈", "車用連接器、IGBT 模組、車燈與充電樁",
     ["2308", "2317", "3665", "3023", "1536", "6279", "1319", "1522", "3346", "2231", "3552"]),
    ("th_green_energy", "電力綠能／太陽能", "風電鋼構、太陽能電池模組與儲能電廠",
     ["6869", "6873", "9958", "3708", "6443", "3576", "6244", "6477", "3691"]),
    ("th_panel_led", "面板／MicroLED／FOPLP", "面板扇出型封裝(FOPLP)、MicroLED 與電子紙",
     ["2409", "3481", "6116", "8069", "3714", "2393", "6168", "6706"]),
]


def load_subthemes_spec(pulse_dir: Path | None = None) -> list[tuple[str, str, str, list[str]]]:
    """唯讀解析 tw-macro-pulse/scripts/build_pulse.py 之 SUBTHEMES_SPEC，失敗則回退內建鏡像。"""
    if pulse_dir:
        bp_path = Path(pulse_dir) / "scripts" / "build_pulse.py"
        if bp_path.exists():
            try:
                txt = bp_path.read_text(encoding="utf-8")
                m_spec = re.search(r"SUBTHEMES_SPEC[^=]*=\s*\[(.*?)\n\]", txt, re.S)
                if m_spec:
                    parsed: list[tuple[str, str, str, list[str]]] = []
                    for m in re.finditer(
                        r'\("([^"]+)",\s*"([^"]+)",\s*"([^"]*)",\s*\[([^\]]+)\]',
                        m_spec.group(1),
                    ):
                        tid, tname, tdesc, cstr = m.groups()
                        codes = re.findall(r'"(\d{4})"', cstr)
                        if tid and codes:
                            parsed.append((tid, tname, tdesc, codes))
                    if len(parsed) >= 15:
                        return parsed
            except OSError:
                pass
    return list(SUBTHEMES_SPEC)


def now_tw() -> datetime:
    return datetime.now(TZ_TW)


def now_tw_iso() -> str:
    return now_tw().replace(microsecond=0).isoformat()


def is_common_stock_code(code: Any) -> bool:
    """僅保留一般上市櫃普通股（4 碼數字且排除 00xx ETF/ETN 與 91xx TDR）。"""
    s = str(code or "").strip()
    return bool(COMMON_STOCK_RE.match(s)) and not s.startswith(("00", "91"))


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
    gz = gzip.compress(raw, compresslevel=compresslevel, mtime=0)
    tmp = p.with_suffix(p.suffix + ".tmp")
    with open(tmp, "wb") as f:
        f.write(gz)
    os.replace(tmp, p)
    return len(gz)


def atomic_write_gz_if_changed(
    path: str | Path,
    obj: Any,
    compresslevel: int = 6,
    volatile_keys: tuple[str, ...] = ("updated_at",),
) -> tuple[bool, int]:
    """僅當忽略 volatile_keys 後之語意 JSON SHA-256 有變更才寫入（固定 mtime=0 防休市空 Commit）。"""
    p = Path(path)

    def _strip_volatile(data_obj: Any) -> Any:
        if isinstance(data_obj, dict) and volatile_keys:
            return {k: v for k, v in data_obj.items() if k not in volatile_keys}
        return data_obj

    new_sig = hashlib.sha256(_json_dumps(_strip_volatile(obj), compact=True)).hexdigest()
    if p.exists():
        try:
            old_obj = load_gz_json(p, default=None)
            if old_obj is not None:
                old_sig = hashlib.sha256(_json_dumps(_strip_volatile(old_obj), compact=True)).hexdigest()
                if old_sig == new_sig:
                    return False, p.stat().st_size
        except (OSError, ValueError, TypeError, gzip.BadGzipFile):
            pass
    gz_len = atomic_write_gz_json(p, obj, compresslevel=compresslevel)
    return True, gz_len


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


def bucket_id_for_code(code: str, num_buckets: int = NUM_BUCKETS) -> int:
    s = str(code or "").strip()
    if s.isdigit():
        return int(s) % num_buckets
    h = sum(ord(ch) for ch in s)
    return h % num_buckets


def bucket_filename(code: str, num_buckets: int = NUM_BUCKETS) -> str:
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
