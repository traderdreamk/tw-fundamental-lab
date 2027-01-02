# PROJECT_MEMORY.md — `tw-fundamental-lab` 實測記憶與決策紀錄

## Phase 1–2 實測結論（2026-12-26）
- 全數官方免費端點（TWSE/TPEx OpenAPI、TWSE/TPEx RWD、`mopsov.twse.com.tw`）均 HTTP 200；但 MOPS 併發或 `<1.3s` 間隔會觸發 `TimeoutError`/`ConnectionResetError`，故全站嚴格單執行緒、`1.6~2.2s` 禮貌間隔並共用 `tw-fund-data-lock`。
- **已棄用失效端點**：`t187ap08/09`（停更）、`mopsfin_t187ap39_O`/`t187ap39_L`（凍結於 2021 年 `1100804`）、`TWT49U` 日期區間（逾時）、`ajax_t114sb01`/`t120sb01`/`t120sb02_new`（遠端關閉）；TPEx 舊網頁 URL 會回傳 **假 HTTP 200 HTML 404（11,865 B）**，必須驗證 `isinstance(rows, list)` 與 `TITLE,/HEADER,`。
- `ajax_t164sb03` 單次帶回 3 個比較期（本期／去年底／去年同期），且**必須加總 `合約負債－流動` ＋ `合約負債－非流動`**（如 `8996 高力`）；金控（`ind=17`）會回傳子公司選擇頁，須排除。
- `ajax_t164sb05` 擷取 `取得不動產、廠房及設備` 精準計算 `真 FCF = OCF - |CapEx|`（YTD 累計）。
- `ajax_t108sb27` 一次涵蓋近 5–6 年股利與除權息日，第 12–14 欄同步含原股東現增；`t187ap45_L` 搶先補上市董事會最新股利預告；`tw-backtest-lab/data/corp_actions.json` 中 `stock_div` 須乘上實際面額 `par_val`。
- `bond_ISSBD5_data` 涵蓋全台流通 CB（382 檔／304 家），搭配 `RSta0113.{ymd}-C.csv`（`cp950`）實際 CB 收盤市價校準，免疫除息調整誤差；`publicForm` 同步含上市櫃公開申購現金增資與撥券日。

## v2.0 大成版架構與排雷決策（2026-12-26）
1. **自結 EPS 四階段精準解析**：修復 `6614`（橫式 `最近一個月` 拆行）、`3491`（裸 `115/11`）、`6274`（`(一)` 直式單月）、`6148`（`稅後純益淨利`）、`6590`（跨行淨利）、`span_months`（`1/2/3` 分別 `×3.0/×1.5/×1.0`）與 ROC→AD 官方月營收交叉校驗。
2. **量化暗病清除**：剔除 4 檔 `91xx` TDR（`9103/9105/9110/9136`）；面額變更過渡期鎖定 `bs_sh` 並重算拆解（修 `6870`/`7734` 4× 假市值）；營建 `strong_growth` 要求 `lat_yoy >= 0`（剔除 `1438`/`1808`）；新增實質獲利底線（`EPS還原 >= 0.5` 或 `營益率 >= 3%`，擋掉 `2002`）；拆分 `gm_up`/`om_up` 文案（修 78 檔假毛利擴張文字）；單月 YoY 夾限 `[-100, 300]` 後計算 3/12 月均；`pctile >= 90` 顯著警示勿追高。
3. **307 質數分桶與防空 Commit**：`NUM_BUCKETS = 307` 打破模數 `1000` 碰撞（零空桶，單桶硬紅線 `< 120 KB`）；自動清除殘留桶；所有 `.json.gz` 強制 `mtime=0`；`daily_fundamental.yml` 休市日比對無變更優雅 `exit 0`；`backfill_profiles.py` 加 30 天空業務冷卻。
4. **五大新武器**：活躍股（~417 檔）存貨 vs 合約負債＋真 FCF、5 年股利穩定度＋CB/現增稀釋排雷、白話參考股價區間（4 防失真紅線）＋4 年同月淡旺季中位數、唯讀整合 `tw-macro-pulse` v2.0（大盤水溫、`25` 條次題材 RRG PK、`vip.dump_watchlist` 明日隔日沖高危警訊）、以及 `2–4` 檔並排基本面 PK 比較器（`?compare=` 深連結與 `100dvh` 抽屜）。
5. **API v2.0 向下相容升級**：維持 `["vm","vp","rm","ry"]` 前 4 欄不變，新增第 5 欄 `fl` 位元整數（`db`, `cb`, `spo`, `seps`, `seas`），嚴守 `< 50 KB`。

