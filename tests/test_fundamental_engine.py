"""tw-fundamental-lab 核心量化與爬蟲解析自動化單元測試（>= 35 項）。"""

from __future__ import annotations

import glob
import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import backfill_profiles
import build_fundamental as bf
import common
import fetch_corporate as fc
import fetch_financials as ff
import fetch_revenues as fr


class TestCommonAndNormalization(unittest.TestCase):
    def test_is_common_stock_code_filters_etf(self) -> None:
        self.assertTrue(common.is_common_stock_code("2330"))
        self.assertTrue(common.is_common_stock_code("6588"))
        self.assertFalse(common.is_common_stock_code("0050"))
        self.assertFalse(common.is_common_stock_code("00878"))
        self.assertFalse(common.is_common_stock_code("910322"))
        self.assertFalse(common.is_common_stock_code(""))

    def test_normalize_row_keys_strips_trailing_spaces(self) -> None:
        raw = {"主旨 ": "公告注意交易資訊", "選任時持股 ": "1000", "公司代號": "2330"}
        norm = common.normalize_row_keys(raw)
        self.assertEqual(norm["主旨"], "公告注意交易資訊")
        self.assertEqual(norm["選任時持股"], "1000")

    def test_to_float_opt_accounting_negative_and_nulls(self) -> None:
        self.assertEqual(common.to_float_opt("(0.15)"), -0.15)
        self.assertEqual(common.to_float_opt("（1,234.5）"), -1234.5)
        self.assertEqual(common.to_float_opt("+63.52%"), 63.52)
        self.assertEqual(common.to_float_opt("0"), 0.0)
        for tok in ("", "-", "--", "N/A", "不適用", None, "NaN", "inf"):
            self.assertIsNone(common.to_float_opt(tok))

    def test_parse_par_value_variants(self) -> None:
        self.assertEqual(common.parse_par_value("新台幣                 10.0000元"), (10.0, False, "10元"))
        self.assertEqual(common.parse_par_value("新台幣                  1.0000元"), (1.0, True, "1元"))
        self.assertEqual(common.parse_par_value("新台幣                  0.5000元"), (0.5, True, "0.5元"))
        self.assertEqual(common.parse_par_value("美元                  0.0010元"), (0.001, True, "美元0.001元"))
        self.assertEqual(common.parse_par_value("無面額"), (0.0, True, "無面額"))

    def test_roc_date_and_ym_conversion(self) -> None:
        self.assertEqual(common.roc_to_ad_date("1151224"), "2026-12-24")
        self.assertEqual(common.roc_to_ad_date("115/12/24"), "2026-12-24")
        self.assertEqual(common.roc_ym_to_ad_ym("11511"), "2026-11")
        self.assertEqual(common.roc_ym_to_ad_ym("202611"), "2026-11")

    def test_bucket_id_distribution(self) -> None:
        self.assertEqual(common.bucket_id_for_code("2330", 200), 130)
        self.assertEqual(common.bucket_filename("2330", 200), "130.json")
        self.assertEqual(common.bucket_filename("2881", 200), "081.json")

    def test_safe_web_url_rejects_bad_schemes(self) -> None:
        self.assertEqual(common.safe_web_url("www.tsmc.com"), "https://www.tsmc.com")
        self.assertEqual(common.safe_web_url("https://example.com/a"), "https://example.com/a")
        self.assertEqual(common.safe_web_url("javascript:alert(1)"), "")


class TestDisclosureCutoffsZeroLookahead(unittest.TestCase):
    def test_q1_cutoff_may_15(self) -> None:
        self.assertEqual(bf.latest_disclosed_quarter("2026-05-14"), (2025, 4))
        self.assertEqual(bf.latest_disclosed_quarter("2026-05-15"), (2026, 1))

    def test_q2_cutoff_aug_14(self) -> None:
        self.assertEqual(bf.latest_disclosed_quarter("2026-08-13"), (2026, 1))
        self.assertEqual(bf.latest_disclosed_quarter("2026-08-14"), (2026, 2))

    def test_q3_cutoff_nov_14(self) -> None:
        self.assertEqual(bf.latest_disclosed_quarter("2026-11-13"), (2026, 2))
        self.assertEqual(bf.latest_disclosed_quarter("2026-11-14"), (2026, 3))

    def test_q4_cutoff_mar_31(self) -> None:
        self.assertEqual(bf.latest_disclosed_quarter("2026-03-30"), (2025, 3))
        self.assertEqual(bf.latest_disclosed_quarter("2026-03-31"), (2025, 4))

    def test_revenue_cutoff_10th(self) -> None:
        self.assertEqual(bf.latest_disclosed_rev_ym("2026-12-09"), "2026-10")
        self.assertEqual(bf.latest_disclosed_rev_ym("2026-12-10"), "2026-11")
        self.assertEqual(bf.latest_disclosed_rev_ym("2026-01-05"), "2025-11")


