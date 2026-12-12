"""
박종훈 지식한방 검증 엔진 자동화 테스트 (회귀 방지)
실행: python -m unittest discover -s tests -v
"""

import datetime
import os
import sys
import unittest
from unittest.mock import patch

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import amazon_screener
import portfolio_backtest
import verify_agent
import youtube_tracker


def _mk_snap_item(current, base_date, base_change_pct, vs_ma200=0.0, c3m=0.0):
    return {
        "current": current,
        "vs_ma200_pct": vs_ma200,
        "change_pct_3m": c3m,
        "change_pct_1y": base_change_pct,
        "baselines": {
            base_date: {
                "matched_date": base_date,
                "price": current,
                "change_pct": base_change_pct,
            }
        },
    }


class TestVerifyEngineFairness(unittest.TestCase):
    """1단계 공정성 개편 및 핵심 지표 경계값 테스트"""

    def test_gold_high_level_but_sharp_drop_is_partial_priced_in(self):
        """금 가격이 $2,500+ 고점대 유지 중이면 강의일 대비 조정받아도 반증이 아닌 부분확인(선반영 조정)"""
        old_date = "2026-01-30"
        snap = {"GOLD": _mk_snap_item(3700.0, old_date, -21.0, vs_ma200=-13.0)}
        claim = {"id": "c1_3", "category": "금", "claim": "금 상승", "claim_date": old_date, "horizon": "중장기(2026~2028)"}
        res = verify_agent.evaluate_claim(claim, snap, old_date)
        self.assertIn("🟡", res["raw_verdict"])
        self.assertEqual(res["timing_type"], "priced_in")

        # 반대로 기준선($2,200) 자체가 무너지면 반증됨
        snap_low = {"GOLD": _mk_snap_item(2100.0, old_date, -30.0, vs_ma200=-20.0)}
        res_low = verify_agent.evaluate_claim(claim, snap_low, old_date)
        self.assertIn("❌", res_low["raw_verdict"])

    def test_krw_high_level_but_strengthening_is_partial(self):
        """환율이 1,300원대라도 강의일 대비 -3% 초과 하락(원화 강세) 시 확인됨이 아닌 부분확인"""
        old_date = "2026-02-27"
        snap = {"USD_KRW": _mk_snap_item(1320.0, old_date, -6.5, vs_ma200=-3.0)}
        claim = {"id": "c2_2", "category": "환율", "claim": "원화 약세", "claim_date": old_date, "horizon": "중장기(2026~2028)"}
        res = verify_agent.evaluate_claim(claim, snap, old_date)
        self.assertIn("🟡", res["raw_verdict"])
        self.assertLess(res["score"], 70)

    def test_copper_unit_conversion_usd_per_lb(self):
        """구리 선물(HG=F) USD/lb(5.39) -> 톤당 환산($11,883/t) 회귀 방지"""
        old_date = "2026-10-02"
        snap = {"COPPER": _mk_snap_item(5.39, old_date, 4.0, vs_ma200=2.0)}
        claim = {"id": "c6_2", "category": "구리", "claim": "구리 수요 급증", "claim_date": old_date, "horizon": "중장기(2026~2028)"}
        res = verify_agent.evaluate_claim(claim, snap, old_date)
        self.assertIn("✅", res["raw_verdict"])
        self.assertTrue(any("$11," in ev for ev in res["evidence"]), f"톤당 환산 근거 누락: {res['evidence']}")

    def test_maturity_separation_under_14_days(self):
        """작성 후 14일 미만 주장은 관찰중(is_maturing=True)으로 분리"""
        recent_date = (datetime.date.today() - datetime.timedelta(days=3)).strftime("%Y-%m-%d")
        snap = {"GOLD": _mk_snap_item(3800.0, recent_date, 6.0)}
        claim = {"id": "c1_3", "category": "금", "claim": "금 상승", "claim_date": recent_date, "horizon": "중장기(2026~2028)"}
        res = verify_agent.evaluate_claim(claim, snap, recent_date)
        self.assertTrue(res["is_maturing"])
        self.assertIn("⏳ 관찰중", res["verdict"])

    def test_data_health_detects_fallback_and_yf_error(self):
        """FRED 폴백 또는 yfinance 오류 발생 시 data_health.is_healthy == False"""
        snap = {
            "SPY": {"current": 700.0},
            "NVDA": {"error": "timeout"},
            "FRED_FEDFUNDS": {"name": "미 기준금리", "value": 3.88, "is_fallback": False, "source": "FRED 실시간 CSV"},
            "FRED_CPIAUCSL": {"name": "미국 CPI", "value": 3.0, "is_fallback": True, "source": "기준값 폴백"},
            "KRX_GOLD_KP": {"krx_krw_per_g": 156960, "kimchi_premium_pct": -1.48},
        }
        dh = verify_agent.build_data_health(snap)
        self.assertFalse(dh["is_healthy"])
        self.assertEqual(len(dh["yfinance_failed"]), 1)
        self.assertEqual(len(dh["fred_fallback"]), 1)
        self.assertIn("폴백", dh["warning_message"])

    def test_allocation_invariants_across_extreme_regimes(self):
        """모든 성향과 극단적 시장 국면에서 버킷 합계=100%, 원화>=3%, 단기채>금 불변식 검증"""
        extreme_snaps = [
            # 극단적 공포 + 반도체 급락 + 금 조정
            {
                "USD_KRW": {"current": 1450.0, "vs_ma200_pct": 8.0},
                "FRED_FEDFUNDS": {"value": 4.5},
                "US10Y": {"current": 5.2},
                "VIX": {"current": 35.0},
                "FRED_BAMLH0A0HYM2": {"value": 5.1},
                "GOLD": {"current": 3000.0, "vs_ma200_pct": -12.0},
                "SOXX": {"vs_ma200_pct": -18.0},
                "NVDA": {"vs_ma200_pct": -20.0},
                "XLU": {"vs_ma200_pct": 3.0},
                "QQQ": {"vs_ma200_pct": -10.0},
                "KOSPI": {"vs_ma200_pct": -8.0},
                "FRED_M2SL": {"yoy_pct": 5.5},
                "FRED_UNRATE": {"diff_1y": 0.6},
            },
            # 극단적 안도(공격 모드)
            {
                "USD_KRW": {"current": 1250.0, "vs_ma200_pct": -6.0},
                "FRED_FEDFUNDS": {"value": 3.0},
                "US10Y": {"current": 3.8},
                "VIX": {"current": 13.0},
                "FRED_BAMLH0A0HYM2": {"value": 2.9},
                "GOLD": {"current": 3500.0, "vs_ma200_pct": 12.0},
                "SOXX": {"vs_ma200_pct": 15.0},
                "NVDA": {"vs_ma200_pct": 20.0},
                "XLU": {"vs_ma200_pct": 4.0},
                "QQQ": {"vs_ma200_pct": 12.0},
                "KOSPI": {"vs_ma200_pct": 5.0},
                "FRED_M2SL": {"yoy_pct": 4.0},
                "FRED_UNRATE": {"diff_1y": -0.1},
            },
        ]
        for snap in extreme_snaps:
            prop = verify_agent.build_allocation_proposal(snap, [])
            for pname, prof in prop["profiles"].items():
                total_pct = sum(b["pct"] for b in prof["buckets"])
                bmap = {b["id"]: b["pct"] for b in prof["buckets"]}
                self.assertEqual(total_pct, 100, f"{pname} 합계 오류: {total_pct}")
                self.assertEqual(prof["anchor_pct"] + prof["sail_pct"], 100)
                self.assertGreaterEqual(bmap["krw_assets"], 3, f"{pname} 원화 최소 3% 위반")
                self.assertGreater(bmap["usd_cash"], bmap["gold_silver"], f"{pname} 단기채>금 원칙 위반")

    def test_counter_thesis_excludes_maturing_claims(self):
        """관찰중(is_maturing=True) 반증은 반대 시나리오 경고에서 제외하고 성숙 반증만 반영"""
        claims = [
            {"claim_id": "c7_1", "is_maturing": False, "raw_verdict": "❌ 반증됨", "score": 28},
            {"claim_id": "c1_2", "is_maturing": True, "raw_verdict": "❌ 반증됨", "score": 28},
        ]
        alerts = verify_agent.build_counter_thesis_alerts(claims)
        ids = [a["id"] for a in alerts]
        self.assertIn("ct_korea_vs_us", ids)
        self.assertNotIn("ct_dollar_strong", ids)

    def test_c7_1_structural_weakness_not_refuted_by_short_bounce(self):
        """c7_1: 15일 단기 반등이 있어도 3개월·200일선에서 KOSPI가 SPY보다 크게 급락 중이면 취약성 확인됨"""
        d = "2026-11-27"
        snap = {
            "KOSPI": _mk_snap_item(5064.0, d, 3.0, vs_ma200=-22.2, c3m=-28.0),
            "SPY": _mk_snap_item(705.0, d, -3.2, vs_ma200=-3.8, c3m=-6.7),
            "SOXX": _mk_snap_item(133.0, d, -0.2, vs_ma200=-17.5, c3m=-19.6),
        }
        claim = {"id": "c7_1", "category": "한국경제", "claim": "한국 증시 취약성", "claim_date": d, "horizon": "중기(2026~2028)"}
        res = verify_agent.evaluate_claim(claim, snap, d)
        self.assertIn("✅", res["raw_verdict"])
        self.assertGreaterEqual(res["score"], 78)

    def test_c6_5_mixed_oil_drop_and_gas_rally_is_partial(self):
        """c6_5: WTI 원유는 급락(-22%)하고 천연가스만 강세일 때 확인됨이 아닌 부분확인"""
        d = "2026-09-11"
        snap = {
            "CL": _mk_snap_item(77.2, d, -22.8, vs_ma200=-13.8, c3m=-27.1),
            "NG": _mk_snap_item(3.97, d, 40.3, vs_ma200=32.4, c3m=36.0),
            "XLU": _mk_snap_item(41.8, d, -0.6, vs_ma200=-4.6, c3m=1.9),
        }
        claim = {"id": "c6_5", "category": "에너지", "claim": "에너지 비용 상승", "claim_date": d, "horizon": "중장기(2026~2028)"}
        res = verify_agent.evaluate_claim(claim, snap, d)
        self.assertIn("🟡", res["raw_verdict"])

    def test_c6_4_silver_high_level_drop_is_partial_and_breakdown_is_refuted(self):
        """c6_4: 은 가격이 $35+ 강세권 유지 중 조정은 부분확인(선반영 조정), $25 하회 시 반증됨"""
        d = "2026-10-02"
        snap = {
            "SILVER": _mk_snap_item(43.29, d, -27.8, vs_ma200=-33.3, c3m=-31.5),
            "GOLD": _mk_snap_item(3743.7, d, -20.0, vs_ma200=-13.9, c3m=-13.6),
        }
        claim = {"id": "c6_4", "category": "은", "claim": "은 강세", "claim_date": d, "horizon": "중장기(2026~2028)"}
        res = verify_agent.evaluate_claim(claim, snap, d)
        self.assertIn("🟡", res["raw_verdict"])
        self.assertEqual(res["timing_type"], "priced_in")

        snap_low = {
            "SILVER": _mk_snap_item(23.0, d, -40.0, vs_ma200=-35.0, c3m=-30.0),
            "GOLD": _mk_snap_item(3743.7, d, -20.0, vs_ma200=-13.9, c3m=-13.6),
        }
        res_low = verify_agent.evaluate_claim(claim, snap_low, d)
        self.assertIn("❌", res_low["raw_verdict"])

    def test_timing_context_distinguishes_phase_shift_vs_trend_miss(self):
        """시점 경과·국면 전환(c5_1) vs 순수 추세 엇갈림(c1_4) 구분 검증"""
        d_ai = "2026-06-26"
        snap_ai = {
            "NVDA": _mk_snap_item(127.5, d_ai, -33.6, vs_ma200=-36.1),
            "SOXX": {**_mk_snap_item(133.7, d_ai, -31.9, vs_ma200=-17.5), "change_pct_1y": 28.0},
            "XLU": _mk_snap_item(41.8, d_ai, -8.8, vs_ma200=-4.6),
        }
        res_ai = verify_agent.evaluate_claim(
            {"id": "c5_1", "category": "AI투자", "claim": "AI 인프라 곡괭이", "claim_date": d_ai, "horizon": "중기(2026~2027)"},
            snap_ai, d_ai
        )
        self.assertEqual(res_ai["timing_type"], "phase_shift")
        self.assertEqual(res_ai["superseded_by"], "c8_2")

        d_btc = "2026-01-30"
        snap_btc = {"BTC": {**_mk_snap_item(47700.0, d_btc, -43.2, vs_ma200=-31.6), "change_pct_1y": -30.8}}
        res_btc = verify_agent.evaluate_claim(
            {"id": "c1_4", "category": "디지털화폐", "claim": "디지털 화폐 성장", "claim_date": d_btc, "horizon": "중장기(2026~2028)"},
            snap_btc, d_btc
        )
        self.assertEqual(res_btc["timing_type"], "trend_miss")


