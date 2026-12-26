# AGENTS.md — `tw-fundamental-lab` 開發與治理規範

## 1. 專案定位與嚴格隔離
- 本庫為個人台股生態鏈第 4 站：**`tw-fundamental-lab`（台股飆股 30 秒白話基本面・營收＆估值翻譯機 v1.1）**。
- 純靜態 `0 元/月` 架構：Python 3.11+ + GitHub Actions + GitHub Pages（免付費 API Key）。
- **嚴格隔離鐵律**：開發與自動排程僅允許寫入 `traderdreamk/tw-fundamental-lab`；對 `tw-stock-screener`、`tw-backtest-lab`、`tw-macro-pulse` 僅限唯讀參考或淺抓至 `_ext/`（已被 `.gitignore` 忽略）。

## 2. 已驗證之官方端點與 6 大必避地雷
1. **月營收 `t21sc03_{roc}_{mo}.html`**：嚴禁加 `_0`/`_1` 後綴（單檔含國內＋KY＋創新板）；`cp950` 解碼；表頭 10 欄、資料列 11 欄（第 11 欄為官方「備註」）。
2. **季財報 `ajax_t163sb04/05/20`**：YTD 累計值（仟元）。`歸屬於母公司業主淨利` 為 `--` 時必須 fallback 讀 `本期淨利`（如 `6865`）。`ajax_t163sb05` 不含存貨／應收帳款／合約負債明細，週轉天數由年報 `ajax_t51sb02` 補齊。
3. **面額分割與特別股**：計算流通普通股數一律採 `已發行普通股數 - 庫藏股股數`，嚴禁 `實收資本額 ÷ 10`（防 `2881` 特別股與 33 檔非 10 元彈性面額股失真）。單季拆解一律用「金額相減」，並偵測 `淨利÷EPS` 與日 K 跳空 `>±15%` 校準分割倍率（修正 `4763`、`5314`）；UI `spl` 徽章僅於彈性面額、近 16 季單季股本跳變 `>20%` 或近 4 年視窗跳空 `≥1.20/≤0.80` 時顯示。
4. **董監設質與鍵名空白**：`t187ap08/09` 已停更逾 4 個月，棄用改採 `t187ap11_L/O` 自算彙總。TWSE `t187ap04_L`（`'主旨 '`）、`t187ap11_L`（`'選任時持股 '`）尾部有空白，全鍵須 `.strip()`。TPEx `t187ap12_O` 寫成 `申請人身分` 且無申報時會回傳空假列。
5. **自結 EPS 原文**：`tw-stock-screener/data/news.json` 會截斷長重訊 `body`（600 字），本專案必須直抓官方 `t187ap04_L/O` 原文。
6. **內部人事前申報轉讓歷史 `ajax_t56sb12`**：採 `POST`（`step=2`, `report=SY/OY`, `year/month/day` 民國日期），首欄「異動情形」可能為 `<th>` 而非 `<td>`，解析時須同時擷取 `<th>`/`<td>` 並依日期欄對齊。

## 3. 靜態資料體積硬紅線（raw UTF-8）
- `data/fundamental_index.json`：`< 450 KB`（欄式陣列）
- `data/buckets/{000..199}.json`：單桶 `< 150 KB`（共 200 桶，SHA-256 內容未變不重寫）
- `data/alerts_feed.json`：`< 120 KB`
- `data/api/fundamental_api.json`：`< 50 KB`
- 全數 JSON 嚴禁 `NaN` / `Infinity`（序列化強制 `allow_nan=False`）。

## 4. 前端安全、隱私與測試指令
- 鎖定 CDN：Tailwind `3.4.17`、Chart.js `4.4.1`、Lucide `0.460.0`。
- 隱私：`noindex, nofollow, noarchive, nosnippet`、`referrer="no-referrer"`、`robots.txt Disallow: /`、頁面不露 GitHub 連結。
- 安全：`escHtml()`、`safeHttpUrl()`、`rel="noopener noreferrer"`、禁 `alert/confirm/prompt`。
- `localStorage`：僅准寫入 `tw_fund_*`；對 `tw_v25_theme`、`tw_v25_watchlist`、`tw_v37_holdings` 一律唯讀＋`try/catch`。
- 驗收指令：
  ```bash
  python3 -m py_compile scripts/*.py tests/*.py
  python3 -m unittest discover -s tests -v
  node --check assets/app.js
  node --check assets/demo_bundle.js
  node --test tests/test_frontend.mjs
  ```