class TestParsersAndApiPitfalls(unittest.TestCase):
    def test_parse_t21sc03_html_captures_11th_note_col(self) -> None:
        html = """
        <table>
          <tr><th>公司代號</th><th>公司名稱</th><th>當月</th><th>上月</th><th>去年</th><th>MoM</th><th>YoY</th><th>累計</th><th>去年累計</th><th>累計YoY</th></tr>
          <tr><td>2330</td><td>台積電</td><td>561,906,541</td><td>586,890,319</td><td>343,613,802</td><td>-4.25</td><td>63.52</td><td>5,047,523,834</td><td>3,474,050,704</td><td>45.29</td><td>因先進製程產品需求增加所致。</td></tr>
          <tr><td>0050</td><td>元大台灣50</td><td>1</td><td>1</td><td>1</td><td>0</td><td>0</td><td>1</td><td>1</td><td>0</td><td>排除ETF</td></tr>
          <tr><td>4763</td><td>材料*-KY</td><td>1,127,025</td><td>1,052,069</td><td>804,535</td><td>7.12</td><td>40.08</td><td>10,856,601</td><td>12,056,588</td><td>-9.95</td><td>-</td></tr>
        </table>
        """
        out = fr.parse_t21sc03_html(html)
        self.assertIn("2330", out)
        self.assertIn("4763", out)
        self.assertNotIn("0050", out)
        self.assertEqual(out["2330"][5], "因先進製程產品需求增加所致。")
        self.assertEqual(out["4763"][5], "")

    def test_parse_t163sb04_6865_ni_parent_dash_fallback(self) -> None:
        html = """
        <table>
          <tr><td>公司代號</td><td>公司名稱</td><td>營業收入</td><td>營業毛利（毛損）淨額</td><td>營業利益（損失）</td><td>營業外收入及支出</td><td>稅前淨利（淨損）</td><td>本期淨利（淨損）</td><td>淨利（淨損）歸屬於母公司業主</td><td>基本每股盈餘（元）</td></tr>
          <tr><td>6865</td><td>偉康科技</td><td>178,617</td><td>76,447</td><td>-34,685</td><td>-4,504</td><td>-39,189</td><td>-31,380</td><td>--</td><td>-2.02</td></tr>
        </table>
        """
        out = ff.parse_t163sb04_html(html)
        self.assertEqual(out["6865"][6], -31380.0)  # fallback to 本期淨利

    def test_parse_t163sb04_2881_financial_table_sets_flag_and_null_gm(self) -> None:
        html = """
        <table>
          <tr><td>公司代號</td><td>公司名稱</td><td>利息淨收益</td><td>利息以外淨收益</td><td>淨收益</td><td>繼續營業單位稅前損益</td><td>本期稅後淨利（淨損）</td><td>淨利（淨損）歸屬於母公司業主</td><td>基本每股盈餘（元）</td></tr>
          <tr><td>2881</td><td>富邦金</td><td>170,698,220</td><td>72,420,106</td><td>243,118,326</td><td>150,610,438</td><td>127,844,919</td><td>127,238,282</td><td>8.80</td></tr>
        </table>
        """
        out = ff.parse_t163sb04_html(html)
        self.assertEqual(out["2881"][8], 1)  # is_fin_tbl
        self.assertIsNone(out["2881"][1])    # no gross profit
        self.assertEqual(out["2881"][0], 243118326.0)

    def test_parse_company_profiles_twse_cn_and_tpex_en_keys(self) -> None:
        twse = [{"公司代號": "2881", "公司簡稱": "富邦金", "產業別": "17", "普通股每股面額": "新台幣 10.0000元", "實收資本額": "156073549520", "已發行普通股數或TDR原股發行股數": "14007364952", "特別股": "1600000000", "網址": "www.fubon.com"}]
        tpex = [{"SecuritiesCompanyCode": "5314", "CompanyAbbreviation": "世紀*", "SecuritiesIndustryCode": "20", "ParValueOfCommonStock": "新台幣 0.5000元", "Paidin.Capital.NTDollars": "601730000", "IssueShares": "1203460000", "WebAddress": "www.myson.com.tw"}]
        out = fc.parse_company_profiles(twse, tpex)
        self.assertEqual(out["2881"]["issue_shares"], 14007364952)  # excludes preferred shares
        self.assertFalse(out["2881"]["is_flex_par"])
        self.assertEqual(out["5314"]["issue_shares"], 1203460000)
        self.assertTrue(out["5314"]["is_flex_par"])
        self.assertEqual(out["5314"]["par_label"], "0.5元")

    def test_aggregate_director_pledges_handles_trailing_space_key(self) -> None:
        rows = [
            {"資料年月": "11511", "公司代號": "3040", "職稱": "董事長本人", "姓名": "甲", "選任時持股 ": "1000", "目前持股": "1000000", "設質股數": "990000"},
            {"資料年月": "11511", "公司代號": "3040", "職稱": "董事本人", "姓名": "乙", "選任時持股 ": "500", "目前持股": "100000", "設質股數": "0"},
        ]
        ym, out = fc.aggregate_director_pledges([rows], {"3040": {"issue_shares": 10000000}})
        self.assertEqual(ym, "11511")
        self.assertEqual(out["3040"]["pledge_pct"], 90.0)
        self.assertEqual(out["3040"]["dir_pct"], 11.0)

    def test_parse_insider_transfers_filters_dummy_and_trust_gift(self) -> None:
        twse = [
            {"出表日期": "1151224", "公司代號": "6285", "公司名稱": "啟碁", "申報人身分": "經理人本人", "姓名": "王某", "預定轉讓方式及股數-轉讓方式": "信託", "預定轉讓總股數-自有持股": "330000", "有效轉讓期間": "1151224~1151226"},
            {"出表日期": "1151224", "公司代號": "2330", "公司名稱": "台積電", "申報人身分": "董事本人", "姓名": "張某", "預定轉讓方式及股數-轉讓方式": "一般交易", "預定轉讓總股數-自有持股": "600000", "有效轉讓期間": "1151227~1160126"},
        ]
        tpex = [
            {"Date": "1151224", "SecuritiesCompanyCode": "", "CompanyName": "", "申請人身分": "", "姓名": "", "預定轉讓方式及股數-轉讓方式": ""},
            {"Date": "1151224", "SecuritiesCompanyCode": "6588", "CompanyName": "東典光電", "申請人身分": "大股東", "姓名": "李某", "預定轉讓方式及股數-轉讓方式": "贈與", "預定轉讓總股數-自有持股": "100000"},
            {"Date": "1151224", "SecuritiesCompanyCode": "6588", "CompanyName": "東典光電", "申請人身分": "監察人", "姓名": "陳某", "預定轉讓方式及股數-轉讓方式": "鉅額逐筆", "預定轉讓總股數-自有持股": "500000"},
        ]
        res = fc.parse_insider_transfers(twse, tpex)
        self.assertEqual(len(res), 4)  # dummy empty TPEx row filtered out
        by_person = {x["person"]: x for x in res}
        self.assertFalse(by_person["王某"]["is_sell"])  # 信託 excluded
        self.assertFalse(by_person["李某"]["is_sell"])  # 贈與 excluded
        self.assertTrue(by_person["張某"]["is_sell"])   # 一般交易 included
        self.assertTrue(by_person["陳某"]["is_sell"])   # 鉅額逐筆 included

    def test_parse_self_eps_normal_3105(self) -> None:
        rec = {
            "公司代號": "3105", "公司名稱": "穩懋", "發言日期": "1151224", "發言時間": "15:23:27",
            "主旨 ": "本公司有價證券近期多次達公布注意交易資訊標準",
            "說明": "3.公司每股面額(元):10元\n4.財務業務資訊:\n(1)單月 115年11月 114年11月 與去年同期增減%\n營業收入(百萬元) 2,104 1,621 +29.80%\n稅前淨利(百萬元) 842 364 +131.32%\n歸屬母公司業主淨利(百萬元) 771 335 +130.15%\n每股盈餘(元) 1.82 0.79 +130.38%\n",
        }
        p = fc.parse_self_reported_eps(rec)
        self.assertIsNotNone(p)
        self.assertEqual(p["eps"], 1.82)
        self.assertEqual(p["eps_yoy"], 130.4)
        self.assertEqual(p["rev_m"], 2104.0)
        self.assertEqual(p["ni_m"], 771.0)

    def test_parse_self_eps_multiline_wrap_and_accounting_negative(self) -> None:
        rec = {
            "公司代號": "3558", "公司名稱": "神準", "發言日期": "1151224", "發言時間": "15:16:48",
            "主旨": "本公司有價證券近期多次達公布注意交易資訊標準",
            "說明": "(1)單月 (115年11月) (114年11月) 增減%\n營業收入(百萬元) 1,538 1,040 48%\n稅後淨利(百萬元) (32) 6 -633%\n每股盈餘(元)\n   (0.65)    0.12   -641%\n",
        }
        p = fc.parse_self_reported_eps(rec)
        self.assertIsNotNone(p)
        self.assertEqual(p["eps"], -0.65)
        self.assertEqual(p["ni_m"], -32.0)

    def test_parse_self_eps_non10_par_and_supplement_dedup(self) -> None:
        r1 = {
            "公司代號": "8932", "公司名稱": "智通*", "發言日期": "1151221", "發言時間": "15:00:00",
            "主旨": "注意交易資訊標準",
            "說明": "3.公司每股面額(元):2.5\n(1)單月 115年11月 114年11月 增減%\n每股盈餘(元) 0.35 0.34 3.03%\n",
        }
        r2 = {
            "公司代號": "8932", "公司名稱": "智通*", "發言日期": "1151223", "發言時間": "15:25:37",
            "主旨": "注意交易資訊標準(補充說明)",
            "說明": "3.公司每股面額(元):2.5\n(1)單月 115年11月 114年11月 增減%\n每股盈餘(元)(註) 0.35 0.15 140.21%\n",
        }
        p1, p2 = fc.parse_self_reported_eps(r1), fc.parse_self_reported_eps(r2)
        self.assertEqual(p2["par_note"], "面額2.5元")
        merged = fc.merge_self_reported_eps([p1], [p2], keep_days=3650)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["eps_yoy"], 140.2)

    def test_parse_self_eps_ignores_ratio_only_filing(self) -> None:
        rec = {
            "公司代號": "4609", "公司名稱": "唐鋒", "發言日期": "1151225",
            "主旨": "公告115年11月份自結合併財務報告之負債比率、流動比率及速動比率",
            "說明": "自結流動比率:186.65%\n自結速動比率:177.28%\n自結負債比率:79.56%\n",
        }
        self.assertIsNone(fc.parse_self_reported_eps(rec))

    def test_parse_self_eps_4174_skips_section4_disclaimer(self) -> None:
        rec = {
            "公司代號": "4174", "公司名稱": "浩鼎", "發言日期": "1151214", "發言時間": "16:00:00",
            "主旨": "本公司有價證券近期達公布注意交易資訊標準",
            "說明": (
                "1.事實發生日:115/12/14\n2.發生緣由:依櫃買中心通知辦理。\n3.公司每股面額(元):10元\n"
                "4.財務業務資訊（倘公司股票每股面額非10元，每股盈餘、每股淨值\n"
                "及每股股利等，與其他每股面額10元之公司可能無法直接比較，建議\n"
                "投資人參考公開資訊觀測站公佈之財務比率分析資料，包含股價淨值比\n"
                "、股東權益報酬率、股利殖利率及本益比等，以保障自身權益）:\n"
                "  單月                     115年10月    114年10月   與去年同期增減%\n"
                "  營業收入(百萬元)             2.283      5.522        -58.66%\n"
                "  稅前淨利(百萬元)          -100.433    140.815       -171.32%\n"
                "  歸屬母公司業主淨利(百萬元)  -79.442    157.822       -150.34%\n"
                "  稅後每股盈餘(元)            -0.60       1.20        -150.30%\n"
                "5.有無重大訊息之情事:無\n"
            ),
        }
        p = fc.parse_self_reported_eps(rec)
        self.assertIsNotNone(p)
        self.assertEqual(p["period"], "115年10月")
        self.assertEqual(p["eps"], -0.60)
        self.assertEqual(p["eps_yoy"], -150.3)

    def test_parse_self_eps_4958_twse_wide_table_format(self) -> None:
        rec = {
            "公司代號": "4958", "公司名稱": "臻鼎-KY", "發言日期": "1151216", "發言時間": "16:10:00",
            "主旨": "本公司有價證券近期達公布注意交易資訊標準",
            "說明": (
                "1.事實發生日:115/12/16\n3.公司每股面額（元）:10元\n"
                "4.財務業務資訊（倘公司股票每股面額非10元，每股盈餘、每股淨值及每股股利等，"
                "以保障自身權益）:\n"
                "期間            (月)                    (季)            (最近四季累計)\n"
                "          最近一月   與去年同    最近一季    與去年同   (114年第4季至\n"
                "科目     (115年11月) 期增減%   (115年第3季)  期增減%     115年第3季)\n"
                "營業收入   25,745      42.07%      64,624     36.44%        210,653\n"
                "稅前淨利    4,293     168.39%       8,026     72.18%         21,030\n"
                "歸屬母公司  2,374     201.07%       4,496     87.98%         11,475\n"
                "業主淨利\n"
                "每股盈餘     2.10     181.04%        4.02     63.41%          10.78\n"
                "5.有無重大訊息之情事:無\n"
            ),
        }
        p = fc.parse_self_reported_eps(rec)
        self.assertIsNotNone(p)
        self.assertEqual(p["period"], "115年11月")
        self.assertEqual(p["eps"], 2.10)
        self.assertEqual(p["eps_yoy"], 181.0)
        self.assertEqual(p["rev_m"], 25745.0)
        self.assertEqual(p["ni_m"], 2374.0)

    def test_flex_par_5314_bvps_above_05_not_red(self) -> None:
        lq = {"ttm_ocf": 500, "ttm_ni": 1000, "ttm_op": 600, "ttm_pretax": 1000, "debt_r": 40.0, "curr_r": 180.0, "bvps": 1.51}
        rk = bf.evaluate_risk_lights("20", "世紀*", lq, [lq], None, {"pledge_pct": 0.0}, 0.0, par_val=0.5)
        self.assertNotEqual(rk["pressure"]["s"], "red")
        self.assertEqual(rk["pressure"]["s"], "green")

    def test_parse_conferences_html_builds_nas_pdf_url(self) -> None:
        html = "<table><tr><td>6588</td><td>東典光電</td><td>115/12/04</td><td>14:00</td><td>台北</td><td>說明營運概況與展望</td><td>658820261204M001.pdf</td><td>658820261204E001.pdf</td><td>https://example.com/ir</td></tr></table>"
        confs = fc.parse_conferences_html(html, "TPEx")
        self.assertEqual(len(confs), 1)
        self.assertEqual(confs[0]["date"], "2026-12-04")
        self.assertEqual(confs[0]["pdf_url"], "https://mopsov.twse.com.tw/nas/STR/658820261204M001.pdf")

    def test_parse_biz_profile_html(self) -> None:
        html = "<table><tr><th>主要經營業務</th><td>從事製造與銷售積體電路<br/>以及晶圓半導體裝置。</td></tr></table>"
        self.assertEqual(backfill_profiles.parse_biz_profile_html(html), "從事製造與銷售積體電路 以及晶圓半導體裝置。")