class TestYoutubeTrackerFairness(unittest.TestCase):
    """유튜브 검증 로직 반증 가능성 및 한국어 부정어 보정 테스트"""

    def test_caution_is_falsifiable_on_rally(self):
        """caution 방향 영상이 +6% 상승 시 '변동성 경계 부합'이 아닌 '엇갈림'으로 반증되어야 함"""
        old_pub = "2026-10-01"
        fake_videos = [{
            "video_id": "v_rally",
            "title": "AI 주식 거품 경고",
            "url": "https://youtu.be/v_rally",
            "published_date": old_pub,
            "topic": "AI",
            "primary_key": "QQQ",
            "secondary_key": "SOXX",
            "direction": "caution",
            "hypothesis": "단기 조정 경계",
            "summary_sentences": [],
            "transcript_extracted": True,
        }]
        snap = {
            "QQQ": _mk_snap_item(680.0, old_pub, 6.5, vs_ma200=8.0),
            "SOXX": _mk_snap_item(150.0, old_pub, 5.0, vs_ma200=4.0),
            "VIX": {"current": 16.0},
        }
        with patch.object(youtube_tracker, "load_youtube_db", return_value=fake_videos):
            res = youtube_tracker.evaluate_youtube_videos(snap)
        self.assertEqual(len(res), 1)
        self.assertIn("❌", res[0]["raw_verdict"])
        self.assertLessEqual(res[0]["score"], 40)

    def test_korean_negation_adjustment(self):
        """'폭락 아니다', '거품 아니다' 부정 표현이 있을 때 무작정 bearish로 오분류되지 않는지 확인"""
        analysis = youtube_tracker.infer_topic_and_direction(
            "AI 거품 아니다, 지금이 기회인가?",
            "많은 사람들이 폭락하지 않을까 걱정하지만 이번 조정은 폭락 아닙니다. 거품은 아니다라고 볼 수 있으며 상승 기회가 열려 있습니다."
        )
        self.assertEqual(analysis["topic"], "AI · 반도체 · 미국주식")
        self.assertNotEqual(analysis["direction"], "bearish")


