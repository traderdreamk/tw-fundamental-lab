/* tw-fundamental-lab v1.1 離線降級示範快照（僅當無法 fetch ./data/fundamental_index.json 時啟用，例如 file:// 直接雙擊開啟）。 */
(function (root) {
  "use strict";
  const rd = ["2025-12-26", "2026-03-27", "2026-06-26", "2026-09-25", "2026-12-24"];
  const cols = [
    "c", "n", "m", "i", "fx", "px", "chg", "mc", "rs",
    "vd", "ry", "rm", "y3", "acc", "hi", "nt",
    "gm", "om", "nm", "rd", "eps",
    "vm", "vn", "vp", "bm", "pl", "se", "cf",
  ];
  const rows = [
    ["2330", "台積電", "L", "24", 0, 2120, 2.66, 549766, 44, 1, 63.5, -4.3, 52.1, 8.2, 0, 1, 66.4, 59.0, 52.4, 0, 98.26, "P", 21.58, 62, 0, 0.2, 0, 1],
    ["2881", "富邦金", "L", "17", 0, 124.5, 0.4, 17439, 55, 3, -71.1, 19.0, -18.2, -10.5, 0, 1, null, null, null, 0, 10.94, "B", 1.45, 58, 0, 4.5, 0, 0],
    ["6446", "藥華藥", "L", "22", 0, 1440, 3.2, 5968, 86, 1, 102.0, 10.6, 89.4, 14.2, 36, 1, 96.8, 45.1, 41.2, 1, 22.41, "S", 21.4, 71, 0, 1.2, 0, 1],
    ["4174", "浩鼎", "O", "22", 0, 29.8, -1.1, 39, 21, 5, 7.8, 274.6, -18.5, -5.1, 0, 0, -329.5, -900.0, -950.0, 0, -16.13, "B", 3.23, 35, 17, 2.1, 0, 0],
    ["6588", "東典光電", "O", "27", 0, 99.4, 5.4, 34, 88, 2, 79.4, 29.7, 68.5, 22.4, 18, 1, 40.9, 12.1, 10.5, 1, 0.97, "S", 9.6, 68, 0, 0.0, 0, 1],
    ["6865", "偉康科技", "O", "36", 0, 72.6, -0.5, 11, 32, 5, -42.9, -24.2, -35.0, -12.0, 0, 0, 39.9, -18.2, -16.5, 0, -1.89, "S", 3.8, 28, 0, 0.0, 0, 0],
    ["4763", "材料*-KY", "L", "21", 1, 35.0, 1.2, 346, 51, 3, 40.1, 7.1, 22.5, 15.0, 0, 0, 48.0, 40.9, 21.2, 0, 3.01, "P", 11.64, 24, 0, 0.5, 0, 0],
    ["3661", "世芯-KY", "L", "24", 0, 4125, 4.1, 3564, 92, 1, 520.9, 2.8, 310.0, 88.5, 24, 1, 18.0, 14.5, 13.8, 0, 94.23, "P", 45.69, 64, 1, 0.0, 0, 0],
    ["5314", "世紀*", "O", "20", 1, 19.05, 0.0, 229, 48, 3, 18.0, -2.5, 15.2, 3.1, 0, 0, 33.6, 12.2, 10.4, 0, 0.89, "P", 21.53, 52, 0, 3.2, 0, 0],
  ];

  const demoIndex = {
    schema_version: 1,
    updated_at: "2026-12-26T00:00:00+08:00",
    trade_date: "2026-12-24",
    rev_ym: "2026-11",
    fin_period: "2026-Q3",
    stock_count: rows.length,
    biz_filled: rows.length,
    pledge_ym: "11511",
    stats: {
      strong_growth: 3, turnaround: 1, steady: 3, maturing: 0, chip_air: 2,
      self_eps_cnt: 2, insider_sell_cnt: 0, high_pledge_cnt: 0, conf_recent_cnt: 3,
    },
    industries: [
      { id: "17", name: "金融保險業", cnt: 1 },
      { id: "20", name: "其他業", cnt: 1 },
      { id: "21", name: "化學工業", cnt: 1 },
      { id: "22", name: "生技醫療業", cnt: 2 },
      { id: "24", name: "半導體業", cnt: 2 },
      { id: "27", name: "通信網路業", cnt: 1 },
      { id: "36", name: "數位雲端", cnt: 1 },
    ],
    rev_notes: {
      "6446": "本年累計營收較去年成長，主要來自認列美國子公司營收。",
      "6588": "光通與網通需求回升帶動營收回穩",
      "3661": "本月營收較去年同期增加，係因量產產品增加所致。",
    },
    cols,
    rows,
  };

  const demoAlerts = {
    schema_version: 1,
    updated_at: "2026-12-26T00:00:00+08:00",
    trade_date: "2026-12-24",
    self_eps: [
      { code: "3105", name: "穩懋", date: "2026-12-24", period: "115年11月", rev_m: 2104, pretax_m: 842, ni_m: 771, eps: 1.82, eps_yoy: 130.4, par_note: "", last_q_eps: 4.56, last_q_key: "26Q3", surprise_tag: "⚖️ 符合上季水準", vd: 1, bm: 0, ind: "24" },
      { code: "3147", name: "大綜", date: "2026-12-22", period: "115年11月", rev_m: 1969.97, pretax_m: 136.82, ni_m: 109.46, eps: 2.51, eps_yoy: 221, par_note: "", last_q_eps: 6.09, last_q_key: "26Q3", surprise_tag: "⚖️ 符合上季水準", vd: 1, bm: 0, ind: "30" },
    ],
    insider_sells: [],
    conferences: [
      { c: "2330", n: "台積電", d: "2027-01-14", t: "14:00", topic: "公布2026年Q4財報及2027年Q1展望", pdf: "", vid: "", ir: "https://investor.tsmc.com", vd: 1, bm: 0 },
      { c: "6588", n: "東典光電", d: "2026-12-04", t: "14:00", topic: "說明營運概況、營運成果及未來展望", pdf: "https://mopsov.twse.com.tw/nas/STR/658820261204M001.pdf", vid: "", ir: "", vd: 2, bm: 0 },
    ],
  };

  function makeDemoDetail(r) {
    const [c, n, m, ic, fx, px, chg, mc, rs, vd, ry, rm, y3, acc, hi, nt, gm, om, nm, rdir, eps, vm, vn, vp, bm, pl] = r;
    const vdMap = { 1: ["strong_growth", "🔥 真業績助攻"], 2: ["turnaround", "🌱 轉機翻揚"], 3: ["steady", "⚖️ 穩健一般"], 4: ["maturing", "⚡ 高檔鈍化"], 5: ["chip_air", "💨 純籌碼空氣局"] };
    const modeFull = vm === "P" ? "PE" : vm === "B" ? "PB" : "PSR";
    return {
      c, n, m: m === "L" ? "TWSE" : "TPEx", ic, in: ic === "24" ? "半導體業" : ic === "17" ? "金融保險業" : ic === "22" ? "生技醫療業" : ic === "27" ? "通信網路業" : "其他業",
      par: fx ? (c === "4763" ? 1 : 0.5) : 10, par_l: fx ? (c === "4763" ? "1元" : "0.5元") : "10元", fx,
      sh: 0, mc, px, chg, rs, web: "", biz: "（離線示範快照：請連線開啟以檢視完整公司主要經營業務說明。）",
      vd: vdMap[vd][0], vd_l: vdMap[vd][1], rsn: ["離線示範資料，僅供介面預覽。", "連線後自動顯示近 48 月營收與 16 季財報。"], spl: fx,
      rev: [[2607, 1000000, ry, 2], [2608, 1050000, ry, 5], [2609, 1080000, ry, 2.8], [2610, 1100000, ry, 1.8], [2611, 1150000, ry, rm]],
      rn: demoIndex.rev_notes[c] ? [["2611", demoIndex.rev_notes[c]]] : [],
      rm: { ym: "2026-11", yoy: ry, mom: rm, y3, y12: y3 - acc, acc, hi, cy: ry },
      q: [["26Q1", 3000000, gm, om, nm, eps / 3, 500000, -100000, 25, 35, 180, 0], ["26Q2", 3200000, gm, om, nm, eps / 3, 600000, -120000, 26, 34, 185, 0], ["26Q3", 3500000, gm, om, nm, eps / 3, 700000, -150000, 27, 33, 190, 0]],
      q_ttm: { qk: "2026-Q3", eps, rev: 12000000, op: 2000000, ni_p: 1500000, ocf: 1800000, icf: -400000, bvps: 27, cash: 5000000, gm, om, nm },
      ann: [],
      val: { mode: modeFull, cur: vn, pe: vm === "P" ? vn : null, pb: vm === "B" ? vn : null, psr: vm === "S" ? vn : null, ope: vn, opb: 1.5, pct: vp, zone: vp < 25 ? "便宜區" : vp < 75 ? "合理區" : vp < 90 ? "偏熱區" : "高檔警戒", why: "離線示範尺規。", hw: 100, b: { PE: { p25: 15, p50: 20, p75: 25, p90: 30 }, PB: { p25: 1.2, p50: 1.8, p75: 2.5, p90: 3.2 }, PSR: { p25: 3, p50: 5, p75: 8, p90: 12 } }, pts: rd.map((_, idx) => [idx, px * (0.85 + idx * 0.04), vm === "P" ? vn * (0.85 + idx * 0.04) : null, vm === "B" ? vn * (0.85 + idx * 0.04) : 1.5, vm === "S" ? vn * (0.85 + idx * 0.04) : 4.0]) },
      rk: { bm, cash: { s: bm & 1 ? "red" : "green", label: bm & 1 ? "需留意" : "真金白銀", desc: "離線示範燈號。" }, pur: { s: ic === "17" ? "na" : "green", label: ic === "17" ? "金融不適用" : "本業紮實", desc: "離線示範燈號。" }, gov: { s: pl >= 50 ? "red" : "green", label: `設質 ${pl}%`, val: pl, insider_sell: false, desc: "離線示範燈號。" }, pre: { s: bm & 16 ? "red" : "green", label: bm & 16 ? "淨值偏低" : "結構穩健", desc: "離線示範燈號。" } },
      pl: { pledge_pct: pl, dir_pct: 12.5 },
      tr: [],
      cf: demoAlerts.conferences.filter((x) => x.c === c),
      se: [],
      peer: { id: ic, name: "示範產業", cnt: 2, med_gm: 40, med_yoy3m: 15, med_pe: 20, med_pb: 2.0, leaders: [[c, n, mc, gm, y3]] },
    };
  }

  const demoDetails = {};
  for (const r of rows) demoDetails[r[0]] = makeDemoDetail(r);

  root.TW_FUND_DEMO_BUNDLE = { rd, index: demoIndex, alerts: demoAlerts, details: demoDetails };
})(typeof globalThis !== "undefined" ? globalThis : window);