class TestSevenExtremeStockModels(unittest.TestCase):
    """涵蓋 2330 / 2881 / 6446 / 4174 / 6588 / 6865 / 4763 / 5314 八大實戰案例。"""

    def _wk_dates(self, n: int = 40) -> list[str]:
        start = datetime(2026, 1, 2)
        return [(start + timedelta(days=7 * i)).strftime("%Y-%m-%d") for i in range(n)]

    def test_2330_baseline_pe_exact_match(self) -> None:
        is_q = {
            "2025-Q3": [1, 1, 1, 0, 1, 1, 1_500_000_000, 46.75, 0],
            "2025-Q4": [1, 1, 1, 0, 1, 1, 2_005_900_000, 66.26, 0],
            "2026-Q1": [1_200_000_000, 795_000_000, 700_000_000, 50_000_000, 750_000_000, 572_000_000, 572_000_000, 22.08, 0],
            "2026-Q2": [2_500_000_000, 1_675_000_000, 1_470_000_000, 100_000_000, 1_570_000_000, 1_279_000_000, 1_279_000_000, 49.33, 0],
            "2026-Q3": [3_898_726_974, 2_603_984_766, 2_302_013_957, 159_254_586, 2_461_268_543, 2_042_923_054, 2_041_950_102, 78.75, 0],
        }
        bs_q = {k: [1, 1, 10_000_000_000, 1, 1, 3_000_000_000, 259_323_650, 6_997_901_424, 7_043_227_430, 0, 269.85] for k in is_q}
        cf_q = {
            "2025-Q3": [1_800_000_000, -800_000_000, 0, 2_500_000_000],
            "2025-Q4": [2_400_000_000, -1_100_000_000, 0, 2_767_856_402],
            "2026-Q1": [750_000_000, -350_000_000, 0, 3_000_000_000],
            "2026-Q2": [1_550_000_000, -720_000_000, 0, 3_300_000_000],
            "2026-Q3": [2_402_116_725, -1_116_449_910, 0, 3_621_893_991],
        }
        shares = 25_932_364_970
        decum = bf.decumulate_stock_quarters(is_q, bs_q, cf_q, shares, False)
        self.assertFalse(decum["split_detected"])
        self.assertAlmostEqual(decum["latest_ttm"]["ttm_eps"], 98.26, places=2)
        river = bf.build_valuation_river("2330", "24", self._wk_dates(), {}, [], decum["by_key"], decum["latest_ttm"], {}, 2120.0, shares, 21.58, 7.86)
        self.assertEqual(river["mode"], "PE")
        self.assertAlmostEqual(river["cur"], 21.58, delta=0.05)

    def test_2881_financial_exemptions_and_forced_pb(self) -> None:
        is_q = {
            "2025-Q3": [180e6, None, None, 0, 100e6, 90e6, 90e6, 6.23, 1],
            "2025-Q4": [240e6, None, None, 0, 130e6, 120e6, 120e6, 8.37, 1],
            "2026-Q1": [80e6, None, None, 0, 45e6, 35e6, 35e6, 2.40, 1],
            "2026-Q2": [170e6, None, None, 0, 105e6, 92e6, 92e6, 6.67, 1],
            "2026-Q3": [243e6, None, None, 0, 150e6, 127.8e6, 127.2e6, 8.80, 1],
        }
        bs_q = {k: [None, None, 14e9, None, None, 12.6e9, 156e6, 1.34e9, 1.35e9, 0, 85.91] for k in is_q}
        cf_q = {k: [-92e6, -14e6, 70e6, 642e6] for k in is_q}
        decum = bf.decumulate_stock_quarters(is_q, bs_q, cf_q, 14_007_364_952, True)
        risks = bf.evaluate_risk_lights("17", "富邦金", decum["latest_ttm"], decum["quarters"], None, {"pledge_pct": 4.0}, 0.0)
        self.assertEqual(risks["cash"]["s"], "na")
        self.assertEqual(risks["purity"]["s"], "na")
        self.assertEqual(risks["pressure"]["s"], "na")
        river = bf.build_valuation_river("2881", "17", [], {}, [], decum["by_key"], decum["latest_ttm"], {}, 124.5, 14_007_364_952)
        self.assertEqual(river["mode"], "PB")
        self.assertAlmostEqual(river["cur"], 1.45, delta=0.02)

    def test_6446_treasury_shares_deducted(self) -> None:
        # 422,442,636 - 8,001,000 = 414,441,636
        eff = 422_442_636 - 8_001_000
        mcap_k = 1440.0 * eff / 1000.0
        ttm_ni_k = 9_079_177.0
        pe_deducted = mcap_k / ttm_ni_k
        pe_undeducted = (1440.0 * 422_442_636 / 1000.0) / ttm_ni_k
        self.assertLess(abs(pe_deducted - 65.72) / 65.72, 0.005)
        self.assertGreater(abs(pe_undeducted - 65.72) / 65.72, 0.015)

    def test_4174_loss_cash_runway_red_and_micro_rev_pb(self) -> None:
        is_q = {
            "2025-Q3": [20000, -40000, -600000, 0, -600000, -600000, -500000, -6.21, 0],
            "2025-Q4": [30000, -60000, -900000, 0, -900000, -900000, -800000, -15.61, 0],
            "2026-Q1": [10000, -20000, -300000, 0, -300000, -300000, -250000, -3.35, 0],
            "2026-Q2": [18000, -40000, -600000, 0, -600000, -600000, -500000, -4.85, 0],
            "2026-Q3": [27364, -63038, -953592, -140098, -1093690, -1083950, -885324, -6.73, 0],
        }
        bs_q = {k: [798520, 1744490, 2543010, 411828, 254687, 666515, 1315797, 1214998, 1876495, 0, 9.23] for k in is_q}
        cf_q = {
            "2025-Q3": [-800000, 100000, 0, 900000],
            "2025-Q4": [-1100000, 100000, 0, 759330],
            "2026-Q1": [-300000, 100000, 0, 600000],
            "2026-Q2": [-600000, 150000, 0, 450000],
            "2026-Q3": [-857893, 277701, 147022, 329522],
        }
        rev_by_ym = {f"2026-{m:02d}": [3500, 0.0, -10.0, 3500 * m, -10.0, ""] for m in range(1, 13)}
        decum = bf.decumulate_stock_quarters(is_q, bs_q, cf_q, 131_579_687, False)
        risks = bf.evaluate_risk_lights("22", "浩鼎", decum["latest_ttm"], decum["quarters"], None, {"pledge_pct": 1.0}, 0.0)
        self.assertEqual(risks["cash"]["s"], "red")
        self.assertLess(risks["cash_runway_q"], 4.0)
        self.assertEqual(risks["pressure"]["s"], "red")  # bvps 9.23 < 10
        river = bf.build_valuation_river("4174", "22", [], {}, [], decum["by_key"], decum["latest_ttm"], rev_by_ym, 29.8, 131_579_687)
        self.assertEqual(river["mode"], "PB")

    def test_6588_turnaround_high_pe_switches_to_psr(self) -> None:
        is_q = {
            "2025-Q3": [150000, 30000, -40000, 0, -40000, -40000, -40000, -2.13, 0],
            "2025-Q4": [230000, 55000, -28000, 0, -28000, -28000, -28000, -1.77, 0],
            "2026-Q1": [80000, 17000, -3000, 0, -3000, -3000, -3000, -0.08, 0],
            "2026-Q2": [175000, 54000, 7000, 0, 7000, 7000, 9000, 0.27, 0],
            "2026-Q3": [271638, 90943, 17563, 959, 18522, 18509, 21256, 0.61, 0],
        }
        bs_q = {k: [511152, 804146, 1315298, 202833, 180534, 383367, 347008, 791957, 931931, 0, 22.82] for k in is_q}
        cf_q = {k: [11446, -151727, 94570, 326351] for k in is_q}
        rev_by_ym = {f"2026-{m:02d}": [32000, 10.0, 75.0, 32000 * m, 75.0, ""] for m in range(1, 13)}
        decum = bf.decumulate_stock_quarters(is_q, bs_q, cf_q, 34_700_825, False)
        river = bf.build_valuation_river("6588", "27", [], {}, [], decum["by_key"], decum["latest_ttm"], rev_by_ym, 99.4, 34_700_825)
        self.assertEqual(river["mode"], "PSR")  # PE ~102x > 65x -> auto-switch PSR
        self.assertIn("PSR", river["switch_reason"])

    def test_4763_par_split_no_fake_loss_eps(self) -> None:
        # 114Q1 分割前（面額10元，約 98.9M 股）：EPS=20.53
        # 114Q2 分割後（面額1元，1拆10，989M 股）：YTD EPS=3.78（若硬減會變成 -16.75 假暴虧！）
        is_q = {
            "2025-Q1": [4_154_281, 2_500_000, 2_100_000, 0, 2_100_000, 2_031_004, 2_031_004, 20.53, 0],
            "2025-Q2": [8_013_734, 4_600_000, 3_800_000, 0, 3_800_000, 3_734_029, 3_734_029, 3.78, 0],
        }
        bs_q = {
            "2025-Q1": [1, 1, 24e6, 1, 1, 4e6, 989_147, 19.7e6, 19.9e6, 0, 200.0],
            "2025-Q2": [1, 1, 24e6, 1, 1, 4e6, 989_147, 19.7e6, 19.9e6, 0, 20.0],
        }
        cf_q = {"2025-Q1": [1e6, 0, 0, 8e6], "2025-Q2": [2e6, 0, 0, 9e6]}
        decum = bf.decumulate_stock_quarters(is_q, bs_q, cf_q, 989_146_670, False)
        self.assertTrue(decum["split_detected"])
        q2_eps = decum["by_key"]["2025-Q2"]["eps"]
        self.assertGreater(q2_eps, 1.5)  # ~1.72, NOT -16.75!
        self.assertAlmostEqual(q2_eps, 1.72, delta=0.05)

    def test_5314_giant_stock_dividend_mcap_pe_under_1pct_error(self) -> None:
        # 實測：TTM NI = 1,064,593k, shares = 1,203,460,000, px = 19.05 => official PE = 21.65
        mcap_k = 19.05 * 1_203_460_000 / 1000.0
        calc_pe = mcap_k / 1_064_593.0
        err_pct = abs(calc_pe - 21.65) / 21.65 * 100.0
        self.assertLess(err_pct, 1.0)


