"""
박종훈 강의 바벨 전략 vs 지수·예금 실제 수익률·MDD 백테스트 모듈
================================================================
2026-01-09(Part 1 강의 시작일)부터 현재까지 실제 시장 일별 종가와 원/달러 환율을 반영해
한국 투자자(원화 환산) 기준 실제 누적 수익률 · 최대낙폭(MDD) · 변동성을 비교 검증합니다.
"""

import datetime
import math
import warnings

warnings.filterwarnings("ignore")

START_DATE = "2026-01-09"


def compute_portfolio_stats(nav_series: list) -> dict:
    """일별 NAV(초기 100 기준) 시계열로부터 누적수익률, MDD, 연환산 변동성, 1억원 환산액 계산"""
    if not nav_series or len(nav_series) < 2:
        return {"total_return_pct": 0.0, "mdd_pct": 0.0, "ann_vol_pct": 0.0, "final_manwon": 10000}

    start_v = nav_series[0]
    end_v = nav_series[-1]
    total_ret = round(((end_v / start_v) - 1.0) * 100.0, 2)

    peak = start_v
    max_dd = 0.0
    daily_rets = []
    for i, v in enumerate(nav_series):
        if v > peak:
            peak = v
        dd = ((v - peak) / peak) * 100.0
        if dd < max_dd:
            max_dd = dd
        if i > 0 and nav_series[i - 1] > 0:
            daily_rets.append((v / nav_series[i - 1]) - 1.0)

    if len(daily_rets) >= 2:
        mean_r = sum(daily_rets) / len(daily_rets)
        var = sum((r - mean_r) ** 2 for r in daily_rets) / (len(daily_rets) - 1)
        ann_vol = round(math.sqrt(var * 252) * 100.0, 1)
    else:
        ann_vol = 0.0

    return {
        "total_return_pct": total_ret,
        "mdd_pct": round(max_dd, 2),
        "ann_vol_pct": ann_vol,
        "final_manwon": int(round(10000 * (end_v / start_v))),
    }


