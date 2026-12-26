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