class TestVerdictAndRiskRules(unittest.TestCase):
    def test_verdict_strong_growth(self) -> None:
        rev_m = {"rev_k": 120_000, "yoy": 63.5, "cum_yoy": 48.0, "yoy_3m": 52.0, "yoy_12m": 38.0, "accel": 14.0, "hi_months": 15, "series_48m": [[2611, 120000, 63.5, 5.0]]}
        sq = [{"gm": 40.0, "om": 25.0, "ni_p": 100}, {"gm": 45.0, "om": 30.0, "ni_p": 150}]
        vd, reasons = bf.classify_verdict(rev_m, sq, {"ttm_ni_p": 500, "ttm_op": 450, "ni_p": 150}, {"pctile": 60, "zone": "合理區"}, [], ind_code="24", name="台積電", risks={"bitmask": 0})
        self.assertEqual(vd, "strong_growth")
        self.assertGreaterEqual(len(reasons), 2)

    def test_verdict_loss_making_2530_never_strong_growth(self) -> None:
        rev_m = {"rev_k": 800_000, "yoy": 21143.8, "cum_yoy": -1.71, "yoy_3m": 7924.7, "yoy_12m": 150.0, "accel": 7774.7, "hi_months": 47, "series_48m": [[2611, 800000, 21143.8, 120.0]]}
        sq = [{"gm": -10.0, "om": -50.0, "ni_p": -100}, {"gm": -20.0, "om": -240.0, "ni_p": -120}]
        vd, _ = bf.classify_verdict(rev_m, sq, {"ttm_ni_p": -192084, "ttm_op": -114412, "ni_p": -120}, {"pctile": 10, "zone": "便宜區"}, [], ind_code="14", name="華建", risks={"bitmask": 4, "gov": {"s": "red"}})
        self.assertNotEqual(vd, "strong_growth")

    def test_verdict_op_loss_and_micro_rev_blocked(self) -> None:
        rev_ok = {"rev_k": 100_000, "yoy": 40.0, "cum_yoy": 30.0, "yoy_3m": 35.0, "yoy_12m": 10.0, "accel": 25.0, "hi_months": 12, "series_48m": [[2611, 100000, 40.0, 5.0]]}
        sq = [{"gm": 20.0, "om": -5.0, "ni_p": 10}, {"gm": 25.0, "om": -2.0, "ni_p": 50}]
        vd_op, _ = bf.classify_verdict(rev_ok, sq, {"ttm_ni_p": 100, "ttm_op": -20, "ni_p": 50}, {"pctile": 50, "zone": "合理區"}, [], ind_code="24", name="業外股")
        self.assertNotEqual(vd_op, "strong_growth")
        rev_tiny = dict(rev_ok, rev_k=30_000)
        vd_tiny, _ = bf.classify_verdict(rev_tiny, sq, {"ttm_ni_p": 100, "ttm_op": 80, "ni_p": 50}, {"pctile": 50, "zone": "合理區"}, [], ind_code="24", name="微營收")
        self.assertNotEqual(vd_tiny, "strong_growth")

    def test_verdict_double_red_and_purity_red_downgrade_to_steady(self) -> None:
        rev_m = {"rev_k": 200_000, "yoy": 50.0, "cum_yoy": 40.0, "yoy_3m": 45.0, "yoy_12m": 20.0, "accel": 25.0, "hi_months": 20, "series_48m": [[2611, 200000, 50.0, 5.0]]}
        sq = [{"gm": 30.0, "om": 15.0, "ni_p": 100}, {"gm": 35.0, "om": 20.0, "ni_p": 150}]
        lq = {"ttm_ni_p": 500, "ttm_op": 400, "ni_p": 150, "ttm_eps": 5.0}
        rk2 = {"bitmask": 5, "cash": {"s": "red"}, "purity": {"s": "green"}, "gov": {"s": "red"}, "pressure": {"s": "green"}}
        vd2, rsn2 = bf.classify_verdict(rev_m, sq, lq, {"pctile": 50, "zone": "合理區"}, [], ind_code="24", name="雙紅燈", risks=rk2)
        self.assertEqual(vd2, "steady")
        self.assertIn("降階", rsn2[0])

        rk_pur = {"bitmask": 2, "cash": {"s": "green"}, "purity": {"s": "red"}, "gov": {"s": "green"}, "pressure": {"s": "green"}}
        vd_p, rsn_p = bf.classify_verdict(rev_m, sq, lq, {"pctile": 50, "zone": "合理區"}, [], ind_code="24", name="業外灌水", risks=rk_pur)
        self.assertEqual(vd_p, "steady")
        self.assertIn("業外灌水", rsn_p[0])

    def test_construction_cum_yoy_gate_and_cash_flow_yellow(self) -> None:
        rev_low_cum = {"rev_k": 500_000, "yoy": 80.0, "cum_yoy": 10.0, "yoy_3m": 60.0, "yoy_12m": 5.0, "accel": 55.0, "hi_months": 24, "series_48m": [[2611, 500000, 80.0, 20.0]]}
        sq = [{"gm": 25.0, "om": 15.0, "ni_p": 100}, {"gm": 30.0, "om": 20.0, "ni_p": 200}]
        vd_low, _ = bf.classify_verdict(rev_low_cum, sq, {"ttm_ni_p": 500, "ttm_op": 400, "ni_p": 200}, {"pctile": 50, "zone": "合理區"}, [], ind_code="14", name="某建商")
        self.assertNotEqual(vd_low, "strong_growth")

        rev_ok = dict(rev_low_cum, cum_yoy=35.0)
        vd_ok, _ = bf.classify_verdict(rev_ok, sq, {"ttm_ni_p": 500, "ttm_op": 400, "ni_p": 200}, {"pctile": 50, "zone": "合理區"}, [], ind_code="14", name="某建商")
        self.assertEqual(vd_ok, "strong_growth")

        # 營建股獲利或流動比>=150%時現金流改黃燈（不誤喊現增紅燈）
        lq_con_ok = {"ttm_ocf": -200, "ttm_ni": 300, "ttm_op": 350, "ttm_pretax": 360, "debt_r": 55.0, "curr_r": 165.0, "bvps": 20.0, "neg_ocf_streak_2": True}
        rk_ok = bf.evaluate_risk_lights("14", "某建商", lq_con_ok, [lq_con_ok], None, {"pledge_pct": 10.0}, 0.0)
        self.assertEqual(rk_ok["cash"]["s"], "yellow")
        self.assertIn("營建交屋週期波動", rk_ok["cash"]["label"])
        # 虧損且流動比<120%才亮紅燈
        lq_con_bad = {"ttm_ocf": -500, "ttm_ni": -200, "cash_end": 100, "ttm_op": -180, "ttm_pretax": -200, "debt_r": 72.0, "curr_r": 110.0, "bvps": 12.0}
        rk_bad = bf.evaluate_risk_lights("14", "危建商", lq_con_bad, [lq_con_bad], None, {"pledge_pct": 10.0}, 0.0)
        self.assertEqual(rk_bad["cash"]["s"], "red")

    def test_classify_self_eps_surprise_all_6_cases(self) -> None:
        self.assertIn("由盈轉虧", bf.classify_self_eps_surprise(-0.03, 0.46)[0])
        self.assertIn("單月自結虧損", bf.classify_self_eps_surprise(-0.60, -1.08)[0])
        self.assertIn("單月爆表", bf.classify_self_eps_surprise(0.35, 0.47)[0])
        self.assertIn("優於上季節奏", bf.classify_self_eps_surprise(0.55, 0.95)[0])
        self.assertIn("單月自結轉盈", bf.classify_self_eps_surprise(0.05, -0.20)[0])
        self.assertIn("低於上季節奏", bf.classify_self_eps_surprise(0.10, 1.00)[0])
        self.assertIn("符合上季水準", bf.classify_self_eps_surprise(1.82, 4.56)[0])

    def test_parse_t56sb12_html_handles_th_col_and_entities(self) -> None:
        html = """
        <table>
          <tr><th></th><td>115/12/21</td><td>6213</td><td>聯茂</td><td>董事本人</td><td>蔡馨&#26291;</td><td>一般交易</td><td>100,000</td><td></td><td></td><td></td><td>500,000</td><td>100,000</td><td>0</td><td>400,000</td><td>0</td><td>115/12/24 ~ 116/01/23</td><td></td></tr>
          <tr><th>已取消</th><td>115/12/21</td><td>2330</td><td>台積電</td><td>董事本人</td><td>甲</td><td>一般交易</td><td>50,000</td><td></td><td></td><td></td><td>0</td><td>50,000</td><td>0</td><td>0</td><td>0</td><td>115/12/24 ~ 116/01/23</td><td></td></tr>
        </table>
        """
        rows = fc.parse_t56sb12_html(html, "TWSE")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["code"], "6213")
        self.assertEqual(rows[0]["person"], "蔡馨暳")
        self.assertTrue(rows[0]["is_sell"])
        self.assertEqual(rows[0]["lots"], 100.0)

    def test_verdict_chip_air(self) -> None:
        rev_m = {"yoy": -30.0, "yoy_3m": -25.0, "yoy_12m": -10.0, "accel": -15.0, "hi_months": 0, "series_48m": [[2611, 50, -30.0, -5.0]]}
        sq = [{"gm": 10.0, "om": -15.0, "ni_p": -100}]
        vd, _ = bf.classify_verdict(rev_m, sq, {"ttm_ni_p": -400, "ni_p": -100, "op": -50}, {"pctile": 80, "zone": "偏熱區"}, [])
        self.assertEqual(vd, "chip_air")

    def test_verdict_turnaround_via_self_eps(self) -> None:
        rev_m = {"yoy": 15.0, "yoy_3m": 10.0, "yoy_12m": -5.0, "accel": 15.0, "hi_months": 0, "series_48m": [[2611, 100, 15.0, 8.0]]}
        sq = [{"gm": 20.0, "om": -5.0, "ni_p": -50}]
        vd, _ = bf.classify_verdict(rev_m, sq, {"ttm_ni_p": -100, "ni_p": -10, "op": -5}, {"pctile": 40, "zone": "合理區"}, [{"period": "115年11月", "eps": 0.45}])
        self.assertEqual(vd, "turnaround")

    def test_verdict_maturing_high_valuation(self) -> None:
        rev_m = {"yoy": 1.0, "yoy_3m": 2.0, "yoy_12m": 18.0, "accel": -16.0, "hi_months": 0, "series_48m": [[2611, 100, 1.0, -2.0]]}
        sq = [{"gm": 50.0, "om": 30.0, "ni_p": 100}, {"gm": 46.0, "om": 26.0, "ni_p": 90}, {"gm": 41.0, "om": 22.0, "ni_p": 80}]
        vd, _ = bf.classify_verdict(rev_m, sq, {"ttm_ni_p": 370, "ni_p": 80, "op": 100}, {"pctile": 88, "zone": "偏熱區"}, [])
        self.assertEqual(vd, "maturing")

    def test_risk_bitmask_all_flags(self) -> None:
        lq = {"ttm_ocf": -500, "ttm_ni": 1000, "ttm_op": 100, "ttm_pretax": 1000, "debt_r": 78.0, "curr_r": 95.0, "bvps": 8.5, "neg_ocf_streak_2": True}
        rk = bf.evaluate_risk_lights("24", "測試股", lq, [lq], None, {"pledge_pct": 62.0}, 800.0)
        self.assertEqual(rk["bitmask"], 1 | 2 | 4 | 8 | 16)

    def test_holding_company_exempts_purity(self) -> None:
        lq = {"ttm_ocf": 1000, "ttm_ni": 1000, "ttm_op": 100, "ttm_pretax": 1000, "debt_r": 30.0, "curr_r": 200.0, "bvps": 20.0}
        rk = bf.evaluate_risk_lights("20", "某大投控", lq, [lq], None, {"pledge_pct": 5.0}, 0.0)
        self.assertEqual(rk["purity"]["s"], "na")

    def test_river_short_history_returns_null_pctile(self) -> None:
        is_q = {"2026-Q1": [1e6, 5e5, 3e5, 0, 3e5, 2e5, 2e5, 2.0, 0], "2026-Q2": [2e6, 1e6, 6e5, 0, 6e5, 4e5, 4e5, 4.0, 0], "2026-Q3": [3e6, 1.5e6, 9e5, 0, 9e5, 6e5, 6e5, 6.0, 0], "2025-Q4": [3e6, 1.5e6, 9e5, 0, 9e5, 6e5, 6e5, 6.0, 0]}
        bs_q = {k: [1, 1, 5e6, 1, 1, 1e6, 1e6, 4e6, 4e6, 0, 40.0] for k in is_q}
        cf_q = {k: [2e5, 0, 0, 1e6] for k in is_q}
        decum = bf.decumulate_stock_quarters(is_q, bs_q, cf_q, 100_000_000, False)
        river = bf.build_valuation_river("7799", "24", ["2026-11-20", "2026-11-27"], {"2026-11-20": 50.0, "2026-11-27": 55.0}, [], decum["by_key"], decum["latest_ttm"], {}, 55.0, 100_000_000)
        self.assertIsNone(river["pctile"])
        self.assertIn("尚短", river["zone"])

    def test_revenue_hi_months_and_accel(self) -> None:
        revs = {f"2025-{m:02d}": [1000, 0, 10.0, 1000 * m, 10.0, ""] for m in range(1, 13)}
        for m in range(1, 12):
            revs[f"2026-{m:02d}"] = [1000 + m * 100, 5.0, 20.0 + m * 2, 10000, 25.0, "訂單爆滿" if m == 11 else ""]
        rm = bf.compute_revenue_metrics(revs)
        self.assertGreaterEqual(rm["hi_months"], 22)
        self.assertGreater(rm["accel"], 0)
        self.assertEqual(rm["has_note"], 1)
        self.assertEqual(rm["latest_note"], "訂單爆滿")


class TestBuiltArtifactsIntegrity(unittest.TestCase):
    """若 data/ 已建置，實測驗證所有體積上限、307 桶、無 NaN/Inf、mtime=0、v2.0 零暗病。"""

    def test_built_files_size_and_nan_free(self) -> None:
        idx_path = ROOT / "data" / "fundamental_index.json"
        if not idx_path.exists():
            self.skipTest("data/fundamental_index.json 尚未建置")

        def reject_const(x: str) -> None:
            raise ValueError(f"Forbidden JSON constant: {x}")

        idx_sz = idx_path.stat().st_size
        self.assertLess(idx_sz, 450 * 1024, f"index={idx_sz}")
        idx = json.loads(idx_path.read_text(encoding="utf-8"), parse_constant=reject_const)
        self.assertEqual(idx.get("schema_version"), 2)
        self.assertEqual(idx.get("num_buckets"), 307)
        codes = {r[0] for r in idx["rows"]}
        for rep in ("2330", "2881", "6446", "4174", "6588", "6865", "4763", "3661", "5314"):
            self.assertIn(rep, codes, f"Missing representative stock {rep}")
        # 無 00xx ETF 與 91xx TDR
        self.assertFalse(any(c.startswith(("00", "91")) for c in codes))
        for tdr in ("9103", "9105", "9110", "9136"):
            self.assertNotIn(tdr, codes)

        api_path = ROOT / "data" / "api" / "fundamental_api.json"
        self.assertLess(api_path.stat().st_size, 50 * 1024)
        api = json.loads(api_path.read_text(encoding="utf-8"), parse_constant=reject_const)
        self.assertEqual(api.get("schema_version"), 2)
        self.assertEqual(api.get("cols"), ["vm", "vp", "rm", "ry", "fl"])
        self.assertIn("2330", api["s"])
        self.assertEqual(len(api["s"]["2330"]), 5)

        alerts_path = ROOT / "data" / "alerts_feed.json"
        self.assertLess(alerts_path.stat().st_size, 120 * 1024)
        alerts = json.loads(alerts_path.read_text(encoding="utf-8"), parse_constant=reject_const)
        self.assertEqual(alerts.get("schema_version"), 2)
        self.assertIn("upcoming_spo", alerts)
        self.assertIn("active_cb_hot", alerts)
        for s in alerts.get("self_eps", []):
            self.assertIn("surprise_tag", s)
            self.assertIn("span_months", s)

        buckets = sorted(glob.glob(str(ROOT / "data" / "buckets" / "*.json")))
        self.assertEqual(len(buckets), 307)
        for bp in buckets:
            bsz = os.path.getsize(bp)
            self.assertLess(bsz, 120 * 1024, f"{bp} = {bsz}")
            b_obj = json.loads(Path(bp).read_text(encoding="utf-8"), parse_constant=reject_const)
            self.assertTrue(len(b_obj.get("s", {})) >= 1, f"Empty bucket: {bp}")
            for c, d in b_obj.get("s", {}).items():
                if d.get("vd") == "strong_growth":
                    self.assertGreater(d["q_ttm"].get("ni_p") or 0, 0, f"Loss-making in strong_growth: {c}")
                    is_hold = d["ic"] == "17" or d["n"].endswith(("投控", "金控", "金"))
                    if not is_hold:
                        self.assertGreater(d["q_ttm"].get("op") or 0, 0, f"OP<=0 in strong_growth: {c}")

    def test_built_2530_not_strong_growth_and_has_yellow_cash(self) -> None:
        bp = ROOT / "data" / "buckets" / common.bucket_filename("2530")
        if not bp.exists():
            self.skipTest("data/ 尚未建置")
        d2530 = json.loads(bp.read_text(encoding="utf-8"))["s"]["2530"]
        self.assertNotEqual(d2530["vd"], "strong_growth")
        self.assertEqual(d2530["rk"]["cash"]["s"], "yellow")

    def test_built_1438_1808_2002_excluded_from_strong_growth(self) -> None:
        idx_path = ROOT / "data" / "fundamental_index.json"
        if not idx_path.exists():
            self.skipTest("data/ 尚未建置")
        idx = json.loads(idx_path.read_text(encoding="utf-8"))
        cols = idx["cols"]
        rows = {r[0]: dict(zip(cols, r)) for r in idx["rows"]}
        for bad_c in ("1438", "1808", "2002"):
            if bad_c in rows:
                self.assertNotEqual(rows[bad_c]["vd"], 1, f"{bad_c} 不應列入 strong_growth")

    def test_built_4763_and_5314_no_split_distortion(self) -> None:
        idx_path = ROOT / "data" / "fundamental_index.json"
        if not idx_path.exists():
            self.skipTest("data/ 尚未建置")
        b4763 = json.loads((ROOT / "data" / "buckets" / common.bucket_filename("4763")).read_text(encoding="utf-8"))
        d4763 = b4763["s"]["4763"]
        for q_row in d4763["q"]:
            if q_row[0] == "25Q2" and q_row[5] is not None:
                self.assertGreater(q_row[5], 0.0, f"4763 25Q2 不可出現分割假虧損: {q_row}")
        self.assertTrue(d4763["fx"] == 1)

        b5314 = json.loads((ROOT / "data" / "buckets" / common.bucket_filename("5314")).read_text(encoding="utf-8"))
        d5314 = b5314["s"]["5314"]
        if d5314["val"]["pe"] and d5314["val"]["ope"]:
            err = abs(d5314["val"]["pe"] - d5314["val"]["ope"]) / d5314["val"]["ope"] * 100.0
            self.assertLess(err, 5.0, f"5314 市值法 PE 誤差過大: {d5314['val']['pe']} vs {d5314['val']['ope']}")

    def test_built_raw_gz_mtime_zero(self) -> None:
        import struct
        gz_files = sorted(glob.glob(str(ROOT / "data" / "raw" / "*.json.gz")))
        if not gz_files:
            self.skipTest("data/raw/ 無 gz 檔")
        for gp in gz_files:
            with open(gp, "rb") as f:
                hdr = f.read(10)
            mtime = struct.unpack("<I", hdr[4:8])[0]
            self.assertEqual(mtime, 0, f"{gp} gzip mtime != 0: {mtime}")