def compute_backtest_from_prices(dates: list, prices: dict) -> dict:
    """
    정렬된 날짜 리스트와 자산별 종가 리스트(딕셔너리)로 5대 전략 백테스트 수행.
    (단위 테스트 가능하도록 순수 계산 함수로 분리)
    필수 키: SGOV, GOLD, QQQ, XLU, SPY, KOSPI, USD_KRW
    """
    n = len(dates)
    if n < 2:
        return {"error": "백테스트 기간 데이터 부족"}

    required = ["SGOV", "GOLD", "QQQ", "XLU", "SPY", "KOSPI", "USD_KRW"]
    for k in required:
        if k not in prices or len(prices[k]) != n or prices[k][0] in (None, 0):
            return {"error": f"필수 시계열 누락: {k}"}

    # 원화 환산 정규화 수익률 배수(t0 = 1.0)
    krw0 = prices["USD_KRW"][0]

    def norm_usd_to_krw(key):
        p0 = prices[key][0] * krw0
        return [(prices[key][i] * prices["USD_KRW"][i]) / p0 for i in range(n)]

    def norm_krw(key):
        p0 = prices[key][0]
        return [prices[key][i] / p0 for i in range(n)]

    sgov_k = norm_usd_to_krw("SGOV")
    gold_k = norm_usd_to_krw("GOLD")
    qqq_k = norm_usd_to_krw("QQQ")
    xlu_k = norm_usd_to_krw("XLU")
    spy_k = norm_usd_to_krw("SPY")
    kospi_k = norm_krw("KOSPI")
    cash_k = [(1.03) ** (i / 252.0) for i in range(n)]

    strategies_spec = [
        {
            "id": "babel_balanced",
            "name": "⚖️ 강의 균형 바벨 (60:40)",
            "desc": "단기채(SGOV) 45% + 금 15% + 미국AI(QQQ) 20% + 전력(XLU) 12% + 원화/코스피 8%",
            "color": "#58a6ff",
            "nav": [
                100.0 * (0.45 * sgov_k[i] + 0.15 * gold_k[i] + 0.20 * qqq_k[i] + 0.12 * xlu_k[i] + 0.04 * cash_k[i] + 0.04 * kospi_k[i])
                for i in range(n)
            ],
        },
        {
            "id": "babel_conservative",
            "name": "🛡️ 강의 안정 바벨 (70:30)",
            "desc": "단기채(SGOV) 55% + 금 15% + 미국AI(QQQ) 15% + 전력(XLU) 10% + 원화/코스피 5%",
            "color": "#3fb950",
            "nav": [
                100.0 * (0.55 * sgov_k[i] + 0.15 * gold_k[i] + 0.15 * qqq_k[i] + 0.10 * xlu_k[i] + 0.03 * cash_k[i] + 0.02 * kospi_k[i])
                for i in range(n)
            ],
        },
        {
            "id": "spy_krw",
            "name": "🇺🇸 S&P500 몰빵 (SPY 원화환산)",
            "desc": "미국 대표지수 100% 보유 (환노출)",
            "color": "#bc8cff",
            "nav": [100.0 * spy_k[i] for i in range(n)],
        },
        {
            "id": "kospi",
            "name": "🇰🇷 한국 코스피 몰빵",
            "desc": "KOSPI 지수 100% 보유",
            "color": "#f85149",
            "nav": [100.0 * kospi_k[i] for i in range(n)],
        },
        {
            "id": "krw_deposit",
            "name": "💵 원화 예금·CMA (연 3.0%)",
            "desc": "원화 무위험 기준선 (환율·인플레 미반영)",
            "color": "#8b949e",
            "nav": [100.0 * cash_k[i] for i in range(n)],
        },
    ]

    # 차트용 샘플링 (최대 ~48 포인트)
    step = max(1, n // 45)
    sample_idx = list(range(0, n, step))
    if sample_idx[-1] != n - 1:
        sample_idx.append(n - 1)

    sampled_dates = [dates[i] for i in sample_idx]
    strategies_out = []
    for sp in strategies_spec:
        stats = compute_portfolio_stats(sp["nav"])
        strategies_out.append({
            "id": sp["id"],
            "name": sp["name"],
            "desc": sp["desc"],
            "color": sp["color"],
            **stats,
            "series": [round(sp["nav"][i], 2) for i in sample_idx],
        })

    # 핵심 인사이트 자동 생성 (균형 바벨 vs SPY vs KOSPI 비교)
    by_id = {s["id"]: s for s in strategies_out}
    bal = by_id["babel_balanced"]
    spy = by_id["spy_krw"]
    kos = by_id["kospi"]
    fx_chg = round(((prices["USD_KRW"][-1] / krw0) - 1.0) * 100.0, 1)

    mdd_saved_spy = round(abs(spy["mdd_pct"]) - abs(bal["mdd_pct"]), 1)
    mdd_saved_kos = round(abs(kos["mdd_pct"]) - abs(bal["mdd_pct"]), 1)
    ret_vs_spy = round(bal["total_return_pct"] - spy["total_return_pct"], 1)

    summary_note = (
        f"{dates[0]} ~ {dates[-1]} (원/달러 환율 {fx_chg:+.1f}% 반영, 한국 투자자 원화 환산 기준): "
        f"강의 균형 바벨은 누적 {bal['total_return_pct']:+.2f}% · 최대낙폭(MDD) {bal['mdd_pct']:.2f}%를 기록했습니다. "
        f"S&P500 대비 수익률 {ret_vs_spy:+.1f}%p, 최대낙폭 {mdd_saved_spy:+.1f}%p 방어 · "
        f"코스피(MDD {kos['mdd_pct']:.1f}%) 대비 낙폭을 {mdd_saved_kos:+.1f}%p 줄였습니다."
    )

    return {
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "start_date": dates[0],
        "end_date": dates[-1],
        "trading_days": n,
        "fx_change_pct": fx_chg,
        "currency_basis": "KRW (한국 투자자 원화 환산 · 환노출 기준)",
        "summary_note": summary_note,
        "dates": sampled_dates,
        "strategies": strategies_out,
    }


def run_backtest(start_date: str = START_DATE) -> dict:
    """yfinance 일별 종가를 수집해 강의 시작일 이후 실제 포트폴리오 백테스트 실행"""
    print(f"  📊 실제 포트폴리오 백테스트 실행 중 ({start_date} ~ 현재, 원화 환산)...")
    try:
        import pandas as pd
        import yfinance as yf

        ticker_map = {
            "SGOV": "SGOV",
            "GOLD": "GC=F",
            "QQQ": "QQQ",
            "XLU": "XLU",
            "SPY": "SPY",
            "KOSPI": "^KS11",
            "USD_KRW": "KRW=X",
        }
        series_dict = {}
        for key, tk in ticker_map.items():
            hist = yf.Ticker(tk).history(start=start_date)
            if hist.empty or "Close" not in hist:
                return {"error": f"백테스트용 시계열 수집 실패: {tk}"}
            s = hist["Close"].dropna()
            s.index = pd.to_datetime(s.index).tz_localize(None).normalize()
            s = s[~s.index.duplicated(keep="last")]
            series_dict[key] = s

        df = pd.DataFrame(series_dict).sort_index().ffill().bfill().dropna()
        if df.empty or len(df) < 5:
            return {"error": "공통 거래일 부족"}

        dates = [d.strftime("%Y-%m-%d") for d in df.index]
        prices = {k: [float(v) for v in df[k].tolist()] for k in ticker_map.keys()}
        result = compute_backtest_from_prices(dates, prices)
        if "error" not in result:
            bal = next((s for s in result["strategies"] if s["id"] == "babel_balanced"), None)
            if bal:
                print(f"    └─ 완료 ({result['trading_days']}거래일): 균형 바벨 {bal['total_return_pct']:+.2f}% (MDD {bal['mdd_pct']:.2f}%)")
        return result
    except Exception as e:
        print(f"  ⚠️ 백테스트 실패: {e}")
        return {"error": str(e)[:80]}


if __name__ == "__main__":
    res = run_backtest()
    if "error" in res:
        print("ERR:", res["error"])
    else:
        print(res["summary_note"])
        for s in res["strategies"]:
            print(f"  {s['name']:26s} | 수익률 {s['total_return_pct']:+6.2f}% | MDD {s['mdd_pct']:6.2f}% | 변동성 {s['ann_vol_pct']:4.1f}% | 1억→{s['final_manwon']:,}만원")
