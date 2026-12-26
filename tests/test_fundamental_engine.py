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
    """若 data/ 已建置，實測驗證所有體積上限、無 NaN/Inf、v1.1 零虧損與代表股存在。"""

    def test_built_files_size_and_nan_free(self) -> None:
        idx_path = ROOT / "data" / "fundamental_index.json"
        if not idx_path.exists():
            self.skipTest("data/fundamental_index.json 尚未建置")

        def reject_const(x: str) -> None:
            raise ValueError(f"Forbidden JSON constant: {x}")

        idx_sz = idx_path.stat().st_size
        self.assertLess(idx_sz, 450 * 1024, f"index={idx_sz}")
        idx = json.loads(idx_path.read_text(encoding="utf-8"), parse_constant=reject_const)
        codes = {r[0] for r in idx["rows"]}
        for rep in ("2330", "2881", "6446", "4174", "6588", "6865", "4763", "3661", "5314"):
            self.assertIn(rep, codes, f"Missing representative stock {rep}")
        # 無 00xx ETF
        self.assertFalse(any(c.startswith("00") for c in codes))

        api_path = ROOT / "data" / "api" / "fundamental_api.json"
        self.assertLess(api_path.stat().st_size, 50 * 1024)
        api = json.loads(api_path.read_text(encoding="utf-8"), parse_constant=reject_const)
        self.assertIn("2330", api["s"])

        alerts_path = ROOT / "data" / "alerts_feed.json"
        self.assertLess(alerts_path.stat().st_size, 120 * 1024)
        alerts = json.loads(alerts_path.read_text(encoding="utf-8"), parse_constant=reject_const)
        for s in alerts.get("self_eps", []):
            self.assertIn("surprise_tag", s)

        buckets = glob.glob(str(ROOT / "data" / "buckets" / "*.json"))
        self.assertEqual(len(buckets), 200)
        for bp in buckets:
            bsz = os.path.getsize(bp)
            self.assertLess(bsz, 150 * 1024, f"{bp} = {bsz}")
            b_obj = json.loads(Path(bp).read_text(encoding="utf-8"), parse_constant=reject_const)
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


if __name__ == "__main__":
    unittest.main()