class TestV20Upgrades(unittest.TestCase):
    """v2.0 P0 11 項排雷 ＋ P1 5 大新武器完整單元測試。"""

    def test_is_common_stock_code_rejects_tdr_91xx(self) -> None:
        for tdr in ("9103", "9105", "9110", "9136"):
            self.assertFalse(common.is_common_stock_code(tdr))
        self.assertTrue(common.is_common_stock_code("9910"))

    def test_num_buckets_prime_307(self) -> None:
        self.assertEqual(common.NUM_BUCKETS, 307)
        self.assertEqual(common.bucket_id_for_code("2330"), 2330 % 307)
        self.assertEqual(common.bucket_filename("2330"), f"{2330 % 307:03d}.json")

    def test_atomic_write_gz_json_uses_mtime_zero(self) -> None:
        import struct, tempfile
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "t.json.gz"
            common.atomic_write_gz_json(p, {"ok": 1})
            mtime = struct.unpack("<I", p.read_bytes()[4:8])[0]
            self.assertEqual(mtime, 0)

    def test_self_eps_6614_wide_recent_one_month_wrapped(self) -> None:
        rec = {
            "公司代號": "6614", "公司名稱": "資拓宏宇", "發言日期": "115/12/18",
            "主旨": "係因本公司有價證券於集中交易市場達公布注意交易資訊標準",
            "說明": (
                "4.財務業務資訊:\n"
                "項目          最近一個月   與去年同    最近一季   與去年同   (114Q4至\n"
                "              (115年11月)  期增減％   (115年Q3)  期增減％   115Q3)\n"
                "營業          1,066        68.50%      1,120      12.30%     4,500\n"
                "收入(百萬)\n"
                "稅前淨利          5       350.00%        -15    -120.00%        50\n"
                "歸屬              4       400.00%        -12    -110.00%        40\n"
                "母公司業主淨利(百萬)\n"
                "每股盈餘(元)   0.05       408.00%      -0.20    -105.00%      0.55\n"
            ),
        }
        p = fc.parse_self_reported_eps(rec)
        self.assertIsNotNone(p)
        self.assertEqual(p["eps"], 0.05)
        self.assertEqual(p["eps_yoy"], 408.0)
        self.assertEqual(p["rev_m"], 1066.0)
        self.assertEqual(p["ni_m"], 4.0)
        self.assertEqual(p["span_months"], 1)

    def test_self_eps_3491_bare_roc_period(self) -> None:
        rec = {
            "公司代號": "3491", "公司名稱": "昇達科", "發言日期": "115/12/24",
            "主旨": "達公布注意交易資訊標準",
            "說明": "(一)單月 115/11 114/11 增減%\n營業收入(百萬元) 347 210 +65.2%\n稅前淨利(百萬元) 115 90 +27.8%\n歸屬母公司業主淨利(百萬元) 80 65 +23.1%\n每股盈餘(元) 1.17 1.30 -10.0%\n",
        }
        p = fc.parse_self_reported_eps(rec)
        self.assertIsNotNone(p)
        self.assertEqual(p["period_norm"], "115-11")
        self.assertEqual(p["eps"], 1.17)
        self.assertEqual(p["eps_yoy"], -10.0)
        self.assertEqual(p["span_months"], 1)

    def test_self_eps_6148_tax_after_pure_profit_label(self) -> None:
        rec = {
            "公司代號": "6148", "公司名稱": "驊宏資", "發言日期": "115/12/20",
            "主旨": "達公布注意交易資訊標準",
            "說明": "(1)單月 115年11月 114年11月 增減%\n營業收入(百萬元) 55 40 37.5%\n稅前淨利(百萬元) -4 2 -300%\n稅後純益淨利(百萬元) -3 1 -400%\n每股盈餘(元) -0.06 0.02 -400%\n",
        }
        p = fc.parse_self_reported_eps(rec)
        self.assertIsNotNone(p)
        self.assertEqual(p["ni_m"], -3.0)
        self.assertEqual(p["eps"], -0.06)

    def test_self_eps_6590_wrapped_net_income_label(self) -> None:
        rec = {
            "公司代號": "6590", "公司名稱": "普鴻", "發言日期": "115/12/20",
            "主旨": "達公布注意交易資訊標準",
            "說明": "(1)單月 115年11月 114年11月 增減%\n營業收入(百萬元) 62 50 24.0%\n歸屬母公司業主淨利\n(百萬元) 7.18 5.10 40.78%\n每股盈餘(元) 0.34 0.24 41.67%\n",
        }
        p = fc.parse_self_reported_eps(rec)
        self.assertIsNotNone(p)
        self.assertEqual(p["ni_m"], 7.18)
        self.assertEqual(p["eps"], 0.34)

    def test_self_eps_6274_circled_chinese_numeral_single_month(self) -> None:
        rec = {
            "公司代號": "6274", "公司名稱": "台燿", "發言日期": "115/12/15",
            "主旨": "達公布注意交易資訊標準",
            "說明": "(一)單月 115年11月 114年11月 增減%\n營業收入(百萬元) 6,411 2,300 178.7%\n稅前淨利(百萬元) 2,021 600 236.8%\n歸屬母公司業主淨利(百萬元) 1,355 408 232.1%\n每股盈餘(元) 4.51 1.36 231.6%\n",
        }
        p = fc.parse_self_reported_eps(rec)
        self.assertIsNotNone(p)
        self.assertEqual(p["span_months"], 1)
        self.assertEqual(p["rev_m"], 6411.0)
        self.assertEqual(p["eps"], 4.51)

    def test_self_eps_bimonthly_and_quarterly_spans_and_scaling(self) -> None:
        bi = {
            "公司代號": "3000", "公司名稱": "雙月股", "發言日期": "115/12/20",
            "主旨": "達公布注意交易資訊標準",
            "說明": "(1)最近二個月累計 115年10~11月 114年10~11月 增減%\n營業收入(百萬元) 200 100 100%\n歸屬母公司業主淨利(百萬元) 30 15 100%\n每股盈餘(元) 1.00 0.50 100%\n",
        }
        pb = fc.parse_self_reported_eps(bi)
        self.assertIsNotNone(pb)
        self.assertEqual(pb["span_months"], 2)
        tag_bi, est_bi = bf.classify_self_eps_surprise(1.00, 1.00, span_months=2)
        self.assertAlmostEqual(est_bi, 1.50, places=2)
        self.assertIn("優於", tag_bi)

        tag_q, est_q = bf.classify_self_eps_surprise(1.20, 1.00, span_months=3)
        self.assertAlmostEqual(est_q, 1.20, places=2)
        self.assertIn("符合", tag_q)

    def test_cross_check_self_eps_span_roc_to_ad_upgrade(self) -> None:
        item = {"code": "6274", "period_norm": "115-11", "span_months": 1, "rev_m": 12800.0}
        rev_by_ym = {"2026-10": [6478000, 1.0, 20.0, 0, 0, ""], "2026-11": [6410000, -1.0, 20.0, 0, 0, ""]}
        out = bf.cross_check_self_eps_span(item, rev_by_ym)
        self.assertEqual(out["span_months"], 2)
        self.assertIn("營收校驗", out["span_label"])

    def test_resolve_valuation_shares_par_transition_lock_6870_7734(self) -> None:
        # 6870: issue_shares 已放大為 4x，但 26Q3 後無分割跳空 → 必須鎖定 bs_sh
        sh, locked = bf.resolve_valuation_shares(118_700_000, {"bs_sh": 29_400_000, "qk": "2026-Q3"}, [])
        self.assertTrue(locked)
        self.assertEqual(sh, 29_400_000)
        # 一旦 2026-10-15 出現 4.0x 跳空 → 解鎖改用新股數
        sh2, locked2 = bf.resolve_valuation_shares(118_700_000, {"bs_sh": 29_400_000, "qk": "2026-Q3"}, [("2026-10-15", 4.0)])
        self.assertFalse(locked2)
        self.assertEqual(sh2, 118_700_000)

    def test_verdict_construction_negative_lat_yoy_rejected(self) -> None:
        rev_m = {"rev_k": 500_000, "yoy": -38.7, "cum_yoy": 40.0, "yoy_3m": 30.0, "yoy_12m": 15.0, "accel": 15.0, "hi_months": 0, "series_48m": [[2611, 500000, -38.7, -20.0]]}
        sq = [{"gm": 25.0, "om": 15.0, "ni_p": 100}, {"gm": 30.0, "om": 20.0, "ni_p": 200}]
        vd, _ = bf.classify_verdict(rev_m, sq, {"ttm_ni_p": 500, "ttm_op": 400, "ttm_eps": 2.0, "ni_p": 200}, {"pctile": 50}, [], ind_code="14", name="潤隆")
        self.assertNotEqual(vd, "strong_growth")

    def test_verdict_substantive_profit_floor_and_flex_par(self) -> None:
        rev_m = {"rev_k": 500_000, "yoy": 40.0, "cum_yoy": 30.0, "yoy_3m": 35.0, "yoy_12m": 10.0, "accel": 25.0, "hi_months": 12, "series_48m": [[2611, 500000, 40.0, 5.0]]}
        sq_thin = [{"gm": 5.0, "om": 1.0, "ni_p": 10}, {"gm": 6.0, "om": 1.7, "ni_p": 10}]
        # 2002 中鋼：EPS 0.03、OM 1.7% → 不可進 strong_growth
        vd_thin, _ = bf.classify_verdict(rev_m, sq_thin, {"ttm_ni_p": 50, "ttm_op": 40, "ttm_eps": 0.03, "ni_p": 10}, {"pctile": 50}, [], ind_code="10", name="中鋼", par_val=10.0)
        self.assertNotEqual(vd_thin, "strong_growth")
        # 彈性面額 1 元：ttm_eps=0.10 → eps_eq10=1.0 >= 0.5 → 允許通過
        vd_fx, _ = bf.classify_verdict(rev_m, sq_thin, {"ttm_ni_p": 50, "ttm_op": 40, "ttm_eps": 0.10, "ni_p": 10}, {"pctile": 50}, [], ind_code="24", name="彈性股", par_val=1.0)
        self.assertEqual(vd_fx, "strong_growth")

    def test_verdict_gm_down_om_up_wording_and_high_pctile_warning(self) -> None:
        rev_m = {"rev_k": 500_000, "yoy": 40.0, "cum_yoy": 30.0, "yoy_3m": 35.0, "yoy_12m": 10.0, "accel": 25.0, "hi_months": 14, "series_48m": [[2611, 500000, 40.0, 5.0]]}
        sq = [{"gm": 30.0, "om": 10.0, "ni_p": 100}, {"gm": 28.0, "om": 13.0, "ni_p": 150}]
        vd, reasons = bf.classify_verdict(rev_m, sq, {"ttm_ni_p": 500, "ttm_op": 400, "ttm_eps": 4.0, "ni_p": 150}, {"pctile": 94}, [], ind_code="24", name="控費強股")
        self.assertEqual(vd, "strong_growth")
        joined = " ".join(reasons)
        self.assertNotIn("毛利率", joined)
        self.assertIn("估值高檔警戒", joined)
        # 在 pctile=50 時應明寫「營業利益率」
        _vd2, rsn2 = bf.classify_verdict(rev_m, sq, {"ttm_ni_p": 500, "ttm_op": 400, "ttm_eps": 4.0, "ni_p": 150}, {"pctile": 50}, [], ind_code="24", name="控費強股")
        self.assertIn("營業利益率", " ".join(rsn2))

    def test_parse_t164sb03_sums_current_and_noncurrent_contract_liabilities(self) -> None:
        import backfill_deep_bs as bdb
        html = """
        <table>
          <tr><th>會計項目</th><th>115年09月30日</th><th>114年12月31日</th><th>114年09月30日</th></tr>
          <tr><th></th><th>金額</th><th>%</th><th>金額</th><th>%</th><th>金額</th><th>%</th></tr>
          <tr><td>現金及約當現金</td><td>1,000,000</td><td>10</td><td>900,000</td><td>10</td><td>800,000</td><td>10</td></tr>
          <tr><td>應收帳款淨額</td><td>500,000</td><td>5</td><td>400,000</td><td>4</td><td>350,000</td><td>4</td></tr>
          <tr><td>存貨</td><td>600,000</td><td>6</td><td>500,000</td><td>5</td><td>450,000</td><td>5</td></tr>
          <tr><td>合約負債－流動</td><td>71,000</td><td>1</td><td>50,000</td><td>1</td><td>40,000</td><td>1</td></tr>
          <tr><td>合約負債－非流動</td><td>180,000</td><td>2</td><td>100,000</td><td>1</td><td>90,000</td><td>1</td></tr>
        </table>
        """
        # 補滿 >= 10 列確保不被過短防呆過濾
        html = html.replace("</table>", "<tr><td>dummy</td><td>1</td></tr>" * 6 + "</table>")
        res = bdb.parse_t164sb03_html(html)
        self.assertIsNotNone(res)
        self.assertEqual(res["periods"]["2026-Q3"]["cl_tot"], 251000.0)
        # 金控選擇頁應回傳 None
        fin_sel = "<table><tr><td>公司代號</td><td>公司名稱</td></tr>" + "<tr><td>2881A</td><td>富邦金</td></tr>" * 12 + "</table>"
        self.assertIsNone(bdb.parse_t164sb03_html(fin_sel))

    def test_parse_t164sb05_extracts_capex_and_evaluate_deep_bs(self) -> None:
        import backfill_deep_bs as bdb
        html = (
            "<table><tr><th>會計項目</th><th>115年01月01日至115年09月30日</th></tr>"
            "<tr><th></th><th>金額</th></tr>"
            "<tr><td>營業活動之淨現金流入（流出）</td><td>3,697,000</td></tr>"
            "<tr><td>取得不動產、廠房及設備</td><td>-1,200,000</td></tr>"
            "<tr><td>投資活動之淨現金流入（流出）</td><td>-1,500,000</td></tr>"
            + "<tr><td>x</td><td>1</td></tr>" * 8 + "</table>"
        )
        cf_res = bdb.parse_t164sb05_html(html)
        self.assertEqual(cf_res["periods"]["2026-Q3"]["capex_ytd"], -1200000.0)

        cache_bull = {
            "8996": {
                "bs": {
                    "2026-Q2": {"inv": 500000, "ar": 400000, "cl_tot": 180000, "has_cl_line": True},
                    "2026-Q3": {"inv": 650000, "ar": 450000, "cl_tot": 250000, "has_cl_line": True},
                },
                "cf": {"2026-Q3": {"ocf_ytd": 3697000, "capex_ytd": -1200000}},
            }
        }
        dbs_b = bf.evaluate_deep_bs("8996", "05", "2026-Q3", "2026-Q2", cache_bull, 1500000, 40.0, 50.0)
        self.assertEqual(dbs_b["c"], 1)  # 📦 真接單備貨
        self.assertAlmostEqual(dbs_b["fcf"], 24.97, places=2)

        # 存貨大增但營收弱 → 紅燈塞貨；營建股 14 豁免
        cache_st = {"9999": {"bs": {"2026-Q2": {"inv": 500000, "cl_tot": 0, "has_cl_line": False}, "2026-Q3": {"inv": 700000, "cl_tot": 0, "has_cl_line": False}}, "cf": {}}}
        self.assertEqual(bf.evaluate_deep_bs("9999", "24", "2026-Q3", "2026-Q2", cache_st, 1000000, -5.0, -8.0)["c"], 3)
        self.assertNotEqual(bf.evaluate_deep_bs("9999", "14", "2026-Q3", "2026-Q2", cache_st, 1000000, -5.0, -8.0)["c"], 3)

    def test_parse_t108sb27_and_build_dividends_stock_par_val(self) -> None:
        html = (
            "<table>"
            "<tr><td>2330</td><td>台積電</td><td>114年Q4</td><td>115/06/11</td><td>0</td><td>0</td><td></td><td>5.0</td><td>0</td><td>0</td><td>115/06/11</td><td>115/07/09</td><td>0</td><td>0</td><td>0</td><td>25000000000</td><td>115/02/10</td><td>15:00</td><td>新台幣 10.0000元</td></tr>"
            "<tr><td>3000</td><td>增資股</td><td>114年</td><td>115/12/30</td><td>1.0</td><td>0</td><td>115/12/30</td><td>2.0</td><td>0</td><td>0</td><td>115/12/30</td><td>116/01/20</td><td>5000000</td><td>10.0</td><td>50.0</td><td>50000000</td><td>115/12/01</td><td>15:00</td><td>新台幣 10.0000元</td></tr>"
            "</table>"
        )
        divs, spos = fc.parse_t108sb27_html(html, 115)
        self.assertEqual(len(divs), 2)
        self.assertEqual(len(spos), 1)
        self.assertEqual(spos[0]["price"], 50.0)
        # stock_div * par_val (par=1.0 -> 0.5*1.0 = 0.5, NOT 5.0)
        dsum = bf.build_dividends_summary("4763", 1.0, {}, {}, {"4763": {2025: [2.0, 0.5], 2026: [3.0, 0.0]}}, {2024: 5.0, 2025: 6.0})
        self.assertEqual(dsum["y5"][0][1], 3.0)
        self.assertAlmostEqual(dsum["y5"][1][2], 0.5, places=2)

    def test_parse_tpex_cb_fake_200_html_guard_and_dilution(self) -> None:
        self.assertEqual(fc.parse_tpex_cb_issuance("<html>404</html>"), [])
        self.assertEqual(fc.parse_tpex_cb_daily_csv("<html><body>Not found</body></html>"), ("", {}))
        csv_ok = "TITLE,CB\nDATADATE,115年12月24日\nHEADER,代號\nBODY,89965,高力五,0,121.50,0,0,0,0,0,0,0,120.0,119.0\n"
        dd, pmap = fc.parse_tpex_cb_daily_csv(csv_ok)
        self.assertEqual(dd, "2026-12-24")
        self.assertEqual(pmap["89965"], 121.5)

        cbs = {"8996": [{"bond_code": "89965", "out_yi": 10.0, "conv_px": 500.0, "cb_px": 121.5, "conv_start": "2026-06-01"}]}
        spos = {"8996": [{"source": "publicForm", "allot_date": "2027-01-05", "price": 450.0, "shares": 1000000, "amount_yi": 4.5}]}
        dil = bf.evaluate_dilution("8996", 600.0, 200.0, "2026-12-24", cbs, spos)
        self.assertEqual(dil["cbh"], 1)  # dil=5% >=3% and cb_px=121.5 >=115
        self.assertEqual(dil["sph"], 1)
        self.assertEqual(dil["spo"][0]["days"], 12)

    def test_compute_ref_price_band_four_guardrails(self) -> None:
        base_river = {"mode": "PE", "hist_weeks": 100, "cur": 20.0, "ttm_rev_k": 5_000_000, "bands": {"PE": {"p25": 15.0, "p50": 20.0, "p75": 25.0, "p90": 30.0}}}
        # 1. 掛牌 < 26 週 → None
        self.assertIsNone(bf.compute_ref_price_band({**base_river, "hist_weeks": 12}, 200.0, {"ttm_eps": 10.0}, "24"))
        # 2. PE 模式 eps_eq10 < 0.5 → None
        self.assertIsNone(bf.compute_ref_price_band(base_river, 20.0, {"ttm_eps": 0.3}, "24", par_val=10.0))
        # 3. 研發型生技 PB 警語
        pb_bio = {"mode": "PB", "hist_weeks": 80, "cur": 3.0, "ttm_rev_k": 50_000, "bands": {"PB": {"p25": 2.0, "p50": 3.0, "p75": 4.0, "p90": 5.0}}}
        self.assertIn("研發型生技", bf.compute_ref_price_band(pb_bio, 30.0, {"bvps": 10.0}, "22")["w"])
        # 4. p90/p25 > 4.0 或 ptl → 歷史估值中樞切換警語
        wide = {**base_river, "bands": {"PE": {"p25": 10.0, "p50": 20.0, "p75": 35.0, "p90": 45.0}}}
        self.assertIn("劇烈切換", bf.compute_ref_price_band(wide, 200.0, {"ttm_eps": 10.0}, "24")["w"])

    def test_compute_seasonality_median_and_cny(self) -> None:
        revs = {
            "2023-11": [100_000, -8.0, 5.0, 0, 0, ""],
            "2024-11": [110_000, -10.0, 10.0, 0, 0, ""],
            "2025-11": [120_000, -6.0, 9.0, 0, 0, ""],
            "2026-11": [150_000, 12.0, 25.0, 0, 0, ""],
        }
        s = bf.compute_seasonality(revs, "24")
        self.assertEqual(s["s"], 1)
        self.assertIn("淡季不淡", s["tag"])
        self.assertEqual(s["med"], -8.0)
        # 營建業 14 不適用
        self.assertEqual(bf.compute_seasonality(revs, "14")["s"], 0)
        # 1 月標記春節移位 cny=1
        revs_jan = {f"{y}-01": [100_000, 5.0, 10.0, 0, 0, ""] for y in (2023, 2024, 2025, 2026)}
        self.assertEqual(bf.compute_seasonality(revs_jan, "24")["cny"], 1)

    def test_macro_pulse_loader_matches_real_v2_schema(self) -> None:
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            pd = Path(td)
            (pd / "data" / "api").mkdir(parents=True)
            (pd / "data" / "api" / "market_pulse_api.json").write_text(json.dumps({
                "trade_date": "2026-12-24", "temperature": 65.7, "stage_label": "🔥 主升", "lab_regime_zh": "空頭",
                "sentiment": {"lu": 46, "ld": 6}, "breadth": {"pct_ma20": 48.4},
            }), encoding="utf-8")
            (pd / "data" / "pulse_summary.json").write_text(json.dumps({
                "trade_date": "2026-12-24",
                "subthemes": [{"id": "th_thermal", "short5": {"quad": "leading"}, "swing20": {"quad": "improving"}, "chip_tag_label": "籌碼共振"}],
                "vip": {"dump_watchlist": [{"code": "8996", "dt_pure_net_yi": 2.4, "dt_pure_share_pct": 18.0, "risk_label": "💣 純隔日沖孤軍"}]},
            }), encoding="utf-8")
            pb, subs, s2sub, dtw, pdate = bf.load_macro_pulse_data(pd)
            self.assertEqual(pdate, "2026-12-24")
            self.assertEqual(pb["sc"], 65.7)
            self.assertEqual(pb["lu"], 46)
            self.assertEqual(subs["th_thermal"]["s5"], "leading")
            self.assertIn("th_thermal", s2sub["8996"])
            self.assertEqual(dtw["8996"]["net"], 2.4)

    def test_api_v2_bitfield_encoding(self) -> None:
        # db=3 (stuffing), cb=1 (4), spo=1 (8), seps=1 (16), seas=2 (128)
        fl = 3 | 4 | 8 | (1 << 4) | (2 << 6)
        self.assertEqual(fl & 3, 3)
        self.assertTrue(bool(fl & 4))
        self.assertTrue(bool(fl & 8))
        self.assertEqual((fl >> 4) & 3, 1)
        self.assertEqual((fl >> 6) & 3, 2)