## v2.2 雙模式 AI 研報複製引擎（2026-12-31）
- 純前端升級（零 Python / `data/` 異動）：抽取共用 `buildHardDataSections(d, options)` 改採動態中文序號（`一、二、三...`），徹底修復無自結 EPS 時從「五」跳到「七」的斷層；保留原 `buildAiReportPrompt(d)`（400 字 30 秒快篩版，`#copyAiPromptBtn`）100% 向下相容。
- 新增 `buildDeepResearchPrompt(d)`（外資投行 × 自營部聯合深度研究報告，`#copyDeepResearchBtn`）：涵蓋 8 大外資投行章節、4 張真實數據圖表規格、聯網補證與資料來源標籤紀律、有/無流通 CB 動態切換第 5 章（同時相容 `d.dil.cb` 與 `d.dil.cbs`）、自動偵測近 8 季業外異常季度（如 `4541 25Q2` 營益率 > 5% 但淨利率 < 0%）、以及跨 AI 環境自適應成檔協議（HTML Artifact / Python 出圖下載 / 純文字 Markdown + 單檔 HTML）。
- 手機 `375×620` `#modalHeaderBar` 維持單列 `100dvh` 零切頂（精簡雙鈕文字 `⚡快篩` / `📑深研`、`＋比`、`K線`）。

## v2.3 Quiet Luxury 美編統一 ＋ 外資級多股橫向 PK 決策引擎（2026-12-31）
- **經典介面永久備份**：於動手前在 `523da1b` 建立 tag `v2.2-classic-ui-backup` 與分支 `backup/v2.2-classic-ui` 並推送至 `origin`。
- **純前端升級（零 Python / `data/` 異動）**：統一四站 Quiet Luxury 雙主題（Alabaster Light `#F6F5F1`/`#FFFFFF`/`#E6E4DD`/`#EFECE4`/`#141518`/`#575B66`、Matte Obsidian Dark `#090A0D`/`#111318`/`#23262F`/`#171A21`/`#F3F4F6`/`#949BA8`）、導入 `Inter` / `Noto Sans TC` / `JetBrains Mono`、`chartColors()` 與 `<meta name="theme-color">` 動態切換；版本快取參數 `?v=2.3`。
- **進化版 2–4 檔並排 PK 比較器（`#compareModal`）**：新增 `#comparePkSummaryStrip` 速覽結論條（成長最強／安全邊際最優［排除空氣局］／排雷最乾淨）與 5 大可量化列琥珀金細框微高亮（`pk-win-cell` + `勝` 徽章）；`#stockModal` 頂列切換鍵升級 `⚖️ +PK` / `✓ 已入PK`。
- **外資投資委員會（IC）同業 PK 報告引擎**：新增並匯出 `computeComparePkHighlights(details)` 與 `buildComparePkPrompt(details)`，於 `#compareModal` 頂列新增 `#copyComparePkPromptBtn`，完整打包 2–4 檔官方硬數據（複用 `buildHardDataSections(d, { includeDividends: true })`、過濾 `undefined`/`NaN`）並附 7 大強制章節、4 張跨股同軸圖表規格與跨 AI 自適應成檔協議。

