import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";

const ROOT = path.resolve(import.meta.dirname, "..");
const html = fs.readFileSync(path.join(ROOT, "index.html"), "utf8");
const appJs = fs.readFileSync(path.join(ROOT, "assets/app.js"), "utf8");
const demoJs = fs.readFileSync(path.join(ROOT, "assets/demo_bundle.js"), "utf8");
const robotsTxt = fs.readFileSync(path.join(ROOT, "robots.txt"), "utf8");
const manifest = JSON.parse(fs.readFileSync(path.join(ROOT, "manifest.json"), "utf8"));

// 載入純函式模組至獨立 vm context
const ctx = { globalThis: {}, console, URL, URLSearchParams, Set, Map, Array, Object, Number, String, Boolean, Math, JSON };
ctx.globalThis = ctx;
vm.runInNewContext(demoJs, ctx);
vm.runInNewContext(appJs, ctx);
const EX = ctx.__TW_FUND_EXPORTS__;
const DEMO = ctx.TW_FUND_DEMO_BUNDLE;

// --- HTML / 隱私 / 安全靜態規範 ---

test("1. HTML has noindex, nofollow, noarchive, nosnippet and no-referrer", () => {
  assert.match(html, /name="robots"\s+content="noindex,\s*nofollow,\s*noarchive,\s*nosnippet"/i);
  assert.match(html, /name="googlebot"\s+content="noindex,\s*nofollow,\s*noarchive,\s*nosnippet"/i);
  assert.match(html, /name="referrer"\s+content="no-referrer"/i);
});

