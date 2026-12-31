# 📊 tw-fundamental-lab — 台股飆股 30 秒白話基本面・營收＆估值翻譯機 (v2.2)

專為**動能鎖漲交易者**打造的 `0 元/月` 純靜態基本面旗艦站。選股或漲停後點進來，**30 秒看懂**：
1. **真業績助攻 or 純籌碼空氣局？**（嚴格獲利底線＋48 月營收加速度＆4 年同月淡旺季＋16 季單季還原三率＋RS 綜合排序＋毛利/營益率文字精準區分＋`👑 業績標竿` 篩選）
2. **存貨塞貨 vs 真接單備貨 ＋ 真 FCF**（針對活躍動能股補抓 `ajax_t164sb03/05`：四類產業存貨/合約負債防呆矩陣、精準 CapEx 自由現金流）
3. **現在貴不貴、歷史參考價區間在哪？**（免算 PE 的 0–100% 估值溫度計＋PE/PB/PSR 自動切換＋4 年倍數換算白話參考股價區間與 4 道防失真紅線＋3 秒定生死結論卡）
4. **有沒有隱藏稀釋或治理地雷？**（4 盞排雷燈＋**5 年股利配息穩定度**＋**CB 三重動態雷達（消化率／除權息防呆／130% 連續日）＆現增撥券倒數**＋唯讀串接 **明日 09:00 純隔日沖高危警訊**）
5. **跨站 25 條次題材 PK ＋ 並排比較器 ＋ 雙模式 AI 研報引擎**（`⚡ 30秒快篩` 400 字雙核簡報 ＋ `📑 外資深研報告` 8 大章節・4 圖表・跨 AI 自動成檔／存 PDF 協議）

## 個人台股生態鏈（4 站互聯）
| 站點 | 定位 | 連結 |
|---|---|---|
| 📡 `tw-stock-screener` | 每日盤後選股、VIP 27 分點、35 官方產業 | https://traderdreamk.github.io/tw-stock-screener/ |
| 🧪 `tw-backtest-lab` | 6–8 年歷史日 K 與策略回測 | https://traderdreamk.github.io/tw-backtest-lab/ |
| 🌡️ `tw-macro-pulse` | 動能水溫、25 次題材 RRG、明日隔日沖名單 | https://traderdreamk.github.io/tw-macro-pulse/ |
| 📊 `tw-fundamental-lab` | **30 秒白話基本面・深度接單・CB 排雷與 PK（本站）** | https://traderdreamk.github.io/tw-fundamental-lab/ |

支援 URL 深連結：`?code=3661`（直達個股體檢卡）、`?tab=risks`（直達排雷牆）、`?compare=3017,3324,3653,8996`（開啟 2–4 檔並排 PK）。

## 自動更新排程（台灣時間 UTC+8，共用 `tw-fund-data-lock` 防併發）
- **平日盤後 `22:40`**：更新官方 PE/PB、注意股自結 EPS、內部人轉讓、流通 CB 市價與現金增資撥券（休市無變更優雅跳過不 commit；週五同步更新 307 桶）。
- **每月 `10 / 11 / 12 / 15 日 21:35`**：捕抓最新月營收與官方成長備註。
- **每週六 `10:00`**：同步季財報、基本資料、董監設質、5 年股利與法說會簡報 PDF。
- **每 4 小時**：自動分批補齊全市場主營業務簡介（30 天空業務冷卻＋補滿自動煞車）。
- **每 6 小時**：自動分批補齊活躍動能股池存貨／合約負債／CapEx（`t164sb03/05`，當季補滿自動煞車）。

## 本地測試與驗收
```bash
pip install -r requirements.txt
python3 -m py_compile scripts/*.py tests/*.py
python3 -m unittest discover -s tests -v
node --check assets/app.js
node --check assets/demo_bundle.js
node --test tests/test_frontend.mjs
```

> 免責聲明：所有資料來自 TWSE / TPEx / MOPS 免費公開資訊，參考價區間依自身 4 年歷史倍數換算，非目標價亦非買賣建議。