class TestAmazonScreener(unittest.TestCase):
    """아마존 3대 기준 기업 발굴 스크리너 채점 테스트"""

    def test_top_pick_high_quality_discounted(self):
        """성장+순현금+고마진 우량주가 고점 대비 -20% 조정 시 폭락장 1순위 후보(top_pick)"""
        res = amazon_screener.score_company_fundamentals({
            "revenue_growth_pct": 22.0,
            "earnings_growth_pct": 25.0,
            "gross_margin_pct": 68.0,
            "operating_margin_pct": 32.0,
            "roe_pct": 28.0,
            "free_cashflow": 30_000_000_000,
            "fcf_margin_pct": 24.0,
            "cash_to_debt": 1.4,
            "current_ratio": 1.8,
            "drawdown_52w_pct": -22.0,
            "vs_ma200_pct": -10.0,
        })
        self.assertGreaterEqual(res["total_score"], 90)
        self.assertEqual(res["tier"], "top_pick")
        self.assertTrue(res["is_discounted"])

    def test_overvaluation_warning_badge(self):
        """선행 PER 50배 이상 기업은 고평가 경고(overvalued) 배지가 붙어야 함"""
        res = amazon_screener.score_company_fundamentals({
            "revenue_growth_pct": 30.0,
            "earnings_growth_pct": 30.0,
            "gross_margin_pct": 75.0,
            "operating_margin_pct": 30.0,
            "roe_pct": 25.0,
            "free_cashflow": 5_000_000_000,
            "fcf_margin_pct": 25.0,
            "cash_to_debt": 2.0,
            "current_ratio": 2.0,
            "drawdown_52w_pct": -20.0,
            "forward_pe": 65.0,
        })
        self.assertEqual(res["valuation_status"], "overvalued")
        self.assertIn("고평가 주의", res["valuation_badge"])

    def test_ocf_aggressive_reinvestment_not_penalized_like_bankrupt(self):
        """AMZN 유형: 본업 영업현금(OCF) 탄탄한데 CAPEX 투자로 FCF 음수일 때 공격적 재투자 보정"""
        res = amazon_screener.score_company_fundamentals({
            "revenue_growth_pct": 12.1,
            "earnings_growth_pct": 5.0,
            "gross_margin_pct": 51.4,
            "operating_margin_pct": 13.1,
            "roe_pct": 18.0,
            "free_cashflow": -34_730_000_000,
            "fcf_margin_pct": -4.4,
            "operating_cashflow": 140_000_000_000,
            "ocf_margin_pct": 21.0,
            "cash_to_debt": 0.37,
            "current_ratio": 1.1,
            "drawdown_52w_pct": -12.0,
        })
        self.assertTrue(res["aggressive_reinvest"])
        self.assertGreaterEqual(res["score_cash"], 18)
        self.assertGreaterEqual(res["total_score"], 65)

    def test_cycle_12_clock_warning_blocks_blind_top_pick(self):
        """NVDA/VRT 유형: CAPEX 사이클주가 초호실적+저PER인데 -40% 급락 시 사이클 12시 경고 및 cycle_watch 분류"""
        res = amazon_screener.score_company_fundamentals({
            "revenue_growth_pct": 90.0,
            "earnings_growth_pct": 95.0,
            "gross_margin_pct": 74.0,
            "operating_margin_pct": 60.0,
            "roe_pct": 50.0,
            "free_cashflow": 50_000_000_000,
            "fcf_margin_pct": 27.0,
            "cash_to_debt": 2.5,
            "current_ratio": 3.0,
            "drawdown_52w_pct": -45.0,
            "forward_pe": 8.0,
        }, is_cyclical=True, macro_mode="go")
        self.assertTrue(res["cycle_peak_warning"])
        self.assertEqual(res["tier"], "cycle_watch")

    def test_earnings_collapse_disqualifies_top_pick(self):
        """DUOL 유형: 이익이 -90% 급감한 기업은 현금이 많아도 1순위에서 자동 제외"""
        res = amazon_screener.score_company_fundamentals({
            "revenue_growth_pct": 14.0,
            "earnings_growth_pct": -90.9,
            "gross_margin_pct": 72.8,
            "operating_margin_pct": 12.7,
            "roe_pct": 10.0,
            "free_cashflow": 310_000_000,
            "fcf_margin_pct": 26.5,
            "cash_to_debt": 16.0,
            "current_ratio": 2.5,
            "drawdown_52w_pct": -18.0,
            "forward_pe": 21.0,
        }, macro_mode="go")
        self.assertTrue(res["earnings_collapse"])
        self.assertEqual(res["tier"], "selective")

    def test_macro_gate_wait_mode_changes_top_pick_label(self):
        """미 10년 금리 4.88%('그날' 전)일 때 거시 신호등은 wait 모드 + 1순위 라벨은 대기 워치리스트"""
        gate = amazon_screener.evaluate_macro_gate({"US10Y": {"current": 4.88}, "VIX": {"current": 23.0}})
        self.assertEqual(gate["mode"], "wait")
        res = amazon_screener.score_company_fundamentals({
            "revenue_growth_pct": 25.0,
            "earnings_growth_pct": 25.0,
            "gross_margin_pct": 70.0,
            "operating_margin_pct": 30.0,
            "roe_pct": 25.0,
            "free_cashflow": 10_000_000_000,
            "fcf_margin_pct": 25.0,
            "cash_to_debt": 1.5,
            "current_ratio": 2.0,
            "drawdown_52w_pct": -22.0,
            "forward_pe": 20.0,
        }, macro_mode=gate["mode"])
        self.assertIn("워치리스트", res["verdict"])