test("2. robots.txt disallows all crawling", () => {
  assert.match(robotsTxt, /User-agent:\s*\*/);
  assert.match(robotsTxt, /Disallow:\s*\//);
});

test("3. manifest.json valid Traditional Chinese metadata", () => {
  assert.equal(manifest.lang, "zh-Hant");
  assert.equal(manifest.display, "standalone");
  assert.ok(manifest.short_name.includes("白話基本面"));
});

test("4. CDN versions strictly pinned (Tailwind 3.4.17, Chart.js 4.4.1, Lucide 0.460.0)", () => {
  assert.ok(html.includes("https://cdn.tailwindcss.com/3.4.17"));
  assert.ok(html.includes("https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js"));
  assert.ok(html.includes("https://unpkg.com/lucide@0.460.0/dist/umd/lucide.min.js"));
});

test("5. Zero duplicate DOM IDs in index.html", () => {
  const ids = [...html.matchAll(/\bid="([^"]+)"/g)].map((m) => m[1]);
  const seen = new Set();
  const dups = [];
  for (const id of ids) {
    if (seen.has(id)) dups.push(id);
    seen.add(id);
  }
  assert.deepEqual(dups, [], `Duplicate IDs: ${dups.join(", ")}`);
});

test("6. Required core DOM IDs exist", () => {
  for (const id of [
    "stockSearchInput", "searchDropdown", "ecoPersonalRibbon", "tabBar",
    "filterIndustry", "filterMarket", "filterExcludeRed", "tableFilterInput",
    "tabTableHost", "stockModal", "modalHeaderTitle", "modalBody",
    "copyAiPromptBtn", "closeModalBtn", "toastBox", "themeToggleBtn", "demoBanner",
  ]) {
    assert.ok(html.includes(`id="${id}"`), `Missing id="${id}"`);
  }
});

test("7. Four-site ecosystem navigation bar present with rel=noopener noreferrer", () => {
  assert.ok(html.includes("https://traderdreamk.github.io/tw-stock-screener/"));
  assert.ok(html.includes("https://traderdreamk.github.io/tw-backtest-lab/"));
  assert.ok(html.includes("https://traderdreamk.github.io/tw-macro-pulse/"));
  assert.ok(html.includes("📡 盤後選股"));
  assert.ok(html.includes("🧪 回測實驗室"));
  assert.ok(html.includes("🌡️ 動能水溫"));
  assert.ok(html.includes("📊 白話基本面"));
  const anchors = [...html.matchAll(/<a\b[^>]*target="_blank"[^>]*>/g)].map((m) => m[0]);
  assert.ok(anchors.length >= 3);
  for (const a of anchors) {
    assert.match(a, /rel="noopener noreferrer"/);
  }
});

test("8. Zero GitHub admin links exposed in UI HTML", () => {
  assert.doesNotMatch(html, /github\.com\/traderdreamk/i);
});

test("9. Zero blocking alert/confirm/prompt dialogs in app.js", () => {
  assert.doesNotMatch(appJs, /\b(?:alert|confirm|prompt)\s*\(/);
});

test("10. localStorage writes strictly limited to tw_fund_* namespace", () => {
  const writes = [...appJs.matchAll(/localStorage\.setItem\(\s*['"]([^'"]+)['"]/g)].map((m) => m[1]);
  assert.ok(writes.length >= 1);
  for (const k of writes) {
    assert.ok(k.startsWith("tw_fund_"), `Forbidden localStorage write key: ${k}`);
  }
  // 確保 HTML boot script 也不寫入非 tw_fund_* 鍵
  assert.doesNotMatch(html, /localStorage\.setItem\(/);
});

test("11. Chart.js canvas containers use fixed height class h-64 and maintainAspectRatio: false", () => {
  const matches = appJs.match(/class="relative h-64 w-full"><canvas id="(?:rev|fin|river)Chart"/g) || [];
  assert.equal(matches.length, 3);
  const ratioCount = (appJs.match(/maintainAspectRatio:\s*false/g) || []).length;
  assert.equal(ratioCount, 3);
});

test("12. External links in app.js enforce rel=noopener noreferrer", () => {
  const targetBlank = [...appJs.matchAll(/target="_blank"[^>]*>/g)].map((m) => m[0]);
  assert.ok(targetBlank.length >= 3);
  for (const t of targetBlank) {
    assert.match(t, /rel="noopener noreferrer"/);
  }
});

// --- 純函式與安全邏輯測試 ---

test("13. escHtml escapes all HTML special characters", () => {
  assert.equal(EX.escHtml(`<script>alert("x"&'y')</script>`), "&lt;script&gt;alert(&quot;x&quot;&amp;&#39;y&#39;)&lt;/script&gt;");
  assert.equal(EX.escHtml(null), "");
});

test("14. safeHttpUrl blocks javascript:/data: and allows https:/http:", () => {
  assert.equal(EX.safeHttpUrl("javascript:alert(1)"), "");
  assert.equal(EX.safeHttpUrl("data:text/html,<script>x</script>"), "");
  assert.equal(EX.safeHttpUrl("ftp://example.com/a"), "");
  assert.equal(EX.safeHttpUrl("https://mopsov.twse.com.tw/nas/STR/6588.pdf"), "https://mopsov.twse.com.tw/nas/STR/6588.pdf");
});

test("15. parseUrlParams extracts valid 4-digit stock code, tab, and compare", () => {
  assert.deepEqual(JSON.parse(JSON.stringify(EX.parseUrlParams("?code=2330&tab=rev_high"))), { code: "2330", tab: "rev_high", compare: [] });
  assert.deepEqual(JSON.parse(JSON.stringify(EX.parseUrlParams("?code=6588"))), { code: "6588", tab: "strong", compare: [] });
  assert.deepEqual(
    JSON.parse(JSON.stringify(EX.parseUrlParams("?compare=3017,3324,3653,8996,2330,0050,9103"))),
    { code: "", tab: "strong", compare: ["3017", "3324", "3653", "8996"] },
  );
});

test("16. parseUrlParams rejects XSS payloads, ETFs, TDRs, and invalid tabs", () => {
  assert.deepEqual(JSON.parse(JSON.stringify(EX.parseUrlParams("?code=<script>&tab=evil"))), { code: "", tab: "strong", compare: [] });
  assert.deepEqual(JSON.parse(JSON.stringify(EX.parseUrlParams("?code=0050&tab=risks"))), { code: "", tab: "risks", compare: [] });
  assert.deepEqual(JSON.parse(JSON.stringify(EX.parseUrlParams("?code=9103&tab=strong"))), { code: "", tab: "strong", compare: [] });
  assert.deepEqual(JSON.parse(JSON.stringify(EX.parseUrlParams("?code=2330%22onerror=1"))), { code: "", tab: "strong", compare: [] });
});

test("17. bucketPathForCode maps codes deterministically with dynamic num_buckets (default 307)", () => {
  assert.equal(EX.DEFAULT_NUM_BUCKETS, 307);
  assert.equal(EX.bucketPathForCode("2330"), `./data/buckets/${String(2330 % 307).padStart(3, "0")}.json`);
  assert.equal(EX.bucketPathForCode("2881"), `./data/buckets/${String(2881 % 307).padStart(3, "0")}.json`);
  assert.equal(EX.bucketPathForCode("2330", 200), "./data/buckets/130.json");
  assert.equal(EX.bucketPathForCode("4763", 200), "./data/buckets/163.json");
});

test("18. formatValuationZone maps all 4 color bands and null short-history", () => {
  assert.equal(EX.formatValuationZone(12).label, "便宜區");
  assert.equal(EX.formatValuationZone(50).label, "合理區");
  assert.equal(EX.formatValuationZone(82).label, "偏熱區");
  assert.equal(EX.formatValuationZone(95).label, "高檔警戒");
  assert.ok(EX.formatValuationZone(null).label.includes("尚短"));
});

test("19. decodeIndexRows converts columnar array into map and array", () => {
  const { list, byCode } = EX.decodeIndexRows(DEMO.index);
  assert.equal(list.length, DEMO.index.rows.length);
  assert.equal(byCode.get("2330").n, "台積電");
  assert.equal(byCode.get("4763").fx, 1);
});

test("20. buildPersonalEcoSummary combines holdings and watchlist without double counting", () => {
  const { byCode } = EX.decodeIndexRows(DEMO.index);
  const sum = EX.buildPersonalEcoSummary(byCode, ["2330", "8996", "9999"], [{ code: "2330", shares: 100 }, { code: "6588", shares: 1000 }]);
  assert.equal(sum.totalMatched, 3); // 2330 deduped, 9999 ignored
  assert.equal(sum.strong, 2);
  assert.equal(sum.turn, 1);
  assert.equal(sum.riskWarn, 1); // 8996 has dl=1 (CB hot)
});

test("21. buildPersonalEcoSummary handles empty or corrupted inputs gracefully", () => {
  const { byCode } = EX.decodeIndexRows(DEMO.index);
  const sum = EX.buildPersonalEcoSummary(byCode, null, "bad");
  assert.equal(sum.totalMatched, 0);
  assert.deepEqual(JSON.parse(JSON.stringify(sum.riskItems)), []);
});

test("22. buildAiReportPrompt includes all v2.1 sections and 400-char dual-core rules for 2330", () => {
  const prompt = EX.buildAiReportPrompt(DEMO.details["2330"]);
  assert.ok(prompt.includes("2330 台積電"));
  assert.ok(prompt.includes("估值溫度計"));
  assert.ok(prompt.includes("歷史倍數參考價區間"));
  assert.ok(prompt.includes("4年同月淡旺季"));
  assert.ok(prompt.includes("近 6 個月營收"));
  assert.ok(prompt.includes("近 8 季單季還原財報"));
  assert.ok(prompt.includes("四盞白話排雷燈"));
  assert.ok(prompt.includes("400 字以內"));
  assert.ok(prompt.includes("【題材純度鑑定】"));
  assert.ok(prompt.includes("【放空分析師踢館：3 個致命破綻】"));
  assert.ok(prompt.includes("【明日操作 2 個觀察錨點】"));
});

test("23. buildAiReportPrompt includes flexible par, self-EPS, dbs, dil, and dtw", () => {
  const sample = structuredClone(DEMO.details["8996"]);
  sample.fx = 1;
  sample.par_l = "1元";
  sample.se = [{ date: "2026-12-24", period: "115年11月", span_label: "雙月累計", rev_m: 1127, eps: 0.42, est_q_eps: 0.63, eps_yoy: 40, surprise_tag: "🔥 優於上季節奏" }];
  const prompt = EX.buildAiReportPrompt(sample);
  assert.ok(prompt.includes("彈性面額非10元"));
  assert.ok(prompt.includes("存貨 vs 合約負債深度體檢"));
  assert.ok(prompt.includes("流通可轉債 CB"));
  assert.ok(prompt.includes("明日 09:00 純隔日沖高危名單"));
  assert.ok(prompt.includes("雙月累計"));
  assert.ok(prompt.includes("0.42 元"));
});

test("24. demo_bundle.js contains v2.1 representative stocks with valid detail shapes", () => {
  assert.equal(DEMO.index.schema_version, 2);
  assert.equal(DEMO.index.num_buckets, 307);
  for (const code of ["2330", "3661", "8996", "3017", "6870", "2881", "6446", "6588", "4763"]) {
    assert.ok(DEMO.details[code], `Missing demo detail ${code}`);
    assert.ok(DEMO.details[code].val?.mode);
    assert.ok(DEMO.details[code].rk?.cash);
  }
});

test("25. VERDICT_META covers all 5 integer verdict codes", () => {
  for (const k of [1, 2, 3, 4, 5]) {
    assert.ok(EX.VERDICT_META[k]?.label);
  }
});

test("26. Taiwan color convention uses rose/red for up and emerald/green for down", () => {
  assert.match(html, /\.tw-up\s*\{\s*color:\s*#e11d48/);
  assert.match(html, /\.tw-down\s*\{\s*color:\s*#059669/);
});

// --- v1.1 & v2.0 手機介面、比較器、排序篩選、無障礙測試 ---

test("27. Mobile stockModal & compareModal use 100dvh flex drawer CSS", () => {
  assert.match(html, /#stockModal\[open\],\s*#compareModal\[open\]\s*\{[\s\S]*display:\s*flex;[\s\S]*flex-direction:\s*column;/);
  assert.match(html, /height:\s*100dvh;/);
  assert.match(html, /max-height:\s*100dvh;/);
  assert.match(html, /safe-area-inset-top/);
  assert.doesNotMatch(html, /max-h-\[92vh\]/);
  assert.doesNotMatch(html, /calc\(92vh-60px\)/);
  assert.match(html, /id="modalBody"[^>]*flex-1 min-h-0 overflow-y-auto overscroll-contain/);
  assert.match(html, /id="compareModalBody"[^>]*flex-1 min-h-0 overflow-y-auto overscroll-contain/);
});

test("28. v2.3.2 controls, version tags, and ?v=2.3.2 cache busting exist", () => {
  const linkMatch = html.match(/<a[^>]*id="modalScreenerLink"[^>]*>/);
  assert.ok(linkMatch, "Missing #modalScreenerLink");
  assert.doesNotMatch(linkMatch[0], /\bhidden\b/);
  assert.match(html, /id="filterExcludeConstruction"[^>]*checked/);
  assert.ok(html.includes('id="filterStrongRs"'));
  assert.ok(html.includes('id="sortSelect"'));
  assert.ok(html.includes("v2.3.2"));
  assert.ok(html.includes("assets/demo_bundle.js?v=2.3.2"));
  assert.ok(html.includes("assets/app.js?v=2.3.2"));
  assert.equal(manifest.name.includes("v2.3.2"), true);
});

test("29. Sticky first column class present in CSS and all tables", () => {
  assert.match(html, /\.table-sticky td\.col-sticky-first[\s\S]*left:\s*0;/);
  const hits = (appJs.match(/col-sticky-first/g) || []).length;
  assert.ok(hits >= 16, `Expected >=16 sticky column markers across tabs + compareModal, got ${hits}`);
});

test("30. computeCompositeScore caps extreme YoY, rewards bull deep_bs, and extra-penalizes pledge/sell", () => {
  const steadyHighRs = { rs: 92, y3: 85, ry: 90, hi: 47, rd: 1, vd: 1, bm: 0, db: 0 };
  const bullOrderStock = { ...steadyHighRs, db: 1 };
  const stuffingStock = { ...steadyHighRs, db: 3 };
  const extremeOutlierLowRs = { rs: 35, y3: 8000, ry: 21143, hi: 47, rd: 0, vd: 1, bm: 0, db: 0 };
  const pledgeRedStock = { ...steadyHighRs, bm: 4 }; // 18 + 10 extra penalty
  assert.ok(EX.computeCompositeScore(steadyHighRs) > EX.computeCompositeScore(extremeOutlierLowRs));
  assert.equal(+(EX.computeCompositeScore(bullOrderStock) - EX.computeCompositeScore(steadyHighRs)).toFixed(2), 8);
  assert.equal(+(EX.computeCompositeScore(steadyHighRs) - EX.computeCompositeScore(stuffingStock)).toFixed(2), 12);
  assert.equal(+(EX.computeCompositeScore(steadyHighRs) - EX.computeCompositeScore(pledgeRedStock)).toFixed(2), 28);
});

test("31. sortStockRows supports composite, rs, yoy, and cheap modes", () => {
  const sample = [
    { c: "A", rs: 60, ry: 20, y3: 20, hi: 0, rd: 0, vd: 1, bm: 0, vp: 80 },
    { c: "B", rs: 95, ry: 80, y3: 70, hi: 24, rd: 1, vd: 1, bm: 0, vp: 50 },
    { c: "C", rs: 50, ry: 500, y3: 300, hi: 12, rd: 0, vd: 1, bm: 0, vp: 15 },
    { c: "D", rs: 70, ry: 10, y3: 10, hi: 0, rd: 0, vd: 3, bm: 0, vp: null },
  ];
  assert.equal(EX.sortStockRows(sample, "composite")[0].c, "B");
  assert.equal(EX.sortStockRows(sample, "rs")[0].c, "B");
  assert.equal(EX.sortStockRows(sample, "yoy")[0].c, "C");
  assert.deepEqual(EX.sortStockRows(sample, "cheap").map((x) => x.c), ["C", "B", "A", "D"]);
});

test("32. clampSeriesForPlot clamps extreme YoY/margins while preserving raw tooltip values", () => {
  const resYoy = EX.clampSeriesForPlot([-250, -50, 120, 21143.8, null], -100, 300);
  assert.deepEqual(JSON.parse(JSON.stringify(resYoy.plotted)), [-100, -50, 120, 300, null]);
  assert.deepEqual(JSON.parse(JSON.stringify(resYoy.raw)), [-250, -50, 120, 21143.8, null]);
  assert.equal(resYoy.clampedCount, 2);

  const resMargin = EX.clampSeriesForPlot([-4420, 35.2, 220], -100, 100);
  assert.deepEqual(JSON.parse(JSON.stringify(resMargin.plotted)), [-100, 35.2, 100]);
  assert.deepEqual(JSON.parse(JSON.stringify(resMargin.raw)), [-4420, 35.2, 220]);
  assert.equal(resMargin.clampedCount, 2);
});

test("33. app.js includes empty states for rev/fin/river charts and -100%～+300% clamp label", () => {
  assert.ok(appJs.includes("riverEmptyState"));
  assert.ok(appJs.includes("revEmptyState"));
  assert.ok(appJs.includes("finEmptyState"));
  assert.ok(appJs.includes("本股近 4 季虧損或無有效本益比資料"));
  assert.ok(appJs.includes("i === lastIdx ? 5 : 0"));
  assert.ok(appJs.includes("YoY 線封頂 -100%～+300%（滑過看原值）"));
  assert.ok(appJs.includes("三率封頂 ±100%（滑過看原值）"));
});

test("34. decodeApiFlags decodes packed v2.0 8-bit integer accurately", () => {
  const fl = 3 | 4 | 8 | (1 << 4) | (2 << 6);
  const dec = EX.decodeApiFlags(fl);
  assert.equal(dec.db, 3);
  assert.equal(dec.cb, true);
  assert.equal(dec.spo, true);
  assert.equal(dec.seps, 1);
  assert.equal(dec.seas, 2);
  const zero = EX.decodeApiFlags(0);
  assert.equal(zero.db, 0);
  assert.equal(zero.cb, false);
  assert.equal(zero.spo, false);
  assert.equal(zero.seps, 0);
  assert.equal(zero.seas, 0);
});

test("35. formatSeasonalityBadge formats positive/negative/neutral deviations", () => {
  const hi = EX.formatSeasonalityBadge({ s: 1, tag: "🔥 淡季不淡", d: 18.4 });
  assert.ok(hi.text.includes("淡季不淡"));
  assert.ok(hi.text.includes("+18.4pp"));
  const lo = EX.formatSeasonalityBadge({ s: 2, tag: "⚠️ 旺季不旺", d: -15.2 });
  assert.ok(lo.text.includes("-15.2pp"));
  assert.equal(EX.formatSeasonalityBadge(null).text, "");
});

test("36. formatRefPriceSummary formats P25/P50/P75/P90 and warnings", () => {
  const ref = EX.formatRefPriceSummary({ m: "PE", p25: 1780, p50: 2180, p75: 2650, p90: 3100, u50: 2.8, u90: 46.2, w: "僅供輔助" });
  assert.equal(ref.mode, "PE");
  assert.ok(ref.cheap.includes("1,780"));
  assert.equal(ref.mid, "2,180");
  assert.equal(ref.warn, "僅供輔助");
  assert.equal(EX.formatRefPriceSummary(null), null);
});

test("37. HTML includes mobile collapsible filter toggle and pulse banner", () => {
  assert.ok(html.includes('id="mobileFilterToggleBtn"'));
  assert.ok(html.includes('id="advancedFiltersWrap"'));
  assert.ok(html.includes('id="pulseBanner"'));
  assert.ok(html.includes('id="freshnessWarn"'));
});

test("38. Search input implements ARIA combobox contract", () => {
  assert.match(html, /id="stockSearchInput"[^>]*role="combobox"/);
  assert.match(html, /id="stockSearchInput"[^>]*aria-expanded="false"/);
  assert.match(html, /id="stockSearchInput"[^>]*aria-controls="searchDropdown"/);
  assert.ok(appJs.includes('input.setAttribute("aria-expanded", "true")'));
});

test("39. Keyboard accessibility (tabindex rows, Enter/Space open, focus restore)", () => {
  assert.ok(appJs.includes('el.setAttribute("tabindex", "0")'));
  assert.ok(appJs.includes("restoreTriggerFocus()"));
});

test("40. History API pushState and popstate support hardware back button", () => {
  assert.ok(appJs.includes("history.pushState"));
  assert.ok(appJs.includes('window.addEventListener("popstate"'));
});

test("41. Side-by-side compare modal controls and group PK button exist", () => {
  assert.ok(html.includes('id="compareBar"'));
  assert.ok(html.includes('id="openCompareBtn"'));
  assert.ok(html.includes('id="toggleCompareFromModalBtn"'));
  assert.ok(html.includes('id="compareModal"'));
  assert.ok(appJs.includes("data-compare-group"));
  assert.ok(appJs.includes("⚔️ 並排 PK 本族群"));
});

test("42. Detail modal uses case-insensitive RRG quadrant lookup", () => {
  assert.ok(appJs.includes('String(activeTh.s5 || "").toLowerCase()'));
  assert.ok(appJs.includes('String(activeTh.s20 || "").toLowerCase()'));
  assert.ok(appJs.includes("leading:"));
  assert.ok(appJs.includes("improving:"));
});

test("43. Risks tab renders SPO allotment and hot CB tables", () => {
  assert.ok(appJs.includes("近期現金增資撥券警報"));
  assert.ok(appJs.includes("流通可轉債（CB）高轉換套利賣壓警戒"));
});

test("44. Ref price card displays mandatory non-target-price disclaimer", () => {
  assert.ok(appJs.includes("依自身 4 年歷史倍數換算，非目標價亦非買賣建議"));
});

test("45. No unexpected external mutations or github.com admin links in demo_bundle.js", () => {
  assert.doesNotMatch(demoJs, /github\.com/i);
  assert.doesNotMatch(demoJs, /localStorage/);
});

// --- v2.1 自營級重度檢修＋30 秒實戰減法測試 ---

test("46. buildVerdictStripSummary renders elite leader and clean hazard capsule", () => {
  const vs = EX.buildVerdictStripSummary(DEMO.details["2330"]);
  assert.equal(vs.perf.isElite, true);
  assert.equal(vs.perf.label, "👑 業績標竿");
  assert.ok(vs.perf.reason.length > 0);
  assert.equal(vs.val.zone, "合理");
  assert.equal(vs.hazards.clean, true);
  assert.equal(vs.hazards.summaryText, "✅ 近期無明顯籌碼／財報雷");
});

test("47. buildVerdictStripSummary maps valuation percentile bands incl. >=90% 高檔勿追", () => {
  const base = structuredClone(DEMO.details["2330"]);
  base.val.pct = 94;
  assert.equal(EX.buildVerdictStripSummary(base).val.zone, "高檔勿追");
  base.val.pct = 82;
  assert.equal(EX.buildVerdictStripSummary(base).val.zone, "偏熱");
  base.val.pct = 18;
  assert.equal(EX.buildVerdictStripSummary(base).val.zone, "便宜");
  base.val.pct = null;
  assert.equal(EX.buildVerdictStripSummary(base).val.zone, "掛牌尚短");
});

test("48. buildVerdictStripSummary prioritizes top-2 highest hazards across dtw/CB130/heavy/SPO/lights/dbs/sei", () => {
  const risky = structuredClone(DEMO.details["8996"]);
  risky.el = 0;
  risky.dtw = { net: 3.1, rsn: "純隔日沖" };
  risky.dil = { cby: 12, cbd: 5.2, cbh: 1, cb_heavy: 1, r130: 2, s130: 31, spo: [{ t: "公", d: "2027-01-05", days: 8 }] };
  risky.rk = { bm: 12 }; // 設質 + 賣股
  risky.dbs = { c: 3, cls: "B", l: "⚠️ 庫存塞車警戒" };
  risky.sei = { s: -1, tag: "⚠️ 歷史自結曾灌水／業外撐場" };
  const vs = EX.buildVerdictStripSummary(risky);
  assert.equal(vs.hazards.clean, false);
  assert.equal(vs.hazards.top2.length, 2);
  assert.ok(vs.hazards.top2[0].includes("純隔日沖高危"));
  assert.ok(vs.hazards.top2[1].includes("130%強制贖回"));
  assert.ok(vs.hazards.summaryText.includes("（+"));
});

test("49. buildAiReportPrompt v2.1 injects elite, 4-class dbs, CB triple radar, sei, RRG, and strict rules", () => {
  const sample = structuredClone(DEMO.details["8996"]);
  sample.el = 0;
  sample.ths = ["th_thermal"];
  sample.subthemes = { th_thermal: { id: "th_thermal", name: "AI 散熱", s5: "leading", s20: "improving", chip: "法人買超" } };
  sample.dbs = { c: 3, cls: "B", qk: "2026-Q3", l: "⚠️ 庫存塞車警戒", inv: 12.5, ar: 8.1, cl: 1.2, iq: 15, iy: 45, cp: 8, cq: -5, cy: 10, cfk: "2026-Q3", ocf: 5.0, cap: 2.0, fcf: 3.0, gap: 35.0, pgap: 15.0, d: "連2季惡化" };
  sample.dil = { cby: 8.0, cbd: 4.5, cbh: 1, cb_heavy: 1, cb_ex: 0, s130: 25, r130: 1, cb_note: "💣 潛在轉換倒貨重壓", cb: [["89965", 8.0, 500, 140, "260101", 1, 10.0, 20.0, 25, 10]], spo: [] };
  sample.sei = { s: 1, tag: "✅ 自結誠信高", qk: "26Q3", est: 4.2, act: 4.5, n: 1 };
  const prompt = EX.buildAiReportPrompt(sample);
  assert.ok(prompt.includes("AI 散熱（5日RRG:領先／20日RRG:轉強／法人買超）"));
  assert.ok(prompt.includes("B類・製造/IC剪刀差"));
  assert.ok(prompt.includes("+15.0% → +35.0%"));
  assert.ok(prompt.includes("逼近130%贖回(連25/30日)"));
  assert.ok(prompt.includes("已轉 20%"));
  assert.ok(prompt.includes("✅ 自結誠信高"));
  assert.ok(prompt.includes("禁止出現「注意風險」"));
  assert.ok(prompt.includes("真受惠龍頭／二線跟風／純蹭題材"));
});

test("50. buildAiReportPrompt stays silent on missing sei and suppresses fake premium during CB ex-div", () => {
  const sample = structuredClone(DEMO.details["2330"]);
  delete sample.sei;
  sample.dil = { cby: 5.0, cbd: 2.0, cbh: 0, cb_heavy: 0, cb_ex: 1, s130: 0, r130: 0, cb_note: "除權息轉換價校準中", cb: [["23301", 5.0, 1000, 110, "260101", 0, 10.0, 50.0, 0, 4]], spo: [] };
  const prompt = EX.buildAiReportPrompt(sample);
  assert.ok(!prompt.includes("跨季誠信標籤"));
  assert.ok(prompt.includes("除權息轉換價校準中"));
  assert.ok(!prompt.includes("溢價率"));
});

test("51. Homepage quick filter bar exposes #filterEliteBtn outside #advancedFiltersWrap and #kpiElite", () => {
  assert.match(html, /id="filterEliteBtn"[^>]*aria-pressed="false"/);
  assert.ok(html.includes('id="kpiElite"'));
  assert.ok(html.includes('id="filterEliteCnt"'));
  const elitePos = html.indexOf('id="filterEliteBtn"');
  const advPos = html.indexOf('id="advancedFiltersWrap"');
  assert.ok(elitePos > 0 && advPos > elitePos, "#filterEliteBtn must appear before #advancedFiltersWrap");
});

test("52. app.js renders #verdictStrip, 4-class DBS cards, CB triple radar, and seiBadgeHtml", () => {
  assert.ok(appJs.includes('id="verdictStrip"'));
  assert.ok(appJs.includes("DBS_CLASS_META"));
  assert.ok(appJs.includes("seiBadgeHtml"));
  assert.ok(appJs.includes("130%強制贖回"));
  assert.ok(appJs.includes("除權息轉換價校準中"));
});

test("53. demo_bundle.js includes v2.1 el column and elite_leader stats", () => {
  assert.ok(DEMO.index.cols.includes("el"));
  assert.ok(typeof DEMO.index.stats.elite_leader === "number");
  const { byCode } = EX.decodeIndexRows(DEMO.index);
  assert.equal(byCode.get("2330").el, 1);
  assert.equal(byCode.get("2881").el, 0);
});

// --- v2.2 雙模式 AI 研報複製引擎測試 ---

test("54. buildHardDataSections produces consecutive Chinese section numbering without gaps", () => {
  const cn = ["一", "二", "三", "四", "五", "六", "七", "八"];
  const minimal = structuredClone(DEMO.details["2330"]);
  delete minimal.dbs;
  delete minimal.se;
  delete minimal.sei;
  minimal.cf = [{ date: "2027-01-14", topic: "Q4法說", pdf_url: "https://mopsov.twse.com.tw/nas/STR/2330.pdf" }];
  const headings = EX.buildHardDataSections(minimal).filter((l) => l.startsWith("## "));
  assert.equal(headings.length, 5);
  headings.forEach((h, i) => assert.ok(h.startsWith(`## ${cn[i]}、`), `Expected ## ${cn[i]}、 but got ${h}`));

  const deepHeadings = EX.buildHardDataSections(minimal, { includeDividends: true }).filter((l) => l.startsWith("## "));
  assert.equal(deepHeadings.length, 6);
  deepHeadings.forEach((h, i) => assert.ok(h.startsWith(`## ${cn[i]}、`), `Expected ## ${cn[i]}、 but got ${h}`));
});

test("55. buildDeepResearchPrompt includes 8 institutional chapters, 4 charts, honesty labels, and cross-AI A/B/C protocol", () => {
  const prompt = EX.buildDeepResearchPrompt(DEMO.details["2330"]);
  assert.ok(prompt.includes("Morgan Stanley / Goldman Sachs"));
  assert.ok(prompt.includes("解除 400 字上限"));
  for (const marker of [
    "官方硬數據", "聯網公開資料（附來源與日期）", "分析師模型推估",
    "封面摘要卡 Executive Summary",
    "商業模式、護城河與台灣同業橫向對比表",
    "營收動能與淡旺季突破解讀",
    "獲利品質、三率拆解與現金流／存貨／擴產診斷",
    "未來 1 年估值模型與 Bear / Base / Bull 三情境敏感度矩陣表",
    "毒舌放空分析師踢館（Red Team Bear Case）",
    "未來 3～6 個月催化劑日曆與交易員觀察手冊",
    "圖 1", "圖 2", "圖 3", "圖 4",
    "情況 A", "情況 B", "情況 C",
    "#FAF9F6", "#141518", "@media print", "列印／存成 PDF",
  ]) {
    assert.ok(prompt.includes(marker), `Missing marker: ${marker}`);
  }
});

test("56. buildDeepResearchPrompt switches Chapter 5 dynamically for CB vs non-CB stocks", () => {
  const withCb = structuredClone(DEMO.details["8996"]);
  withCb.dil = { cby: 5.0, cbd: 13.1, cbh: 0, cb_heavy: 0, cb_ex: 0, s130: 0, r130: 0, cb: [["45415", 3.0, 68.8, 109.3, "261222", 0, 3.0, 0.0, 0, 0]], spo: [] };
  const pCb = EX.buildDeepResearchPrompt(withCb);
  assert.ok(pCb.includes("【資本結構深度博弈：CB 稀釋與籌碼攻防專章】"));
  assert.ok(pCb.includes("Fully Diluted EPS"));
  assert.ok(pCb.includes("並疊加流通 CB 轉換價水平線"));

  const noCb = structuredClone(DEMO.details["2330"]);
  noCb.dil = null;
  const pNoCb = EX.buildDeepResearchPrompt(noCb);
  assert.ok(pNoCb.includes("【資本結構、5 年配息品質與董監籌碼穩定度】"));
  assert.ok(!pNoCb.includes("【資本結構深度博弈：CB 稀釋與籌碼攻防專章】"));
  assert.ok(!pNoCb.includes("並疊加流通 CB 轉換價水平線"));
});

test("57. buildDeepResearchPrompt auto-detects non-operating anomaly quarters like 25Q2", () => {
  const sample = structuredClone(DEMO.details["2330"]);
  sample.q = [["25Q1", 343507, 18.9, 6.4, 12.2, 0.62, 61696], ["25Q2", 407166, 24.7, 16.4, -9.5, -0.57, 4551]];
  const prompt = EX.buildDeepResearchPrompt(sample);
  assert.ok(prompt.includes("系統自動偵測到業外異常季度"));
  assert.ok(prompt.includes("25Q2（營益率 16.4% vs 淨利率 -9.5%）"));
  assert.ok(prompt.includes("還原常態本業獲利能力"));
});

test("58. Modal header exposes dual copy buttons with zero inline onclick handlers", () => {
  assert.ok(html.includes('id="copyAiPromptBtn"'));
  assert.ok(html.includes('id="copyDeepResearchBtn"'));
  assert.ok(html.includes("30秒快篩"));
  assert.ok(html.includes("外資深研報告"));
  assert.ok(html.includes("跨 AI 自動成檔"));
  assert.doesNotMatch(html, /\bonclick\s*=/i);
  assert.ok(appJs.includes("buildDeepResearchPrompt(state.currentDetail)"));
  assert.ok(appJs.includes("已複製外資深研報告 Prompt"));
});

test("59. buildDeepResearchPrompt includes 5Y dividend table and MOPS PDF URL", () => {
  const sample = structuredClone(DEMO.details["2330"]);
  sample.div = { st: 5, po: 42, y5: [[2026, 26.0, 0.0, 39, "261210"], [2025, 19.0, 0.0, 42, "251211"]] };
  sample.cf = [{ date: "2026-10-15", topic: "Q3法說", pdf_url: "https://mopsov.twse.com.tw/nas/STR/233020261015M001.pdf" }];
  const prompt = EX.buildDeepResearchPrompt(sample);
  assert.ok(prompt.includes("近 5 年股利配息穩定度"));
  assert.ok(prompt.includes("連續配息年數：**5 年**"));
  assert.ok(prompt.includes("https://mopsov.twse.com.tw/nas/STR/233020261015M001.pdf"));
});

// --- v2.3 Quiet Luxury 美編統一 ＋ 外資級多股橫向 PK 決策引擎測試 ---

test("60. Quiet Luxury dual-theme tokens and fonts are defined in index.html, manifest.json, and app.js", () => {
  for (const token of ["#F6F5F1", "#FFFFFF", "#E6E4DD", "#EFECE4", "#141518", "#575B66", "#090A0D", "#111318", "#23262F", "#171A21", "#F3F4F6", "#949BA8"]) {
    assert.ok(html.includes(token), `Missing Quiet Luxury token ${token} in index.html`);
  }
  assert.ok(html.includes("fonts.googleapis.com"));
  assert.ok(html.includes("JetBrains+Mono"));
  assert.ok(html.includes("Noto+Sans+TC"));
  assert.ok(html.includes("pk-win-cell"));
  assert.equal(manifest.background_color, "#090A0D");
  assert.equal(manifest.theme_color, "#090A0D");
  assert.ok(appJs.includes('meta[name="theme-color"]'));
  assert.ok(appJs.includes("#F6F5F1"));
  assert.ok(appJs.includes("#090A0D"));
  assert.ok(appJs.includes("#949BA8"));
});

test("61. computeComparePkHighlights selects growth, safe margin (excluding air), and cleanest risk winners", () => {
  const s1 = structuredClone(DEMO.details["2330"]);
  s1.c = "2330"; s1.n = "台積電"; s1.rs = 90; s1.vd = "strong_growth"; s1.rm = { y3: 35, yoy: 40, hi: 12 }; s1.q_ttm = { eps: 55, gm: 56 }; s1.val = { mode: "PE", cur: 20, pct: 55 }; s1.rk = { bm: 0 }; s1.dil = null;

  const s2 = structuredClone(DEMO.details["8996"]);
  s2.c = "8996"; s2.n = "高力"; s2.rs = 80; s2.vd = "strong_growth"; s2.rm = { y3: 62, yoy: 68, hi: 24 }; s2.q_ttm = { eps: 12, gm: 32 }; s2.val = { mode: "PE", cur: 35, pct: 72 }; s2.rk = { bm: 0 }; s2.dil = { cby: 8, cb_heavy: 1, r130: 1, s130: 18 };

  const s3 = structuredClone(DEMO.details["2330"]);
  s3.c = "9999"; s3.n = "空氣股"; s3.rs = 95; s3.vd = "chip_air"; s3.rm = { y3: 10, yoy: 5, hi: 0 }; s3.q_ttm = { eps: 0.2, gm: 15 }; s3.val = { mode: "PE", cur: 12, pct: 5 }; s3.rk = { bm: 4 }; s3.dil = null;

  const pk = EX.computeComparePkHighlights([s1, s2, s3]);
  assert.equal(pk.bestGrowth.c, "8996");
  assert.equal(pk.bestMargin.c, "2330"); // air stock 9999 excluded despite lower pct
  assert.equal(pk.cleanest.c, "2330"); // 0 red bits & no CB heavy/130%
  assert.equal(pk.winners.rs.has("9999"), true);
  assert.equal(pk.winners.rev.has("8996"), true);
  assert.equal(pk.winners.gm.has("2330"), true);
  assert.equal(pk.winners.val.has("2330"), true);
  assert.equal(pk.winners.risk.has("2330"), true);
});

test("62. buildComparePkPrompt packs 2–4 stocks with 7 sequential chapters, 4 charts, and no undefined/NaN", () => {
  const s1 = structuredClone(DEMO.details["2330"]);
  const s2 = structuredClone(DEMO.details["8996"]);
  const s3 = structuredClone(DEMO.details["2881"]);
  s3.q_ttm.gm = undefined;
  const prompt = EX.buildComparePkPrompt([s1, s2, s3]);
  assert.ok(prompt.includes("投資委員會（Investment Committee, IC）主席"));
  assert.ok(prompt.includes("2330 台積電 vs. 8996 高力 vs. 2881 富邦金"));
  assert.ok(prompt.includes("候選股 1：2330"));
  assert.ok(prompt.includes("候選股 2：8996"));
  assert.ok(prompt.includes("候選股 3：2881"));
  for (let i = 1; i <= 7; i++) {
    assert.ok(prompt.includes(`\n${i}. **`), `Missing chapter ${i}`);
  }
  for (const m of [
    "投資委員會最終裁決",
    "六大維度量化 PK 總評分表",
    "基本面成長含金量對決",
    "估值河流與上檔空間對決",
    "毒舌放空壓力測試",
    "2027 實戰情境劇本與換股觸發條件",
    "30 秒操盤手追蹤清單",
    "圖 1", "圖 2", "圖 3", "圖 4",
    "情況 A", "情況 B", "情況 C",
    "#FAF9F6", "#141518", "列印／存成 PDF",
    "嚴格禁止捏造",
  ]) {
    assert.ok(prompt.includes(m), `Missing marker: ${m}`);
  }
  assert.equal(/\bundefined\b/.test(prompt), false, "Prompt must not contain literal undefined");
  assert.equal(/\bNaN\b/.test(prompt), false, "Prompt must not contain literal NaN");
  assert.equal(EX.buildComparePkPrompt([]), "");
});

test("63. #compareModal exposes #copyComparePkPromptBtn and PK summary strip without inline onclick", () => {
  assert.ok(html.includes('id="copyComparePkPromptBtn"'));
  assert.ok(html.includes("複製外資級 PK 報告"));
  assert.ok(html.includes("PK報告"));
  assert.doesNotMatch(html, /\bonclick\s*=/i);
  assert.ok(appJs.includes('id="comparePkSummaryStrip"'));
  assert.ok(appJs.includes("buildComparePkPrompt(list)"));
  assert.ok(appJs.includes("外資級同業 PK 報告 Prompt"));
});

test("64. #stockModal exposes +PK toggle button matching v2.3 compact mobile labels", () => {
  assert.ok(html.includes('id="toggleCompareFromModalBtn"'));
  assert.ok(html.includes("+PK"));
  assert.ok(appJs.includes("✓ 已入PK"));
  assert.ok(appJs.includes("✓PK"));
});

// --- v2.3.1 外資研報閱讀＆真 PDF 輸出神器 ＋ 沙盒列印防呆測試 ---

test("65. Both deep research prompts enforce light paper default, pure inline SVG (forbid canvas/CDN), and sandbox-smart print button", () => {
  const deep = EX.buildDeepResearchPrompt(DEMO.details["2330"]);
  const pk = EX.buildComparePkPrompt([DEMO.details["2330"], DEMO.details["8996"]]);
  for (const [label, p] of [["deep", deep], ["pk", pk]]) {
    for (const marker of [
      "Quiet Luxury 淺色紙本排版",
      "#FFFFFF",
      "#F6F5F1",
      "一鍵深淺主題切換鈕",
      "圖表防空白鐵律",
      "嚴禁使用 `<canvas>`",
      "svg viewBox=\"0 0 800 320\"",
      "animation: false",
      "beforeprint",
      "沙盒智慧偵測列印鈕",
      "window.self !== window.top",
      "若 Gemini 預覽環境限制列印",
      "研報轉 PDF 轉換器",
      "break-inside: avoid",
    ]) {
      assert.ok(p.includes(marker), `[${label}] Missing marker: ${marker}`);
    }
    assert.equal(/\bundefined\b/.test(p), false, `[${label}] must not contain undefined`);
    assert.equal(/\bNaN\b/.test(p), false, `[${label}] must not contain NaN`);
  }
});

test("66. report-pdf.html exists with noindex, code-fence stripping, async img.decode print isolation, and IndexedDB tw_fund_reports_v1", () => {
  const reportPdfPath = path.join(ROOT, "report-pdf.html");
  assert.ok(fs.existsSync(reportPdfPath), "Missing report-pdf.html");
  const rHtml = fs.readFileSync(reportPdfPath, "utf8");
  assert.match(rHtml, /<meta[^>]*name="robots"[^>]*noindex,\s*nofollow,\s*noarchive/i);
  assert.ok(rHtml.includes('const DB_NAME = "tw_fund_reports_v1"'));
  assert.ok(rHtml.includes("function stripCodeFences("));
  assert.ok(rHtml.includes(".no-print"));
  assert.ok(rHtml.includes("break-inside: avoid"));
  assert.ok(rHtml.includes("toDataURL(\"image/png\")"));
  assert.ok(rHtml.includes("img.decode()"));
  assert.ok(rHtml.includes('inst.update("none")'));
  assert.ok(rHtml.includes("60000"));
  assert.ok(rHtml.includes("#printMirrorRoot"));
  assert.ok(rHtml.includes("btnPaperMode"));
  assert.ok(rHtml.includes("btnDownloadHtml"));
  assert.ok(rHtml.includes("btnSaveBookshelf"));
  // 確保嚴格不使用 localStorage 存報告內容（僅允許讀寫 tw_fund_theme / 唯讀 tw_v25_theme）
  const lsWrites = [...rHtml.matchAll(/localStorage\.setItem\(([^,]+)/g)].map((m) => m[1].trim());
  assert.deepEqual(lsWrites, ['"tw_fund_theme"'], `Unexpected localStorage writes: ${lsWrites.join(",")}`);
  // 無行內 onclick 或原生彈窗
  assert.doesNotMatch(rHtml, /\bonclick\s*=/i);
  assert.doesNotMatch(rHtml, /\b(alert|confirm|prompt)\s*\(/);
});

test("67. index.html exposes 📄 研報轉PDF link pointing to report-pdf.html", () => {
  assert.ok(html.includes('href="report-pdf.html"'));
  assert.ok(html.includes("📄 研報轉PDF"));
});

test("68. v2.3.2 upgrades ecosystem nav to 5 research sites and adds #modalAtlasLink deep link", () => {
  assert.ok(html.includes('href="https://traderdreamk.github.io/tw-industry-atlas/"'));
  assert.ok(html.includes("🗺️ 產業圖譜"));
  assert.ok(appJs.includes("id=\"modalAtlasLink\""));
  assert.ok(appJs.includes("tw-industry-atlas/?tab=stock&stock="));
  assert.ok(appJs.includes("🗺️ 產業上下游"));
});


