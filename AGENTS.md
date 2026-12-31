# AGENTS.md — `tw-fundamental-lab` 開發與治理規範

## 1. 專案定位與嚴格隔離
- 本庫為個人台股生態鏈第 4 站：**`tw-fundamental-lab`（台股飆股 30 秒白話基本面・營收＆估值翻譯機 v2.3）**。
- 純靜態 `0 元/月` 架構：Python 3.11+ + GitHub Actions + GitHub Pages（免付費 API Key）。
- **嚴格隔離鐵律**：開發與自動排程僅允許寫入 `traderdreamk/tw-fundamental-lab`；對 `tw-stock-screener`、`tw-backtest-lab`、`tw-macro-pulse` 僅限唯讀參考或淺抓至 `_ext/`（已被 `.gitignore` 忽略）。

## 2. 已驗證之官方端點與 7 大必避地雷
1. **月營收 `t21sc03_{roc}_{mo}.html`**：嚴禁加 `_0`/`_1` 後綴（單檔含國內＋KY＋創新板）；`cp950` 解碼；表頭 10 欄、資料列 11 欄（第 11 欄為官方「備註」）。
2. **季財報 `ajax_t163sb04/05/20` 與深度明細 `ajax_t164sb03/05`**：YTD 累計值（仟元）。`歸屬於母公司業主淨利` 為 `--` 時必須 fallback 讀 `本期淨利`（如 `6865`）。`ajax_t163sb05` 不含存貨／應收帳款／合約負債細項，活躍動能股池由 `backfill_deep_bs.py`（單執行緒 `1.6~2.1s` 間隔、排除金融業 `17`）補抓 `ajax_t164sb03`（加總 `合約負債－流動`＋`合約負債－非流動`）與 `ajax_t164sb05`（精準 CapEx `取得不動產、廠房及設備`）。
3. **面額分割、過渡期股本鎖定與 TDR 剔除**：排除 `00xx` ETF 與 `91xx` TDR。流通股數採 `已發行普通股數 - 庫藏股股數`；若面額變更過渡期 `eff_shares_now / bs_sh >= 1.5`（或 `<= 0.67`）且季末後無跳空分割，強制鎖定 `bs_sh`（修正 `6870`/`7734` 4 倍假市值）。
4. **董監設質與鍵名空白**：`t187ap08/09` 已停更，棄用改採 `t187ap11_L/O` 自算彙總。TWSE `t187ap04_L`（`'主旨 '`）、`t187ap11_L`（`'選任時持股 '`）尾部有空白，全鍵須 `.strip()`。TPEx `t187ap12_O` 無申報時回傳空假列。
5. **注意股自結 EPS 四階段精準解析**：直抓官方 `t187ap04_L/O` 與 `ajax_t05st02` 原文，支援橫式 `最近一個月`（`6614`）、直式 `(1)/(一)/（1）/（一）`（`6274`）、裸 `115/11`（`3491`）、拆行折疊、`span_months`（`1/2/3` 分別乘 `3.0/1.5/1.0`）與官方月營收交叉校驗。
6. **5 年股利與 CB／現增排雷**：`mopsfin_t187ap39_O`/`t187ap39_L` 已於 2021 停更，全面棄用！改採 `ajax_t108sb27`（含原股東現增）＋ `t187ap45_L`（上市董事會預告）＋ `corp_actions.json`（`stock_div * par_val`）。CB 與現增採 `bond_ISSBD5_data` ＋ `RSta0113.{ymd}-C.csv`（強制檢核 `TITLE,/HEADER,` 防 TPEx 假 200 HTML 404）＋ `publicForm`。
7. **內部人事前申報轉讓歷史 `ajax_t56sb12`**：採 `POST`（`step=2`, `report=SY/OY`），首欄可能為 `<th>`，須同時擷取 `<th>`/`<td>`。

## 3. 靜態資料體積硬紅線（raw UTF-8）
- `data/fundamental_index.json`：`< 450 KB`（欄式陣列，含 `num_buckets: 307`、`freshness`、`pulse_banner`、`subthemes`）
- `data/buckets/{000..306}.json`：**307 質數分桶**，單桶嚴格 `< 120 KB`（零空桶與殘留檔，SHA-256 內容未變不重寫）
- `data/alerts_feed.json`：`< 120 KB`（含 `upcoming_spo` 與 `active_cb_hot`）
- `data/api/fundamental_api.json` v2.0：`< 50 KB`（5 欄 `["vm","vp","rm","ry","fl"]`，100% 向下相容前 4 欄）
- 全數 JSON 嚴禁 `NaN` / `Infinity`（`allow_nan=False`）；全數 `.json.gz` 強制 `mtime=0` 防休市空 Commit。

## 4. 4 支排程共用鎖與前端安全規範
- 4 支 `.github/workflows/*.yml` 共用 `concurrency: group: tw-fund-data-lock`（嚴禁併發撞 MOPS）：`daily_fundamental.yml`（含休市日防空 Commit）、`weekly_monthly_sync.yml`、`backfill_profiles.yml`（30 天冷卻防重試死結）、`backfill_deep_bs.yml`（補滿自動煞車）。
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