## v2.3.1 外資研報閱讀＆真 PDF 輸出神器 ＋ 沙盒列印防呆（2027-01-01）
- **獨立工具頁 `report-pdf.html`（零後端 / `data/` / 姊妹站異動）**：`index.html` 頂部操作區新增 `📄 研報轉PDF` 入口；支援一鍵讀取剪貼簿、手動貼上（自動剝除 ```` ```html ```` 圍欄）與匯入 `.html` 檔。
- **無沙盒主文件列印架構**：預覽採無 `sandbox` 之同源 `iframe`，點擊「🖨️ 一鍵存成 PDF」時自動將報告內所有 `<canvas>` 圖表轉高解析度 PNG `<img>` 快照，鏡像至主文件 `#printMirrorRoot`（`@media print` 隱藏 `.no-print` 工具列與套用 A4 `break-inside: avoid`），徹底破解 Gemini Canvas / Claude Artifact 沙盒封鎖與圖表空白問題；並支援「☀️ 白底紙本模式」與獨立 `.html` 下載。
- **獨立 IndexedDB 私人研報書櫃**：採用 `tw_fund_reports_v1` 儲存收藏之報告 HTML（絕不寫入 `localStorage`，僅沿用 `tw_fund_theme`），支援一鍵重開檢視、頁內雙步驟確認刪除（零 `confirm()`）與顯示篇數／容量。
- **雙深度 Prompt 沙盒防呆微調**：維持原有機構級專業章節與深度不變，僅微調 `buildDeepResearchPrompt()` 與 `buildComparePkPrompt()` 的「情況 A」為預設淺色紙本＋深淺切換鈕、**圖表防空白鐵律（嚴禁 `<canvas>`／外部 Chart.js CDN，強制純原生內嵌 `<svg viewBox="0 0 800 320">` 向量圖）**、以及頂部「沙盒智慧偵測列印鈕」（`window.self !== window.top` 即刻彈出頁內引導提示）。
- **Android Chrome PDF 空白圖表根因修復**：實測 `1815` PDF 發現 `<canvas>` 轉 PNG 存在 `img.decode()` 未完成、`Chart.js` 動畫未定格、以及 `1800ms` 提早清空 `#printMirrorRoot` 三大競態；已將 `prepareAndPrintPdf()` 改為 `async`（`inst.stop(); inst.update("none")`、`await img.decode()`、雙 `requestAnimationFrame`、清理計時放寬至 `60000ms` 並強制白底去深色邊框）。

## v2.3.2 2027 跨年防雷與 5 座研究站生態閉環（2027-01-02）
- **2027 / 民國 116 跨年深度稽核與實質暗病修復**：
  - `fetch_revenues.py`、`fetch_financials.py`、`common.py`（`TW_MARKET_HOLIDAYS` 與 `roc_to_ad_date`/`roc_ym_to_ad_ym`）經查 2027 跨年轉換皆正確。
  - **抓出並修復 1 個跨年真暗病**：`fetch_corporate.py` 的 `_extract_period_and_span()` 遇跨年雙月自結 EPS（如 `115年12月~116年1月`）因首月後多出 `月` 字而匹配失敗、會誤落單月 `115年12月`（`span_months=1` 導致折季 EPS `×3.0` 放大 2 倍！）；且 `115/12~116/1` 會遺失次年 `116`。已修正支援可選 `月` 與雙年份 `period_norm = "115-12~116-01"`、`span_months=2`，並於 `build_fundamental.py` 的 `self_eps_period_to_qk()` 保護跨年雙月不硬塞單季對帳。
  - 於 `tests/test_fundamental_engine.py` 新增 `TestV232CrossYear2027`（4 項 2027/民國 116 跨年測試）。
- **5 座研究站統一導覽列 ＋ 體檢卡直連產業圖譜**：`index.html` 頂部生態列新增第 5 顆 `🗺️ 產業圖譜`（`tw-industry-atlas`）；`#stockModal` 體檢卡新增 `🗺️ 產業上下游`（`#modalAtlasLink`，直開 `?tab=stock&stock=${code}`），手機 `375×620` 頂列維持單排零切頂不爆框；零 `data/` 與 `__pycache__/` 異動，嚴格不連結他站交易日誌。

## 歷史版本摘要
- `v1.0`：點時市值法 4 年河流、200 分桶、4 盞排雷燈、`biz_profiles` 補齊。
- `v1.1`：`100dvh` 手機防切頂抽屜、營建現金流黃燈細化、RS 綜合排序、自結 EPS 驚喜度與 `ajax_t56sb12`。
- `v2.1`：`elite_leader` 業績標竿、四類產業存貨/合約負債防呆、CB 三重動態雷達、自結 EPS 跨季誠信與 3 秒定生死結論卡。
- `v2.2`：雙模式 AI 研報複製引擎（30 秒快篩 ＋ 外資級深研報告）；備份 tag `v2.2-classic-ui-backup`。