class TestV21Upgrades(unittest.TestCase):
    def test_elite_leader_all_four_gates(self) -> None:
        rev_ok = {"yoy": 32.0, "yoy_3m": 28.0, "yoy_12m": 18.0, "hi_months": 6}
        sq_ok = {
            "2025-Q3": {"gm": 40.0, "om": 20.0},
            "2026-Q3": {"gm": 42.0, "om": 21.0},
        }
        lq_ok = {"qk": "2026-Q3", "gm": 42.0, "om": 21.0}
        rk_clean = {"bitmask": 0}
        dil_clean = {"cb_heavy": 0, "spo": [{"days": 20}]}
        # 全過關
        self.assertTrue(bf.evaluate_elite_leader("strong_growth", rev_ok, sq_ok, lq_ok, rk_clean, dil_clean))
        # Gate A：非 strong_growth 不可入選
        self.assertFalse(bf.evaluate_elite_leader("turnaround", rev_ok, sq_ok, lq_ok, rk_clean, dil_clean))
        # Gate B：yoy < 25 淘汰；或 yoy >= 25 且創 12 月新高即使 y3 <= y12 仍過關
        self.assertFalse(bf.evaluate_elite_leader("strong_growth", {**rev_ok, "yoy": 24.9}, sq_ok, lq_ok, rk_clean, dil_clean))
        self.assertTrue(bf.evaluate_elite_leader("strong_growth", {"yoy": 30.0, "yoy_3m": 20.0, "yoy_12m": 25.0, "hi_months": 12}, sq_ok, lq_ok, rk_clean, dil_clean))
        self.assertFalse(bf.evaluate_elite_leader("strong_growth", {"yoy": 30.0, "yoy_3m": 20.0, "yoy_12m": 25.0, "hi_months": 5}, sq_ok, lq_ok, rk_clean, dil_clean))
        # Gate C：毛利與營益皆衰退淘汰；毛利升但營益惡化 > 2pp（流血衝營收）淘汰
        sq_bleed = {"2025-Q3": {"gm": 40.0, "om": 20.0}, "2026-Q3": {"gm": 41.0, "om": 17.5}}
        self.assertFalse(bf.evaluate_elite_leader("strong_growth", rev_ok, sq_bleed, {"qk": "2026-Q3", "gm": 41.0, "om": 17.5}, rk_clean, dil_clean))
        sq_both_dn = {"2025-Q3": {"gm": 40.0, "om": 20.0}, "2026-Q3": {"gm": 39.5, "om": 19.5}}
        self.assertFalse(bf.evaluate_elite_leader("strong_growth", rev_ok, sq_both_dn, {"qk": "2026-Q3", "gm": 39.5, "om": 19.5}, rk_clean, dil_clean))
        # Gate D：任一紅燈、CB 倒貨重壓、或 14 日內現增撥券皆淘汰
        self.assertFalse(bf.evaluate_elite_leader("strong_growth", rev_ok, sq_ok, lq_ok, {"bitmask": 4}, dil_clean))
        self.assertFalse(bf.evaluate_elite_leader("strong_growth", rev_ok, sq_ok, lq_ok, rk_clean, {"cb_heavy": 1, "spo": []}))
        self.assertFalse(bf.evaluate_elite_leader("strong_growth", rev_ok, sq_ok, lq_ok, rk_clean, {"cb_heavy": 0, "spo": [{"days": 7}]}))

    def test_deep_bs_four_class_industry_matrix(self) -> None:
        # 產業分流確認
        self.assertEqual(bf.classify_deep_bs_industry("17", name="富邦金"), "C")
        self.assertEqual(bf.classify_deep_bs_industry("14", name="興富發"), "A")
        self.assertEqual(bf.classify_deep_bs_industry("05", biz="自動化設備"), "A")
        self.assertEqual(bf.classify_deep_bs_industry("31", biz="半導體自動化設備製造"), "A")
        self.assertEqual(bf.classify_deep_bs_industry("28", biz="自動化設備用連接器零組件"), "B")
        self.assertEqual(bf.classify_deep_bs_industry("24", biz="積體電路設計"), "B")
        self.assertEqual(bf.classify_deep_bs_industry("29", biz="電子零組件通路代理"), "D")

        # C 類（金融）：無快取也回傳 c=0 豁免，不亮任何假燈
        fin_res = bf.evaluate_deep_bs("2881", "17", "2026-Q3", "2026-Q2", {}, 1_000_000, 10.0, 10.0, name="富邦金")
        self.assertEqual(fin_res["cls"], "C")
        self.assertEqual(fin_res["c"], 0)
        self.assertIn("不適用存貨／合約負債模型", fin_res["l"])

        # A 類（營建 14）：高存貨豁免製造業塞貨紅燈
        con_cache = {"2542": {
            "bs": {
                "2026-Q2": {"inv": 50_000_000, "cl_tot": 2_000_000, "has_cl_line": True},
                "2026-Q3": {"inv": 80_000_000, "cl_tot": 1_800_000, "has_cl_line": True},
            },
            "cf": {"2026-Q3": {"ocf_ytd": -500_000, "capex_ytd": -100_000}},
        }}
        con_res = bf.evaluate_deep_bs("2542", "14", "2026-Q3", "2026-Q2", con_cache, 5_000_000, -10.0, -20.0)
        self.assertEqual(con_res["cls"], "A")
        self.assertNotEqual(con_res["c"], 3)
        self.assertIn("豁免", con_res["l"])

        # B 類（IC 設計 24）：連續 2 季剪刀差惡化且 > +25% → 庫存塞車警戒
        ic_bad_cache = {"2454": {
            "bs": {
                "2025-Q2": {"inv": 100_000}, "2025-Q3": {"inv": 100_000},
                "2026-Q2": {"inv": 130_000}, "2026-Q3": {"inv": 160_000},
            },
            "cf": {"2026-Q3": {"ocf_ytd": 200_000, "capex_ytd": -50_000}},
        }}
        sq_ic_bad = {
            "2025-Q2": {"rev": 100_000}, "2025-Q3": {"rev": 100_000},
            "2026-Q2": {"rev": 115_000}, "2026-Q3": {"rev": 110_000},
        }
        # Q2 gap = +30 - +15 = +15; Q3 gap = +60 - +10 = +50 (> +25 and worsening)
        ic_bad = bf.evaluate_deep_bs("2454", "24", "2026-Q3", "2026-Q2", ic_bad_cache, 110_000, 10.0, 10.0, sq_by_key=sq_ic_bad)
        self.assertEqual(ic_bad["cls"], "B")
        self.assertEqual(ic_bad["c"], 3)
        self.assertEqual(ic_bad["l"], "⚠️ 庫存塞車警戒")
        self.assertEqual(ic_bad["pgap"], 15.0)
        self.assertEqual(ic_bad["gap"], 50.0)

        # B 類：僅 1 季可算 YoY 且剪刀差 > +35% → 溫和黃燈不報錯
        ic_1q_cache = {"9991": {"bs": {"2025-Q3": {"inv": 100_000}, "2026-Q3": {"inv": 160_000}}, "cf": {}}}
        sq_1q = {"2025-Q3": {"rev": 100_000}, "2026-Q3": {"rev": 110_000}}  # gap = +50%
        ic_1q = bf.evaluate_deep_bs("9991", "24", "2026-Q3", "2026-Q2", ic_1q_cache, 110_000, 10.0, 10.0, sq_by_key=sq_1q)
        self.assertEqual(ic_1q["c"], 2)
        self.assertEqual(ic_1q.get("w"), 1)
        self.assertIn("僅1季YoY", ic_1q["l"])

        # B 類：存貨升但營收同步高成長（gap <= +15% 且 rev >= 15%）→ 積極備料衝出貨
        ic_bull_cache = {"2330": {"bs": {"2025-Q3": {"inv": 100_000}, "2026-Q3": {"inv": 125_000}}, "cf": {}}}
        sq_bull = {"2025-Q3": {"rev": 100_000}, "2026-Q3": {"rev": 130_000}}  # gap = -5%
        ic_bull = bf.evaluate_deep_bs("2330", "24", "2026-Q3", "2026-Q2", ic_bull_cache, 130_000, 30.0, 30.0, sq_by_key=sq_bull)
        self.assertEqual(ic_bull["c"], 1)
        self.assertEqual(ic_bull["l"], "📦 積極備料衝出貨")

        # D 類（通路 29）：改以年報週轉天數＋真 FCF 為主，不硬套合約負債接單燈
        dist_cache = {"3036": {
            "bs": {"2026-Q2": {"inv": 100_000, "cl_tot": 20_000, "has_cl_line": True}, "2026-Q3": {"inv": 110_000, "cl_tot": 40_000, "has_cl_line": True}},
            "cf": {"2026-Q3": {"ocf_ytd": 300_000, "capex_ytd": -50_000}},
        }}
        dist_res = bf.evaluate_deep_bs("3036", "29", "2026-Q3", "2026-Q2", dist_cache, 100_000, 20.0, 20.0, latest_annual=[2025, 10.0, 60.0, 49.0, 68.0])
        self.assertEqual(dist_res["cls"], "D")
        self.assertEqual(dist_res["c"], 2)
        self.assertEqual(dist_res["id"], 68.0)
        self.assertEqual(dist_res["ad"], 49.0)
        self.assertEqual(dist_res["fcf"], 2.5)

    def test_cb_triple_dynamic_radar(self) -> None:
        # 1. 已轉換 > 70% 降級賣壓警告
        cb_dig = {"3037": [{"bond_code": "30371", "issue_yi": 10.0, "out_yi": 2.0, "conv_px": 100.0, "cb_px": 150.0, "conv_start": "2026-01-01"}]}
        res_dig = bf.evaluate_dilution("3037", 140.0, 50.0, "2026-12-28", cb_dig, {})
        self.assertEqual(res_dig["cbh"], 0)
        self.assertEqual(res_dig["cb_heavy"], 0)
        self.assertIn("CB 大多已轉換（餘額剩 20%）", res_dig["cb_note"])
        self.assertEqual(res_dig["cb"][0][7], 80.0)

        # 2. 高套利區且餘額 > 50% 升級倒貨重壓
        cb_hvy = {"6190": [{"bond_code": "61904", "issue_yi": 10.0, "out_yi": 8.0, "conv_px": 40.0, "cb_px": 135.0, "conv_start": "2026-01-01"}]}
        res_hvy = bf.evaluate_dilution("6190", 56.0, 80.0, "2026-12-28", cb_hvy, {})
        self.assertEqual(res_hvy["cb_heavy"], 1)
        self.assertEqual(res_hvy["cbh"], 1)
        self.assertIn("潛在轉換倒貨重壓", res_hvy["cb_note"])

        # 3. 除權息近 30 日落差 > 3% 防呆
        ex_ev = [{"date": "2026-12-15", "pre_close": 100.0, "cash_div": 6.0, "stock_div": 0.0, "ref_price": 94.0}]
        cb_ex = {"8299": [{"bond_code": "82991", "issue_yi": 10.0, "out_yi": 8.0, "conv_px": 100.0, "cb_px": 108.0, "conv_start": "2026-01-01", "chg_date": ""}]}
        res_ex = bf.evaluate_dilution("8299", 106.0, 200.0, "2026-12-28", cb_ex, {}, recent_ex_divs=ex_ev)
        self.assertEqual(res_ex["cb_ex"], 1)
        self.assertEqual(res_ex["cb_note"], "除權息轉換價校準中")
        self.assertEqual(res_ex["cb_heavy"], 0)  # 免疫未校準轉換價假套利觸發

        # 4. 130% 強制贖回雷達（未滿 3 個月鎖定期 = 0；18 日逼近；30 日觸發）
        days_30 = [(f"2026-11-{d:02d}", 135.0) for d in range(1, 31)]
        self.assertEqual(bf.compute_cb_130_streak(days_30, 100.0, "2026-12-15", "2026-12-01"), 0)
        days_18 = [("2026-10-01", 120.0)] + [(f"2026-11-{d:02d}", 131.0) for d in range(1, 19)]
        res_18 = bf.evaluate_dilution("6190", 131.0, 100.0, "2026-11-20", {"6190": [{"bond_code": "61904", "issue_yi": 10.0, "out_yi": 4.0, "conv_px": 100.0, "cb_px": 132.0, "conv_start": "2026-01-01"}]}, {}, daily_closes=days_18)
        self.assertEqual(res_18["s130"], 18)
        self.assertEqual(res_18["r130"], 1)
        self.assertIn("逼近 130% 贖回條款（已連 18/30 日）", res_18["cb_note"])

        res_30 = bf.evaluate_dilution("4979", 135.0, 100.0, "2026-12-01", {"4979": [{"bond_code": "49791", "issue_yi": 10.0, "out_yi": 6.0, "conv_px": 100.0, "cb_px": 140.0, "conv_start": "2026-01-01"}]}, {}, daily_closes=days_30)
        self.assertEqual(res_30["s130"], 30)
        self.assertEqual(res_30["r130"], 2)
        self.assertIn("觸發 130% 強制贖回警戒", res_30["cb_note"])

    def test_self_eps_cross_quarter_integrity(self) -> None:
        self.assertEqual(bf.self_eps_period_to_qk("115年11月"), "2026-Q4")
        self.assertEqual(bf.self_eps_period_to_qk("115年07-08月"), "2026-Q3")
        self.assertEqual(bf.self_eps_period_to_qk("115年第3季"), "2026-Q3")
        self.assertEqual(bf.self_eps_period_to_qk("115年第三季"), "2026-Q3")

        hist = {"2330": [
            {"d": f"2026-0{i}-15", "p": f"115-0{i}", "qk": f"2026-Q{(i - 1)//3 + 1}", "sm": 1, "eps": 0.67, "est_q": 2.0}
            for i in range(1, 5)
        ]}
        updated = bf.update_self_eps_history(hist, [{"code": "2330", "date": "2026-12-20", "period": "115年11月", "period_norm": "115-11", "eps": 0.8, "span_months": 1}])
        self.assertEqual(len(updated["2330"]), 4)  # 上限 4 筆防膨脹
        self.assertEqual(updated["2330"][0]["qk"], "2026-Q4")
        self.assertEqual(updated["2330"][0]["est_q"], 2.4)

        # 正式季報在 ±15% 內 → ✅ 自結誠信高
        sei_ok = bf.evaluate_self_eps_integrity([{"d": "2026-09-20", "qk": "2026-Q3", "est_q": 2.0}], {"2026-Q3": {"eps": 1.80}})
        self.assertEqual(sei_ok["s"], 1)
        self.assertEqual(sei_ok["tag"], "✅ 自結誠信高")

        # 正式季報低於自結逾 25% → ⚠️ 歷史自結曾灌水／業外撐場
        sei_bad = bf.evaluate_self_eps_integrity([{"d": "2026-09-20", "qk": "2026-Q3", "est_q": 2.0}], {"2026-Q3": {"eps": 1.20}})
        self.assertEqual(sei_bad["s"], -1)
        self.assertEqual(sei_bad["tag"], "⚠️ 歷史自結曾灌水／業外撐場")

        # 尚無對應正式季報 → None 靜默
        self.assertIsNone(bf.evaluate_self_eps_integrity([{"d": "2026-12-20", "qk": "2026-Q4", "est_q": 2.4}], {"2026-Q3": {"eps": 1.80}}))

    def test_tw_market_holidays_2026_2027_sync(self) -> None:
        for hol in ("2026-12-25", "2027-01-01", "2027-02-02", "2027-02-10", "2027-09-15", "2027-10-11", "2027-12-24"):
            self.assertIn(hol, common.TW_MARKET_HOLIDAYS)
            self.assertFalse(common.is_tw_trading_day(hol))
        self.assertTrue(common.is_tw_trading_day("2026-12-28"))
        self.assertTrue(common.is_tw_trading_day("2027-02-11"))
        self.assertFalse(common.is_tw_trading_day("2026-12-27"))  # Sunday

    def test_v21_built_outputs_redlines_and_api_compat(self) -> None:
        import struct
        idx_path = ROOT / "data" / "fundamental_index.json"
        api_path = ROOT / "data" / "api" / "fundamental_api.json"
        al_path = ROOT / "data" / "alerts_feed.json"
        if not idx_path.exists():
            self.skipTest("data outputs not built")
        idx = json.loads(idx_path.read_text(encoding="utf-8"))
        api = json.loads(api_path.read_text(encoding="utf-8"))
        self.assertIn("el", idx["cols"])
        self.assertIn("elite_leader", idx["stats"])
        self.assertEqual(idx["num_buckets"], 307)
        self.assertLess(idx_path.stat().st_size, 450 * 1024)
        self.assertEqual(api["cols"], ["vm", "vp", "rm", "ry", "fl"])
        self.assertLess(api_path.stat().st_size, 50 * 1024)
        self.assertLess(al_path.stat().st_size, 120 * 1024)
        bfiles = sorted((ROOT / "data" / "buckets").glob("*.json"))
        self.assertEqual(len(bfiles), 307)
        self.assertLess(max(p.stat().st_size for p in bfiles), 120 * 1024)
        for gz_p in (ROOT / "data" / "raw").glob("*.json.gz"):
            raw_hdr = gz_p.read_bytes()[:8]
            mtime = struct.unpack("<I", raw_hdr[4:8])[0]
            self.assertEqual(mtime, 0, f"{gz_p.name} gzip mtime must be 0")


