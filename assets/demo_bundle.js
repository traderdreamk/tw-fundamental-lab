/* tw-fundamental-lab v2.1 離線降級示範快照（僅當無法 fetch ./data/fundamental_index.json 時啟用）。 */
(function (root) {
  "use strict";
  const rd = ["251226", "260327", "260626", "260925", "261224"];
  const cols = [
    "c", "n", "m", "i", "fx", "px", "chg", "mc", "rs",
    "vd", "ry", "rm", "y3", "acc", "hi", "nt",
    "gm", "om", "nm", "rd", "eps",
    "vm", "vn", "vp", "bm", "pl", "se", "cf",
    "ss", "db", "dl", "el",
  ];
  const rows = [
    ["2330", "台積電", "L", "24", 0, 2120, 2.66, 549766, 44, 1, 63.5, -4.3, 52.1, 8.2, 0, 1, 66.4, 59.0, 52.4, 0, 98.26, "P", 21.58, 62, 0, 0.2, 0, 1, 0, 1, 0, 1],
    ["3661", "世芯-KY", "L", "24", 0, 4125, 4.1, 3564, 92, 1, 520.9, 2.8, 300.0, 88.5, 24, 1, 18.0, 14.5, 13.8, 0, 94.23, "P", 45.69, 64, 1, 0.0, 0, 0, 0, 3, 0, 0],
    ["8996", "高力", "L", "05", 0, 620, 3.8, 560, 89, 1, 118.4, 12.1, 95.3, 21.0, 12, 1, 31.2, 19.5, 15.8, 1, 12.6, "P", 49.2, 82, 0, 0.4, 0, 1, 0, 1, 9, 0],
    ["3017", "奇鋐", "L", "25", 0, 1280, 2.4, 4950, 90, 1, 84.2, 6.4, 72.1, 15.6, 18, 1, 25.1, 16.4, 12.8, 1, 35.4, "P", 36.1, 74, 0, 0.0, 0, 1, 0, 1, 4, 1],
    ["6870", "騰雲", "O", "36", 1, 215, 1.2, 63, 68, 3, 26.5, 4.1, 21.0, 4.2, 6, 0, 68.5, 28.2, 24.0, 0, 6.1, "P", 35.2, 58, 0, 0.0, 0, 0, 0, 0, 0, 0],
    ["2881", "富邦金", "L", "17", 0, 124.5, 0.4, 17439, 55, 3, -71.1, 19.0, -18.2, -10.5, 0, 1, null, null, null, 0, 10.94, "B", 1.45, 58, 0, 4.5, 0, 0, 0, 0, 0, 0],
    ["6446", "藥華藥", "L", "22", 0, 1440, 3.2, 5968, 86, 1, 102.0, 10.6, 89.4, 14.2, 36, 1, 96.8, 45.1, 41.2, 1, 22.41, "S", 21.4, 71, 0, 1.2, 0, 1, 0, 1, 0, 1],
    ["6588", "東典光電", "O", "27", 0, 99.4, 5.4, 34, 88, 2, 79.4, 29.7, 68.5, 22.4, 18, 1, 40.9, 12.1, 10.5, 1, 0.97, "S", 9.6, 68, 0, 0.0, 0, 1, 0, 1, 0, 0],
    ["4763", "材料*-KY", "L", "21", 1, 35.0, 1.2, 346, 51, 3, 40.1, 7.1, 22.5, 15.0, 0, 0, 48.0, 40.9, 21.2, 0, 3.01, "P", 11.64, 24, 0, 0.5, 0, 0, 0, 2, 0, 0],
  ];

  const demoIndex = {
    schema_version: 2,
    num_buckets: 307,
    updated_at: "2026-12-28T00:00:00+08:00",
    trade_date: "2026-12-28",
    rev_ym: "2026-11",
    fin_period: "2026-Q3",
    stock_count: rows.length,
    biz_filled: rows.length,
    pledge_ym: "11511",
    freshness: { sc: "2026-12-28", lb: "2026-12-28", pl: "2026-12-28", cb: "2026-12-28", stale: [] },
    pulse_banner: { d: "2026-12-28", sc: 68, rg: "偏多震盪", lu: 24, ld: 2, ma20: 61.5 },
    subthemes: [
      { id: "th_thermal", n: "AI 散熱／液冷", s5: "Leading", s20: "Leading", c: 6 },
      { id: "th_ic_design", n: "IC 設計／矽智財IP", s5: "Improving", s20: "Leading", c: 16 },
    ],
    stats: {
      strong_growth: 5, elite_leader: 3, turnaround: 1, steady: 3, maturing: 0, chip_air: 0,
      self_eps_cnt: 3, insider_sell_cnt: 0, high_pledge_cnt: 0, conf_recent_cnt: 4,
      deep_bs_cnt: 7, deep_bs_bull_cnt: 5, deep_bs_red_cnt: 1, cb_cnt: 2, cb_hot_cnt: 1, cb_heavy_cnt: 1, cb_130_cnt: 1, spo_cnt: 0,
    },
    industries: [
      { id: "05", name: "電機機械", cnt: 1 },
      { id: "17", name: "金融保險業", cnt: 1 },
      { id: "21", name: "化學工業", cnt: 1 },
      { id: "22", name: "生技醫療業", cnt: 1 },
      { id: "24", name: "半導體業", cnt: 2 },
      { id: "25", name: "電腦及週邊設備業", cnt: 1 },
      { id: "27", name: "通信網路業", cnt: 1 },
      { id: "36", name: "數位雲端", cnt: 1 },
    ],
    rev_notes: {
      "6446": "本年累計營收較去年成長，主要來自認列美國子公司營收。",
      "3661": "本月營收較去年同期增加，係因量產產品增加所致。",
    },
    cols,
    rows,
  };

  const demoAlerts = {
    schema_version: 2,
    updated_at: "2026-12-28T00:00:00+08:00",
    trade_date: "2026-12-28",
    self_eps: [
      { code: "6614", name: "資拓宏宇", date: "2026-12-24", period: "115年11月", span_months: 1, span_label: "單月", rev_m: 1066, pretax_m: 5, ni_m: 4, eps: 0.05, eps_yoy: 408, est_q_eps: 0.15, par_note: "", last_q_eps: -0.2, last_q_key: "26Q3", surprise_tag: "🌱 單月自結轉盈", vd: 3, bm: 0, ind: "30" },
      { code: "3491", name: "昇達科", date: "2026-12-24", period: "115年11月", span_months: 1, span_label: "單月", rev_m: 312, pretax_m: 98, ni_m: 81, eps: 1.24, eps_yoy: 85, est_q_eps: 3.72, par_note: "", last_q_eps: 2.8, last_q_key: "26Q3", surprise_tag: "🔥 優於上季節奏", vd: 1, bm: 0, ind: "27" },
    ],
    insider_sells: [],
    conferences: [
      { c: "2330", n: "台積電", d: "2027-01-14", t: "14:00", topic: "公布2026年Q4財報及2027年Q1展望", pdf: "", vid: "", ir: "https://investor.tsmc.com", vd: 1, bm: 0 },
    ],
    upcoming_spo: [],
    active_cb_hot: [
      { c: "8996", n: "高力", bc: "89965", yi: 8.5, dil: 1.5, cpx: 520, mpx: 121.5, px: 620, vd: 1, cpct: 15.0, s130: 18, r130: 1, hvy: 1, ex: 0, note: "💣 潛在轉換倒貨重壓" },
    ],
  };

  const demoSubthemes = {
    th_thermal: {
      id: "th_thermal",
      name: "AI 散熱／液冷",
      desc: "水冷板、均熱片、CDU 分歧管與熱交換器",
      s5: "Leading",
      s20: "Leading",
      chip: "投信共振鎖碼",
      cnt: 2,
      med_gm: 28.2,
      med_yoy3m: 83.7,
      med_pe: 42.6,
      peers: [
        ["3017", "奇鋐", 1, 25.1, 72.1, 74],
        ["8996", "高力", 1, 31.2, 95.3, 82],
      ],
    },
  };

  function makeDemoDetail(r) {
    const [c, n, m, ic, fx, px, chg, mc, rs, vd, ry, rm, y3, acc, hi, nt, gm, om, nm, rdir, eps, vm, vn, vp, bm, pl, _se, _cf, _ss, _db, _dl, el] = r;
    const vdMap = { 1: ["strong_growth", "🔥 真業績助攻"], 2: ["turnaround", "🌱 轉機翻揚"], 3: ["steady", "⚖️ 穩健一般"], 4: ["maturing", "⚡ 高檔鈍化"], 5: ["chip_air", "💨 純籌碼空氣局"] };
    const modeFull = vm === "P" ? "PE" : vm === "B" ? "PB" : "PSR";
    const isThermal = c === "8996" || c === "3017";
    const dbsObj = ic === "17"
      ? { c: 0, cls: "C", qk: "2026-Q3", l: "🏦 金融業不適用存貨／合約負債模型", d: "金融業因放款與保單結構特殊，不套用製造業存貨與合約負債模型，不亮任何假燈。" }
      : isThermal || c === "3661" || c === "2330"
        ? { c: c === "3661" ? 3 : 1, cls: c === "8996" ? "A" : "B", qk: "2026-Q3", l: c === "8996" ? "📦 真接單備貨" : c === "3661" ? "⚠️ 庫存塞車警戒" : "📦 積極備料衝出貨", inv: 12.5, ar: 18.2, cl: 6.8, iq: 14.2, iy: 28.0, cq: 31.5, cy: 52.0, cp: 16.4, cfk: "2026-Q3", ocf: 4.65, cap: 2.1, fcf: 2.55, gap: c === "3661" ? 42.0 : -2.7, pgap: c === "3661" ? 28.0 : -9.3, ry: 50.9, d: c === "8996" ? "合約負債季增顯著，屬接單預收型在手訂單驅動備貨。" : "存貨年增與近季營收同步成長，屬積極備料衝出貨。" }
        : null;
    const obj = {
      c, n, m: m === "L" ? "TWSE" : "TPEx", ic, in: ic === "24" ? "半導體業" : ic === "25" ? "電腦及週邊設備業" : ic === "05" ? "電機機械" : ic === "17" ? "金融保險業" : "其他業",
      par: fx ? (c === "4763" ? 1 : 2.5) : 10, par_l: fx ? (c === "4763" ? "1元" : "2.5元") : "10元", fx,
      sh: 0, mc, px, chg, rs, web: "", biz: "（離線示範快照：請透過 HTTP 開啟以檢視完整公司主要經營業務說明。）",
      vd: vdMap[vd][0], vd_l: vdMap[vd][1], rsn: ["離線示範資料，僅供介面預覽。", "連線後自動顯示近 48 月營收、16 季財報與四類產業存貨/合約負債。"], spl: fx || c === "6870",
      rev: [[2607, 1000000, ry, 2], [2608, 1050000, ry, 5], [2609, 1080000, ry, 2.8], [2610, 1100000, ry, 1.8], [2611, 1150000, ry, rm]],
      rn: demoIndex.rev_notes[c] ? [["2611", demoIndex.rev_notes[c]]] : [],
      seas: { s: rm > 5 ? 1 : 0, tag: rm > 5 ? "🔥 淡季不淡" : "⚖️ 符合季節常態", med: -3.2, d: +(rm + 3.2).toFixed(1), n: 3, cny: 0 },
      rm: { ym: "2026-11", yoy: ry, mom: rm, y3, y12: y3 - acc, acc, hi, cy: ry },
      q: [["26Q1", 3000000, gm, om, nm, eps / 3, 500000, -100000, 25, 35, 180, 0], ["26Q2", 3200000, gm, om, nm, eps / 3, 600000, -120000, 26, 34, 185, 0], ["26Q3", 3500000, gm, om, nm, eps / 3, 700000, -150000, 27, 33, 190, 0]],
      q_ttm: { qk: "2026-Q3", eps, rev: 12000000, op: 2000000, ni_p: 1500000, ocf: 1800000, icf: -400000, bvps: 27, cash: 5000000, gm, om, nm },
      ann: [],
      val: { mode: modeFull, cur: vn, pe: vm === "P" ? vn : null, pb: vm === "B" ? vn : null, psr: vm === "S" ? vn : null, ope: vn, opb: 1.5, pct: vp, zone: vp < 25 ? "便宜區" : vp < 75 ? "合理區" : vp < 90 ? "偏熱區" : "高檔警戒", why: c === "6870" ? "面額變更過渡期已鎖定舊股本防失真。" : "離線示範尺規。", hw: 100, ptl: c === "6870" ? 1 : 0, b: { PE: { p25: 15, p50: 20, p75: 25, p90: 30 }, PB: { p25: 1.2, p50: 1.8, p75: 2.5, p90: 3.2 }, PSR: { p25: 3, p50: 5, p75: 8, p90: 12 } }, pts: rd.map((_, idx) => [idx, px * (0.85 + idx * 0.04), vm === "P" ? vn * (0.85 + idx * 0.04) : null, vm === "B" ? vn * (0.85 + idx * 0.04) : 1.5, vm === "S" ? vn * (0.85 + idx * 0.04) : 4.0]) },
      ref: { m: modeFull, p25: Math.round(px * 0.78), p50: Math.round(px * 0.94), p75: Math.round(px * 1.15), p90: Math.round(px * 1.32), u50: -6.0, u90: 32.0, w: c === "6870" ? "歷史估值中樞曾劇烈切換，僅供相對位階輔助" : "" },
      dbs: dbsObj,
      div: { st: 5, po: 62, y5: [[2026, 4.5, 0, 62, "260715"], [2025, 3.8, 0, 60, "250716"], [2024, 3.2, 0, 58, "240718"], [2023, 2.5, 0, 55, "230719"], [2022, 2.1, 0, 52, "220720"]] },
      dil: c === "8996" ? { cb: [["89965", 8.5, 520, 121.5, "260601", 1, 10.0, 15.0, 18, 10]], cby: 8.5, cbd: 1.5, cbh: 1, cb_heavy: 1, cb_ex: 0, s130: 18, r130: 1, cb_note: "💣 潛在轉換倒貨重壓", spo: [], sph: 0 } : null,
      ths: isThermal ? ["th_thermal"] : [],
      dtw: c === "8996" ? { net: 3.4, rat: 18.2, rsn: "純隔日沖鎖停" } : null,
      rk: { bm, cash: { s: bm & 1 ? "red" : "green", label: bm & 1 ? "需留意" : "真金白銀", desc: "離線示範燈號。" }, pur: { s: ic === "17" ? "na" : "green", label: ic === "17" ? "金融不適用" : "本業紮實", desc: "離線示範燈號。" }, gov: { s: pl >= 50 ? "red" : "green", label: `設質 ${pl}%`, val: pl, insider_sell: false, desc: "離線示範燈號。" }, pre: { s: bm & 16 ? "red" : "green", label: bm & 16 ? "淨值偏低" : "結構穩健", desc: "離線示範燈號。" } },
      pl: { pledge_pct: pl, dir_pct: 12.5 },
      tr: [],
      cf: demoAlerts.conferences.filter((x) => x.c === c),
      se: [],
      peer: { id: ic, name: "示範產業", cnt: 2, med_gm: 40, med_yoy3m: 15, med_pe: 20, med_pb: 2.0, leaders: [[c, n, mc, gm, y3]] },
      subthemes: isThermal ? demoSubthemes : {},
    };
    if (el) obj.el = 1;
    return obj;
  }

  const demoDetails = {};
  for (const r of rows) demoDetails[r[0]] = makeDemoDetail(r);

  root.TW_FUND_DEMO_BUNDLE = { rd, index: demoIndex, alerts: demoAlerts, details: demoDetails, subthemes: demoSubthemes };
})(typeof globalThis !== "undefined" ? globalThis : window);
