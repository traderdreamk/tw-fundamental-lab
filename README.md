# 📊 tw-fundamental-lab — 台股飆股 30 秒白話基本面・營收＆估值翻譯機 (v1.1)

專為**動能鎖漲交易者**打造的 `0 元/月` 純靜態基本面翻譯機。選股或漲停後點進來，**30 秒看懂**：
1. **真業績助攻 or 純籌碼空氣局？**（嚴格校準獲利底線＋48 個月營收加速度＋16 季單季還原三率與 EPS＋預設排除營建交屋波動＋RS 綜合排序）
2. **現在貴不貴、上面還有沒有肉？**（免算 PE 的 0–100% 估值溫度計，依體質自動切換 PE / PB / PSR 河流＋今日亮點標記）
3. **有沒有財務或籌碼地雷？**（真金白銀現金流/現金跑道、本業純度防灌水、董監設質與近 14 天內部人賣股、財務壓力與週轉天數）
4. **公司在做什麼、最近炒什麼故事？**（一句話主營業務、官方月營收備註自白書、注意股單月自結 EPS 驚喜度翻譯、法說會簡報 PDF 直達、一鍵複製 AI 研報 Prompt）

## 個人台股生態鏈（4 站互聯）
| 站點 | 定位 | 連結 |
|---|---|---|
| 📡 `tw-stock-screener` | 每日盤後選股、VIP 27 分點、35 官方產業 | https://traderdreamk.github.io/tw-stock-screener/ |
| 🧪 `tw-backtest-lab` | 6–8 年歷史日 K 與策略回測 | https://traderdreamk.github.io/tw-backtest-lab/ |
| 🌡️ `tw-macro-pulse` | 動能水溫、短線情緒、產業 RRG 輪動 | https://traderdreamk.github.io/tw-macro-pulse/ |
| 📊 `tw-fundamental-lab` | **30 秒白話基本面・估值河流與排雷（本站）** | https://traderdreamk.github.io/tw-fundamental-lab/ |

支援 URL 深連結：`?code=2330`（直接開啟指定個股 30 秒體檢卡）、`?tab=rev_high`（直接切換快篩榜）。

## 自動更新排程（台灣時間 UTC+8）
- **平日盤後 `22:40`**：更新當日官方 PE/PB、注意股單月自結 EPS 與內部人申報轉讓（週五同步寫入每週估值河流點進 200 個分桶）。
- **每月 `10 / 11 / 12 / 15 日 21:35`**：捕抓最新月營收與官方成長備註。
- **每週六 `10:00`**：同步最新季財報、基本資料、董監設質明細與本月／下月法說會簡報 PDF。
- **每 4 小時**：自動分批補齊全市場 2,000 家主營業務簡介（補滿自動煞車）。

## 本地測試與建置
```bash
pip install -r requirements.txt
python3 -m py_compile scripts/*.py tests/*.py
python3 -m unittest discover -s tests -v
node --check assets/app.js
node --check assets/demo_bundle.js
node --test tests/test_frontend.mjs
```

> 免責聲明：所有資料來自 TWSE / TPEx / MOPS 免費公開資訊，僅供個人研究參考，不構成任何投資建議。
