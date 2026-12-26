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

test("15. parseUrlParams extracts valid 4-digit stock code and tab", () => {
  assert.deepEqual(JSON.parse(JSON.stringify(EX.parseUrlParams("?code=2330&tab=rev_high"))), { code: "2330", tab: "rev_high" });
  assert.deepEqual(JSON.parse(JSON.stringify(EX.parseUrlParams("?code=6588"))), { code: "6588", tab: "strong" });
});

test("16. parseUrlParams rejects XSS payloads, ETFs, and invalid tabs", () => {
  assert.deepEqual(JSON.parse(JSON.stringify(EX.parseUrlParams("?code=<script>&tab=evil"))), { code: "", tab: "strong" });
  assert.deepEqual(JSON.parse(JSON.stringify(EX.parseUrlParams("?code=0050&tab=risks"))), { code: "", tab: "risks" });
  assert.deepEqual(JSON.parse(JSON.stringify(EX.parseUrlParams("?code=2330%22onerror=1"))), { code: "", tab: "strong" });
});

test("17. bucketPathForCode maps codes deterministically to 000..199", () => {
  assert.equal(EX.bucketPathForCode("2330"), "./data/buckets/130.json");
  assert.equal(EX.bucketPathForCode("2881"), "./data/buckets/081.json");
  assert.equal(EX.bucketPathForCode("6446"), "./data/buckets/046.json");
  assert.equal(EX.bucketPathForCode("4763"), "./data/buckets/163.json");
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
  const sum = EX.buildPersonalEcoSummary(byCode, ["2330", "4174", "9999"], [{ code: "2330", shares: 100 }, { code: "6588", shares: 1000 }]);
  assert.equal(sum.totalMatched, 3); // 2330 deduped, 9999 ignored
  assert.equal(sum.strong, 1);
  assert.equal(sum.turn, 1);
  assert.equal(sum.air, 1);
  assert.equal(sum.riskWarn, 1); // 4174
});

test("21. buildPersonalEcoSummary handles empty or corrupted inputs gracefully", () => {
  const { byCode } = EX.decodeIndexRows(DEMO.index);
  const sum = EX.buildPersonalEcoSummary(byCode, null, "bad");
  assert.equal(sum.totalMatched, 0);
  assert.deepEqual(JSON.parse(JSON.stringify(sum.riskItems)), []);
});

test("22. buildAiReportPrompt includes all required sections for 2330", () => {
  const prompt = EX.buildAiReportPrompt(DEMO.details["2330"]);
  assert.ok(prompt.includes("2330 台積電"));
  assert.ok(prompt.includes("估值溫度計"));
  assert.ok(prompt.includes("近 6 個月營收"));
  assert.ok(prompt.includes("近 8 季單季還原財報"));
  assert.ok(prompt.includes("四盞白話排雷燈"));
  assert.ok(prompt.includes("300 字"));
});

test("23. buildAiReportPrompt marks flexible par value and self-reported EPS when present", () => {
  const sample = structuredClone(DEMO.details["4763"]);
  sample.se = [{ date: "2026-12-24", period: "115年11月", rev_m: 1127, eps: 0.42, eps_yoy: 40, par_note: "面額1元" }];
  const prompt = EX.buildAiReportPrompt(sample);
  assert.ok(prompt.includes("彈性面額非10元"));
  assert.ok(prompt.includes("注意股單月自結 EPS 速報"));
  assert.ok(prompt.includes("0.42 元"));
});

test("24. demo_bundle.js contains all 9 representative stocks with valid detail shapes", () => {
  for (const code of ["2330", "2881", "6446", "4174", "6588", "6865", "4763", "3661", "5314"]) {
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

// --- v1.1 手機介面根治、排序篩選、圖表封頂測試 ---

test("27. Mobile modal uses 100dvh flex drawer CSS with zero legacy vh calc clipping", () => {
  assert.match(html, /#stockModal\[open\]\s*\{[\s\S]*display:\s*flex;[\s\S]*flex-direction:\s*column;/);
  assert.match(html, /height:\s*100dvh;/);
  assert.match(html, /max-height:\s*100dvh;/);
  assert.match(html, /safe-area-inset-top/);
  assert.doesNotMatch(html, /max-h-\[92vh\]/);
  assert.doesNotMatch(html, /calc\(92vh-60px\)/);
  assert.match(html, /id="modalBody"[^>]*flex-1 min-h-0 overflow-y-auto overscroll-contain/);
});

test("28. #modalScreenerLink is visible on mobile (no hidden class) and v1.1 controls exist", () => {
  const linkMatch = html.match(/<a[^>]*id="modalScreenerLink"[^>]*>/);
  assert.ok(linkMatch, "Missing #modalScreenerLink");
  assert.doesNotMatch(linkMatch[0], /\bhidden\b/);
  assert.match(html, /id="filterExcludeConstruction"[^>]*checked/);
  assert.ok(html.includes('id="filterStrongRs"'));
  assert.ok(html.includes('id="sortSelect"'));
  assert.ok(html.includes("v1.1"));
  assert.equal(manifest.name.includes("v1.1"), true);
});

test("29. Sticky first column class present in CSS and all 5 table builders", () => {
  assert.match(html, /\.table-sticky td\.col-sticky-first[\s\S]*left:\s*0;/);
  const hits = (appJs.match(/col-sticky-first/g) || []).length;
  assert.ok(hits >= 12, `Expected >=12 sticky column markers across 5 tabs, got ${hits}`);
});

test("30. computeCompositeScore caps extreme YoY at +150% and penalizes red flags", () => {
  const steadyHighRs = { rs: 92, y3: 85, ry: 90, hi: 47, rd: 1, vd: 1, bm: 0 };
  const extremeOutlierLowRs = { rs: 35, y3: 8000, ry: 21143, hi: 47, rd: 0, vd: 1, bm: 0 };
  const redFlagStock = { rs: 92, y3: 85, ry: 90, hi: 47, rd: 1, vd: 1, bm: 4 };
  assert.ok(EX.computeCompositeScore(steadyHighRs) > EX.computeCompositeScore(extremeOutlierLowRs));
  assert.equal(EX.computeCompositeScore(steadyHighRs) - EX.computeCompositeScore(redFlagStock), 18);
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
  assert.deepEqual(
    EX.sortStockRows(sample, "cheap").map((x) => x.c),
    ["C", "B", "A", "D"],
  );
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

test("33. app.js includes river empty-state guidance and latest-point highlight", () => {
  assert.ok(appJs.includes("riverEmptyState"));
  assert.ok(appJs.includes("本股近 4 季虧損或無有效本益比資料"));
  assert.ok(appJs.includes("i === lastIdx ? 5 : 0"));
  assert.ok(appJs.includes("YoY 線封頂 ±300%（滑過看原值）"));
  assert.ok(appJs.includes("三率封頂 ±100%（滑過看原值）"));
});

