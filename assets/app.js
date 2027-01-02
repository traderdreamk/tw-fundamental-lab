/* tw-fundamental-lab v2.2 前端邏輯（雙模式 AI 研報引擎：30秒快篩＋外資級完整深度研究報告〔4圖表與跨AI成檔〕） */
(function (root) {
  "use strict";

  const SCREENER_BASE = "https://traderdreamk.github.io/tw-stock-screener/";
  const IC_TPEX_BASE = "https://ic.tpex.org.tw/company_basic.php?stk_code=";
  const VALID_TABS = new Set(["strong", "rev_high", "self_eps", "conferences", "risks"]);
  const DEFAULT_NUM_BUCKETS = 307;

  const VERDICT_META = {
    1: { key: "strong_growth", label: "🔥 真業績助攻", short: "真業績", cls: "bg-rose-500/15 text-rose-600 dark:text-rose-300 border-rose-500/30" },
    2: { key: "turnaround", label: "🌱 轉機翻揚", short: "轉機", cls: "bg-amber-500/15 text-amber-700 dark:text-amber-300 border-amber-500/30" },
    3: { key: "steady", label: "⚖️ 穩健一般", short: "穩健", cls: "bg-slate-500/15 text-slate-600 dark:text-slate-300 border-slate-500/30" },
    4: { key: "maturing", label: "⚡ 高檔鈍化", short: "鈍化", cls: "bg-yellow-500/15 text-yellow-700 dark:text-yellow-300 border-yellow-500/30" },
    5: { key: "chip_air", label: "💨 純籌碼空氣局", short: "空氣局", cls: "bg-purple-500/15 text-purple-700 dark:text-purple-300 border-purple-500/30" },
  };

  const DBS_CLASS_META = {
    A: { label: "A類・接單預收型", short: "接單型" },
    B: { label: "B類・製造/IC剪刀差", short: "製造/IC" },
    C: { label: "C類・金融業豁免", short: "金融豁免" },
    D: { label: "D類・通路/消費服務", short: "通路/服務" },
  };

  const RRG_ZH = {
    leading: { label: "領先", cls: "bg-rose-500/15 text-rose-600 dark:text-rose-300" },
    improving: { label: "轉強", cls: "bg-amber-500/15 text-amber-700 dark:text-amber-300" },
    weakening: { label: "轉弱", cls: "bg-sky-500/15 text-sky-600 dark:text-sky-300" },
    lagging: { label: "落後", cls: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300" },
  };

  // ---------------------------------------------------------------------------
  // 純函式工具（供瀏覽器與 Node test_frontend.mjs 共用驗證）
  // ---------------------------------------------------------------------------

  function escHtml(input) {
    return String(input ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeHttpUrl(raw) {
    const s = String(raw ?? "").trim();
    if (!s) return "";
    try {
      const u = new URL(s);
      if (u.protocol === "https:" || u.protocol === "http:") return u.href;
      return "";
    } catch (_e) {
      return "";
    }
  }

  function isCommonCode(raw) {
    const s = String(raw ?? "").trim();
    return /^\d{4}$/.test(s) && !s.startsWith("00") && !s.startsWith("91");
  }

  function parseUrlParams(searchStr) {
    const qs = new URLSearchParams(String(searchStr || "").replace(/^\?/, ""));
    const rawCode = String(qs.get("code") || "").trim();
    const code = isCommonCode(rawCode) ? rawCode : "";
    const rawTab = String(qs.get("tab") || "").trim();
    const tab = VALID_TABS.has(rawTab) ? rawTab : "strong";
    const rawCompare = String(qs.get("compare") || "").trim();
    const seen = new Set();
    const compare = [];
    if (rawCompare) {
      for (const part of rawCompare.split(",")) {
        const c = part.trim();
        if (isCommonCode(c) && !seen.has(c)) {
          seen.add(c);
          compare.push(c);
          if (compare.length >= 4) break;
        }
      }
    }
    return { code, tab, compare };
  }

  function bucketPathForCode(code, numBuckets = DEFAULT_NUM_BUCKETS) {
    const s = String(code || "").trim();
    const mod = Number.isInteger(Number(numBuckets)) && Number(numBuckets) > 0 ? Number(numBuckets) : DEFAULT_NUM_BUCKETS;
    const id = /^\d+$/.test(s)
      ? Number(s) % mod
      : Array.from(s).reduce((a, ch) => a + ch.charCodeAt(0), 0) % mod;
    return `./data/buckets/${String(id).padStart(3, "0")}.json`;
  }

  function decodeApiFlags(fl) {
    const v = Number.isFinite(Number(fl)) ? (Number(fl) | 0) : 0;
    return {
      db: v & 0x3,          // 0=未涵蓋 1=真接單備貨 2=中性 3=存貨塞貨
      cb: Boolean(v & 4),   // 流通 CB
      spo: Boolean(v & 8),  // 近期現增/撥券
      seps: (v >> 4) & 0x3, // 0=無 1=爆表/優於/轉盈 2=符合 3=低於/虧損/見光死
      seas: (v >> 6) & 0x3, // 0=常態 1=淡季不淡/超季節 2=旺季不旺/弱於季節
    };
  }

  function formatValuationZone(pctile) {
    if (pctile === null || pctile === undefined || !Number.isFinite(Number(pctile))) {
      return { label: "掛牌尚短，暫無歷史位階", cls: "text-slate-500 dark:text-slate-400", badge: "bg-slate-500/15 text-slate-600 dark:text-slate-300" };
    }
    const p = Number(pctile);
    if (p < 25) return { label: "便宜區", cls: "text-emerald-600 dark:text-emerald-400", badge: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300" };
    if (p < 75) return { label: "合理區", cls: "text-sky-600 dark:text-sky-400", badge: "bg-sky-500/15 text-sky-700 dark:text-sky-300" };
    if (p < 90) return { label: "偏熱區", cls: "text-amber-600 dark:text-amber-400", badge: "bg-amber-500/15 text-amber-700 dark:text-amber-300" };
    return { label: "高檔警戒", cls: "text-rose-600 dark:text-rose-400", badge: "bg-rose-500/15 text-rose-700 dark:text-rose-300" };
  }

  function formatSeasonalityBadge(seas) {
    if (!seas || !seas.tag) return { text: "", cls: "" };
    const s = Number(seas.s || 0);
    const cls = s === 1
      ? "bg-rose-500/15 text-rose-600 dark:text-rose-300 border-rose-500/30"
      : s === 2
        ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border-emerald-500/30"
        : "bg-slate-500/15 text-slate-600 dark:text-slate-300 border-slate-500/20";
    const extra = seas.d !== null && seas.d !== undefined && Number.isFinite(Number(seas.d))
      ? ` (${Number(seas.d) > 0 ? "+" : ""}${Number(seas.d).toFixed(1)}pp)`
      : "";
    return { text: `${seas.tag}${extra}`, cls };
  }

  function formatRefPriceSummary(ref) {
    if (!ref || ref.p50 === null || ref.p50 === undefined) return null;
    const fmt = (v) => (v === null || v === undefined || !Number.isFinite(Number(v)) ? "—" : Number(v).toLocaleString("zh-TW"));
    return {
      mode: ref.m || "PE",
      cheap: `≤ ${fmt(ref.p25)}`,
      mid: fmt(ref.p50),
      hot: `≥ ${fmt(ref.p75)}`,
      ceil: fmt(ref.p90),
      u50: ref.u50,
      u90: ref.u90,
      warn: ref.w || "",
    };
  }

  function formatNum(v, digits = 1, suffix = "") {
    if (v === null || v === undefined || !Number.isFinite(Number(v))) return "—";
    return `${Number(v).toFixed(digits)}${suffix}`;
  }

  function formatPctSigned(v, digits = 1) {
    if (v === null || v === undefined || !Number.isFinite(Number(v))) return "—";
    const n = Number(v);
    return `${n > 0 ? "+" : ""}${n.toFixed(digits)}%`;
  }

  function formatYi(vK) {
    if (vK === null || vK === undefined || !Number.isFinite(Number(vK))) return "—";
    const yi = Number(vK) / 100000;
    return Math.abs(yi) >= 100 ? `${yi.toFixed(0)} 億` : `${yi.toFixed(2)} 億`;
  }

  function formatYiDirect(yi) {
    if (yi === null || yi === undefined || !Number.isFinite(Number(yi))) return "—";
    const n = Number(yi);
    return Math.abs(n) >= 100 ? `${n.toFixed(0)} 億` : `${n.toFixed(2)} 億`;
  }

  function twSignClass(v) {
    if (v === null || v === undefined || !Number.isFinite(Number(v)) || Number(v) === 0) return "tw-flat";
    return Number(v) > 0 ? "tw-up" : "tw-down";
  }

  function lightBadge(lightObj) {
    const s = lightObj?.s || "na";
    if (s === "green") return { dot: "🟢", cls: "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300" };
    if (s === "yellow") return { dot: "🟡", cls: "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300" };
    if (s === "red") return { dot: "🔴", cls: "border-rose-500/35 bg-rose-500/10 text-rose-700 dark:text-rose-300" };
    return { dot: "⚪", cls: "border-slate-400/30 bg-slate-500/10 text-slate-600 dark:text-slate-300" };
  }

  function buildVerdictStripSummary(d) {
    if (!d) return null;
    const isElite = Boolean(d.el === 1);
    const vdMeta = Object.values(VERDICT_META).find((m) => m.key === d.vd) || VERDICT_META[3];
    const perfLabel = isElite ? "👑 業績標竿" : (d.vd_l || vdMeta.label);
    const perfTone = isElite
      ? "border-amber-500/45 bg-amber-500/12 text-amber-800 dark:text-amber-200"
      : vdMeta.cls;
    const perfReason = (Array.isArray(d.rsn) && d.rsn.length ? String(d.rsn[0]) : "") || (isElite ? "四道門檻全過，主升段基本面乾淨" : "詳見下方營收與三率明細");

    const mode = d.val?.mode || "PE";
    const curVal = d.val?.cur !== null && d.val?.cur !== undefined && Number.isFinite(Number(d.val.cur))
      ? `${Number(d.val.cur).toFixed(1)}x`
      : "—";
    const hasPct = d.val?.pct !== null && d.val?.pct !== undefined && Number.isFinite(Number(d.val.pct));
    const pctNum = hasPct ? Number(d.val.pct) : null;
    let valZone = "掛牌尚短";
    let valTone = "border-slate-300/70 dark:border-slate-700 bg-slate-500/10 text-slate-700 dark:text-slate-200";
    if (pctNum !== null) {
      if (pctNum < 25) {
        valZone = "便宜";
        valTone = "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300";
      } else if (pctNum < 75) {
        valZone = "合理";
        valTone = "border-sky-500/40 bg-sky-500/10 text-sky-700 dark:text-sky-300";
      } else if (pctNum < 90) {
        valZone = "偏熱";
        valTone = "border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300";
      } else {
        valZone = "高檔勿追";
        valTone = "border-rose-500/45 bg-rose-500/12 text-rose-700 dark:text-rose-300";
      }
    }

    // 彙整近 14 天高危地雷（依殺傷力優先序：隔日沖 > CB130%強制贖回 > CB倒貨重壓 > CB逼近130% > 現增撥券<=14天 > 4盞紅燈 > 存貨塞車 > 自結灌水）
    const items = [];
    if (d.dtw) {
      items.push(`💣 明日09:00純隔日沖高危${d.dtw.net !== null && d.dtw.net !== undefined ? `(${d.dtw.net}億)` : ""}`);
    }
    if (d.dil?.r130 === 2) {
      items.push(`🚨 CB觸發130%強制贖回(${d.dil.s130}日)`);
    }
    if (d.dil?.cb_heavy) {
      items.push("💣 CB潛在轉換倒貨重壓");
    }
    if (d.dil?.r130 === 1) {
      items.push(`⚡ CB逼近130%贖回(${d.dil.s130}/30日)`);
    }
    for (const sp of (d.dil?.spo || [])) {
      const days = Number(sp.days);
      if (Number.isFinite(days) && days >= -2 && days <= 14) {
        items.push(`🎟️ 現增${sp.t === "公" ? "撥券" : "基準"}(${days >= 0 ? `剩${days}天` : `剛過${Math.abs(days)}天`})`);
        break;
      }
    }
    const bm = Number(d.rk?.bm || 0);
    if (bm & 8) items.push("🔴 近14日內部人賣股");
    if (bm & 4) items.push("🔴 董監高設質紅燈");
    if (bm & 2) items.push("🔴 本業純度紅燈");
    if (bm & 1) items.push("🔴 現金流紅燈");
    if (bm & 16) items.push("🔴 財務壓力紅燈");
    if (d.dbs?.c === 3 && d.dbs?.l) {
      items.push(d.dbs.l);
    }
    if (d.sei?.s === -1) {
      items.push("⚠️ 歷史自結曾灌水");
    }

    const top2 = items.slice(0, 2);
    const clean = items.length === 0;
    const extraCnt = items.length > 2 ? `（+${items.length - 2}項）` : "";
    const hazardText = clean ? "✅ 近期無明顯籌碼／財報雷" : `${top2.join("；")}${extraCnt}`;
    const hazardTone = clean
      ? "border-emerald-500/35 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
      : "border-rose-500/45 bg-rose-500/12 text-rose-700 dark:text-rose-300";

    return {
      perf: { isElite, label: perfLabel, reason: perfReason, tone: perfTone },
      val: { mode, cur: curVal, pct: pctNum, zone: valZone, tone: valTone, headline: `${mode} ${curVal} · ${valZone}`, sub: pctNum !== null ? `4年歷史位階 ${pctNum}%` : "歷史資料尚短" },
      hazards: { clean, items, top2, summaryText: hazardText, tone: hazardTone },
    };
  }

  function buildPersonalEcoSummary(stockByCode, watchlist, holdings) {
    const seen = new Set();
    const matched = [];
    let strong = 0, turn = 0, air = 0, riskWarn = 0, eventHit = 0;

    function add(codeRaw, src) {
      const code = String(codeRaw || "").trim();
      if (!isCommonCode(code) || seen.has(code)) return;
      const item = stockByCode?.get ? stockByCode.get(code) : stockByCode?.[code];
      if (!item) return;
      seen.add(code);
      if (item.vd === 1) strong += 1;
      else if (item.vd === 2) turn += 1;
      else if (item.vd === 5) air += 1;
      if ((item.bm || 0) > 0 || (item.dl || 0) & 27) riskWarn += 1;
      if (item.se || item.cf) eventHit += 1;
      matched.push({ code, name: item.n, src, vd: item.vd, el: item.el || 0, bm: item.bm || 0, dl: item.dl || 0, db: item.db || 0, se: item.se || 0, cf: item.cf || 0, ry: item.ry });
    }

    for (const h of (Array.isArray(holdings) ? holdings : [])) {
      add(typeof h === "string" ? h : h?.code, "持股");
    }
    for (const w of (Array.isArray(watchlist) ? watchlist : [])) {
      add(typeof w === "string" ? w : w?.code, "自選");
    }
    return {
      totalMatched: matched.length,
      strong, turn, air, riskWarn, eventHit,
      riskItems: matched.filter((x) => x.bm > 0 || x.vd === 5 || (x.dl & 27) || x.db === 3),
      eventItems: matched.filter((x) => x.se || x.cf),
      all: matched,
    };
  }

  const CN_SECTION_NUMS = ["一", "二", "三", "四", "五", "六", "七", "八", "九", "十"];

  function buildHardDataSections(d, options = {}) {
    if (!d) return [];
    const lines = [];
    const vs = buildVerdictStripSummary(d);
    const eliteTxt = d.el === 1 ? "👑 業績主升段標竿（通過四道嚴格門檻）" : "未入選業績標竿（一般分級）";
    let secIdx = 0;
    const addSection = (title, bodyLines) => {
      const cn = CN_SECTION_NUMS[secIdx] || String(secIdx + 1);
      secIdx += 1;
      lines.push("");
      lines.push(`## ${cn}、${title}`);
      lines.push(...bodyLines);
    };

    // 基本盤、業績分級與估值溫度計
    const s1 = [];
    s1.push(`- 現價：${d.px ?? "—"} 元（${formatPctSigned(d.chg, 2)}）｜市值：約 ${d.mc ?? "—"} 億｜流通股數：${d.sh ? `${Number(d.sh).toLocaleString("zh-TW")} 股` : "—"}｜RS：${d.rs ?? "—"}｜每股面額：${d.par_l || "10元"}${d.fx ? "（⚠️ 彈性面額非10元）" : ""}`);
    s1.push(`- 系統白話定性：**${d.vd_l || "—"}**｜菁英分級：**${eliteTxt}**（${(d.rsn || []).join("；")}）`);
    s1.push(`- 估值溫度計：**${d.val?.mode || "PE"} = ${d.val?.cur ?? "—"}x**，4年歷史位階 **${d.val?.pct ?? "尚無"}%**（${vs?.val?.zone || d.val?.zone || "—"}）— ${d.val?.why || ""}`);
    if (d.ref) {
      s1.push(`- 歷史倍數參考價區間（非目標價）：便宜 ≤ ${d.ref.p25} 元｜中軸 ${d.ref.p50} 元 (${formatPctSigned(d.ref.u50)})｜偏熱 ≥ ${d.ref.p75} 元｜警戒 ${d.ref.p90} 元 (${formatPctSigned(d.ref.u90)})${d.ref.w ? ` ⚠️ ${d.ref.w}` : ""}`);
    }
    if (d.seas && d.seas.med !== null && d.seas.med !== undefined) {
      s1.push(`- 4年同月淡旺季：**${d.seas.tag}**（歷史同月 MoM 中位 ${formatPctSigned(d.seas.med)}，今年超季節 ${d.seas.d > 0 ? "+" : ""}${d.seas.d}pp）`);
    }
    s1.push(`- 主營業務：${d.biz || "（待補齊，請依官方產業與營收備註交叉研判）"}`);
    if (Array.isArray(d.ths) && d.ths.length) {
      const thParts = d.ths.map((tid) => {
        const th = d.subthemes?.[tid];
        if (!th) return tid;
        const r5 = RRG_ZH[String(th.s5 || "").toLowerCase()]?.label || th.s5 || "—";
        const r20 = RRG_ZH[String(th.s20 || "").toLowerCase()]?.label || th.s20 || "—";
        return `${th.name}（5日RRG:${r5}／20日RRG:${r20}${th.chip ? `／${th.chip}` : ""}）`;
      });
      s1.push(`- 所屬動能次題材 RRG：${thParts.join("；")}`);
    } else {
      s1.push(`- 所屬動能次題材 RRG：無對應熱門次題材（屬官方「${d.in}」）`);
    }
    addSection("基本盤、業績分級與估值溫度計", s1);

    // 四類產業存貨 / 合約負債深度體檢
    if (d.dbs) {
      const clsMeta = DBS_CLASS_META[d.dbs.cls] || { label: `產業分流(${d.dbs.cls || "B"})` };
      const s2 = [];
      s2.push(`- 產業分流：**${clsMeta.label}**｜判定：**${d.dbs.l}**（${d.dbs.qk || ""}）— ${d.dbs.d}`);
      if (d.dbs.cls === "C") {
        s2.push("- 說明：金融業不適用製造業存貨與合約負債模型。");
      } else if (d.dbs.cls === "D") {
        s2.push(`- 年報週轉天數：銷貨 ${d.dbs.id ?? "—"} 天｜收現 ${d.dbs.ad ?? "—"} 天`);
        s2.push(`- ${d.dbs.cfk || d.dbs.qk} YTD 累計真 FCF：${formatYiDirect(d.dbs.fcf)}（OCF ${formatYiDirect(d.dbs.ocf)} - CapEx ${formatYiDirect(d.dbs.cap)}）`);
      } else {
        const gapTxt = d.dbs.gap !== undefined && d.dbs.gap !== null
          ? `｜剪刀差(存貨YoY−營收YoY)：${d.dbs.pgap !== undefined && d.dbs.pgap !== null ? `${formatPctSigned(d.dbs.pgap)} → ` : ""}${formatPctSigned(d.dbs.gap)}`
          : "";
        s2.push(`- 存貨：${formatYiDirect(d.dbs.inv)}（QoQ ${formatPctSigned(d.dbs.iq)}／YoY ${formatPctSigned(d.dbs.iy)}）｜應收帳款：${formatYiDirect(d.dbs.ar)}${gapTxt}`);
        s2.push(`- 合約負債（流動+非流動）：${formatYiDirect(d.dbs.cl)}（佔季營收 ${formatNum(d.dbs.cp, 1, "%")}／QoQ ${formatPctSigned(d.dbs.cq)}／YoY ${formatPctSigned(d.dbs.cy)}）`);
        s2.push(`- ${d.dbs.cfk || d.dbs.qk} YTD 累計真 FCF：${formatYiDirect(d.dbs.fcf)}（OCF ${formatYiDirect(d.dbs.ocf)} - CapEx ${formatYiDirect(d.dbs.cap)}）`);
      }
      addSection("存貨 vs 合約負債深度體檢（四類產業防呆）& 真 FCF", s2);
    }

    // 近 3 個月營收動能、近 6 個月營收與官方備註原文
    const s3 = [];
    const rev6 = (d.rev || []).slice(-6);
    const rev3YoY = rev6.slice(-3).map((r) => `${String(r[0]).replace(/^(\d{2})(\d{2})$/, "20$1-$2")} ${formatPctSigned(r[2])}`).join(" → ");
    s3.push(`- 近 3 個月 YoY 軌跡：${rev3YoY || "—"}（3月均 ${formatPctSigned(d.rm?.y3)} vs 12月均 ${formatPctSigned(d.rm?.y12)}｜創 ${d.rm?.hi || 0} 月高）`);
    for (const r of rev6) {
      const ymStr = String(r[0]).replace(/^(\d{2})(\d{2})$/, "20$1-$2");
      s3.push(`- ${ymStr}：${formatYi(r[1])}｜YoY ${formatPctSigned(r[2])}｜MoM ${formatPctSigned(r[3])}`);
    }
    if ((d.rn || []).length) {
      s3.push("- 官方月營收備註原文：");
      for (const n of d.rn.slice(0, 6)) s3.push(`  - [${n[0]}] ${n[1]}`);
    }
    addSection("近 3 個月營收動能、近 6 個月營收與官方備註原文", s3);

    // 近 8 季單季還原財報
    const s4 = [];
    s4.push("| 季度 | 單季營收 | 毛利率 | 營益率 | 淨利率 | 還原EPS | 營業現金流 |");
    s4.push("|---|---:|---:|---:|---:|---:|---:|");
    for (const q of (d.q || []).slice(-8)) {
      s4.push(`| ${q[0]} | ${formatYi(q[1])} | ${formatNum(q[2], 1, "%")} | ${formatNum(q[3], 1, "%")} | ${formatNum(q[4], 1, "%")} | ${formatNum(q[5], 2)} | ${formatYi(q[6])} |`);
    }
    addSection("近 8 季單季還原財報（已防分割假虧損）", s4);

    // 四盞白話排雷燈、CB 三重雷達、現增與隔日沖警訊
    const s5 = [];
    const rk = d.rk || {};
    s5.push(`- 現金流燈：[${rk.cash?.label || "—"}] ${rk.cash?.desc || ""}`);
    s5.push(`- 本業純度燈：[${rk.pur?.label || "—"}] ${rk.pur?.desc || ""}`);
    s5.push(`- 董監設質與賣股燈：[${rk.gov?.label || "—"}] ${rk.gov?.desc || ""}`);
    s5.push(`- 財務壓力燈：[${rk.pre?.label || "—"}] ${rk.pre?.desc || ""}`);
    if (d.dil) {
      const cbList = Array.isArray(d.dil.cb) ? d.dil.cb : (Array.isArray(d.dil.cbs) ? d.dil.cbs : []);
      if (d.dil.cby > 0 || cbList.length > 0) {
        const cbTags = [];
        if (d.dil.r130 === 2) cbTags.push(`🚨 觸發130%強制贖回(連${d.dil.s130}日)`);
        else if (d.dil.r130 === 1) cbTags.push(`⚡ 逼近130%贖回(連${d.dil.s130}/30日)`);
        if (d.dil.cb_heavy) cbTags.push("💣 潛在轉換倒貨重壓");
        if (d.dil.cb_ex) cbTags.push("除權息轉換價校準中");
        else if (!cbTags.length && d.dil.cb_note) cbTags.push(d.dil.cb_note);
        else if (!cbTags.length && d.dil.cbh) cbTags.push("⚠️ 高轉換套利賣壓區");
        s5.push(`- 流通可轉債 CB：總餘額 ${d.dil.cby ?? "—"} 億（約佔市值 ${formatNum(d.dil.cbd, 1, "%")}）${cbTags.length ? `｜${cbTags.join("；")}` : ""}`);
        for (const item of cbList) {
          const [bc, outYi, cpx, mpx, cs, _hot, issYi, convPct, s130, fl] = item;
          const isEx = Boolean((fl || 0) & 4);
          let premTxt = "";
          if (isEx) {
            premTxt = "｜除權息轉換價校準中";
          } else if (mpx && cpx && d.px && cpx > 0 && d.px > 0) {
            const parity = (Number(d.px) / Number(cpx)) * 100;
            const prem = ((Number(mpx) - parity) / parity) * 100;
            premTxt = `｜溢價率 ${formatPctSigned(prem, 1)}`;
          }
          const digTxt = convPct !== null && convPct !== undefined ? `｜已轉 ${convPct}%（餘額剩 ${(100 - Number(convPct)).toFixed(1)}%）` : "";
          const s130Txt = s130 > 0 ? `｜130%連 ${s130}/30日` : "";
          s5.push(`  - ${bc}：餘 ${outYi}${issYi ? `/${issYi}` : ""} 億${digTxt}｜轉換價 ${cpx ?? "—"}｜CB市價 ${mpx ?? "—"}${premTxt}${s130Txt}｜起轉 ${cs || "—"}`);
        }
      }
      for (const sp of (d.dil.spo || [])) {
        s5.push(`- 近期現金增資（${sp.t === "公" ? "公開申購撥券" : "原股東認購基準"}）：${sp.d}（${sp.days >= 0 ? `剩 ${sp.days} 天` : `已過 ${Math.abs(sp.days)} 天`}），承銷/認購價 ${sp.p ?? "—"} 元（折溢價 ${formatPctSigned(sp.disc)}）`);
      }
    }
    if (d.dtw) {
      s5.push(`- ⚠️ 跨站明日 09:00 純隔日沖高危名單：純隔日沖淨買 ${d.dtw.net ?? "—"} 億（${d.dtw.rsn || ""}）`);
    }
    addSection("四盞白話排雷燈、CB 三重雷達、現增與隔日沖警訊", s5);

    // 注意股自結 EPS 速報與歷史誠信兌現
    if ((d.se || []).length || d.sei) {
      const sSe = [];
      if (d.sei?.tag) {
        sSe.push(`- 跨季誠信標籤：**${d.sei.tag}**（歷史比對 ${d.sei.qk}：自結折季 ${formatNum(d.sei.est, 2)} 元 vs 正式季報 ${formatNum(d.sei.act, 2)} 元）`);
      }
      for (const s of (d.se || [])) {
        const spLbl = s.span_label || "單月";
        const cmpTxt = s.last_q_eps !== null && s.last_q_eps !== undefined ? `｜vs 上季 ${s.last_q_key || ""} EPS ${formatNum(s.last_q_eps, 2)} 元` : "";
        const estTxt = s.est_q_eps !== null && s.est_q_eps !== undefined ? `｜換算單季 ${formatNum(s.est_q_eps, 2)} 元` : "";
        sSe.push(`- ${s.date} 公告 **${s.period}（${spLbl}）**：營收 ${s.rev_m ?? "—"} 百萬、EPS **${s.eps} 元**（YoY ${formatPctSigned(s.eps_yoy)}）${estTxt}${cmpTxt} ${s.surprise_tag || ""}`);
      }
      addSection("注意股自結 EPS 速報與歷史誠信兌現", sSe);
    }

    // 近 5 年股利配息穩定度（外資深研模式附帶）
    if (options.includeDividends) {
      const sDiv = [];
      const y5 = Array.isArray(d.div?.y5) ? d.div.y5 : [];
      if (y5.length) {
        sDiv.push(`- 連續配息年數：**${d.div?.st ?? 0} 年**｜最新配息率：${d.div?.po !== null && d.div?.po !== undefined ? `${d.div.po}%` : "—"}`);
        sDiv.push("| 年度 | 現金股利(元) | 股票股利(元) | 配息率 | 除權息/董事會日 |");
        sDiv.push("|---|---:|---:|---:|---|");
        for (const [yr, cash, stk, po, exD] of y5) {
          sDiv.push(`| ${yr} | ${formatNum(cash, 2)} | ${stk > 0 ? formatNum(stk, 2) : "—"} | ${po !== null && po !== undefined ? `${po}%` : "—"} | ${exD || "—"} |`);
        }
      } else {
        sDiv.push("- 近 5 年暫無股利發放紀錄。");
      }
      addSection("近 5 年股利配息穩定度", sDiv);
    }

    // 近期法說會摘要與官方 MOPS PDF 連結
    if ((d.cf || []).length) {
      const sCf = [];
      for (const c of d.cf.slice(0, 3)) {
        const pdf = safeHttpUrl(c.pdf_url);
        const vid = safeHttpUrl(c.video_url);
        const ir = safeHttpUrl(c.ir_url);
        const links = [
          pdf ? `簡報 PDF：${pdf}` : "",
          vid ? `影音：${vid}` : "",
          ir ? `IR：${ir}` : "",
        ].filter(Boolean).join("｜");
        sCf.push(`- ${c.date || c.dt || "近期"}：${c.topic || "法說會"}${links ? `（${links}）` : ""}`);
      }
      addSection("近期法說會摘要與官方簡報連結", sCf);
    }

    return lines;
  }

  function buildAiReportPrompt(d) {
    if (!d) return "";
    const lines = [];
    lines.push(`你現在是台股自營交易室的「雙核研究員」（同時兼具產業多頭專家與毒舌放空分析師視角）。請嚴格根據以下已驗證官方硬數據，幫我完成 **${d.c} ${d.n}**（${d.m === "TWSE" ? "上市" : "上櫃"}／${d.in}）的 30 秒實戰作戰簡報：`);
    lines.push(...buildHardDataSections(d));
    lines.push("");
    lines.push("## 強制輸出規則（務必嚴格遵守）");
    lines.push("- 語言與字數：**繁體中文（台灣股市口語）、嚴格限 400 字以內**。");
    lines.push("- 禁語紅線：**禁止任何法說會官方空話、免責套話，禁止出現「注意風險」「審慎評估」「多方考量」等廢話**。");
    lines.push("- 必須嚴格按照以下三段固定格式輸出：");
    lines.push("1. **【題材純度鑑定】**：交叉比對主營業務與官方營收備註原文，明確給出「真受惠龍頭／二線跟風／純蹭題材」三選一與一句硬證據（禁止兩邊押寶）。");
    lines.push("2. **【放空分析師踢館：3 個致命破綻】**：強制扮演空頭研究員，只針對上述財報、估值、存貨/FCF、CB/現增或籌碼數據，直接挑出 3 個最可能讓追高者套牢的具體破綻。");
    lines.push("3. **【明日操作 2 個觀察錨點】**：列出 2 個明天盤中／盤後可直接驗證的硬條件（明確數字、價位倍數或事件日）。");
    return lines.join("\n");
  }

  function buildDeepResearchPrompt(d) {
    if (!d) return "";
    const cbList = Array.isArray(d.dil?.cbs) && d.dil.cbs.length
      ? d.dil.cbs
      : (Array.isArray(d.dil?.cb) ? d.dil.cb : []);
    const hasCb = cbList.length > 0 || Number(d.dil?.cby || 0) > 0;

    // 偵測近 8 季業外／匯損異常季度（如 4541 25Q2 營益率 16.4% vs 淨利率 -9.5%）
    const nonOpAnomalies = [];
    for (const q of (d.q || []).slice(-8)) {
      const qk = q[0];
      const om = q[3];
      const nm = q[4];
      if (om !== null && om !== undefined && nm !== null && nm !== undefined && Number.isFinite(Number(om)) && Number.isFinite(Number(nm))) {
        const omN = Number(om);
        const nmN = Number(nm);
        if ((omN > 5 && nmN < 0) || (omN < -5 && nmN > 0)) {
          nonOpAnomalies.push(`${qk}（營益率 ${omN.toFixed(1)}% vs 淨利率 ${nmN.toFixed(1)}%）`);
        }
      }
    }

    const lines = [];
    lines.push(`你現在是頂級外資賣方投行（Morgan Stanley / Goldman Sachs 水準）與台股自營部聯合首席研究員。請根據以下已驗證官方硬數據（並於環境支援時主動聯網查證最新公開資訊），為 **${d.c} ${d.n}**（${d.m === "TWSE" ? "上市" : "上櫃"}／${d.in}）撰寫一份**機構級完整深度研究報告**（繁體中文台灣股市用語、徹底解除 400 字上限，禁止空話套話）。`);
    lines.push(...buildHardDataSections(d, { includeDividends: true }));

    lines.push("");
    lines.push("## 外部聯網補證與誠實紀律");
    lines.push("- **聯網補證優先順序**：若你具備聯網搜尋能力，請主動查詢：① 最新法說會重點（優先讀取上方附帶之官方 MOPS PDF 連結）、② 關鍵上下游與主要大客戶、③ 2～3 家台灣同業最新估值與毛利/成長率橫向對比、④ 近期重大新聞／擴產／訂單動態。");
    lines.push("- **資料來源嚴格標記**：報告內每項關鍵數據與論點必須明確區分並標註來源標籤：**「官方硬數據」**、**「聯網公開資料（附來源與日期）」**、**「分析師模型推估」**。查無公開來源者直接寫「待查證」，絕不憑空捏造數字。");

    lines.push("");
    lines.push("## 必備 8 大外資投行章節（請完整撰寫，勿省略）");
    lines.push("1. **封面摘要卡 Executive Summary**：明確評級（強力買進／區間操作／中性觀望／避開）、核心投資論點（3 點硬證據）、關鍵財務與估值速查表。");
    lines.push("2. **商業模式、護城河與台灣同業橫向對比表**：拆解營收與毛利結構、關鍵客戶與產業鏈定位、與 2～3 家台灣同業的毛利率／營收 YoY／PE 或 PB 對比表。");
    lines.push("3. **營收動能與淡旺季突破解讀**：結合近 6 個月營收、官方備註與 4 年同月淡旺季中位數，推演最新單季營收與獲利落點（區分真實成長 vs 基期/季節效應）。");
    if (nonOpAnomalies.length) {
      lines.push(`4. **獲利品質、三率拆解與現金流／存貨／擴產診斷**：解析毛利率、營益率與淨利率變化、存貨/合約負債與真 FCF。**⚠️ 系統自動偵測到業外異常季度：${nonOpAnomalies.join("、")}——本章必須深度拆解業外損益／匯損／一次性干擾，並還原常態本業獲利能力。**`);
    } else {
      lines.push("4. **獲利品質、三率拆解與現金流／存貨／擴產診斷**：解析近 8 季毛利率、營益率、淨利率趨勢與營業槓桿，搭配四類產業分流之存貨／合約負債與 YTD 真 FCF 判斷獲利含金量與擴產循環。");
    }
    if (hasCb) {
      lines.push("5. **【資本結構深度博弈：CB 稀釋與籌碼攻防專章】**：針對上述流通 CB（發行總額、尚餘餘額、轉換價、CB 市價、起轉日與 130% 連續交易日），強制精算**全部轉換後之股本稀釋幅度與完全稀釋 EPS（Fully Diluted EPS）**，並推演轉換價套利壓力帶 vs 130% 強制贖回逼轉劇本。");
    } else {
      lines.push("5. **【資本結構、5 年配息品質與董監籌碼穩定度】**：剖析近 5 年現金/股票股利穩定度與配息率、自由現金流對股利覆蓋度、以及董監設質比與內部人申報轉讓對籌碼的實質影響。");
    }
    lines.push("6. **未來 1 年估值模型與 Bear / Base / Bull 三情境敏感度矩陣表**：列出假設條件、預估 EPS × 本益比（或 PB/PSR）推演區間與對應上/下行幅度（務必明確標註「非投資建議，僅供研究情境模擬」）。");
    lines.push("7. **毒舌放空分析師踢館（Red Team Bear Case）**：強制切換空頭視角，只針對硬數據挑出 **4 個最致命的破綻**，並為每個論點訂出**明確的證偽與止損觀察條件**。");
    lines.push("8. **未來 3～6 個月催化劑日曆與交易員觀察手冊**：整理法說會、營收公布、財報開獎、除權息／CB 起轉與贖回觀察點，並給出可執行的操作檢查清單。");

    lines.push("");
    lines.push("## 必附 4 張視覺化圖表規格（嚴格基於上方真實數據）");
    lines.push("- **圖 1**：近 8 季單季營收（長條柱）× 毛利率／營益率／淨利率（折線）雙軸圖。");
    lines.push("- **圖 2**：近 6 個月月營收（長條柱）× YoY%（折線）動能圖。");
    lines.push(`- **圖 3**：估值河流定位圖（標示現價、便宜 P25 / 中軸 P50 / 偏熱 P75 / 警戒 P90${hasCb ? "，並疊加流通 CB 轉換價水平線" : ""}）。`);
    lines.push("- **圖 4**：Bear / Base / Bull 三情境 EPS × 本益比估值敏感度矩陣圖表（熱力色塊或分組長條）。");

    lines.push("");
    lines.push("## 跨 AI 環境自適應「出圖＋文件檔」交付協議（請自動偵測你所在環境並擇一執行）");
    lines.push("- **情況 A（支援 HTML Artifact / Canvas，如 Claude Artifacts、Gemini Canvas）**：請直接產出**單檔自包含 HTML 機構研究報告**，預設採用 **Quiet Luxury 淺色紙本排版（白底 `#FFFFFF`／暖白 `#F6F5F1`、`#FAF9F6`、深墨字 `#141518`、1px 細灰線、台股紅漲 `#e11d48`／綠跌 `#059669`）並附一鍵深淺主題切換鈕**。**【圖表防空白鐵律】嚴禁使用 `<canvas>` 或任何外部 Chart.js / ECharts / D3 CDN（避免手機、離線與 PDF 列印出現空白框）；上述 4 張真實數據圖表一律強制使用「純原生內嵌 `<svg viewBox=\"0 0 800 320\" xmlns=\"http://www.w3.org/2000/svg\">`」向量圖直接繪製完整座標軸、格線、柱體／折線／散點、圖例與精確數值標籤（若例外環境必須輸出 Chart.js，須同時掛載 `beforeprint` 轉靜態圖並關閉動畫 `animation: false`）**。內建 `@media print` A4 分頁防切斷樣式（`break-inside: avoid`、`html, body { background: #FFFFFF !important; margin: 0; padding: 0; }`），頂部「列印／存成 PDF」按鈕須實作為**「沙盒智慧偵測列印鈕」**：點擊時偵測若處於受限 `iframe`（`window.self !== window.top`），除嘗試呼叫 `window.print()` 外，**立即彈出頁內提示條**提醒：「`若 Gemini 預覽環境限制列印，請點右上角「複製程式碼」貼至【研報轉 PDF 轉換器】，或改用外部瀏覽器開啟即可存 PDF`」。");
    lines.push("- **情況 B（支援 Python 執行與檔案下載，如 ChatGPT Code Interpreter）**：請用 Python 繪製 **4 張高解析度繁體中文圖表**並打包輸出可直接下載的 `.html`（或 `.pdf`）完整研究報告文件檔，同時於對話中提供精華摘要。");
    lines.push("- **情況 C（純文字環境）**：請輸出完整 **8 大章節專業 Markdown**（含完整表格與 Mermaid 圖表），並於文末附上可獨立存成 `.html`（瀏覽器雙擊即看含 4 圖與一鍵存 PDF）的完整單檔 HTML 程式碼。");
    return lines.join("\n");
  }

  function countRedBits(bm) {
    let x = Number(bm) || 0;
    let cnt = 0;
    while (x > 0) {
      cnt += x & 1;
      x >>= 1;
    }
    return cnt;
  }

  function isNonAirStock(d) {
    if (!d) return false;
    return d.vd !== "chip_air" && d.vd !== "air" && d.vd !== 5;
  }

  function computeComparePkHighlights(details) {
    const list = (Array.isArray(details) ? details : []).filter(Boolean);
    const empty = {
      bestGrowth: null,
      bestMargin: null,
      cleanest: null,
      winners: { rs: new Set(), rev: new Set(), gm: new Set(), val: new Set(), risk: new Set() },
    };
    if (!list.length) return empty;

    const pickMax = (items, getter) => {
      let bestVal = -Infinity;
      const codes = new Set();
      for (const d of items) {
        const raw = getter(d);
        if (raw === null || raw === undefined || raw === "") continue;
        const v = Number(raw);
        if (!Number.isFinite(v)) continue;
        if (v > bestVal + 1e-9) {
          bestVal = v;
          codes.clear();
          codes.add(d.c);
        } else if (Math.abs(v - bestVal) <= 1e-9) {
          codes.add(d.c);
        }
      }
      return { codes, value: bestVal === -Infinity ? null : bestVal };
    };

    const pickMin = (items, getter) => {
      let bestVal = Infinity;
      const codes = new Set();
      for (const d of items) {
        const raw = getter(d);
        if (raw === null || raw === undefined || raw === "") continue;
        const v = Number(raw);
        if (!Number.isFinite(v)) continue;
        if (v < bestVal - 1e-9) {
          bestVal = v;
          codes.clear();
          codes.add(d.c);
        } else if (Math.abs(v - bestVal) <= 1e-9) {
          codes.add(d.c);
        }
      }
      return { codes, value: bestVal === Infinity ? null : bestVal };
    };

    const rsWin = pickMax(list, (d) => d.rs);
    const revWin = pickMax(list, (d) => d.rm?.y3);
    const gmWin = pickMax(list, (d) => d.q_ttm?.gm);
    const safePool = list.filter((d) => isNonAirStock(d) && Number(d.q_ttm?.eps ?? 0) > 0 && d.val?.pct !== null && d.val?.pct !== undefined);
    const valWin = pickMin(safePool, (d) => d.val?.pct);

    const riskScore = (d) => {
      const reds = countRedBits(d.rk?.bm);
      const cbPenalty = (d.dil?.cb_heavy ? 1 : 0) + (Number(d.dil?.r130 || 0) >= 1 ? 1 : 0);
      return reds * 10 + cbPenalty * 5;
    };
    const riskMin = pickMin(list, riskScore);
    // 若排雷分數平手，速覽「排雷最乾淨」以 RS 較高者代表，並保留平手高亮給同分乾淨股
    let cleanestCode = null;
    if (riskMin.codes.size) {
      const tied = list.filter((d) => riskMin.codes.has(d.c));
      tied.sort((a, b) => (Number(b.rs) || 0) - (Number(a.rs) || 0));
      cleanestCode = tied[0].c;
    }

    const bestGrowth = revWin.codes.size
      ? list.find((d) => revWin.codes.has(d.c)) || null
      : null;
    const bestMargin = valWin.codes.size
      ? list.find((d) => valWin.codes.has(d.c)) || null
      : null;
    const cleanest = cleanestCode
      ? list.find((d) => d.c === cleanestCode) || null
      : null;

    return {
      bestGrowth: bestGrowth ? { c: bestGrowth.c, n: bestGrowth.n, val: revWin.value } : null,
      bestMargin: bestMargin ? { c: bestMargin.c, n: bestMargin.n, val: valWin.value, mode: bestMargin.val?.mode || "PE" } : null,
      cleanest: cleanest ? { c: cleanest.c, n: cleanest.n, reds: countRedBits(cleanest.rk?.bm), cbRisk: Boolean(cleanest.dil?.cb_heavy || Number(cleanest.dil?.r130 || 0) >= 1) } : null,
      winners: {
        rs: list.length >= 2 ? rsWin.codes : new Set(),
        rev: list.length >= 2 ? revWin.codes : new Set(),
        gm: list.length >= 2 ? gmWin.codes : new Set(),
        val: list.length >= 2 ? valWin.codes : new Set(),
        risk: list.length >= 2 ? riskMin.codes : new Set(),
      },
    };
  }

  function buildComparePkPrompt(details) {
    const list = (Array.isArray(details) ? details : []).filter(Boolean).slice(0, 4);
    if (!list.length) return "";
    const namesLabel = list.map((d) => `${d.c} ${d.n}`).join(" vs. ");
    const lines = [];
    lines.push(`你現在是**台股外資研究部投資委員會（Investment Committee, IC）主席**，同時具備「產業多頭領隊」與「毒舌放空審計師」雙核視角。請嚴格依據以下 ${list.length} 檔候選股之官方已驗證硬數據，針對 **${namesLabel}** 進行機構級同業橫向 PK 決策分析（繁體中文台灣股市用語、禁止空話套話、嚴禁憑空捏造任何未提供之目標價、法人預估或財報數字）。`);

    lines.push("");
    lines.push("# A. 全量官方已驗證硬數據逐檔打包（零遺漏・口徑與單股外資深研報告一致）");
    list.forEach((d, idx) => {
      lines.push("");
      lines.push(`---`);
      lines.push(`### 候選股 ${idx + 1}：${d.c} ${d.n}（${d.m === "TWSE" ? "上市" : "上櫃"}／${d.in || "N/A"}）`);
      const sections = buildHardDataSections(d, { includeDividends: true });
      for (const s of sections) {
        lines.push(s.replace(/\bundefined\b/g, "N/A").replace(/\bNaN\b/g, "N/A"));
      }
    });

    lines.push("");
    lines.push("---");
    lines.push("# B. 外資投資委員會（IC）同業 PK 決策報告強制輸出規範");
    lines.push("");
    lines.push("## 必備 7 大強制章節（請依序編號 1–7 完整撰寫，勿跳號省略）");
    lines.push("1. **投資委員會最終裁決（首選勝出者、排序名單與條件式資金權重建議）**：明確給出若只能集中押注 1～2 檔的優先排序（冠軍／亞軍／觀望／避開）、一句核心裁決理由、條件式資金權重配置建議，並附合規聲明（僅供研究參考，非買賣建議）。");
    lines.push("2. **六大維度量化 PK 總評分表（滿分 10 分）**：以表格橫向評比每檔之「成長加速度、三率與獲利品質、估值安全邊際、現金流與資產負債表真實度、排雷與籌碼乾淨度、2027 催化劑與風報比」，並加總均分排名。");
    lines.push("3. **基本面成長含金量對決**：交叉比對官方月營收備註原文、近 6 月營收動能、4 年同月淡旺季超額表現、存貨 vs 合約負債（四類產業防呆），明確抓出誰是「真需求接單爆棚」、誰是「低基期或庫存灌水」。");
    lines.push("4. **估值河流與上檔空間對決**：以 4 年歷史百分位與 P25 / P50 中軸 / P75 / P90 警戒參考價區間（非目標價）精準比較「誰便宜又有爆發力、誰估值已透支」。");
    lines.push("5. **毒舌放空壓力測試（同場排雷生死鬥）**：逐一拆穿每檔最大罩門（CB 130% 強制贖回／倒貨重壓、現增撥券賣壓、董監高設質或內部人賣股、業外匯損灌水、注意股自結轉虧風險），不得只報喜不報憂。");
    lines.push("6. **2027 實戰情境劇本與換股觸發條件**：明確給出「出現什麼基本面或籌碼訊號時，應把資金從勝出股換到亞軍股，或全數撤退防守」的量化條件。");
    lines.push("7. **30 秒操盤手追蹤清單**：濃縮為 3～5 條下個月營收公告與近期法說會必盯的硬驗證點（含具體數字、日期或事件）。");

    lines.push("");
    lines.push("## 必附 4 張跨股同軸視覺化圖表規格（嚴禁虛構不存在數據，缺值標註 N/A）");
    lines.push("- **圖 1**：營收成長加速度（3 月均 YoY%）vs 估值位階（4 年百分位%）四象限散點對比圖。");
    lines.push("- **圖 2**：近 8 季毛利率與營益率跨股同軸折線疊圖。");
    lines.push("- **圖 3**：六大維度 IC 評分多股比較圖（分組長條圖或雷達圖）。");
    lines.push("- **圖 4**：歷史倍數參考價區間（現價 vs P50 中軸 vs P90 警戒空間%）跨股對比長條圖。");

    lines.push("");
    lines.push("## 跨 AI 軟體自適應成檔規範（請自動偵測你所在環境並擇一執行）");
    lines.push("- **情況 A（Gemini Canvas / Claude Artifact 等支援互動預覽環境）**：請直接產出**單檔自包含 HTML 機構級 PK 決策報告**，預設採用 **Quiet Luxury 淺色紙本排版（白底 `#FFFFFF`／暖白 `#F6F5F1`、`#FAF9F6`、深墨字 `#141518`、1px 細灰線、台股紅漲 `#e11d48`／綠跌 `#059669`、琥珀金勝出高亮）並附一鍵深淺主題切換鈕**。**【圖表防空白鐵律】嚴禁使用 `<canvas>` 或任何外部 Chart.js / ECharts / D3 CDN（避免手機、離線與 PDF 列印出現空白框）；上述 4 張真實數據圖表一律強制使用「純原生內嵌 `<svg viewBox=\"0 0 800 320\" xmlns=\"http://www.w3.org/2000/svg\">`」向量圖直接繪製完整座標軸、格線、柱體／折線／散點、圖例與精確數值標籤（若例外環境必須輸出 Chart.js，須同時掛載 `beforeprint` 轉靜態圖並關閉動畫 `animation: false`）**。支援 `@media print` A4 分頁防切斷樣式（`break-inside: avoid`、`html, body { background: #FFFFFF !important; margin: 0; padding: 0; }`），頂部「列印／存成 PDF」按鈕須實作為**「沙盒智慧偵測列印鈕」**：點擊時偵測若處於受限 `iframe`（`window.self !== window.top`），除嘗試呼叫 `window.print()` 外，**立即彈出頁內提示條**提醒：「`若 Gemini 預覽環境限制列印，請點右上角「複製程式碼」貼至【研報轉 PDF 轉換器】，或改用外部瀏覽器開啟即可存 PDF`」。");
    lines.push("- **情況 B（ChatGPT / 具備 Python 檔案輸出工具環境）**：請繪製 **4 張高解析度繁體中文圖表**並打包生成可直接下載的獨立 `.html`（或 `.pdf`）完整研究報告文件檔，同時於對話中提供 IC 裁決精華摘要。");
    lines.push("- **情況 C（純文字介面）**：請以嚴謹的 **7 大章節專業 Markdown 表格 ＋ Mermaid 圖表**完整輸出。");
    lines.push("- **誠實與合規底線**：嚴格禁止捏造任何未提供之目標價、法人預估 EPS 或不存在之財報數字；凡屬外部推論或情境假設必須明確標註。");

    return lines.join("\n").replace(/\bundefined\b/g, "N/A").replace(/\bNaN\b/g, "N/A");
  }

  function decodeIndexRows(idxObj) {
    const cols = idxObj?.cols || [];
    const rows = idxObj?.rows || [];
    const list = [];
    const byCode = new Map();
    for (const r of rows) {
      const obj = {};
      for (let i = 0; i < cols.length; i++) obj[cols[i]] = r[i];
      list.push(obj);
      byCode.set(obj.c, obj);
    }
    return { list, byCode };
  }

  function computeCompositeScore(row) {
    if (!row) return -999;
    const rs = row.rs !== null && row.rs !== undefined && Number.isFinite(Number(row.rs)) ? Number(row.rs) : 45;
    const y3Raw = row.y3 !== null && row.y3 !== undefined && Number.isFinite(Number(row.y3)) ? Number(row.y3) : 0;
    const ryRaw = row.ry !== null && row.ry !== undefined && Number.isFinite(Number(row.ry)) ? Number(row.ry) : 0;
    const y3 = Math.max(-50, Math.min(150, y3Raw));
    const ry = Math.max(-50, Math.min(150, ryRaw));
    const hi = Number(row.hi || 0);
    const hiBonus = hi >= 24 ? 15 : hi >= 12 ? 10 : hi >= 6 ? 5 : 0;
    const rdBonus = row.rd === 1 ? 10 : row.rd === -1 ? -5 : 0;
    const vdBonus = row.vd === 1 ? 12 : 0;
    const dbBonus = row.db === 1 ? 8 : row.db === 3 ? -12 : 0;
    const bm = Number(row.bm || 0);
    const redPen = bm > 0 ? 18 : 0;
    // v2.0：高設質(bit 2) 或近 14 日內部人大賣股(bit 3) 額外扣分防推上榜首
    const govExtraPen = ((bm & 4) || (bm & 8)) ? 10 : 0;
    return +(rs * 0.55 + y3 * 0.22 + ry * 0.15 + hiBonus + rdBonus + vdBonus + dbBonus - redPen - govExtraPen).toFixed(2);
  }

  function sortStockRows(list, sortMode) {
    const arr = Array.isArray(list) ? list.slice() : [];
    const mode = sortMode || "composite";
    if (mode === "rs") {
      return arr.sort((a, b) => ((b.rs ?? -1) - (a.rs ?? -1)) || (computeCompositeScore(b) - computeCompositeScore(a)));
    }
    if (mode === "yoy") {
      const capYoy = (v) => (v === null || v === undefined || !Number.isFinite(Number(v)) ? -9999 : Math.min(300, Number(v)));
      return arr.sort((a, b) => (capYoy(b.ry) - capYoy(a.ry)) || ((b.rs ?? -1) - (a.rs ?? -1)));
    }
    if (mode === "cheap") {
      const valPct = (v) => (v === null || v === undefined || !Number.isFinite(Number(v)) ? 999 : Number(v));
      return arr.sort((a, b) => (valPct(a.vp) - valPct(b.vp)) || (computeCompositeScore(b) - computeCompositeScore(a)));
    }
    return arr.sort((a, b) => (computeCompositeScore(b) - computeCompositeScore(a)) || ((b.rs ?? -1) - (a.rs ?? -1)));
  }

  function clampSeriesForPlot(values, minVal, maxVal) {
    const raw = [];
    const plotted = [];
    let clampedCount = 0;
    for (const v of (Array.isArray(values) ? values : [])) {
      if (v === null || v === undefined || !Number.isFinite(Number(v))) {
        raw.push(null);
        plotted.push(null);
        continue;
      }
      const n = Number(v);
      raw.push(n);
      if (n > maxVal) {
        plotted.push(maxVal);
        clampedCount += 1;
      } else if (n < minVal) {
        plotted.push(minVal);
        clampedCount += 1;
      } else {
        plotted.push(n);
      }
    }
    return { plotted, raw, clampedCount };
  }

  // 匯出純函式給測試套件使用
  const exportsObj = {
    escHtml,
    safeHttpUrl,
    isCommonCode,
    parseUrlParams,
    bucketPathForCode,
    decodeApiFlags,
    formatValuationZone,
    formatSeasonalityBadge,
    formatRefPriceSummary,
    buildVerdictStripSummary,
    buildPersonalEcoSummary,
    buildHardDataSections,
    buildAiReportPrompt,
    buildDeepResearchPrompt,
    computeComparePkHighlights,
    buildComparePkPrompt,
    decodeIndexRows,
    computeCompositeScore,
    sortStockRows,
    clampSeriesForPlot,
    VERDICT_META,
    DBS_CLASS_META,
    DEFAULT_NUM_BUCKETS,
  };
  root.__TW_FUND_EXPORTS__ = exportsObj;

  if (typeof document === "undefined") return;

  // ---------------------------------------------------------------------------
  // 瀏覽器狀態與工具（嚴格禁止寫入非 tw_fund_* localStorage 鍵）
  // ---------------------------------------------------------------------------

  const state = {
    index: null,
    alerts: null,
    rows: [],
    byCode: new Map(),
    bucketCache: new Map(),
    currentTab: "strong",
    eliteOnly: false,
    currentDetail: null,
    currentCompareDetails: [],
    currentRiverMode: null,
    peerMode: "official", // "official" or subtheme id
    isDemo: false,
    charts: { rev: null, fin: null, river: null },
    finChartMode: "eps",
    searchActiveIdx: -1,
    searchMatches: [],
    compareCodes: [],
    lastTriggerEl: null,
    historyModalDepth: 0,
  };

  function currentNumBuckets() {
    return state.index?.num_buckets || DEFAULT_NUM_BUCKETS;
  }

  function safeGetStorage(key, fallback = null) {
    try {
      const v = localStorage.getItem(key);
      return v === null ? fallback : v;
    } catch (_e) {
      return fallback;
    }
  }

  function safeGetJsonStorage(key, fallback) {
    try {
      const v = localStorage.getItem(key);
      return v ? JSON.parse(v) : fallback;
    } catch (_e) {
      return fallback;
    }
  }

  function safeSetOwnTheme(mode) {
    try {
      localStorage.setItem("tw_fund_theme", mode === "light" ? "light" : "dark");
    } catch (_e) {}
  }

  let toastTimer = null;
  let lastToastMsg = "";
  function showToast(msg) {
    const box = document.getElementById("toastBox");
    if (!box) return;
    const nextText = msg === lastToastMsg && !box.textContent.endsWith("\u00A0") ? `${msg}\u00A0` : msg;
    lastToastMsg = msg;
    box.textContent = nextText;
    box.style.opacity = "1";
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { box.style.opacity = "0"; }, 2200);
  }

  async function copyText(text) {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch (_e) {}
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand("copy");
      document.body.removeChild(ta);
      previousFocus?.focus({ preventScroll: true });
      return ok;
    } catch (_e) {
      previousFocus?.focus({ preventScroll: true });
      return false;
    }
  }

  function isDark() {
    return document.documentElement.classList.contains("dark");
  }

  function applyTheme(mode) {
    const m = mode === "light" ? "light" : "dark";
    if (m === "light") document.documentElement.classList.remove("dark");
    else document.documentElement.classList.add("dark");
    const meta = document.querySelector('meta[name="color-scheme"]');
    if (meta) meta.setAttribute("content", m);
    const tc = document.querySelector('meta[name="theme-color"]');
    if (tc) tc.setAttribute("content", m === "light" ? "#F6F5F1" : "#090A0D");
    const icon = document.getElementById("themeIcon");
    if (icon) icon.textContent = m === "light" ? "🌙" : "☀️";
    if (state.currentDetail && document.getElementById("stockModal")?.open) {
      const bKey = bucketPathForCode(state.currentDetail.c, currentNumBuckets());
      renderDetailCharts(state.currentDetail, state.bucketCache.get(bKey)?.rd || root.TW_FUND_DEMO_BUNDLE?.rd || []);
    }
  }

  function initTheme() {
    const own = safeGetStorage("tw_fund_theme");
    const sis = safeGetStorage("tw_v25_theme");
    const mode = own === "light" || own === "dark" ? own : (sis === "light" || sis === "dark" ? sis : "dark");
    applyTheme(mode);
    document.getElementById("themeToggleBtn")?.addEventListener("click", () => {
      const next = isDark() ? "light" : "dark";
      safeSetOwnTheme(next);
      applyTheme(next);
    });
  }

  // ---------------------------------------------------------------------------
  // 資料載入（支援離線 demo_bundle.js 降級）
  // ---------------------------------------------------------------------------

  async function loadInitialData() {
    try {
      const [idxRes, alRes] = await Promise.all([
        fetch("./data/fundamental_index.json", { cache: "no-store" }),
        fetch("./data/alerts_feed.json", { cache: "no-store" }),
      ]);
      if (!idxRes.ok) throw new Error(`index HTTP ${idxRes.status}`);
      state.index = await idxRes.json();
      state.alerts = alRes.ok ? await alRes.json() : { self_eps: [], insider_sells: [], conferences: [], upcoming_spo: [], active_cb_hot: [] };
      state.isDemo = false;
    } catch (_err) {
      const demo = root.TW_FUND_DEMO_BUNDLE;
      if (!demo) return;
      state.index = demo.index;
      state.alerts = demo.alerts;
      state.isDemo = true;
      document.getElementById("demoBanner")?.classList.remove("hidden");
    }
    const decoded = decodeIndexRows(state.index);
    state.rows = decoded.list;
    state.byCode = decoded.byCode;
    renderHeaderAndKpi();
    populateIndustrySelect();
    renderPersonalRibbon();
    renderActiveTab();
  }

  async function fetchStockDetail(code) {
    if (state.isDemo) {
      const demo = root.TW_FUND_DEMO_BUNDLE;
      return { detail: demo?.details?.[code] || null, rd: demo?.rd || [] };
    }
    const path = bucketPathForCode(code, currentNumBuckets());
    let bucket = state.bucketCache.get(path);
    if (!bucket) {
      const res = await fetch(path, { cache: "no-store" });
      if (!res.ok) throw new Error(`bucket HTTP ${res.status}`);
      bucket = await res.json();
      state.bucketCache.set(path, bucket);
    }
    const rawDetail = bucket?.s?.[code] || null;
    if (!rawDetail) return { detail: null, rd: bucket?.rd || [] };
    const enriched = { ...rawDetail };
    if (!enriched.peer && bucket?.peers?.[rawDetail.ic]) {
      enriched.peer = bucket.peers[rawDetail.ic];
    }
    if (!enriched.subthemes && bucket?.subthemes) {
      enriched.subthemes = bucket.subthemes;
    }
    return { detail: enriched, rd: bucket?.rd || [] };
  }

  // ---------------------------------------------------------------------------
  // 首頁渲染
  // ---------------------------------------------------------------------------

  function renderHeaderAndKpi() {
    const idx = state.index;
    if (!idx) return;
    const st = idx.stats || {};
    const badge = document.getElementById("dataStatusBadge");
    if (badge) badge.textContent = `${idx.trade_date || ""} · 營收 ${idx.rev_ym || ""} · 財報 ${idx.fin_period || ""}`;

    const pb = idx.pulse_banner;
    const pbEl = document.getElementById("pulseBanner");
    if (pbEl) {
      if (pb && pb.sc !== null && pb.sc !== undefined) {
        pbEl.textContent = `🌡️ 大盤水溫 ${pb.sc} 分（${pb.rg || "觀察"}）· 漲停 ${pb.lu ?? "—"} / 跌停 ${pb.ld ?? "—"}`;
        pbEl.classList.remove("hidden");
      } else {
        pbEl.classList.add("hidden");
      }
    }

    const footer = document.getElementById("footerDataStamp");
    if (footer) {
      footer.textContent = `資料基準：股價 ${idx.trade_date || "—"}｜月營收 ${idx.rev_ym || "—"}｜季報 ${idx.fin_period || "—"}｜設質 ${idx.pledge_ym || "—"}｜CB市價 ${idx.freshness?.cb || "—"}｜業務補齊 ${idx.biz_filled || 0}/${idx.stock_count || 0} 檔｜分桶 ${currentNumBuckets()}`;
    }
    const fw = document.getElementById("freshnessWarn");
    if (fw) {
      const stale = idx.freshness?.stale || [];
      if (stale.length) {
        fw.textContent = `⚠️ 上游資料落後提醒：${stale.join("、")}`;
        fw.classList.remove("hidden");
      } else {
        fw.classList.add("hidden");
      }
    }

    const setTxt = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
    const eliteCnt = st.elite_leader ?? state.rows.filter((r) => r.el === 1).length;
    setTxt("kpiTotal", `${idx.stock_count || 0}`);
    setTxt("kpiElite", `${eliteCnt}`);
    setTxt("filterEliteCnt", eliteCnt ? `(${eliteCnt})` : "");
    setTxt("kpiStrong", `${st.strong_growth || 0}`);
    setTxt("kpiTurn", `${st.turnaround || 0}`);
    setTxt("kpiAir", `${st.chip_air || 0}`);
    setTxt("kpiDeepBs", `${st.deep_bs_cnt || 0}`);
    setTxt("kpiRisks", `${(st.cb_hot_cnt || 0) + (st.spo_cnt || 0) + (st.high_pledge_cnt || 0)}`);
  }

  function populateIndustrySelect() {
    const sel = document.getElementById("filterIndustry");
    if (!sel || !state.index?.industries) return;
    const opts = ['<option value="">全部產業</option>'];
    for (const ind of state.index.industries) {
      opts.push(`<option value="${escHtml(ind.id)}">${escHtml(ind.name)} (${ind.cnt})</option>`);
    }
    sel.innerHTML = opts.join("");
  }

  function renderPersonalRibbon() {
    const el = document.getElementById("ecoPersonalRibbon");
    if (!el) return;
    const wl = safeGetJsonStorage("tw_v25_watchlist", []);
    const hd = safeGetJsonStorage("tw_v37_holdings", []);
    const sum = buildPersonalEcoSummary(state.byCode, wl, hd);
    if (!sum.totalMatched) {
      el.classList.add("hidden");
      return;
    }
    el.classList.remove("hidden");
    const riskPills = sum.riskItems.slice(0, 8).map((it) =>
      `<button type="button" data-open-code="${escHtml(it.code)}" class="px-2 py-0.5 rounded-full text-[11px] font-mono bg-rose-500/15 text-rose-700 dark:text-rose-300 hover:bg-rose-500/25 transition">${escHtml(it.code)} ${escHtml(it.name)}${it.vd === 5 ? "·空氣" : ""}${it.db === 3 ? "·塞車" : ""}${it.dl & 2 ? "·現增" : ""}${it.dl & 16 ? "·CB130%" : it.dl & 8 ? "·CB倒貨" : it.dl & 1 ? "·CB熱" : ""}${it.bm ? "·雷" : ""}</button>`
    ).join("");
    const evPills = sum.eventItems.slice(0, 8).map((it) =>
      `<button type="button" data-open-code="${escHtml(it.code)}" class="px-2 py-0.5 rounded-full text-[11px] font-mono bg-sky-500/15 text-sky-700 dark:text-sky-300 hover:bg-sky-500/25 transition">${escHtml(it.code)} ${escHtml(it.name)}${it.se ? "·自結" : ""}${it.cf ? "·法說" : ""}</button>`
    ).join("");
    el.innerHTML = `
      <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div class="font-semibold">🛡️ 我的自選／持股基本面快檢（共 ${sum.totalMatched} 檔）</div>
        <div class="flex flex-wrap gap-2 font-mono">
          <span class="px-2 py-0.5 rounded bg-rose-500/15 text-rose-600 dark:text-rose-300">🔥 真業績 ${sum.strong}</span>
          <span class="px-2 py-0.5 rounded bg-amber-500/15 text-amber-700 dark:text-amber-300">🌱 轉機 ${sum.turn}</span>
          <span class="px-2 py-0.5 rounded bg-purple-500/15 text-purple-700 dark:text-purple-300">💨 空氣 ${sum.air}</span>
          <span class="px-2 py-0.5 rounded bg-rose-600/15 text-rose-700 dark:text-rose-300">🚨 紅燈/稀釋 ${sum.riskWarn}</span>
        </div>
      </div>
      ${riskPills ? `<div class="flex flex-wrap items-center gap-1.5 text-xs"><span class="text-slate-500">優先留意：</span>${riskPills}</div>` : ""}
      ${evPills ? `<div class="flex flex-wrap items-center gap-1.5 text-xs"><span class="text-slate-500">近期事件：</span>${evPills}</div>` : ""}
    `;
    el.querySelectorAll("[data-open-code]").forEach((btn) => {
      btn.addEventListener("click", (ev) => openStockModal(btn.getAttribute("data-open-code"), ev.currentTarget));
    });
  }

  function getFilters() {
    return {
      ind: document.getElementById("filterIndustry")?.value || "",
      mkt: document.getElementById("filterMarket")?.value || "",
      noCon: document.getElementById("filterExcludeConstruction") ? Boolean(document.getElementById("filterExcludeConstruction").checked) : true,
      strongRs: Boolean(document.getElementById("filterStrongRs")?.checked),
      noRed: Boolean(document.getElementById("filterExcludeRed")?.checked),
      eliteOnly: Boolean(state.eliteOnly),
      sort: document.getElementById("sortSelect")?.value || "composite",
      kw: String(document.getElementById("tableFilterInput")?.value || "").trim().toLowerCase(),
    };
  }

  function passesStockFilter(row, f) {
    if (!row) return false;
    if (f.eliteOnly && row.el !== 1) return false;
    if (f.ind && row.i !== f.ind) return false;
    if (f.mkt && row.m !== f.mkt) return false;
    if (f.noCon && row.i === "14") return false;
    if (f.strongRs && (row.rs === null || row.rs === undefined || Number(row.rs) < 70)) return false;
    if (f.noRed && (row.bm || 0) > 0) return false;
    if (f.kw) {
      const hay = `${row.c} ${row.n}`.toLowerCase();
      if (!hay.includes(f.kw)) return false;
    }
    return true;
  }

  function rsCellHtml(rs) {
    if (rs === null || rs === undefined || !Number.isFinite(Number(rs))) return `<span class="text-slate-400">—</span>`;
    const n = Number(rs);
    const cls = n >= 80 ? "text-rose-600 dark:text-rose-400 font-bold" : n >= 70 ? "text-amber-600 dark:text-amber-400 font-bold" : "text-slate-500 dark:text-slate-400";
    return `<span class="font-mono text-xs ${cls}">${n}</span>`;
  }

  function verdictBadgeHtml(vdInt, isElite = 0) {
    if (isElite) {
      return `<span class="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-bold border whitespace-nowrap bg-amber-500/20 text-amber-800 dark:text-amber-200 border-amber-500/45">👑 業績標竿</span>`;
    }
    const m = VERDICT_META[vdInt] || VERDICT_META[3];
    return `<span class="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold border whitespace-nowrap ${m.cls}">${escHtml(m.label)}</span>`;
  }

  function seiBadgeHtml(sei) {
    if (!sei || !sei.tag) return "";
    const cls = sei.s === -1
      ? "bg-rose-500/15 text-rose-700 dark:text-rose-300 border-rose-500/35"
      : "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border-emerald-500/35";
    const titleTxt = sei.qk ? `${sei.qk} 自結折季 ${sei.est} vs 正式 ${sei.act}` : "";
    return `<span title="${escHtml(titleTxt)}" class="inline-flex items-center px-1.5 py-0.5 rounded border text-[10px] font-semibold whitespace-nowrap ${cls}">${escHtml(sei.tag)}</span>`;
  }

  function extraFlagPillsHtml(row) {
    const bits = [];
    if (row.db === 1) bits.push(`<span class="px-1 py-0.5 rounded bg-sky-500/15 text-sky-700 dark:text-sky-300 text-[9px] font-semibold">📦備料/接單</span>`);
    else if (row.db === 3) bits.push(`<span class="px-1 py-0.5 rounded bg-rose-500/15 text-rose-600 dark:text-rose-300 text-[9px] font-semibold">⚠️庫存塞車</span>`);
    const dl = Number(row.dl || 0);
    if (dl & 2) bits.push(`<span class="px-1 py-0.5 rounded bg-rose-500/15 text-rose-600 dark:text-rose-300 text-[9px] font-semibold">現增</span>`);
    if (dl & 16) bits.push(`<span class="px-1 py-0.5 rounded bg-rose-600 text-white text-[9px] font-bold">🚨CB130%</span>`);
    if (dl & 8) bits.push(`<span class="px-1 py-0.5 rounded bg-rose-500/20 text-rose-700 dark:text-rose-300 text-[9px] font-semibold">💣CB倒貨</span>`);
    else if (dl & 1) bits.push(`<span class="px-1 py-0.5 rounded bg-amber-500/20 text-amber-700 dark:text-amber-300 text-[9px] font-semibold">CB熱</span>`);
    else if (dl & 4) bits.push(`<span class="px-1 py-0.5 rounded bg-slate-500/15 text-slate-600 dark:text-slate-300 text-[9px]">CB</span>`);
    return bits.join(" ");
  }

  function riskDotsHtml(bm) {
    if (!bm) return `<span class="text-[11px] text-emerald-600 dark:text-emerald-400 font-medium whitespace-nowrap">✅ 無紅燈</span>`;
    const tags = [];
    if (bm & 1) tags.push("現金");
    if (bm & 2) tags.push("業外");
    if (bm & 4) tags.push("設質");
    if (bm & 8) tags.push("賣股");
    if (bm & 16) tags.push("財務");
    return `<span class="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-rose-500/15 text-rose-600 dark:text-rose-300 text-[10px] font-semibold whitespace-nowrap">🔴 ${escHtml(tags.join("·"))}</span>`;
  }

  function valPillHtml(vm, vn, vp) {
    const m = vm === "P" ? "PE" : vm === "B" ? "PB" : "PSR";
    const z = formatValuationZone(vp);
    const valTxt = vn !== null && vn !== undefined ? `${Number(vn).toFixed(1)}x` : "—";
    const pctTxt = vp !== null && vp !== undefined ? `${vp}%` : "短";
    return `<div class="inline-flex items-center gap-1 whitespace-nowrap"><span class="font-mono text-[11px] font-semibold">${m} ${valTxt}</span><span class="px-1.5 py-0.5 rounded text-[10px] font-mono ${z.badge}">${pctTxt}</span></div>`;
  }

  function surpriseBadgeHtml(tag) {
    if (!tag) return "";
    let cls = "bg-slate-500/15 text-slate-600 dark:text-slate-300";
    if (tag.includes("爆表") || tag.includes("優於")) cls = "bg-rose-500/15 text-rose-600 dark:text-rose-300";
    else if (tag.includes("轉盈")) cls = "bg-amber-500/15 text-amber-700 dark:text-amber-300";
    else if (tag.includes("見光死") || tag.includes("虧損")) cls = "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300";
    else if (tag.includes("低於")) cls = "bg-sky-500/15 text-sky-700 dark:text-sky-300";
    return `<span class="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-semibold whitespace-nowrap ${cls}">${escHtml(tag)}</span>`;
  }

  // ---------------------------------------------------------------------------
  // 並排比較狀態管理
  // ---------------------------------------------------------------------------

  function syncCompareUI() {
    const bar = document.getElementById("compareBar");
    const lbl = document.getElementById("compareBarLabel");
    if (bar && lbl) {
      if (state.compareCodes.length > 0) {
        lbl.textContent = `已選 ${state.compareCodes.length}/4 檔：${state.compareCodes.join("、")}`;
        bar.classList.remove("hidden");
      } else {
        bar.classList.add("hidden");
      }
    }
    const modalBtn = document.getElementById("toggleCompareFromModalBtn");
    if (modalBtn && state.currentDetail) {
      const has = state.compareCodes.includes(state.currentDetail.c);
      modalBtn.innerHTML = has
        ? '<span class="sm:hidden">✓PK</span><span class="hidden sm:inline">✓ 已入PK</span>'
        : '<span class="sm:hidden">⚖️+PK</span><span class="hidden sm:inline">⚖️ +PK</span>';
      modalBtn.className = has
        ? "inline-flex items-center gap-0.5 sm:gap-1 px-1.5 sm:px-2 py-1.5 rounded-lg bg-amber-600/90 text-white border border-amber-600/60 text-[11px] sm:text-xs font-semibold transition whitespace-nowrap"
        : "inline-flex items-center gap-0.5 sm:gap-1 px-1.5 sm:px-2 py-1.5 rounded-lg bg-[#EFECE4] dark:bg-[#171A21] border border-[#E6E4DD] dark:border-[#23262F] hover:border-amber-500/40 text-[11px] sm:text-xs font-semibold transition whitespace-nowrap";
    }
    document.querySelectorAll("[data-compare-code]").forEach((cb) => {
      cb.checked = state.compareCodes.includes(cb.getAttribute("data-compare-code"));
    });
  }

  function toggleCompareCode(codeRaw) {
    const code = String(codeRaw || "").trim();
    if (!isCommonCode(code)) return;
    const idx = state.compareCodes.indexOf(code);
    if (idx >= 0) {
      state.compareCodes.splice(idx, 1);
    } else {
      if (state.compareCodes.length >= 4) {
        showToast("最多同時比較 4 檔個股，請先移除其中一檔");
        syncCompareUI();
        return;
      }
      state.compareCodes.push(code);
    }
    syncCompareUI();
  }

  function bindInteractiveRows(host) {
    host.querySelectorAll("[data-open-code]").forEach((el) => {
      el.addEventListener("click", (ev) => {
        if (ev.target.closest("a, input, [data-compare-wrap]")) return;
        openStockModal(el.getAttribute("data-open-code"), el);
      });
      if (el.tagName === "TR") {
        el.setAttribute("tabindex", "0");
        el.addEventListener("keydown", (ev) => {
          if (ev.key === "Enter" || ev.key === " ") {
            if (ev.target.closest("a, input")) return;
            ev.preventDefault();
            openStockModal(el.getAttribute("data-open-code"), el);
          }
        });
      }
    });
    host.querySelectorAll("[data-compare-code]").forEach((cb) => {
      cb.addEventListener("click", (ev) => ev.stopPropagation());
      cb.addEventListener("change", (ev) => {
        ev.stopPropagation();
        toggleCompareCode(cb.getAttribute("data-compare-code"));
      });
    });
  }

  function syncEliteFilterUI() {
    const btn = document.getElementById("filterEliteBtn");
    if (!btn) return;
    btn.setAttribute("aria-pressed", state.eliteOnly ? "true" : "false");
    btn.className = state.eliteOnly
      ? "inline-flex items-center gap-1 px-2.5 py-1.5 min-h-[30px] rounded-lg border border-amber-500 bg-amber-500 text-slate-950 font-bold shadow-sm transition whitespace-nowrap"
      : "inline-flex items-center gap-1 px-2.5 py-1.5 min-h-[30px] rounded-lg border border-amber-500/40 bg-amber-500/10 hover:bg-amber-500/20 text-amber-700 dark:text-amber-300 font-semibold transition whitespace-nowrap";
  }

  function renderActiveTab() {
    syncEliteFilterUI();
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      const active = btn.getAttribute("data-tab") === state.currentTab;
      btn.setAttribute("aria-selected", active ? "true" : "false");
      btn.className = active
        ? "tab-btn px-3 py-1.5 rounded-xl font-semibold transition bg-sky-600 text-white shadow-sm"
        : "tab-btn px-3 py-1.5 rounded-xl font-semibold transition bg-slate-100/90 dark:bg-slate-900 hover:bg-slate-200 dark:hover:bg-slate-800 text-slate-700 dark:text-slate-300";
    });
    const sortEl = document.getElementById("sortSelect");
    if (sortEl) {
      const showSort = state.currentTab === "strong" || state.currentTab === "rev_high";
      sortEl.classList.toggle("hidden", !showSort);
    }
    const host = document.getElementById("tabTableHost");
    const cntBadge = document.getElementById("tableCountBadge");
    if (!host) return;
    const f = getFilters();

    if (state.currentTab === "strong") {
      const filtered = state.rows.filter((r) => (r.vd === 1 || r.vd === 2) && passesStockFilter(r, f));
      const list = sortStockRows(filtered, f.sort).slice(0, 120);
      if (cntBadge) cntBadge.textContent = `顯示 ${list.length} / ${filtered.length} 檔`;
      host.innerHTML = buildStockTableHtml(list);
    } else if (state.currentTab === "rev_high") {
      const notes = state.index?.rev_notes || {};
      const filtered = state.rows.filter((r) => (r.hi || 0) >= 6 && passesStockFilter(r, f));
      const list = sortStockRows(filtered, f.sort).slice(0, 120);
      if (cntBadge) cntBadge.textContent = `創 6 個月↑新高 ${filtered.length} 檔`;
      host.innerHTML = buildRevHighTableHtml(list, notes);
    } else if (state.currentTab === "self_eps") {
      const raw = state.alerts?.self_eps || [];
      const list = raw.filter((it) => {
        const row = state.byCode.get(it.code);
        if (row) return passesStockFilter(row, f);
        if (f.kw) return `${it.code} ${it.name}`.toLowerCase().includes(f.kw);
        return !f.ind && !f.mkt && !f.strongRs && !f.eliteOnly;
      });
      if (cntBadge) cntBadge.textContent = `近 45 天共 ${list.length} 筆`;
      host.innerHTML = buildSelfEpsTableHtml(list);
    } else if (state.currentTab === "conferences") {
      const raw = state.alerts?.conferences || [];
      const list = raw.filter((it) => {
        const row = state.byCode.get(it.c);
        if (row) return passesStockFilter(row, f);
        if (f.kw) return `${it.c} ${it.n} ${it.topic}`.toLowerCase().includes(f.kw);
        return !f.ind && !f.mkt && !f.strongRs && !f.eliteOnly;
      });
      if (cntBadge) cntBadge.textContent = `近期／未來 ${list.length} 場`;
      host.innerHTML = buildConfTableHtml(list);
    } else if (state.currentTab === "risks") {
      const filterAlert = (it) => {
        const row = state.byCode.get(it.c);
        return row ? passesStockFilter(row, { ...f, noRed: false, noCon: false, eliteOnly: false }) : (!f.ind && !f.mkt && !f.strongRs);
      };
      const spos = (state.alerts?.upcoming_spo || []).filter(filterAlert);
      const hotCbs = (state.alerts?.active_cb_hot || []).filter(filterAlert);
      const sells = (state.alerts?.insider_sells || []).filter(filterAlert);
      const highPl = state.rows
        .filter((r) => (r.pl || 0) >= 35 && passesStockFilter(r, { ...f, noRed: false, eliteOnly: false }))
        .sort((a, b) => (b.pl || 0) - (a.pl || 0))
        .slice(0, 60);
      if (cntBadge) cntBadge.textContent = `現增 ${spos.length} · CB雷達 ${hotCbs.length} · 賣股 ${sells.length} · 高設質 ${highPl.length}`;
      host.innerHTML = buildRisksTableHtml(spos, hotCbs, sells, highPl);
    }

    bindInteractiveRows(host);
    syncCompareUI();
  }

  function buildStockTableHtml(list) {
    if (!list.length) return `<div class="p-10 text-center text-sm text-slate-400">查無符合條件之個股，請放寬篩選條件。</div>`;
    const body = list.map((r) => {
      const checked = state.compareCodes.includes(r.c) ? "checked" : "";
      const extras = extraFlagPillsHtml(r);
      return `
      <tr data-open-code="${escHtml(r.c)}" class="border-b border-slate-200/60 dark:border-slate-800/70 hover:bg-sky-500/5 cursor-pointer transition">
        <td class="col-sticky-first border-r border-slate-200/70 dark:border-slate-800 px-2.5 py-2.5 whitespace-nowrap">
          <div class="flex items-center gap-2">
            <label data-compare-wrap class="flex items-center cursor-pointer shrink-0" title="勾選加入並排 PK（最多 4 檔）">
              <input type="checkbox" data-compare-code="${escHtml(r.c)}" ${checked} aria-label="比較 ${escHtml(r.c)} ${escHtml(r.n)}" class="w-3.5 h-3.5 rounded accent-sky-500" />
            </label>
            <div>
              <div class="font-mono font-bold text-sm">${escHtml(r.c)}</div>
              <div class="text-xs text-slate-500 dark:text-slate-400">${escHtml(r.n)}${r.fx ? ' <span class="text-[10px] px-1 rounded bg-amber-500/20 text-amber-600 dark:text-amber-300">*</span>' : ""}</div>
            </div>
          </div>
        </td>
        <td class="px-2 py-2.5 text-center whitespace-nowrap">${rsCellHtml(r.rs)}</td>
        <td class="px-2.5 py-2.5 text-right font-mono tabular-nums whitespace-nowrap">
          <div class="text-sm font-semibold">${r.px ?? "—"}</div>
          <div class="text-[11px] ${twSignClass(r.chg)}">${formatPctSigned(r.chg, 2)}</div>
        </td>
        <td class="px-2.5 py-2.5 whitespace-nowrap">
          <div>${verdictBadgeHtml(r.vd, r.el)}</div>
          ${extras ? `<div class="mt-0.5 flex flex-wrap gap-1">${extras}</div>` : ""}
        </td>
        <td class="px-2.5 py-2.5 text-right font-mono tabular-nums whitespace-nowrap">
          <div class="text-xs font-semibold ${twSignClass(r.ry)}">${formatPctSigned(r.ry)}</div>
          <div class="text-[10px] text-slate-500">3月均 ${formatPctSigned(r.y3)}</div>
        </td>
        <td class="px-2.5 py-2.5 text-right font-mono tabular-nums text-xs whitespace-nowrap">
          <div>${formatNum(r.gm, 1, "%")}</div>
          <div class="text-[10px] text-slate-500">${r.rd === 1 ? "🔥三率升" : r.rd === -1 ? "三率降" : "營益 " + formatNum(r.om, 1, "%")}</div>
        </td>
        <td class="px-2.5 py-2.5 text-right font-mono tabular-nums text-xs whitespace-nowrap">${formatNum(r.eps, 2)}</td>
        <td class="px-2.5 py-2.5 whitespace-nowrap">${valPillHtml(r.vm, r.vn, r.vp)}</td>
        <td class="px-3 py-2.5 whitespace-nowrap">${riskDotsHtml(r.bm)}</td>
      </tr>`;
    }).join("");
    return `<table class="w-full text-left table-sticky">
      <thead class="text-[11px] text-slate-500 dark:text-slate-400 border-b border-slate-200 dark:border-slate-800">
        <tr>
          <th class="col-sticky-first border-r border-slate-200/70 dark:border-slate-800 px-3 py-2 font-semibold">比較 / 個股</th>
          <th class="px-2 py-2 font-semibold text-center">RS</th>
          <th class="px-2.5 py-2 font-semibold text-right">股價</th>
          <th class="px-2.5 py-2 font-semibold">白話定性 / 深度燈</th>
          <th class="px-2.5 py-2 font-semibold text-right">月營收 YoY</th>
          <th class="px-2.5 py-2 font-semibold text-right">毛利率</th>
          <th class="px-2.5 py-2 font-semibold text-right">TTM EPS</th>
          <th class="px-2.5 py-2 font-semibold">估值位階</th>
          <th class="px-3 py-2 font-semibold">排雷燈</th>
        </tr>
      </thead>
      <tbody>${body}</tbody>
    </table>`;
  }

  function buildRevHighTableHtml(list, notes) {
    if (!list.length) return `<div class="p-10 text-center text-sm text-slate-400">查無創 6 個月以上新高個股。</div>`;
    const body = list.map((r) => {
      const checked = state.compareCodes.includes(r.c) ? "checked" : "";
      return `
      <tr data-open-code="${escHtml(r.c)}" class="border-b border-slate-200/60 dark:border-slate-800/70 hover:bg-sky-500/5 cursor-pointer transition">
        <td class="col-sticky-first border-r border-slate-200/70 dark:border-slate-800 px-2.5 py-2.5 whitespace-nowrap">
          <div class="flex items-center gap-2">
            <label data-compare-wrap class="flex items-center cursor-pointer shrink-0">
              <input type="checkbox" data-compare-code="${escHtml(r.c)}" ${checked} aria-label="比較 ${escHtml(r.c)} ${escHtml(r.n)}" class="w-3.5 h-3.5 rounded accent-sky-500" />
            </label>
            <div>
              <div class="font-mono font-bold text-sm">${escHtml(r.c)}${r.el === 1 ? ' <span class="text-[10px]">👑</span>' : ""}</div>
              <div class="text-xs text-slate-500">${escHtml(r.n)}</div>
            </div>
          </div>
        </td>
        <td class="px-2 py-2.5 text-center whitespace-nowrap">${rsCellHtml(r.rs)}</td>
        <td class="px-2.5 py-2.5 text-center whitespace-nowrap">
          <span class="px-2 py-0.5 rounded-full text-[11px] font-mono font-bold bg-rose-500/15 text-rose-600 dark:text-rose-300">創 ${r.hi} 月高</span>
        </td>
        <td class="px-2.5 py-2.5 text-right font-mono tabular-nums text-xs whitespace-nowrap">
          <div class="${twSignClass(r.ry)} font-semibold">${formatPctSigned(r.ry)}</div>
          <div class="text-[10px] text-slate-500">MoM ${formatPctSigned(r.rm)}</div>
        </td>
        <td class="px-2.5 py-2.5 text-xs max-w-[320px] text-slate-700 dark:text-slate-200">${notes[r.c] ? `「${escHtml(notes[r.c])}」` : '<span class="text-slate-400">（官方未填備註）</span>'}</td>
        <td class="px-2.5 py-2.5 whitespace-nowrap">${valPillHtml(r.vm, r.vn, r.vp)}</td>
        <td class="px-3 py-2.5 whitespace-nowrap">${riskDotsHtml(r.bm)}</td>
      </tr>`;
    }).join("");
    return `<table class="w-full text-left table-sticky">
      <thead class="text-[11px] text-slate-500 dark:text-slate-400 border-b border-slate-200 dark:border-slate-800">
        <tr>
          <th class="col-sticky-first border-r border-slate-200/70 dark:border-slate-800 px-3 py-2 font-semibold">比較 / 個股</th>
          <th class="px-2 py-2 font-semibold text-center">RS</th>
          <th class="px-2.5 py-2 font-semibold text-center">創高紀錄</th>
          <th class="px-2.5 py-2 font-semibold text-right">YoY / MoM</th>
          <th class="px-2.5 py-2 font-semibold">公司親口填寫的官方成長備註</th>
          <th class="px-2.5 py-2 font-semibold">估值位階</th>
          <th class="px-3 py-2 font-semibold">排雷燈</th>
        </tr>
      </thead>
      <tbody>${body}</tbody>
    </table>`;
  }

  function buildSelfEpsTableHtml(list) {
    if (!list.length) return `<div class="p-10 text-center text-sm text-slate-400">近 45 天暫無解析到之注意股自結 EPS 公告（每日盤後 22:40 自動累積）。</div>`;
    const body = list.map((s) => {
      const spLbl = s.span_label || (s.span_months === 2 ? "雙月累計" : s.span_months === 3 ? "單季自結" : "單月");
      const spCls = s.span_months === 2 ? "bg-amber-500/20 text-amber-700 dark:text-amber-300" : s.span_months === 3 ? "bg-purple-500/20 text-purple-700 dark:text-purple-300" : "bg-sky-500/15 text-sky-700 dark:text-sky-300";
      const seiPill = seiBadgeHtml(s.sei);
      return `
      <tr data-open-code="${escHtml(s.code)}" class="border-b border-slate-200/60 dark:border-slate-800/70 hover:bg-sky-500/5 cursor-pointer transition">
        <td class="col-sticky-first border-r border-slate-200/70 dark:border-slate-800 px-3 py-2.5 whitespace-nowrap">
          <div class="font-mono font-bold text-sm">${escHtml(s.code)}</div>
          <div class="text-xs text-slate-500">${escHtml(s.name)}</div>
        </td>
        <td class="px-2.5 py-2.5 whitespace-nowrap">
          <div class="flex flex-wrap items-center gap-1">${surpriseBadgeHtml(s.surprise_tag) || '<span class="text-[10px] text-slate-400">—</span>'}${seiPill}</div>
          <div class="text-[10px] text-slate-500 font-mono mt-0.5">${s.last_q_eps !== null && s.last_q_eps !== undefined ? `vs ${escHtml(s.last_q_key || "上季")} EPS ${formatNum(s.last_q_eps, 2)} 元` : "無上季參考"}</div>
        </td>
        <td class="px-2.5 py-2.5 text-right font-mono tabular-nums whitespace-nowrap">
          <div class="font-bold text-sm ${twSignClass(s.eps)}">${formatNum(s.eps, 2)} 元</div>
          ${s.est_q_eps !== null && s.est_q_eps !== undefined ? `<div class="text-[10px] text-slate-500">折單季 ${formatNum(s.est_q_eps, 2)}</div>` : ""}
        </td>
        <td class="px-2.5 py-2.5 text-xs whitespace-nowrap">
          <div class="flex items-center gap-1">${escHtml(s.period)}<span class="px-1 rounded text-[10px] font-semibold ${spCls}">${escHtml(spLbl)}</span>${s.par_note ? `<span class="px-1 rounded bg-amber-500/20 text-amber-600 dark:text-amber-300 text-[10px]">${escHtml(s.par_note)}</span>` : ""}</div>
          <div class="font-mono text-[10px] text-slate-500">${escHtml(s.date)}</div>
        </td>
        <td class="px-2.5 py-2.5 text-right font-mono text-xs tabular-nums ${twSignClass(s.eps_yoy)} whitespace-nowrap">${formatPctSigned(s.eps_yoy, 0)}</td>
        <td class="px-2.5 py-2.5 text-right font-mono text-xs tabular-nums whitespace-nowrap">${s.ni_m !== null && s.ni_m !== undefined ? `${s.ni_m} 百萬` : "—"}</td>
        <td class="px-3 py-2.5 whitespace-nowrap">${riskDotsHtml(s.bm)}</td>
      </tr>`;
    }).join("");
    return `<table class="w-full text-left table-sticky">
      <thead class="text-[11px] text-slate-500 dark:text-slate-400 border-b border-slate-200 dark:border-slate-800">
        <tr>
          <th class="col-sticky-first border-r border-slate-200/70 dark:border-slate-800 px-3 py-2 font-semibold">個股</th>
          <th class="px-2.5 py-2 font-semibold">驚喜度 / 誠信</th>
          <th class="px-2.5 py-2 font-semibold text-right">自結 EPS / 折季</th>
          <th class="px-2.5 py-2 font-semibold">期間口徑 / 公告日</th>
          <th class="px-2.5 py-2 font-semibold text-right">年增率</th>
          <th class="px-2.5 py-2 font-semibold text-right">淨利</th>
          <th class="px-3 py-2 font-semibold">排雷燈</th>
        </tr>
      </thead>
      <tbody>${body}</tbody>
    </table>`;
  }

  function buildConfTableHtml(list) {
    if (!list.length) return `<div class="p-10 text-center text-sm text-slate-400">查無符合條件之法說會紀錄。</div>`;
    const body = list.map((cf) => {
      const pdf = safeHttpUrl(cf.pdf);
      const vid = safeHttpUrl(cf.vid);
      const ir = safeHttpUrl(cf.ir);
      const rowRef = state.byCode.get(cf.c);
      return `
      <tr class="border-b border-slate-200/60 dark:border-slate-800/70 hover:bg-sky-500/5 transition">
        <td data-open-code="${escHtml(cf.c)}" class="col-sticky-first border-r border-slate-200/70 dark:border-slate-800 px-3 py-2.5 cursor-pointer whitespace-nowrap">
          <div class="font-mono font-bold text-sm text-sky-600 dark:text-sky-400">${escHtml(cf.c)}</div>
          <div class="text-xs text-slate-500">${escHtml(cf.n)}</div>
        </td>
        <td class="px-2.5 py-2.5 font-mono text-xs whitespace-nowrap">${escHtml(cf.d)}<div class="text-[10px] text-slate-500">${escHtml(cf.t)}</div></td>
        <td class="px-2.5 py-2.5 whitespace-nowrap text-xs">
          <div class="flex items-center gap-1.5">
            ${pdf ? `<a href="${escHtml(pdf)}" target="_blank" rel="noopener noreferrer" class="px-2 py-0.5 rounded bg-rose-500/15 text-rose-600 dark:text-rose-300 font-semibold hover:bg-rose-500/25">📄 簡報PDF</a>` : '<span class="text-slate-400">待公告</span>'}
            ${vid ? `<a href="${escHtml(vid)}" target="_blank" rel="noopener noreferrer" class="px-2 py-0.5 rounded bg-sky-500/15 text-sky-600 dark:text-sky-300 hover:bg-sky-500/25">🎥 影音</a>` : ""}
            ${ir ? `<a href="${escHtml(ir)}" target="_blank" rel="noopener noreferrer" class="px-2 py-0.5 rounded bg-slate-500/15 text-slate-600 dark:text-slate-300 hover:bg-slate-500/25">IR</a>` : ""}
          </div>
        </td>
        <td class="px-2.5 py-2.5 text-xs max-w-[340px]">${escHtml(cf.topic || "營運概況與展望")}</td>
        <td class="px-3 py-2.5 whitespace-nowrap">${verdictBadgeHtml(cf.vd, rowRef?.el || 0)}</td>
      </tr>`;
    }).join("");
    return `<table class="w-full text-left table-sticky">
      <thead class="text-[11px] text-slate-500 dark:text-slate-400 border-b border-slate-200 dark:border-slate-800">
        <tr>
          <th class="col-sticky-first border-r border-slate-200/70 dark:border-slate-800 px-3 py-2 font-semibold">個股</th>
          <th class="px-2.5 py-2 font-semibold">日期</th>
          <th class="px-2.5 py-2 font-semibold">官方直達</th>
          <th class="px-2.5 py-2 font-semibold">法說會擇要</th>
          <th class="px-3 py-2 font-semibold">白話定性</th>
        </tr>
      </thead>
      <tbody>${body}</tbody>
    </table>`;
  }

  function buildRisksTableHtml(spos, hotCbs, sells, highPl) {
    const spoHtml = spos.length
      ? `<table class="w-full text-left text-xs table-sticky">
          <thead class="text-[11px] text-slate-500 border-b border-slate-200 dark:border-slate-800">
            <tr><th class="col-sticky-first border-r border-slate-200/70 dark:border-slate-800 px-3 py-2">個股</th><th class="px-2.5 py-2">類別</th><th class="px-2.5 py-2">撥券/基準日</th><th class="px-2.5 py-2 text-right">認購價</th><th class="px-2.5 py-2 text-right">折溢價</th><th class="px-3 py-2 text-right">倒數</th></tr>
          </thead>
          <tbody>${spos.map((sp) => `
            <tr data-open-code="${escHtml(sp.c)}" class="border-b border-slate-200/60 dark:border-slate-800/70 hover:bg-rose-500/5 cursor-pointer">
              <td class="col-sticky-first border-r border-slate-200/70 dark:border-slate-800 px-3 py-2 font-mono font-bold whitespace-nowrap">${escHtml(sp.c)} <span class="font-sans font-normal text-slate-500">${escHtml(sp.n)}</span></td>
              <td class="px-2.5 py-2 whitespace-nowrap"><span class="px-1.5 py-0.5 rounded bg-rose-500/15 text-rose-600 dark:text-rose-300 font-semibold">${sp.t === "公" ? "公開申購" : "原股東現增"}</span></td>
              <td class="px-2.5 py-2 font-mono whitespace-nowrap">${escHtml(sp.d)}</td>
              <td class="px-2.5 py-2 text-right font-mono whitespace-nowrap">${sp.p ?? "—"}</td>
              <td class="px-2.5 py-2 text-right font-mono ${twSignClass(sp.disc)} whitespace-nowrap">${formatPctSigned(sp.disc)}</td>
              <td class="px-3 py-2 text-right font-mono font-bold whitespace-nowrap">${sp.days >= 0 ? `剩 ${sp.days} 天` : `過 ${Math.abs(sp.days)} 天`}</td>
            </tr>`).join("")}
          </tbody></table>`
      : `<div class="p-4 text-xs text-slate-400">近期（-5~+30天）無公開申購撥券或即將除權現增警報。</div>`;

    const cbHtml = hotCbs.length
      ? `<table class="w-full text-left text-xs table-sticky">
          <thead class="text-[11px] text-slate-500 border-b border-slate-200 dark:border-slate-800">
            <tr><th class="col-sticky-first border-r border-slate-200/70 dark:border-slate-800 px-3 py-2">個股 / CB</th><th class="px-2.5 py-2">三重雷達狀態</th><th class="px-2.5 py-2 text-right">餘額(億) / 已轉</th><th class="px-2.5 py-2 text-right">CB 市價</th><th class="px-2.5 py-2 text-right">轉換價 / 現價</th><th class="px-3 py-2 text-right">130%連日</th></tr>
          </thead>
          <tbody>${hotCbs.map((cb) => {
            const tags = [];
            if (cb.r130 === 2) tags.push(`<span class="px-1.5 py-0.5 rounded bg-rose-600 text-white text-[10px] font-bold">🚨 130%強制贖回</span>`);
            else if (cb.r130 === 1) tags.push(`<span class="px-1.5 py-0.5 rounded bg-amber-500/25 text-amber-800 dark:text-amber-200 text-[10px] font-bold">⚡ 逼近130%</span>`);
            if (cb.hvy) tags.push(`<span class="px-1.5 py-0.5 rounded bg-rose-500/15 text-rose-700 dark:text-rose-300 text-[10px] font-semibold">💣 倒貨重壓</span>`);
            if (cb.ex) tags.push(`<span class="px-1.5 py-0.5 rounded bg-sky-500/15 text-sky-700 dark:text-sky-300 text-[10px]">除權息校準中</span>`);
            if (!tags.length && cb.note) tags.push(`<span class="text-[10px] text-amber-700 dark:text-amber-300">${escHtml(cb.note)}</span>`);
            const s130Txt = cb.s130 > 0 ? `<span class="font-bold ${cb.r130 === 2 ? "text-rose-600 dark:text-rose-400" : cb.r130 === 1 ? "text-amber-600 dark:text-amber-400" : ""}">${cb.s130}/30日</span>` : "—";
            return `
            <tr data-open-code="${escHtml(cb.c)}" class="border-b border-slate-200/60 dark:border-slate-800/70 hover:bg-amber-500/5 cursor-pointer">
              <td class="col-sticky-first border-r border-slate-200/70 dark:border-slate-800 px-3 py-2 font-mono font-bold whitespace-nowrap">${escHtml(cb.c)} <span class="font-sans font-normal text-slate-500">${escHtml(cb.n)}</span> <span class="text-[10px] text-amber-600 dark:text-amber-400">${escHtml(cb.bc)}</span></td>
              <td class="px-2.5 py-2 whitespace-nowrap"><div class="flex flex-wrap gap-1">${tags.join("") || '<span class="text-[10px] text-amber-600">高套利區</span>'}</div></td>
              <td class="px-2.5 py-2 text-right font-mono whitespace-nowrap"><div>${cb.yi ?? "—"} 億 <span class="text-[10px] text-slate-500">(稀${formatNum(cb.dil, 1, "%")})</span></div><div class="text-[10px] text-slate-500">${cb.cpct !== null && cb.cpct !== undefined ? `已轉 ${cb.cpct}%` : ""}</div></td>
              <td class="px-2.5 py-2 text-right font-mono font-bold whitespace-nowrap">${cb.mpx ?? "—"}</td>
              <td class="px-2.5 py-2 text-right font-mono whitespace-nowrap">${cb.cpx ?? "—"} / <strong>${cb.px ?? "—"}</strong></td>
              <td class="px-3 py-2 text-right font-mono whitespace-nowrap">${s130Txt}</td>
            </tr>`;
          }).join("")}
          </tbody></table>`
      : `<div class="p-4 text-xs text-slate-400">目前無觸發 CB 三重雷達（倒貨重壓／130% 贖回條款／高轉換套利區）之可轉債。</div>`;

    const sellHtml = sells.length
      ? `<table class="w-full text-left text-xs table-sticky">
          <thead class="text-[11px] text-slate-500 border-b border-slate-200 dark:border-slate-800">
            <tr><th class="col-sticky-first border-r border-slate-200/70 dark:border-slate-800 px-3 py-2">個股</th><th class="px-2.5 py-2">申報日</th><th class="px-2.5 py-2">身分/姓名</th><th class="px-2.5 py-2">方式</th><th class="px-3 py-2 text-right">張數</th></tr>
          </thead>
          <tbody>${sells.map((t) => `
            <tr data-open-code="${escHtml(t.c)}" class="border-b border-slate-200/60 dark:border-slate-800/70 hover:bg-rose-500/5 cursor-pointer">
              <td class="col-sticky-first border-r border-slate-200/70 dark:border-slate-800 px-3 py-2 font-mono font-bold whitespace-nowrap">${escHtml(t.c)} <span class="font-sans font-normal text-slate-500">${escHtml(t.n)}</span></td>
              <td class="px-2.5 py-2 font-mono whitespace-nowrap">${escHtml(t.d)}</td>
              <td class="px-2.5 py-2 whitespace-nowrap">${escHtml(t.role)} ${escHtml(t.person)}</td>
              <td class="px-2.5 py-2 whitespace-nowrap"><span class="px-1.5 py-0.5 rounded bg-rose-500/15 text-rose-600 dark:text-rose-300 font-semibold">${escHtml(t.method)}</span></td>
              <td class="px-3 py-2 text-right font-mono font-bold tw-down whitespace-nowrap">${Number(t.lots || 0).toLocaleString()} 張</td>
            </tr>`).join("")}
          </tbody></table>`
      : `<div class="p-4 text-xs text-slate-400">近 30 天暫無一般交易／鉅額賣股申報（已自動排除信託／贈與）。</div>`;

    const plHtml = highPl.length
      ? `<table class="w-full text-left text-xs table-sticky">
          <thead class="text-[11px] text-slate-500 border-b border-slate-200 dark:border-slate-800">
            <tr><th class="col-sticky-first border-r border-slate-200/70 dark:border-slate-800 px-3 py-2">個股</th><th class="px-2.5 py-2 text-right">董監設質%</th><th class="px-2.5 py-2">白話定性</th><th class="px-3 py-2">其他紅燈</th></tr>
          </thead>
          <tbody>${highPl.map((r) => `
            <tr data-open-code="${escHtml(r.c)}" class="border-b border-slate-200/60 dark:border-slate-800/70 hover:bg-amber-500/5 cursor-pointer">
              <td class="col-sticky-first border-r border-slate-200/70 dark:border-slate-800 px-3 py-2 font-mono font-bold whitespace-nowrap">${escHtml(r.c)} <span class="font-sans font-normal text-slate-500">${escHtml(r.n)}</span></td>
              <td class="px-2.5 py-2 text-right font-mono font-bold ${(r.pl || 0) >= 50 ? "text-rose-600 dark:text-rose-400" : "text-amber-600 dark:text-amber-400"} whitespace-nowrap">${formatNum(r.pl, 1, "%")}</td>
              <td class="px-2.5 py-2 whitespace-nowrap">${verdictBadgeHtml(r.vd, r.el)}</td>
              <td class="px-3 py-2 whitespace-nowrap">${riskDotsHtml(r.bm)}</td>
            </tr>`).join("")}
          </tbody></table>`
      : `<div class="p-4 text-xs text-slate-400">無設質 ≥ 35% 個股。</div>`;

    return `<div class="p-3 sm:p-4 space-y-5">
      <div><h3 class="text-xs font-bold text-rose-600 dark:text-rose-400 mb-1.5">🎟️ 近期現金增資撥券警報（留意抽籤/認購賣壓）</h3><div class="rounded-xl border border-slate-200/70 dark:border-slate-800 overflow-x-auto">${spoHtml}</div></div>
      <div><h3 class="text-xs font-bold text-amber-600 dark:text-amber-400 mb-1.5">⚠️ 流通可轉債（CB）高轉換套利賣壓警戒（三重動態雷達）</h3><p class="text-[11px] text-slate-500 mb-1.5">整合已轉換消化率（＞70%自動降級、餘額＞50%升級倒貨重壓）、近 30 日除權息轉換價防呆，以及發行滿 3 個月 130% 強制贖回連續交易日雷達。</p><div class="rounded-xl border border-slate-200/70 dark:border-slate-800 overflow-x-auto">${cbHtml}</div></div>
      <div><h3 class="text-xs font-bold text-rose-600 dark:text-rose-400 mb-1.5">🚨 近 30 天內部人申報「市場賣股」（已排除信託／贈與）</h3><div class="rounded-xl border border-slate-200/70 dark:border-slate-800 overflow-x-auto">${sellHtml}</div></div>
      <div><h3 class="text-xs font-bold text-amber-600 dark:text-amber-400 mb-1.5">🏦 董監股票質押比 ≥ 35% 警戒名單（跌深留意斷頭賣壓）</h3><div class="rounded-xl border border-slate-200/70 dark:border-slate-800 overflow-x-auto">${plHtml}</div></div>
    </div>`;
  }

  // ---------------------------------------------------------------------------
  // 搜尋自動完成（ARIA combobox）
  // ---------------------------------------------------------------------------

  function initSearch() {
    const input = document.getElementById("stockSearchInput");
    const dd = document.getElementById("searchDropdown");
    if (!input || !dd) return;

    function closeDropdown() {
      dd.classList.add("hidden");
      input.setAttribute("aria-expanded", "false");
    }

    function renderDropdown(matches) {
      state.searchMatches = matches;
      state.searchActiveIdx = matches.length ? 0 : -1;
      if (!matches.length) {
        closeDropdown();
        return;
      }
      dd.innerHTML = matches.map((r, i) => `
        <button type="button" role="option" aria-selected="${i === state.searchActiveIdx ? "true" : "false"}" data-dd-code="${escHtml(r.c)}"
                class="w-full px-3.5 py-2 flex items-center justify-between gap-2 text-left text-sm hover:bg-sky-500/10 ${i === state.searchActiveIdx ? "bg-sky-500/15" : ""}">
          <span class="min-w-0 truncate"><strong class="font-mono">${escHtml(r.c)}</strong> ${escHtml(r.n)} <span class="text-[11px] text-slate-400">${r.m === "L" ? "上市" : "上櫃"}</span></span>
          <span class="shrink-0 flex items-center gap-1.5">${verdictBadgeHtml(r.vd, r.el)}</span>
        </button>`).join("");
      dd.classList.remove("hidden");
      input.setAttribute("aria-expanded", "true");
      dd.querySelectorAll("[data-dd-code]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const code = btn.getAttribute("data-dd-code");
          closeDropdown();
          input.value = "";
          openStockModal(code, input);
        });
      });
    }

    input.addEventListener("input", () => {
      const q = input.value.trim().toLowerCase();
      if (!q) { closeDropdown(); return; }
      const matches = state.rows
        .filter((r) => r.c.startsWith(q) || r.n.toLowerCase().includes(q))
        .sort((a, b) => (a.c === q ? -1 : b.c === q ? 1 : (a.c.startsWith(q) ? -1 : 1)))
        .slice(0, 10);
      renderDropdown(matches);
    });

    input.addEventListener("keydown", (ev) => {
      if (dd.classList.contains("hidden") && ev.key === "Enter") {
        const raw = input.value.trim();
        if (isCommonCode(raw) && state.byCode.has(raw)) {
          openStockModal(raw, input);
          input.value = "";
        }
        return;
      }
      if (ev.key === "ArrowDown") {
        ev.preventDefault();
        if (state.searchMatches.length) {
          state.searchActiveIdx = (state.searchActiveIdx + 1) % state.searchMatches.length;
          Array.from(dd.children).forEach((el, i) => {
            el.classList.toggle("bg-sky-500/15", i === state.searchActiveIdx);
            el.setAttribute("aria-selected", i === state.searchActiveIdx ? "true" : "false");
          });
        }
      } else if (ev.key === "ArrowUp") {
        ev.preventDefault();
        if (state.searchMatches.length) {
          state.searchActiveIdx = (state.searchActiveIdx - 1 + state.searchMatches.length) % state.searchMatches.length;
          Array.from(dd.children).forEach((el, i) => {
            el.classList.toggle("bg-sky-500/15", i === state.searchActiveIdx);
            el.setAttribute("aria-selected", i === state.searchActiveIdx ? "true" : "false");
          });
        }
      } else if (ev.key === "Enter") {
        ev.preventDefault();
        const pick = state.searchMatches[state.searchActiveIdx] || state.searchMatches[0];
        if (pick) {
          closeDropdown();
          input.value = "";
          openStockModal(pick.c, input);
        }
      } else if (ev.key === "Escape") {
        closeDropdown();
      }
    });

    document.addEventListener("click", (ev) => {
      if (!input.contains(ev.target) && !dd.contains(ev.target)) closeDropdown();
    });

    document.querySelectorAll("[data-quick-code]").forEach((btn) => {
      btn.addEventListener("click", () => openStockModal(btn.getAttribute("data-quick-code"), btn));
    });
  }

  // ---------------------------------------------------------------------------
  // 個股「30 秒白話體檢詳情」Modal 與 3 張 Chart.js 圖表
  // ---------------------------------------------------------------------------

  function destroyCharts() {
    for (const k of ["rev", "fin", "river"]) {
      if (state.charts[k]) {
        state.charts[k].destroy();
        state.charts[k] = null;
      }
    }
  }

  function pushModalHistory(paramsMutator) {
    try {
      const url = new URL(location.href);
      paramsMutator(url);
      history.pushState({ twFundModal: true }, "", url.toString());
      state.historyModalDepth += 1;
    } catch (_e) {}
  }

  async function openStockModal(codeRaw, triggerEl = null, fromPopstate = false) {
    const code = String(codeRaw || "").trim();
    if (!isCommonCode(code)) return;
    const modal = document.getElementById("stockModal");
    const hdr = document.getElementById("modalHeaderTitle");
    const body = document.getElementById("modalBody");
    const scrLink = document.getElementById("modalScreenerLink");
    if (!modal || !hdr || !body) return;

    if (triggerEl) state.lastTriggerEl = triggerEl;
    destroyCharts();
    if (scrLink) scrLink.href = `${SCREENER_BASE}?code=${encodeURIComponent(code)}`;
    hdr.innerHTML = `<span class="font-mono font-bold text-base shrink-0">${escHtml(code)}</span><span class="text-sm text-slate-400 truncate">載入中…</span>`;
    body.innerHTML = `<div class="py-16 text-center text-sm text-slate-400">讀取 ${escHtml(code)} 4 年營收、16 季財報、存貨合約負債與估值河流…</div>`;
    body.scrollTop = 0;
    const wasOpen = modal.open;
    if (!wasOpen) modal.showModal();

    if (!fromPopstate) {
      pushModalHistory((url) => {
        url.searchParams.set("code", code);
        url.searchParams.delete("compare");
      });
    }

    try {
      const { detail, rd } = await fetchStockDetail(code);
      if (!detail) {
        body.innerHTML = `<div class="py-12 text-center text-sm text-slate-400">找不到代號 ${escHtml(code)} 的基本面資料。</div>`;
        return;
      }
      state.currentDetail = detail;
      state.currentRiverMode = detail.val?.mode || "PE";
      state.peerMode = "official";
      renderModalContent(detail, rd);
      syncCompareUI();
      body.scrollTop = 0;
    } catch (err) {
      body.innerHTML = `<div class="py-12 text-center text-sm text-rose-500">讀取個股分桶失敗：${escHtml(err?.message || err)}</div>`;
    }
  }

  function renderPeerCardHtml(d) {
    const peer = d.peer || {};
    const thIds = (d.ths || []).filter((tid) => d.subthemes?.[tid]);
    const activeTh = state.peerMode !== "official" && d.subthemes?.[state.peerMode] ? d.subthemes[state.peerMode] : null;

    const toggleHtml = thIds.length
      ? `<div class="flex flex-wrap items-center gap-1.5">
          <button type="button" data-peer-mode="official" class="px-2 py-0.5 rounded-lg text-[11px] font-semibold transition ${!activeTh ? "bg-sky-600 text-white" : "bg-slate-200 dark:bg-slate-800 text-slate-600 dark:text-slate-300"}">官方產業</button>
          ${thIds.map((tid) => `<button type="button" data-peer-mode="${escHtml(tid)}" class="px-2 py-0.5 rounded-lg text-[11px] font-semibold transition ${activeTh?.id === tid ? "bg-rose-600 text-white" : "bg-slate-200 dark:bg-slate-800 text-slate-600 dark:text-slate-300"}">🔥 ${escHtml(d.subthemes[tid].name)}</button>`).join("")}
        </div>`
      : "";

    if (activeTh) {
      const r5 = RRG_ZH[String(activeTh.s5 || "").toLowerCase()] || null;
      const r20 = RRG_ZH[String(activeTh.s20 || "").toLowerCase()] || null;
      const peerCodes = (activeTh.peers || []).map((p) => p[0]).slice(0, 4);
      const cards = (activeTh.peers || []).map(([lc, ln, vdI, lgm, ly3, lvp]) => `
        <button type="button" data-jump-code="${escHtml(lc)}" class="flex-1 min-w-[140px] text-left rounded-xl p-2.5 border ${lc === d.c ? "border-sky-500 bg-sky-500/10" : "border-slate-200/70 dark:border-slate-800 bg-slate-50 dark:bg-slate-900/60"} hover:border-sky-500/60 transition">
          <div class="flex items-center justify-between gap-1"><span class="font-mono font-bold text-xs text-sky-600 dark:text-sky-400">${escHtml(lc)} ${escHtml(ln)}</span><span class="text-[10px]">${escHtml((VERDICT_META[vdI] || VERDICT_META[3]).short)}</span></div>
          <div class="text-[11px] font-mono mt-1">毛利 ${formatNum(lgm, 1, "%")} · YoY ${formatPctSigned(ly3)}</div>
          <div class="text-[10px] font-mono text-slate-500">估值位階 ${lvp !== null && lvp !== undefined ? lvp + "%" : "—"}</div>
        </button>`).join("");
      return `
        <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
          <div class="flex flex-wrap items-center gap-2">
            <h3 class="font-bold">🥊 細分動能次題材 PK（${escHtml(activeTh.name)} · ${activeTh.cnt} 檔）</h3>
            ${r5 ? `<span class="text-[10px] px-1.5 py-0.5 rounded font-semibold ${r5.cls}">5日 ${r5.label}</span>` : ""}
            ${r20 ? `<span class="text-[10px] px-1.5 py-0.5 rounded font-semibold ${r20.cls}">20日 ${r20.label}</span>` : ""}
            ${activeTh.chip ? `<span class="text-[10px] px-1.5 py-0.5 rounded bg-purple-500/15 text-purple-600 dark:text-purple-300 font-semibold">${escHtml(activeTh.chip)}</span>` : ""}
          </div>
          ${toggleHtml}
        </div>
        <div class="flex flex-wrap items-center justify-between gap-2 font-mono text-[11px]">
          <div class="flex flex-wrap gap-3">
            <span>族群毛利中位 <strong>${formatNum(activeTh.med_gm, 1, "%")}</strong>（本股 ${formatNum(d.q_ttm?.gm, 1, "%")}）</span>
            <span>3月均YoY中位 <strong>${formatPctSigned(activeTh.med_yoy3m)}</strong>（本股 ${formatPctSigned(d.rm?.y3)}）</span>
            <span>族群PE中位 <strong>${formatNum(activeTh.med_pe, 1, "x")}</strong></span>
          </div>
          ${peerCodes.length >= 2 ? `<button type="button" data-compare-group="${escHtml(peerCodes.join(","))}" class="px-2.5 py-1 rounded-lg bg-sky-600 hover:bg-sky-500 text-white font-sans font-semibold text-[11px]">⚔️ 並排 PK 本族群</button>` : ""}
        </div>
        <div class="flex flex-wrap gap-2">${cards}</div>
        <p class="text-[10px] text-slate-400">註：動能次題材對照 tw-macro-pulse v2.0（研究分類，非交易所官方分類）。</p>`;
    }

    const peerLeaders = (peer.leaders || []).map(([lc, ln, lm, lgm, ly3]) => `
      <button type="button" data-jump-code="${escHtml(lc)}" class="flex-1 min-w-[140px] text-left rounded-xl p-2.5 border border-slate-200/70 dark:border-slate-800 bg-slate-50 dark:bg-slate-900/60 hover:border-sky-500/50 transition">
        <div class="font-mono font-bold text-xs text-sky-600 dark:text-sky-400">${escHtml(lc)} ${escHtml(ln)}</div>
        <div class="text-[11px] text-slate-500 mt-0.5 font-mono">市值 ${lm ?? "—"} 億</div>
        <div class="text-[11px] font-mono mt-0.5">毛利 ${formatNum(lgm, 1, "%")} · 均YoY ${formatPctSigned(ly3)}</div>
      </button>`).join("");
    return `
      <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
        <h3 class="font-bold">🥊 官方產業橫向 PK（${escHtml(peer.name || d.in)} · 共 ${peer.cnt || "—"} 檔）</h3>
        ${toggleHtml}
      </div>
      <div class="flex flex-wrap gap-3 font-mono text-[11px]">
        <span>產業毛利中位 <strong>${formatNum(peer.med_gm, 1, "%")}</strong>（本股 ${formatNum(d.q_ttm?.gm, 1, "%")}）</span>
        <span>營收3月均YoY中位 <strong>${formatPctSigned(peer.med_yoy3m)}</strong>（本股 ${formatPctSigned(d.rm?.y3)}）</span>
        <span>產業PE中位 <strong>${formatNum(peer.med_pe, 1, "x")}</strong></span>
      </div>
      <div class="flex flex-wrap gap-2">${peerLeaders}</div>`;
  }

  function renderModalContent(d, rd) {
    const hdr = document.getElementById("modalHeaderTitle");
    const body = document.getElementById("modalBody");
    const scrLink = document.getElementById("modalScreenerLink");
    if (scrLink) scrLink.href = `${SCREENER_BASE}?code=${encodeURIComponent(d.c)}`;

    hdr.innerHTML = `
      <span class="font-mono font-bold text-base sm:text-lg shrink-0">${escHtml(d.c)}</span>
      <span class="font-bold text-base sm:text-lg truncate">${escHtml(d.n)}</span>
    `;

    const vs = buildVerdictStripSummary(d);
    const verdictStripHtml = vs
      ? `<section id="verdictStrip" aria-label="3 秒定生死結論卡" class="grid grid-cols-1 sm:grid-cols-3 gap-2">
          <div class="rounded-xl border px-3 py-2 ${vs.perf.tone}">
            <div class="text-[10px] font-semibold opacity-75">① 業績成色</div>
            <div class="text-sm font-extrabold mt-0.5 leading-snug">${escHtml(vs.perf.label)}</div>
            <div class="text-[11px] opacity-90 mt-0.5 leading-snug line-clamp-2">${escHtml(vs.perf.reason)}</div>
          </div>
          <div class="rounded-xl border px-3 py-2 ${vs.val.tone}">
            <div class="text-[10px] font-semibold opacity-75">② 估值水位</div>
            <div class="text-sm font-extrabold font-mono mt-0.5 leading-snug">${escHtml(vs.val.headline)}</div>
            <div class="text-[11px] font-mono opacity-85 mt-0.5 leading-snug">${escHtml(vs.val.sub)}</div>
          </div>
          <div class="rounded-xl border px-3 py-2 ${vs.hazards.tone}">
            <div class="text-[10px] font-semibold opacity-75">③ 近 14 天地雷總檢</div>
            <div class="text-xs sm:text-[13px] font-bold mt-0.5 leading-snug">${escHtml(vs.hazards.summaryText)}</div>
          </div>
        </section>`
      : "";

    const atlasUrl = safeHttpUrl(`https://traderdreamk.github.io/tw-industry-atlas/?tab=stock&stock=${encodeURIComponent(d.c)}`);
    const metaPillsHtml = `
      <div class="flex flex-wrap items-center gap-1.5">
        <span class="text-[11px] px-2 py-0.5 rounded-full bg-slate-200/80 dark:bg-slate-800 text-slate-600 dark:text-slate-300">${d.m === "TWSE" ? "上市" : "上櫃"} · ${escHtml(d.in)}</span>
        ${atlasUrl ? `<a id="modalAtlasLink" href="${atlasUrl}" target="_blank" rel="noopener noreferrer" class="inline-flex items-center gap-1 text-[11px] px-2.5 py-0.5 rounded-full border border-[#E6E4DD] dark:border-[#23262F] bg-[#EFECE4]/90 dark:bg-[#171A21] hover:border-amber-500/45 text-[#141518] dark:text-[#F3F4F6] font-semibold transition whitespace-nowrap">🗺️ 產業上下游</a>` : ""}
        ${d.el === 1 ? `<span class="text-[11px] px-2 py-0.5 rounded-full bg-amber-500/20 text-amber-800 dark:text-amber-200 border border-amber-500/40 font-bold">👑 業績主升段標竿</span>` : ""}
        ${d.fx ? `<span class="text-[11px] px-2 py-0.5 rounded-full bg-amber-500/20 text-amber-700 dark:text-amber-300 font-semibold">⚠️ 彈性面額 ${escHtml(d.par_l)}</span>` : ""}
        ${d.spl ? `<span class="text-[11px] px-2 py-0.5 rounded-full bg-sky-500/15 text-sky-600 dark:text-sky-300">已還原分割/配股</span>` : ""}
        ${d.val?.ptl ? `<span class="text-[11px] px-2 py-0.5 rounded-full bg-amber-500/20 text-amber-700 dark:text-amber-300 font-semibold">🛡️ 面額變更過渡期已鎖定舊股本</span>` : ""}
        ${d.dtw ? `<span class="text-[11px] px-2 py-0.5 rounded-full bg-rose-600 text-white font-bold">💣 明日 09:00 純隔日沖高危${d.dtw.net !== null && d.dtw.net !== undefined ? `（淨買 ${d.dtw.net} 億）` : ""}</span>` : ""}
      </div>
    `;

    const vdMeta = Object.values(VERDICT_META).find((m) => m.key === d.vd) || VERDICT_META[3];
    const zInfo = formatValuationZone(d.val?.pct);
    const pctPos = d.val?.pct !== null && d.val?.pct !== undefined ? Math.max(2, Math.min(98, Number(d.val.pct))) : null;
    const seasInfo = formatSeasonalityBadge(d.seas);
    const refSum = formatRefPriceSummary(d.ref);
    const rk = d.rk || {};

    const riskCards = [
      { title: "💰 真金白銀現金流", obj: rk.cash },
      { title: "🏭 本業純度防灌水", obj: rk.pur },
      { title: "🏦 董監設質與賣股", obj: rk.gov },
      { title: "📦 財務壓力與週轉", obj: rk.pre },
    ].map(({ title, obj }) => {
      const b = lightBadge(obj);
      return `<div class="rounded-xl border p-3 ${b.cls}">
        <div class="flex items-center justify-between gap-1 text-xs font-bold"><span>${escHtml(title)}</span><span>${b.dot}</span></div>
        <div class="text-sm font-bold mt-1">${escHtml(obj?.label || "—")}</div>
        <p class="text-[11px] opacity-90 mt-1 leading-relaxed">${escHtml(obj?.desc || "")}</p>
      </div>`;
    }).join("");

    // 白話參考股價區間卡
    const refBandHtml = refSum
      ? `<div class="rounded-xl border border-slate-200/80 dark:border-slate-700/80 bg-white/80 dark:bg-slate-950/60 p-2.5 space-y-1.5 text-[11px]">
          <div class="flex flex-wrap items-center justify-between gap-1">
            <span class="font-bold text-slate-700 dark:text-slate-200">🎯 ${escHtml(refSum.mode)} 歷史倍數參考價區間</span>
            <span class="font-mono ${twSignClass(refSum.u90)}">距 P90 天花板 ${formatPctSigned(refSum.u90)}</span>
          </div>
          <div class="grid grid-cols-2 sm:grid-cols-4 gap-1.5 font-mono text-center">
            <div class="rounded-lg bg-emerald-500/10 py-1 px-1.5"><div class="text-[9px] text-emerald-600 dark:text-emerald-400">便宜 P25</div><div class="font-bold">${escHtml(refSum.cheap)}</div></div>
            <div class="rounded-lg bg-sky-500/10 py-1 px-1.5"><div class="text-[9px] text-sky-600 dark:text-sky-400">中軸 P50</div><div class="font-bold">${escHtml(refSum.mid)}</div></div>
            <div class="rounded-lg bg-amber-500/10 py-1 px-1.5"><div class="text-[9px] text-amber-600 dark:text-amber-400">偏熱 P75</div><div class="font-bold">${escHtml(refSum.hot)}</div></div>
            <div class="rounded-lg bg-rose-500/10 py-1 px-1.5"><div class="text-[9px] text-rose-600 dark:text-rose-400">警戒 P90</div><div class="font-bold">${escHtml(refSum.ceil)}</div></div>
          </div>
          ${refSum.warn ? `<div class="text-[10px] text-amber-700 dark:text-amber-300 font-medium">⚠️ ${escHtml(refSum.warn)}</div>` : ""}
          <div class="text-[9.5px] text-slate-400">依自身 4 年歷史倍數換算，非目標價亦非買賣建議。</div>
        </div>`
      : `<div class="text-[10px] text-slate-400 pt-1 border-t border-slate-200/70 dark:border-slate-800">（因掛牌尚短或 EPS &lt; 0.5 元等防失真紅線，不顯示參考價區間）</div>`;

    // v2.1 四類產業存貨/合約負債 + 真 FCF 深度體檢卡
    let deepBsHtml = "";
    if (d.dbs) {
      const dbsCls = d.dbs.cls || "B";
      const clsMeta = DBS_CLASS_META[dbsCls] || { label: "存貨/合約負債" };
      const clsPill = `<span class="px-1.5 py-0.5 rounded bg-slate-200/80 dark:bg-slate-800 text-slate-700 dark:text-slate-300 text-[10px] font-semibold">${escHtml(clsMeta.label)}</span>`;
      if (dbsCls === "C") {
        deepBsHtml = `<div class="rounded-2xl border border-slate-200/80 dark:border-slate-800 bg-slate-50 dark:bg-slate-900/60 p-3.5 space-y-1.5">
          <div class="flex flex-wrap items-center gap-2 text-xs font-bold">${clsPill}<span>${escHtml(d.dbs.l)}</span></div>
          <p class="text-xs leading-relaxed text-slate-600 dark:text-slate-300">${escHtml(d.dbs.d)}</p>
        </div>`;
      } else if (dbsCls === "D") {
        deepBsHtml = `<div class="rounded-2xl border border-slate-200/80 dark:border-slate-800 bg-slate-50 dark:bg-slate-900/60 p-4 space-y-2.5">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex flex-wrap items-center gap-1.5 text-xs font-bold">${clsPill}<span>${escHtml(d.dbs.l)}</span><span class="font-mono text-[10px] text-slate-500">(${escHtml(d.dbs.qk || "")})</span></div>
            <span class="text-[11px] font-mono">真 FCF (${escHtml(d.dbs.cfk || d.dbs.qk || "")} YTD累計)：<strong class="${twSignClass(d.dbs.fcf)}">${formatYiDirect(d.dbs.fcf)}</strong></span>
          </div>
          <p class="text-xs leading-relaxed opacity-90">${escHtml(d.dbs.d)}</p>
          <div class="grid grid-cols-3 gap-2 font-mono text-xs">
            <div class="rounded-xl bg-white/70 dark:bg-slate-950/60 p-2"><div class="text-[10px] text-slate-500">年報銷貨天數</div><div class="font-bold">${d.dbs.id !== null && d.dbs.id !== undefined ? `${d.dbs.id} 天` : "—"}</div></div>
            <div class="rounded-xl bg-white/70 dark:bg-slate-950/60 p-2"><div class="text-[10px] text-slate-500">年報收現天數</div><div class="font-bold">${d.dbs.ad !== null && d.dbs.ad !== undefined ? `${d.dbs.ad} 天` : "—"}</div></div>
            <div class="rounded-xl bg-white/70 dark:bg-slate-950/60 p-2"><div class="text-[10px] text-slate-500">OCF − 資本支出</div><div class="font-bold text-[11px]">${formatYiDirect(d.dbs.ocf)} − ${formatYiDirect(d.dbs.cap)}</div></div>
          </div>
        </div>`;
      } else {
        const dbsCardTone = d.dbs.c === 1
          ? "border-sky-500/40 bg-sky-500/10"
          : d.dbs.c === 3
            ? "border-rose-500/40 bg-rose-500/10"
            : d.dbs.w === 1
              ? "border-amber-500/40 bg-amber-500/10"
              : "border-slate-200/80 dark:border-slate-800 bg-slate-50 dark:bg-slate-900/60";
        const gapPill = d.dbs.gap !== undefined && d.dbs.gap !== null
          ? `<span class="px-1.5 py-0.5 rounded font-mono text-[10px] font-semibold ${d.dbs.c === 3 ? "bg-rose-500/20 text-rose-700 dark:text-rose-300" : d.dbs.w === 1 ? "bg-amber-500/20 text-amber-800 dark:text-amber-200" : "bg-sky-500/15 text-sky-700 dark:text-sky-300"}">剪刀差 ${d.dbs.pgap !== undefined && d.dbs.pgap !== null ? `${formatPctSigned(d.dbs.pgap)} → ` : ""}${formatPctSigned(d.dbs.gap)}</span>`
          : "";
        deepBsHtml = `<div class="rounded-2xl border ${dbsCardTone} p-4 space-y-2.5">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex flex-wrap items-center gap-1.5 text-xs font-bold">${clsPill}<span>${escHtml(d.dbs.l)}</span>${gapPill}<span class="font-mono text-[10px] text-slate-500">(${escHtml(d.dbs.qk || "")})</span></div>
            <span class="text-[11px] font-mono">真 FCF (${escHtml(d.dbs.cfk || d.dbs.qk || "")} YTD累計)：<strong class="${twSignClass(d.dbs.fcf)}">${formatYiDirect(d.dbs.fcf)}</strong></span>
          </div>
          <p class="text-xs leading-relaxed opacity-90">${escHtml(d.dbs.d)}</p>
          <div class="grid grid-cols-2 sm:grid-cols-4 gap-2 font-mono text-xs">
            <div class="rounded-xl bg-white/70 dark:bg-slate-950/60 p-2"><div class="text-[10px] text-slate-500">存貨金額</div><div class="font-bold">${formatYiDirect(d.dbs.inv)}</div><div class="text-[10px] text-slate-500">QoQ ${formatPctSigned(d.dbs.iq)} / YoY ${formatPctSigned(d.dbs.iy)}</div></div>
            <div class="rounded-xl bg-white/70 dark:bg-slate-950/60 p-2"><div class="text-[10px] text-slate-500">合約負債(流+非流)</div><div class="font-bold">${formatYiDirect(d.dbs.cl)}</div><div class="text-[10px] text-slate-500">佔季收 ${formatNum(d.dbs.cp, 1, "%")} · QoQ ${formatPctSigned(d.dbs.cq)}</div></div>
            <div class="rounded-xl bg-white/70 dark:bg-slate-950/60 p-2"><div class="text-[10px] text-slate-500">應收帳款</div><div class="font-bold">${formatYiDirect(d.dbs.ar)}</div></div>
            <div class="rounded-xl bg-white/70 dark:bg-slate-950/60 p-2"><div class="text-[10px] text-slate-500">OCF − 資本支出</div><div class="font-bold text-[11px]">${formatYiDirect(d.dbs.ocf)} − ${formatYiDirect(d.dbs.cap)}</div><div class="text-[10px] text-slate-500">擴廠期 FCF 偏低屬常見</div></div>
          </div>
        </div>`;
      }
    }

    // 5Y 股利 + CB 三重動態雷達 / 現增卡
    const divRowsHtml = (d.div?.y5 || []).length
      ? `<table class="w-full text-[11px] font-mono">
          <thead class="text-slate-400 border-b border-slate-200/70 dark:border-slate-800"><tr><th class="py-1 text-left">年</th><th class="py-1 text-right">現金</th><th class="py-1 text-right">股票</th><th class="py-1 text-right">配息率</th></tr></thead>
          <tbody>${d.div.y5.map(([yr, c, s, po]) => `<tr class="border-b border-slate-200/40 dark:border-slate-800/50"><td class="py-1">${yr}</td><td class="py-1 text-right">${formatNum(c, 2)}</td><td class="py-1 text-right">${s > 0 ? formatNum(s, 2) : "—"}</td><td class="py-1 text-right">${po !== null && po !== undefined ? po + "%" : "—"}</td></tr>`).join("")}</tbody>
        </table>`
      : `<p class="text-xs text-slate-400">近 5 年暫無股利發放紀錄。</p>`;

    const dilParts = [];
    if (d.dil?.cby > 0) {
      const isDanger = Boolean(d.dil.r130 === 2 || d.dil.cb_heavy || d.dil.cbh);
      const isWarn = Boolean(d.dil.r130 === 1 || d.dil.cb_ex);
      const cbBoxCls = isDanger
        ? "bg-rose-500/15 text-rose-700 dark:text-rose-300 border border-rose-500/35"
        : isWarn
          ? "bg-amber-500/15 text-amber-800 dark:text-amber-200 border border-amber-500/35"
          : "bg-slate-500/10 text-slate-700 dark:text-slate-200 border border-slate-300/60 dark:border-slate-700";
      const cbHead = d.dil.cb_note
        ? d.dil.cb_note
        : (d.dil.cbh ? "🔴 CB 高轉換賣壓警戒" : "🟡 流通可轉債（CB）發行中");
      const cbBadges = [];
      if (d.dil.r130 === 2) cbBadges.push(`<span class="px-1.5 py-0.5 rounded bg-rose-600 text-white text-[10px] font-bold">🚨 130%強制贖回（連${d.dil.s130}日）</span>`);
      else if (d.dil.r130 === 1) cbBadges.push(`<span class="px-1.5 py-0.5 rounded bg-amber-500/25 text-amber-800 dark:text-amber-200 text-[10px] font-bold">⚡ 逼近130%（連${d.dil.s130}/30日）</span>`);
      if (d.dil.cb_heavy) cbBadges.push(`<span class="px-1.5 py-0.5 rounded bg-rose-500/20 text-rose-700 dark:text-rose-300 text-[10px] font-bold">💣 潛在轉換倒貨重壓</span>`);
      if (d.dil.cb_ex) cbBadges.push(`<span class="px-1.5 py-0.5 rounded bg-sky-500/15 text-sky-700 dark:text-sky-300 text-[10px] font-semibold">除權息轉換價校準中</span>`);
      const cbRowsHtml = (d.dil.cb || []).map((item) => {
        const [bc, yi, cpx, mpx, cs, hot, issYi, convPct, s130, fl] = item;
        const f = Number(fl || 0);
        const rowTags = [];
        if (f & 16) rowTags.push(`🚨連${s130}日≥130%`);
        else if (f & 8) rowTags.push(`⚡連${s130}/30日≥130%`);
        if (f & 2) rowTags.push("💣倒貨重壓");
        else if (f & 1) rowTags.push(`已消化(剩${convPct !== null && convPct !== undefined ? Math.max(0, 100 - Number(convPct)).toFixed(0) : "—"}%)`);
        else if (hot) rowTags.push("⚠️套利區");
        if (f & 4) rowTags.push("除權息校準中");
        const digTxt = convPct !== null && convPct !== undefined ? ` · 已轉 ${convPct}%` : "";
        return `<div class="font-mono text-[10px] leading-relaxed">${escHtml(bc)}：餘 ${yi}${issYi ? `/${issYi}` : ""}億${digTxt} · 轉換價 ${cpx ?? "—"} · CB市價 ${mpx ?? "—"} · 起轉 ${escHtml(cs || "—")} ${rowTags.length ? `<span class="font-sans font-semibold">${escHtml(rowTags.join(" / "))}</span>` : ""}</div>`;
      }).join("");
      dilParts.push(`<div class="rounded-lg p-2.5 ${cbBoxCls} text-xs space-y-1.5">
        <div class="font-bold">${escHtml(cbHead)}（總餘額 ${d.dil.cby} 億 / 稀釋約 ${formatNum(d.dil.cbd, 1, "%")}）</div>
        ${cbBadges.length ? `<div class="flex flex-wrap gap-1">${cbBadges.join("")}</div>` : ""}
        ${cbRowsHtml}
        <div class="text-[9.5px] opacity-80">註：三重雷達同步檢核已轉換消化率、近 30 日除權息轉換價防呆與滿 3 個月 130% 贖回連續交易日。</div>
      </div>`);
    }
    if ((d.dil?.spo || []).length) {
      for (const sp of d.dil.spo) {
        dilParts.push(`<div class="rounded-lg p-2 bg-rose-500/15 text-rose-700 dark:text-rose-300 border border-rose-500/35 text-xs">
          <div class="font-bold">🔴 近期現金增資（${sp.t === "公" ? "公開申購撥券" : "原股東認購基準"}）：${escHtml(sp.d)}（${sp.days >= 0 ? `倒數 ${sp.days} 天` : `已過 ${Math.abs(sp.days)} 天`}）</div>
          <div class="font-mono text-[10px]">承銷/認購價 ${sp.p ?? "—"} 元（折溢價 ${formatPctSigned(sp.disc)}） · 留意撥券賣壓</div>
        </div>`);
      }
    }
    const divDilCardHtml = `
      <div class="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div class="rounded-2xl border border-slate-200/80 dark:border-slate-800 p-4 space-y-2">
          <div class="flex items-center justify-between gap-2 text-xs">
            <h3 class="font-bold">💰 5 年股利配息穩定度</h3>
            <span class="font-mono text-[11px] px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-700 dark:text-emerald-300">${d.div?.st ? `連續配息 ${d.div.st} 年` : "無連續紀錄"}</span>
          </div>
          ${divRowsHtml}
        </div>
        <div class="rounded-2xl border border-slate-200/80 dark:border-slate-800 p-4 space-y-2">
          <h3 class="text-xs font-bold">💣 可轉債（CB）三重雷達 ＆ 現金增資排雷</h3>
          ${dilParts.length ? dilParts.join("") : `<p class="text-xs text-emerald-600 dark:text-emerald-400">✅ 目前無流通可轉債（CB），近期亦無公開申購／原股東現金增資紀錄。</p>`}
        </div>
      </div>`;

    const seiTagHtml = seiBadgeHtml(d.sei);
    const selfEpsHtml = ((d.se || []).length || seiTagHtml)
      ? `<div class="rounded-xl border border-sky-500/35 bg-sky-500/10 p-3.5 space-y-2">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="text-xs font-bold text-sky-700 dark:text-sky-300">⚡ 最新注意股自結 EPS 速報（比季報快 1–2 個月！）</div>
            ${seiTagHtml}
          </div>
          ${d.sei?.qk ? `<div class="text-[11px] font-mono text-slate-600 dark:text-slate-300">歷史兌現紀錄（${escHtml(d.sei.qk)}）：自結折季 ${formatNum(d.sei.est, 2)} 元 vs 正式季報 ${formatNum(d.sei.act, 2)} 元</div>` : ""}
          ${(d.se || []).map((s) => `<div class="text-xs flex flex-wrap items-center gap-x-2 gap-y-1">
            <span class="font-mono text-slate-500">${escHtml(s.date)}</span>
            <strong>${escHtml(s.period)}</strong>
            <span class="px-1 rounded bg-white/70 dark:bg-slate-900 text-[10px] font-semibold">${escHtml(s.span_label || "單月")}</span>
            <span class="font-mono font-bold ${twSignClass(s.eps)}">EPS ${formatNum(s.eps, 2)} 元</span>
            ${s.est_q_eps !== null && s.est_q_eps !== undefined ? `<span class="text-[11px] font-mono text-slate-500">(折單季 ${formatNum(s.est_q_eps, 2)})</span>` : ""}
            <span class="font-mono ${twSignClass(s.eps_yoy)}">YoY ${formatPctSigned(s.eps_yoy, 0)}</span>
            ${surpriseBadgeHtml(s.surprise_tag)}
            ${s.last_q_eps !== null && s.last_q_eps !== undefined ? `<span class="text-[11px] font-mono text-slate-600 dark:text-slate-300">vs 上季(${escHtml(s.last_q_key || "")}) ${formatNum(s.last_q_eps, 2)}</span>` : ""}
          </div>`).join("")}
        </div>`
      : "";

    const notesHtml = (d.rn || []).length
      ? `<ul class="space-y-1.5 text-xs">${d.rn.slice(0, 6).map(([ym, txt]) => `
          <li class="flex gap-2 items-start"><span class="font-mono px-1.5 py-0.5 rounded bg-slate-200/80 dark:bg-slate-800 text-[10px] shrink-0">${escHtml(ym)}</span><span class="text-slate-700 dark:text-slate-200 leading-relaxed">${escHtml(txt)}</span></li>
        `).join("")}</ul>`
      : `<p class="text-xs text-slate-400">近 12 個月官方月營收未填寫額外變動備註。</p>`;

    const confsHtml = (d.cf || []).length
      ? `<ul class="space-y-2 text-xs">${d.cf.slice(0, 3).map((c) => {
          const pdf = safeHttpUrl(c.pdf_url);
          const vid = safeHttpUrl(c.video_url);
          const ir = safeHttpUrl(c.ir_url);
          return `<li class="rounded-lg bg-slate-50 dark:bg-slate-900/70 border border-slate-200/70 dark:border-slate-800 p-2.5 space-y-1">
            <div class="flex items-center justify-between gap-2">
              <span class="font-mono font-semibold">${escHtml(c.date)} ${escHtml(c.time || "")}</span>
              <div class="flex gap-1">
                ${pdf ? `<a href="${escHtml(pdf)}" target="_blank" rel="noopener noreferrer" class="px-1.5 py-0.5 rounded bg-rose-500/15 text-rose-600 dark:text-rose-300 font-semibold">📄 簡報PDF</a>` : ""}
                ${vid ? `<a href="${escHtml(vid)}" target="_blank" rel="noopener noreferrer" class="px-1.5 py-0.5 rounded bg-sky-500/15 text-sky-600 dark:text-sky-300">影音</a>` : ""}
                ${ir ? `<a href="${escHtml(ir)}" target="_blank" rel="noopener noreferrer" class="px-1.5 py-0.5 rounded bg-slate-500/15 text-slate-600 dark:text-slate-300">IR</a>` : ""}
              </div>
            </div>
            <div class="text-slate-600 dark:text-slate-300">${escHtml(c.topic || "")}</div>
          </li>`;
        }).join("")}</ul>`
      : `<p class="text-xs text-slate-400">近 6 個月無召開法說會紀錄。</p>`;

    const icUrl = safeHttpUrl(`${IC_TPEX_BASE}${encodeURIComponent(d.c)}`);
    const compWeb = safeHttpUrl(d.web);

    body.innerHTML = `
      ${verdictStripHtml}
      ${metaPillsHtml}
      <!-- 第一屏：5 秒看懂定性 ＋ 估值溫度計/白話參考價 ＋ 4 盞排雷燈 -->
      <div class="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <div class="lg:col-span-6 rounded-2xl border p-4 ${vdMeta.cls} space-y-2.5">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <span class="text-lg font-extrabold">${escHtml(d.vd_l || vdMeta.label)}</span>
            <div class="text-right font-mono tabular-nums">
              <span class="text-lg font-bold">${d.px ?? "—"} 元</span>
              <span class="ml-1 text-xs ${twSignClass(d.chg)}">${formatPctSigned(d.chg, 2)}</span>
              <div class="text-[10px] opacity-80">市值 ${d.mc ?? "—"} 億 · RS ${d.rs ?? "—"}</div>
            </div>
          </div>
          <ul class="space-y-1 text-xs sm:text-sm leading-relaxed">
            ${(d.rsn || []).map((line) => `<li>• ${escHtml(line)}</li>`).join("")}
          </ul>
          <div class="pt-2 border-t border-current/15 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] font-mono opacity-95">
            <span>月營收 YoY：<strong>${formatPctSigned(d.rm?.yoy)}</strong></span>
            <span>3月均 YoY：<strong>${formatPctSigned(d.rm?.y3)}</strong></span>
            <span>創高：<strong>${d.rm?.hi ? d.rm.hi + "個月" : "無"}</strong></span>
            <span>TTM EPS：<strong>${formatNum(d.q_ttm?.eps, 2)} 元</strong></span>
          </div>
          ${seasInfo.text ? `<div class="flex flex-wrap items-center gap-1.5 text-[11px]"><span class="px-2 py-0.5 rounded-full border font-semibold ${seasInfo.cls}">${escHtml(seasInfo.text)}</span>${d.seas?.med !== null && d.seas?.med !== undefined ? `<span class="opacity-80 font-mono">4年同月中位 ${formatPctSigned(d.seas.med)}</span>` : ""}${d.seas?.cny ? `<span class="text-[10px] text-amber-700 dark:text-amber-300">（1-2月須留意春節工作天移位）</span>` : ""}</div>` : ""}
        </div>

        <div class="lg:col-span-6 rounded-2xl border border-slate-200/80 dark:border-slate-800 bg-slate-50 dark:bg-slate-900/70 p-4 flex flex-col justify-between gap-2.5">
          <div>
            <div class="flex items-center justify-between gap-2">
              <span class="text-xs font-bold text-slate-600 dark:text-slate-300">🌡️ 免算 PE 估值溫度計</span>
              <span class="text-[11px] font-semibold px-2 py-0.5 rounded-full ${zInfo.badge}">${escHtml(d.val?.zone || zInfo.label)}</span>
            </div>
            <div class="flex items-baseline gap-2 mt-1.5 font-mono tabular-nums">
              <span class="text-2xl font-extrabold">${escHtml(d.val?.mode || "PE")} ${d.val?.cur !== null && d.val?.cur !== undefined ? Number(d.val.cur).toFixed(2) + "x" : "—"}</span>
              <span class="text-xs text-slate-500">4年位階 ${d.val?.pct !== null && d.val?.pct !== undefined ? d.val.pct + "%" : "資料尚短"}</span>
            </div>
            <div class="relative mt-2.5 h-3 rounded-full val-track">
              ${pctPos !== null ? `<div style="left:${pctPos}%" class="absolute top-1/2 -translate-x-1/2 -translate-y-1/2 w-4 h-4 rounded-full bg-white border-2 border-slate-900 shadow"></div>` : ""}
            </div>
            <div class="flex justify-between text-[10px] font-mono text-slate-400 mt-1">
              <span>0% 便宜</span><span>25%</span><span>50%</span><span>75%</span><span>90%+ 警戒</span>
            </div>
          </div>
          ${refBandHtml}
          <p class="text-[11px] text-slate-500 dark:text-slate-400 leading-relaxed">${escHtml(d.val?.why || "")}</p>
        </div>
      </div>

      <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">${riskCards}</div>
      ${deepBsHtml}
      ${selfEpsHtml}
      ${divDilCardHtml}

      <!-- 第二屏：業務 & 官方備註/法說 -->
      <div class="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div class="rounded-2xl border border-slate-200/80 dark:border-slate-800 p-4 space-y-3">
          <div class="flex items-center justify-between gap-2">
            <h3 class="text-xs font-bold">🏢 一句話主營業務 &amp; 產業鏈</h3>
            <div class="flex gap-1.5 text-[11px]">
              ${icUrl ? `<a href="${escHtml(icUrl)}" target="_blank" rel="noopener noreferrer" class="px-2 py-0.5 rounded bg-sky-500/15 text-sky-600 dark:text-sky-300 font-medium">產業鏈直達 ↗</a>` : ""}
              ${compWeb ? `<a href="${escHtml(compWeb)}" target="_blank" rel="noopener noreferrer" class="px-2 py-0.5 rounded bg-slate-500/15 text-slate-600 dark:text-slate-300 font-medium">官網 ↗</a>` : ""}
            </div>
          </div>
          <p class="text-xs leading-relaxed text-slate-700 dark:text-slate-200">${d.biz ? escHtml(d.biz) : `所屬官方產業「${escHtml(d.in)}」（詳細主營業務簡介正由排程自動分批補齊中，可先點上方產業鏈直達或看下方官方營收備註）。`}</p>
          <div class="pt-2 border-t border-slate-200/70 dark:border-slate-800">
            <h4 class="text-xs font-bold mb-2">📝 官方月營收「備註自白書」（近 6 則非空白）</h4>
            ${notesHtml}
          </div>
        </div>
        <div class="rounded-2xl border border-slate-200/80 dark:border-slate-800 p-4 space-y-2.5">
          <h3 class="text-xs font-bold">🎤 近期法說會 &amp; 簡報 PDF 直達</h3>
          ${confsHtml}
        </div>
      </div>

      <!-- 第三屏：三大互動圖表 & 同業/25次題材 PK -->
      <div class="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div class="rounded-2xl border border-slate-200/80 dark:border-slate-800 p-3.5">
          <div class="flex flex-wrap items-center justify-between gap-1 mb-2">
            <span class="text-xs font-bold">📊 48 個月營收（億）與 YoY% 成長折線</span>
            <span id="revClampNote" class="hidden text-[10px] px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-700 dark:text-amber-300"></span>
          </div>
          <div class="relative h-64 w-full"><canvas id="revChart"></canvas><div id="revEmptyState" class="hidden absolute inset-0 flex items-center justify-center rounded-xl bg-slate-50/95 dark:bg-slate-900/90 border border-dashed border-slate-300 dark:border-slate-700 p-4 text-xs text-slate-500">暫無月營收歷史資料</div></div>
        </div>
        <div class="rounded-2xl border border-slate-200/80 dark:border-slate-800 p-3.5">
          <div class="flex flex-wrap items-center justify-between gap-1 mb-2">
            <div class="flex items-center gap-1.5">
              <span class="text-xs font-bold">📈 16 季單季還原三率與獲利現金流</span>
              <span id="finClampNote" class="hidden text-[10px] px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-700 dark:text-amber-300"></span>
            </div>
            <div class="flex gap-1 text-[10px]">
              <button type="button" data-fin-mode="eps" class="fin-mode-btn px-2 py-0.5 rounded ${state.finChartMode === "eps" ? "bg-sky-600 text-white" : "bg-slate-200 dark:bg-slate-800"}">EPS</button>
              <button type="button" data-fin-mode="ocf" class="fin-mode-btn px-2 py-0.5 rounded ${state.finChartMode === "ocf" ? "bg-sky-600 text-white" : "bg-slate-200 dark:bg-slate-800"}">OCF(億)</button>
            </div>
          </div>
          <div class="relative h-64 w-full"><canvas id="finChart"></canvas><div id="finEmptyState" class="hidden absolute inset-0 flex items-center justify-center rounded-xl bg-slate-50/95 dark:bg-slate-900/90 border border-dashed border-slate-300 dark:border-slate-700 p-4 text-xs text-slate-500">暫無季財報歷史資料（新上市/剛補資料）</div></div>
        </div>
      </div>

      <div class="rounded-2xl border border-slate-200/80 dark:border-slate-800 p-3.5">
        <div class="flex flex-wrap items-center justify-between gap-2 mb-2">
          <span class="text-xs font-bold">🌊 4 年每週估值河流圖（點時市值法 · 零前視偏差）</span>
          <div class="flex gap-1 text-[11px] font-mono">
            ${["PE", "PB", "PSR"].map((m) => `<button type="button" data-river-mode="${m}" class="river-mode-btn px-2.5 py-0.5 rounded-lg font-semibold ${state.currentRiverMode === m ? "bg-sky-600 text-white" : "bg-slate-200 dark:bg-slate-800 text-slate-600 dark:text-slate-300"}">${m}</button>`).join("")}
          </div>
        </div>
        <div class="relative h-64 w-full"><canvas id="riverChart"></canvas><div id="riverEmptyState" class="hidden absolute inset-0 flex flex-col items-center justify-center rounded-xl bg-slate-50/95 dark:bg-slate-900/90 border border-dashed border-slate-300 dark:border-slate-700 p-4 text-center text-xs text-slate-600 dark:text-slate-300"></div></div>
      </div>

      <div id="peerPkBox" class="rounded-2xl border border-slate-200/80 dark:border-slate-800 p-4 space-y-3">
        ${renderPeerCardHtml(d)}
      </div>
    `;

    bindPeerBoxEvents(body, d);
    body.querySelectorAll(".river-mode-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.currentRiverMode = btn.getAttribute("data-river-mode");
        body.querySelectorAll(".river-mode-btn").forEach((b) => {
          const act = b.getAttribute("data-river-mode") === state.currentRiverMode;
          b.className = act ? "river-mode-btn px-2.5 py-0.5 rounded-lg font-semibold bg-sky-600 text-white" : "river-mode-btn px-2.5 py-0.5 rounded-lg font-semibold bg-slate-200 dark:bg-slate-800 text-slate-600 dark:text-slate-300";
        });
        renderRiverChart(d, rd);
      });
    });
    body.querySelectorAll(".fin-mode-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.finChartMode = btn.getAttribute("data-fin-mode");
        body.querySelectorAll(".fin-mode-btn").forEach((b) => {
          const act = b.getAttribute("data-fin-mode") === state.finChartMode;
          b.className = act ? "fin-mode-btn px-2 py-0.5 rounded bg-sky-600 text-white" : "fin-mode-btn px-2 py-0.5 rounded bg-slate-200 dark:bg-slate-800";
        });
        renderFinChart(d);
      });
    });

    renderDetailCharts(d, rd);
  }

  function bindPeerBoxEvents(rootEl, d) {
    const box = rootEl.querySelector("#peerPkBox");
    if (!box) return;
    box.querySelectorAll("[data-jump-code]").forEach((btn) => {
      btn.addEventListener("click", () => openStockModal(btn.getAttribute("data-jump-code"), btn));
    });
    box.querySelectorAll("[data-peer-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.peerMode = btn.getAttribute("data-peer-mode") || "official";
        box.innerHTML = renderPeerCardHtml(d);
        bindPeerBoxEvents(rootEl, d);
      });
    });
    box.querySelectorAll("[data-compare-group]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const codes = (btn.getAttribute("data-compare-group") || "").split(",").filter(isCommonCode).slice(0, 4);
        if (codes.length >= 2) {
          state.compareCodes = codes;
          syncCompareUI();
          document.getElementById("stockModal")?.close();
          openCompareModal(codes);
        }
      });
    });
  }

  // ---------------------------------------------------------------------------
  // 2–4 檔並排基本面 PK 比較器
  // ---------------------------------------------------------------------------

  async function openCompareModal(codesOverride = null, fromPopstate = false) {
    const codes = (Array.isArray(codesOverride) ? codesOverride : state.compareCodes).filter(isCommonCode).slice(0, 4);
    if (codes.length < 2) {
      showToast("請至少勾選 2 檔個股再開啟並排 PK");
      return;
    }
    state.compareCodes = codes;
    state.currentCompareDetails = [];
    syncCompareUI();

    const modal = document.getElementById("compareModal");
    const body = document.getElementById("compareModalBody");
    const cntEl = document.getElementById("compareHeaderCount");
    const pkPromptBtn = document.getElementById("copyComparePkPromptBtn");
    if (!modal || !body) return;
    if (pkPromptBtn) pkPromptBtn.disabled = true;
    if (cntEl) cntEl.textContent = `${codes.length} 檔`;
    body.innerHTML = `<div class="py-12 text-center text-sm text-[#575B66] dark:text-[#949BA8]">並行載入 ${escHtml(codes.join("、"))} 基本面資料中…</div>`;
    if (!modal.open) modal.showModal();
    if (!fromPopstate) {
      pushModalHistory((url) => {
        url.searchParams.set("compare", codes.join(","));
        url.searchParams.delete("code");
      });
    }

    try {
      const results = await Promise.all(codes.map((c) => fetchStockDetail(c).then((r) => r.detail)));
      const details = results.filter(Boolean);
      if (!details.length) {
        body.innerHTML = `<div class="py-12 text-center text-sm text-rose-500">無法取得所選個股之比較資料。</div>`;
        return;
      }
      state.currentCompareDetails = details;
      if (pkPromptBtn) pkPromptBtn.disabled = false;

      const pk = computeComparePkHighlights(details);
      const winBadge = `<span class="ml-1 inline-flex items-center px-1 py-0.5 rounded text-[9px] font-bold leading-none bg-amber-500/20 text-amber-800 dark:text-amber-200 border border-amber-500/40 align-middle">勝</span>`;
      const stripItem = (icon, title, main, sub) => `
        <div class="rounded-xl px-3 py-2 bg-[#EFECE4]/70 dark:bg-[#171A21] border border-[#E6E4DD] dark:border-[#23262F] min-w-0">
          <div class="text-[10px] font-semibold text-[#575B66] dark:text-[#949BA8] flex items-center gap-1">${icon}<span>${title}</span></div>
          <div class="text-xs font-bold mt-0.5 truncate">${main}</div>
          <div class="text-[10px] font-mono text-[#575B66] dark:text-[#949BA8] truncate">${sub}</div>
        </div>`;

      const summaryStripHtml = `
        <div id="comparePkSummaryStrip" class="mb-3.5 rounded-2xl p-2.5 sm:p-3 bg-[#F6F5F1] dark:bg-[#090A0D] border border-[#E6E4DD] dark:border-[#23262F] space-y-2">
          <div class="flex items-center justify-between gap-2 text-[11px] font-semibold">
            <span class="flex items-center gap-1">⚡ PK 速覽結論條</span>
            <span class="text-[10px] font-normal text-[#575B66] dark:text-[#949BA8]">琥珀細框「勝」＝ 該列最優</span>
          </div>
          <div class="grid grid-cols-1 sm:grid-cols-3 gap-2">
            ${stripItem(
              "🚀",
              "成長最強",
              pk.bestGrowth ? `${escHtml(pk.bestGrowth.c)} ${escHtml(pk.bestGrowth.n)}` : "—",
              pk.bestGrowth ? `3月均 YoY ${formatPctSigned(pk.bestGrowth.val)}` : "暫無可比資料"
            )}
            ${stripItem(
              "🛡️",
              "安全邊際最優",
              pk.bestMargin ? `${escHtml(pk.bestMargin.c)} ${escHtml(pk.bestMargin.n)}` : "暫無合格獲利股",
              pk.bestMargin ? `${escHtml(pk.bestMargin.mode)} 4年位階 ${pk.bestMargin.val}%` : "已排除空氣局與虧損股"
            )}
            ${stripItem(
              "✨",
              "排雷最乾淨",
              pk.cleanest ? `${escHtml(pk.cleanest.c)} ${escHtml(pk.cleanest.n)}` : "—",
              pk.cleanest ? `${pk.cleanest.reds} 紅燈${pk.cleanest.cbRisk ? " · 含CB警戒" : " · 無CB重壓"}` : "暫無可比資料"
            )}
          </div>
        </div>`;

      const row = (label, fn, winKey = null) => `
        <tr class="border-b border-[#E6E4DD]/80 dark:border-[#23262F]/80">
          <th class="col-sticky-first border-r border-[#E6E4DD] dark:border-[#23262F] px-2.5 py-2 text-[11px] font-semibold text-[#575B66] dark:text-[#949BA8] whitespace-nowrap bg-[#F6F5F1] dark:bg-[#171A21]">${escHtml(label)}</th>
          ${details.map((d) => {
            const isWin = winKey && pk.winners[winKey]?.has(d.c);
            return `<td class="px-3 py-2 text-xs align-top min-w-[148px] ${isWin ? "pk-win-cell" : ""}">${fn(d, isWin)}</td>`;
          }).join("")}
        </tr>`;

      body.innerHTML = `
        ${summaryStripHtml}
        <div class="overflow-x-auto scroll-thin rounded-xl border border-[#E6E4DD] dark:border-[#23262F]">
          <table class="w-full text-left table-sticky">
            <thead>
              <tr class="border-b border-[#E6E4DD] dark:border-[#23262F]">
                <th class="col-sticky-first border-r border-[#E6E4DD] dark:border-[#23262F] px-2.5 py-2 text-xs">PK 項目</th>
                ${details.map((d) => `<th class="px-3 py-2 min-w-[148px]"><button type="button" data-cmp-open="${escHtml(d.c)}" class="text-left hover:text-amber-600 dark:hover:text-amber-400 transition"><div class="font-mono font-bold text-sm">${escHtml(d.c)} ${escHtml(d.n)}</div><div class="text-[11px] font-mono text-[#575B66] dark:text-[#949BA8]">${d.px ?? "—"} 元 <span class="${twSignClass(d.chg)}">${formatPctSigned(d.chg, 2)}</span></div></button></th>`).join("")}
              </tr>
            </thead>
            <tbody>
              ${row("白話定性", (d) => { const m = Object.values(VERDICT_META).find((x) => x.key === d.vd) || VERDICT_META[3]; return d.el === 1 ? `<span class="inline-flex px-2 py-0.5 rounded-full text-[11px] font-bold border bg-amber-500/15 text-amber-800 dark:text-amber-200 border-amber-500/40">👑 業績標竿</span>` : `<span class="inline-flex px-2 py-0.5 rounded-full text-[11px] font-semibold border ${m.cls}">${escHtml(d.vd_l || m.label)}</span>`; })}
              ${row("RS / 市值", (d, w) => `<span class="font-mono font-bold">${d.rs ?? "—"}</span>${w ? winBadge : ""} <span class="text-[#575B66] dark:text-[#949BA8]">/</span> <span class="font-mono">${d.mc ?? "—"} 億</span>`, "rs")}
              ${row("月營收 YoY / 3月均", (d, w) => `<div class="font-mono font-bold ${twSignClass(d.rm?.yoy)}">${formatPctSigned(d.rm?.yoy)}${w ? winBadge : ""}</div><div class="text-[10px] text-[#575B66] dark:text-[#949BA8]">3月均 ${formatPctSigned(d.rm?.y3)} · 創 ${d.rm?.hi || 0} 月高</div>`, "rev")}
              ${row("4年淡旺季", (d) => { const s = formatSeasonalityBadge(d.seas); return s.text ? `<span class="px-1.5 py-0.5 rounded border text-[10px] font-semibold ${s.cls}">${escHtml(s.text)}</span>` : "—"; })}
              ${row("最新季三率", (d, w) => `<div class="font-mono">毛利 ${formatNum(d.q_ttm?.gm, 1, "%")}${w ? winBadge : ""}</div><div class="font-mono text-[10px] text-[#575B66] dark:text-[#949BA8]">營益 ${formatNum(d.q_ttm?.om, 1, "%")} · 淨利 ${formatNum(d.q_ttm?.nm, 1, "%")}</div>`, "gm")}
              ${row("TTM EPS", (d) => `<span class="font-mono font-bold">${formatNum(d.q_ttm?.eps, 2)} 元</span>`)}
              ${row("估值溫度計", (d, w) => { const z = formatValuationZone(d.val?.pct); return `<div class="font-mono font-bold">${escHtml(d.val?.mode || "PE")} ${d.val?.cur ?? "—"}x${w ? winBadge : ""}</div><span class="px-1.5 py-0.5 rounded text-[10px] font-mono ${z.badge}">${d.val?.pct !== null && d.val?.pct !== undefined ? d.val.pct + "%" : "短"} ${escHtml(d.val?.zone || "")}</span>`; }, "val")}
              ${row("參考價 / 距P90", (d) => d.ref ? `<div class="font-mono">中軸 ${d.ref.p50} 元</div><div class="font-mono text-[10px] ${twSignClass(d.ref.u90)}">P90 ${d.ref.p90} (${formatPctSigned(d.ref.u90)})</div>` : `<span class="text-[#575B66] dark:text-[#949BA8]">防失真略過</span>`)}
              ${row("存貨/合約負債", (d) => d.dbs ? `<div class="font-semibold">${escHtml(d.dbs.l)}</div><div class="text-[10px] font-mono text-[#575B66] dark:text-[#949BA8]">${d.dbs.cls === "C" ? "金融豁免" : `FCF ${formatYiDirect(d.dbs.fcf)}`}</div>` : `<span class="text-[#575B66] dark:text-[#949BA8]">待補齊</span>`)}
              ${row("配息 / CB雷達", (d) => `<div class="font-mono">連配 ${d.div?.st || 0} 年</div><div class="text-[10px]">${d.dil?.r130 === 2 ? `🚨130%贖回(${d.dil.s130}日)` : d.dil?.cb_heavy ? "💣CB倒貨重壓" : d.dil?.r130 === 1 ? `⚡逼近130%(${d.dil.s130}/30日)` : d.dil?.cbh ? "🔴 CB熱" : d.dil?.cby ? `🟡 CB ${d.dil.cby}億` : "✅ 無CB"}${d.dil?.sph ? " · 🔴現增" : ""}</div>`)}
              ${row("4 盞排雷燈", (d, w) => `<div class="inline-flex items-center gap-0.5">${riskDotsHtml(d.rk?.bm || 0)}${w ? winBadge : ""}</div>`, "risk")}
              ${row("自結 EPS", (d) => (d.se || []).length ? `<div class="font-bold">${escHtml(d.se[0].period)}(${escHtml(d.se[0].span_label || "單月")})</div><div class="font-mono">${formatNum(d.se[0].eps, 2)} 元</div><div class="mt-0.5 flex flex-wrap gap-1">${surpriseBadgeHtml(d.se[0].surprise_tag)}${seiBadgeHtml(d.sei)}</div>` : `<span class="text-[#575B66] dark:text-[#949BA8]">近期無</span>`)}
            </tbody>
          </table>
        </div>
        <p class="text-[10px] text-[#575B66] dark:text-[#949BA8] mt-3">註：參考價區間依自身 4 年歷史倍數換算，非目標價亦非買賣建議；點選上方股名可開啟完整 30 秒體檢卡，或點頂列「⚔️ 複製外資級 PK 報告」取得 IC 決策 Prompt。</p>
      `;
      body.querySelectorAll("[data-cmp-open]").forEach((btn) => {
        btn.addEventListener("click", () => {
          modal.close();
          openStockModal(btn.getAttribute("data-cmp-open"));
        });
      });
    } catch (err) {
      if (pkPromptBtn) pkPromptBtn.disabled = true;
      body.innerHTML = `<div class="py-12 text-center text-sm text-rose-500">載入失敗：${escHtml(err?.message || err)}</div>`;
    }
  }

  // ---------------------------------------------------------------------------
  // Chart.js 三大圖表（Quiet Luxury 雙主題＋補齊空資料友善覆蓋層）
  // ---------------------------------------------------------------------------

  function chartColors() {
    const dark = isDark();
    return {
      text: dark ? "#949BA8" : "#575B66",
      grid: dark ? "rgba(148,155,168,0.12)" : "rgba(20,21,24,0.08)",
    };
  }

  function renderDetailCharts(d, rd) {
    if (typeof root.Chart !== "function") return;
    renderRevChart(d);
    renderFinChart(d);
    renderRiverChart(d, rd);
  }

  function renderRevChart(d) {
    const canvas = document.getElementById("revChart");
    const emptyEl = document.getElementById("revEmptyState");
    if (!canvas) return;
    if (state.charts.rev) { state.charts.rev.destroy(); state.charts.rev = null; }
    const pts = d.rev || [];
    if (!pts.length) {
      canvas.classList.add("hidden");
      emptyEl?.classList.remove("hidden");
      return;
    }
    canvas.classList.remove("hidden");
    emptyEl?.classList.add("hidden");
    const cc = chartColors();
    const labels = pts.map((r) => String(r[0]).replace(/^(\d{2})(\d{2})$/, "$1/$2"));
    const revYi = pts.map((r) => r[1] !== null && r[1] !== undefined ? +(r[1] / 100000).toFixed(2) : null);
    const yoyClamp = clampSeriesForPlot(pts.map((r) => r[2]), -100, 300);
    const clampEl = document.getElementById("revClampNote");
    if (clampEl) {
      if (yoyClamp.clampedCount > 0) {
        clampEl.textContent = "YoY 線封頂 -100%～+300%（滑過看原值）";
        clampEl.classList.remove("hidden");
      } else {
        clampEl.classList.add("hidden");
      }
    }
    state.charts.rev = new root.Chart(canvas, {
      type: "bar",
      data: {
        labels,
        datasets: [
          { label: "月營收(億)", data: revYi, backgroundColor: "rgba(14,165,233,0.45)", borderColor: "#0ea5e9", borderWidth: 1, yAxisID: "y" },
          { label: "YoY(%)", type: "line", data: yoyClamp.plotted, borderColor: "#f43f5e", backgroundColor: "#f43f5e", borderWidth: 2, pointRadius: 1.5, tension: 0.25, yAxisID: "y1" },
        ],
      },
      options: {
        responsive: true, maintainAspectRatio: false, interaction: { mode: "index", intersect: false },
        plugins: {
          legend: { labels: { color: cc.text, boxWidth: 12, font: { size: 11 } } },
          tooltip: {
            callbacks: {
              label(ctx) {
                if (ctx.datasetIndex === 1) {
                  const rv = yoyClamp.raw[ctx.dataIndex];
                  return `YoY(%): ${rv !== null && rv !== undefined ? `${rv > 0 ? "+" : ""}${rv.toFixed(1)}%` : "—"}`;
                }
                const v = ctx.parsed.y;
                return `月營收(億): ${v !== null && v !== undefined ? `${v} 億` : "—"}`;
              },
            },
          },
        },
        scales: {
          x: { ticks: { color: cc.text, maxTicksLimit: 10, font: { size: 10 } }, grid: { display: false } },
          y: { ticks: { color: cc.text, font: { size: 10 } }, grid: { color: cc.grid } },
          y1: { position: "right", ticks: { color: "#f43f5e", font: { size: 10 }, callback: (v) => `${v}%` }, grid: { display: false } },
        },
      },
    });
  }

  function renderFinChart(d) {
    const canvas = document.getElementById("finChart");
    const emptyEl = document.getElementById("finEmptyState");
    if (!canvas) return;
    if (state.charts.fin) { state.charts.fin.destroy(); state.charts.fin = null; }
    const qs = d.q || [];
    if (!qs.length) {
      canvas.classList.add("hidden");
      emptyEl?.classList.remove("hidden");
      return;
    }
    canvas.classList.remove("hidden");
    emptyEl?.classList.add("hidden");
    const cc = chartColors();
    const labels = qs.map((x) => x[0]);
    const isOcf = state.finChartMode === "ocf";
    const barData = qs.map((x) => isOcf ? (x[6] !== null && x[6] !== undefined ? +(x[6] / 100000).toFixed(2) : null) : x[5]);
    const gmClamp = clampSeriesForPlot(qs.map((x) => x[2]), -100, 100);
    const omClamp = clampSeriesForPlot(qs.map((x) => x[3]), -100, 100);
    const nmClamp = clampSeriesForPlot(qs.map((x) => x[4]), -100, 100);
    const rawMaps = [null, gmClamp.raw, omClamp.raw, nmClamp.raw];
    const anyClamped = (gmClamp.clampedCount + omClamp.clampedCount + nmClamp.clampedCount) > 0;
    const clampEl = document.getElementById("finClampNote");
    if (clampEl) {
      if (anyClamped) {
        clampEl.textContent = "三率封頂 ±100%（滑過看原值）";
        clampEl.classList.remove("hidden");
      } else {
        clampEl.classList.add("hidden");
      }
    }
    state.charts.fin = new root.Chart(canvas, {
      type: "bar",
      data: {
        labels,
        datasets: [
          { label: isOcf ? "單季OCF(億)" : "單季EPS(元)", data: barData, backgroundColor: barData.map((v) => (v ?? 0) >= 0 ? "rgba(244,63,94,0.45)" : "rgba(16,185,129,0.45)"), yAxisID: "y" },
          { label: "毛利率%", type: "line", data: gmClamp.plotted, borderColor: "#f59e0b", borderWidth: 2, pointRadius: 2, tension: 0.2, yAxisID: "y1" },
          { label: "營益率%", type: "line", data: omClamp.plotted, borderColor: "#0ea5e9", borderWidth: 2, pointRadius: 2, tension: 0.2, yAxisID: "y1" },
          { label: "淨利率%", type: "line", data: nmClamp.plotted, borderColor: "#a855f7", borderWidth: 1.5, pointRadius: 1.5, tension: 0.2, yAxisID: "y1" },
        ],
      },
      options: {
        responsive: true, maintainAspectRatio: false, interaction: { mode: "index", intersect: false },
        plugins: {
          legend: { labels: { color: cc.text, boxWidth: 10, font: { size: 10 } } },
          tooltip: {
            callbacks: {
              label(ctx) {
                const rawArr = rawMaps[ctx.datasetIndex];
                if (rawArr) {
                  const rv = rawArr[ctx.dataIndex];
                  return `${ctx.dataset.label}: ${rv !== null && rv !== undefined ? `${rv.toFixed(1)}%` : "—"}`;
                }
                const v = ctx.parsed.y;
                return `${ctx.dataset.label}: ${v !== null && v !== undefined ? v : "—"}`;
              },
            },
          },
        },
        scales: {
          x: { ticks: { color: cc.text, font: { size: 10 } }, grid: { display: false } },
          y: { ticks: { color: cc.text, font: { size: 10 } }, grid: { color: cc.grid } },
          y1: { position: "right", ticks: { color: cc.text, font: { size: 10 }, callback: (v) => `${v}%` }, grid: { display: false } },
        },
      },
    });
  }

  function renderRiverChart(d, rd) {
    const canvas = document.getElementById("riverChart");
    const emptyEl = document.getElementById("riverEmptyState");
    if (!canvas) return;
    if (state.charts.river) { state.charts.river.destroy(); state.charts.river = null; }
    const cc = chartColors();
    const mode = state.currentRiverMode || d.val?.mode || "PE";
    const modeIdx = mode === "PE" ? 1 : mode === "PB" ? 2 : 3;
    const fmtRd = (i) => {
      const raw = rd && rd[i] ? String(rd[i]) : String(i);
      if (/^\d{6}$/.test(raw)) return `${raw.slice(0, 2)}/${raw.slice(2, 4)}/${raw.slice(4, 6)}`;
      return raw.slice(2, 10);
    };
    const labels = [];
    const vals = [];
    if (Array.isArray(d.val?.ptsc) && d.val.ptsc.length === 4) {
      const [idxArr, peArr, pbArr, psrArr] = d.val.ptsc;
      const srcArr = modeIdx === 1 ? peArr : modeIdx === 2 ? pbArr : psrArr;
      for (let k = 0; k < idxArr.length; k++) {
        if (srcArr[k] !== null && srcArr[k] !== undefined) {
          labels.push(fmtRd(idxArr[k]));
          vals.push(srcArr[k]);
        }
      }
    } else {
      const colIdx = mode === "PE" ? 2 : mode === "PB" ? 3 : 4;
      for (const p of (d.val?.pts || [])) {
        if (p[colIdx] !== null && p[colIdx] !== undefined) {
          labels.push(fmtRd(p[0]));
          vals.push(p[colIdx]);
        }
      }
    }
    if (!vals.length) {
      canvas.classList.add("hidden");
      if (emptyEl) {
        const msg = mode === "PE"
          ? "本股近 4 季虧損或無有效本益比資料，建議切換 PB 或 PSR 檢視。"
          : `本股目前無有效歷史 ${mode} 資料，建議切換其他估值尺規檢視。`;
        emptyEl.innerHTML = `<div class="text-base mb-1">ℹ️</div><div class="font-semibold">${escHtml(msg)}</div>`;
        emptyEl.classList.remove("hidden");
      }
      return;
    }
    canvas.classList.remove("hidden");
    emptyEl?.classList.add("hidden");

    const lastIdx = vals.length - 1;
    const band = d.val?.b?.[mode];
    const datasets = [
      {
        label: `${mode} 倍數（最新亮點）`,
        data: vals,
        borderColor: "#0ea5e9",
        backgroundColor: "rgba(14,165,233,0.12)",
        fill: true,
        borderWidth: 2,
        pointRadius: vals.map((_, i) => (i === lastIdx ? 5 : 0)),
        pointHoverRadius: 5,
        pointBackgroundColor: vals.map((_, i) => (i === lastIdx ? "#f43f5e" : "#0ea5e9")),
        pointBorderColor: vals.map((_, i) => (i === lastIdx ? "#ffffff" : "#0ea5e9")),
        pointBorderWidth: vals.map((_, i) => (i === lastIdx ? 2 : 0)),
        tension: 0.15,
      },
    ];
    if (band && labels.length) {
      datasets.push(
        { label: `便宜線 P25 (${band.p25}x)`, data: labels.map(() => band.p25), borderColor: "#10b981", borderDash: [5, 4], borderWidth: 1.3, pointRadius: 0 },
        { label: `中位線 P50 (${band.p50}x)`, data: labels.map(() => band.p50), borderColor: "#94a3b8", borderDash: [3, 4], borderWidth: 1.2, pointRadius: 0 },
        { label: `偏熱線 P75 (${band.p75}x)`, data: labels.map(() => band.p75), borderColor: "#f59e0b", borderDash: [5, 4], borderWidth: 1.3, pointRadius: 0 },
        { label: `警戒線 P90 (${band.p90}x)`, data: labels.map(() => band.p90), borderColor: "#f43f5e", borderDash: [5, 4], borderWidth: 1.3, pointRadius: 0 }
      );
    }
    state.charts.river = new root.Chart(canvas, {
      type: "line",
      data: { labels, datasets },
      options: {
        responsive: true, maintainAspectRatio: false, interaction: { mode: "index", intersect: false },
        plugins: { legend: { labels: { color: cc.text, boxWidth: 12, font: { size: 10 } } } },
        scales: {
          x: { ticks: { color: cc.text, maxTicksLimit: 10, font: { size: 10 } }, grid: { display: false } },
          y: { ticks: { color: cc.text, font: { size: 10 }, callback: (v) => `${v}x` }, grid: { color: cc.grid } },
        },
      },
    });
  }

  function restoreTriggerFocus() {
    if (state.lastTriggerEl && typeof state.lastTriggerEl.focus === "function") {
      try { state.lastTriggerEl.focus(); } catch (_e) {}
    }
    state.lastTriggerEl = null;
  }

  function initEvents() {
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.currentTab = btn.getAttribute("data-tab") || "strong";
        try {
          const url = new URL(location.href);
          url.searchParams.set("tab", state.currentTab);
          history.replaceState(null, "", url.toString());
        } catch (_e) {}
        renderActiveTab();
      });
    });

    document.getElementById("filterEliteBtn")?.addEventListener("click", () => {
      state.eliteOnly = !state.eliteOnly;
      if (state.eliteOnly && state.currentTab === "risks") {
        state.currentTab = "strong";
      }
      renderActiveTab();
    });

    const mFilterBtn = document.getElementById("mobileFilterToggleBtn");
    const mFilterWrap = document.getElementById("advancedFiltersWrap");
    mFilterBtn?.addEventListener("click", () => {
      const hidden = mFilterWrap?.classList.toggle("hidden");
      mFilterBtn.setAttribute("aria-expanded", hidden ? "false" : "true");
    });

    ["filterIndustry", "filterMarket", "sortSelect", "filterExcludeConstruction", "filterStrongRs", "filterExcludeRed"].forEach((id) => {
      document.getElementById(id)?.addEventListener("change", renderActiveTab);
    });
    document.getElementById("tableFilterInput")?.addEventListener("input", renderActiveTab);

    document.getElementById("openCompareBtn")?.addEventListener("click", () => openCompareModal());
    document.getElementById("clearCompareBtn")?.addEventListener("click", () => {
      state.compareCodes = [];
      syncCompareUI();
    });
    document.getElementById("toggleCompareFromModalBtn")?.addEventListener("click", () => {
      if (state.currentDetail) toggleCompareCode(state.currentDetail.c);
    });

    const modal = document.getElementById("stockModal");
    document.getElementById("closeModalBtn")?.addEventListener("click", () => { destroyCharts(); modal?.close(); });
    modal?.addEventListener("click", (ev) => { if (ev.target === modal) { destroyCharts(); modal.close(); } });
    modal?.addEventListener("close", () => {
      destroyCharts();
      try {
        const url = new URL(location.href);
        url.searchParams.delete("code");
        history.replaceState(null, "", url.toString());
      } catch (_e) {}
      restoreTriggerFocus();
    });

    const cmpModal = document.getElementById("compareModal");
    document.getElementById("closeCompareModalBtn")?.addEventListener("click", () => cmpModal?.close());
    cmpModal?.addEventListener("click", (ev) => { if (ev.target === cmpModal) cmpModal.close(); });
    cmpModal?.addEventListener("close", () => {
      try {
        const url = new URL(location.href);
        url.searchParams.delete("compare");
        history.replaceState(null, "", url.toString());
      } catch (_e) {}
      restoreTriggerFocus();
    });
    document.getElementById("copyComparePkPromptBtn")?.addEventListener("click", async () => {
      const list = Array.isArray(state.currentCompareDetails) ? state.currentCompareDetails : [];
      if (!list.length) {
        showToast("尚未載入比較個股資料");
        return;
      }
      const prompt = buildComparePkPrompt(list);
      const ok = await copyText(prompt);
      showToast(ok ? `✅ 已複製 ${list.length} 檔外資級同業 PK 報告 Prompt，直接貼進 Gemini / Claude / ChatGPT 即可產出決策報告` : "複製失敗，請手動選取內容");
    });

    document.getElementById("copyCompareLinkBtn")?.addEventListener("click", async () => {
      try {
        const url = new URL(location.href);
        url.searchParams.set("compare", state.compareCodes.join(","));
        url.searchParams.delete("code");
        const ok = await copyText(url.toString());
        showToast(ok ? "已複製並排 PK 分享連結！" : "複製失敗");
      } catch (_e) {
        showToast("複製失敗");
      }
    });

    document.getElementById("copyAiPromptBtn")?.addEventListener("click", async () => {
      if (!state.currentDetail) return;
      const prompt = buildAiReportPrompt(state.currentDetail);
      const ok = await copyText(prompt);
      showToast(ok ? "✅ 已複製 30 秒快篩 Prompt（400 字雙核簡報），貼至 AI 即可解讀！" : "複製失敗，請手動選取內容");
    });

    document.getElementById("copyDeepResearchBtn")?.addEventListener("click", async () => {
      if (!state.currentDetail) return;
      const prompt = buildDeepResearchPrompt(state.currentDetail);
      const ok = await copyText(prompt);
      showToast(ok ? "✅ 已複製外資深研報告 Prompt（可貼至 Gemini Canvas / Claude / ChatGPT 產出含圖表報告檔）" : "複製失敗，請手動選取內容");
    });

    // 支援手機實體返回鍵直接關閉 Modal / 比較器
    window.addEventListener("popstate", () => {
      const p = parseUrlParams(location.search);
      const sModal = document.getElementById("stockModal");
      const cModal = document.getElementById("compareModal");
      if (p.compare.length >= 2) {
        if (sModal?.open) sModal.close();
        openCompareModal(p.compare, true);
      } else if (p.code) {
        if (cModal?.open) cModal.close();
        openStockModal(p.code, null, true);
      } else {
        if (sModal?.open) { destroyCharts(); sModal.close(); }
        if (cModal?.open) cModal.close();
      }
    });
  }

  async function boot() {
    initTheme();
    initSearch();
    initEvents();
    if (root.lucide?.createIcons) {
      try { root.lucide.createIcons(); } catch (_e) {}
    }
    const params = parseUrlParams(location.search);
    state.currentTab = params.tab;
    if (params.compare.length) state.compareCodes = params.compare.slice();
    await loadInitialData();
    syncCompareUI();
    if (params.compare.length >= 2) {
      openCompareModal(params.compare, true);
    } else if (params.code) {
      openStockModal(params.code, null, true);
    }
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})(typeof globalThis !== "undefined" ? globalThis : window);