class TestPortfolioBacktest(unittest.TestCase):
    """실제 포트폴리오 백테스트 수익률·MDD 계산 정합성 테스트"""

    def test_backtest_mdd_and_return_calculation(self):
        dates = ["2026-01-09", "2026-04-01", "2026-07-01", "2026-10-01"]
        prices = {
            "SGOV": [100.0, 101.0, 102.0, 103.0],
            "GOLD": [100.0, 110.0, 105.0, 108.0],
            "QQQ": [100.0, 110.0, 88.0, 99.0],
            "XLU": [100.0, 105.0, 100.0, 106.0],
            "SPY": [100.0, 110.0, 88.0, 100.0],   # 피크 110 -> 88 = MDD -20%
            "KOSPI": [100.0, 120.0, 84.0, 96.0],  # 피크 120 -> 84 = MDD -30%
            "USD_KRW": [1300.0, 1300.0, 1300.0, 1300.0],
        }
        bt = portfolio_backtest.compute_backtest_from_prices(dates, prices)
        self.assertNotIn("error", bt)
        by_id = {s["id"]: s for s in bt["strategies"]}
        self.assertAlmostEqual(by_id["spy_krw"]["mdd_pct"], -20.0, places=1)
        self.assertAlmostEqual(by_id["kospi"]["mdd_pct"], -30.0, places=1)
        # 바벨 전략은 SPY(-20%)·KOSPI(-30%)보다 MDD가 현저히 작아야 함
        self.assertGreater(by_id["babel_balanced"]["mdd_pct"], by_id["spy_krw"]["mdd_pct"])
        self.assertGreater(by_id["babel_conservative"]["mdd_pct"], by_id["babel_balanced"]["mdd_pct"])

    def test_weak_fundamentals_flagged_caution(self):
        """역성장+적자FCF+낮은마진+과다부채 기업은 주의(caution) 등급"""
        res = amazon_screener.score_company_fundamentals({
            "revenue_growth_pct": -5.0,
            "earnings_growth_pct": -20.0,
            "gross_margin_pct": 18.0,
            "operating_margin_pct": 2.0,
            "roe_pct": -4.0,
            "free_cashflow": -500_000_000,
            "fcf_margin_pct": -5.0,
            "cash_to_debt": 0.1,
            "current_ratio": 0.8,
            "drawdown_52w_pct": -40.0,
            "vs_ma200_pct": -25.0,
        })
        self.assertLess(res["total_score"], 55)
        self.assertEqual(res["tier"], "caution")


if __name__ == "__main__":
    unittest.main()
