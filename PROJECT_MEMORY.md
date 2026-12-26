# PROJECT_MEMORY.md — `tw-fundamental-lab` 實測記憶與決策紀錄

## Phase 1 實測結論（2026-12-26）
- 全數官方免費端點（TWSE/TPEx OpenAPI、TWSE/TPEx RWD、`mopsov.twse.com.tw`）無沙盒攔截且均回傳 HTTP 200。
- `mopsov.twse.com.tw/nas/t21/{sii,otc}/t21sc03_{roc}_{mo}.html`（不加 `_0/_1`）實測回溯至 109 年 1 月（72 個月前），單月僅需 2 請求即可抓全市場（上市 1,093 含 KY＋創新板、上櫃 903），逾 30% 公司備註欄含白話營收成長原因。
- `mopsov.twse.com.tw/mops/web/ajax_t163sb04`（IS）、`t163sb05`（BS）、`t163sb20`（CF）全部存活，連新版 MOPS SPA 前端 JS 仍呼叫這些舊端點。
- `ajax_t163sb05` 不含單季存貨、應收帳款、合約負債細項；v1.0 搭配年報 `ajax_t51sb02`（存貨/應收週轉天數），v1.1 規劃對熱門動能股補抓 `ajax_t164sb03`。
- `ajax_t100sb02_1` 可批次取得全台當月法說會與 PDF 簡報檔名；`https://mopsov.twse.com.tw/nas/STR/{檔名}` 對 `HEAD` 回 307、對 `GET` 直接回 200 `application/pdf`。
- `t187ap08/09` 停更於 `1150819`，改採每月更新之 `t187ap11_L/O` 自算彙總設質比。
- `tw-backtest-lab/data/corp_actions.json` 中 `stock_div` 為「每股配股比率」（例 `3.157029` 表示 1 股配 3.157 股，而非每股配 3.157 元），且未收錄變更面額拆股（如 `4763 材料*-KY` 2025/06 1拆10、`5314 世紀*` 2025/03 1拆20）；故 `build_fundamental.py` 同時結合 `corp_actions.json` 與日 K 單日跳空 `>±15%` 偵測修正股數倍率。

## v1.0 架構決策
- 採「點時市值法（`未還原股價 × 當下流通普通股數 ÷ TTM 歸屬母公司淨利/權益/12月營收`）」建立零前視偏差 4 年每週估值河流，徹底免疫面額分割與巨量配股。
- 200 桶分片（`int(code) % 200`）確保單桶 `< 150 KB`；平日盤後排程僅更新 `index`、`api`、`alerts`（週五才寫入 200 桶），防止 Git 歷史膨脹。
- 主營業務 `ajax_t05st03` 初次建站只抓種子（代表股＋高活躍動能股約 150 檔），其餘由 `backfill_profiles.yml` 每 4 小時自動分批補滿 2,000 家並自動煞車。

## 已知限制與 v1.1 路線圖
1. **v1.1 熱門股存貨 vs 合約負債精準燈**：每季對選股主站活躍股 150–300 檔補抓 `ajax_t164sb03` / `t164sb05`（精準合約負債與 CapEx 自由現金流）。
2. **v1.1 歷史自結 EPS 兌現率**：比對單月自結 EPS × 3 與後續實際季報 EPS，標示公司是否常過度樂觀或保守。
3. **v1.1 股利穩定度**：串接 `t187ap45_L` 與 `mopsfin_t187ap39_O`。