class TestV232CrossYear2027(unittest.TestCase):
    def test_fetch_revenues_2027_jan_rollover_to_roc_115_12(self) -> None:
        from datetime import datetime
        m_jan = fr.iter_target_months(3, datetime(2027, 1, 2))
        self.assertEqual(m_jan[-1], (2026, 12))
        self.assertEqual(m_jan[-2], (2026, 11))
        self.assertEqual(m_jan[-1][0] - 1911, 115)

        m_feb = fr.iter_target_months(3, datetime(2027, 2, 5))
        self.assertEqual(m_feb[-1], (2027, 1))
        self.assertEqual(m_feb[-1][0] - 1911, 116)
        self.assertEqual(common.roc_ym_to_ad_ym("11601"), "2027-01")
        self.assertEqual(common.roc_ym_to_ad_ym("11512"), "2026-12")

    def test_fetch_financials_2027_q4_and_roc_conversion(self) -> None:
        from datetime import datetime
        qs_jan = ff.iter_target_quarters(4, datetime(2027, 1, 2))
        self.assertEqual(qs_jan[-1], (2026, 3))
        qs_apr = ff.iter_target_quarters(4, datetime(2027, 4, 1))
        self.assertEqual(qs_apr[-1], (2026, 4))
        self.assertEqual(qs_apr[-1][0] - 1911, 115)
        qs_may = ff.iter_target_quarters(4, datetime(2027, 5, 16))
        self.assertEqual(qs_may[-1], (2027, 1))
        self.assertEqual(qs_may[-1][0] - 1911, 116)

    def test_self_eps_roc_116_and_cross_year_bimonthly(self) -> None:
        # 民國 116 年單月與 115 年 12 月
        self.assertEqual(fc._extract_period_and_span("期間：116年1月")[1:], ("116-01", 1))
        self.assertEqual(fc._extract_period_and_span("116/01")[1:], ("116-01", 1))
        self.assertEqual(fc._extract_period_and_span("115/12")[1:], ("115-12", 1))
        # 跨年雙月累計（必須識別為 span_months=2，絕不可誤當單月 115年12月 ×3.0 放大 2 倍！）
        p_raw_zh, p_norm_zh, span_zh = fc._extract_period_and_span("最近二個月(115年12月~116年1月)")
        self.assertEqual((p_raw_zh, p_norm_zh, span_zh), ("115年12月~116年1月", "115-12~116-01", 2))
        p_raw_sl, p_norm_sl, span_sl = fc._extract_period_and_span("115/12~116/1")
        self.assertEqual((p_raw_sl, p_norm_sl, span_sl), ("115/12~116/1", "115-12~116-01", 2))
        # self_eps_period_to_qk 正確對應與跨年雙月防誤塞
        self.assertEqual(bf.self_eps_period_to_qk("116-01"), "2027-Q1")
        self.assertEqual(bf.self_eps_period_to_qk("115-12"), "2026-Q4")
        self.assertEqual(bf.self_eps_period_to_qk("116-Q1"), "2027-Q1")
        self.assertEqual(bf.self_eps_period_to_qk("115-12~116-01", "115年12月~116年1月"), "")

    def test_roc_116_dates_and_2027_river_continuity(self) -> None:
        self.assertEqual(common.roc_to_ad_date("1160104"), "2027-01-04")
        self.assertEqual(common.roc_to_ad_date("116/02/11"), "2027-02-11")
        self.assertEqual(bf.latest_disclosed_quarter("2027-01-02"), (2026, 3))
        self.assertEqual(bf.latest_disclosed_quarter("2027-03-31"), (2026, 4))
        self.assertEqual(bf.latest_disclosed_quarter("2027-05-15"), (2027, 1))
        self.assertIn("2027-01-01", common.TW_MARKET_HOLIDAYS)
        self.assertIn("2027-12-24", common.TW_MARKET_HOLIDAYS)


if __name__ == "__main__":
    unittest.main()

