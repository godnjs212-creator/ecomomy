"""
아마존 3대 점검 기준 기반 폭락장 승자 기업 발굴 스크리너
========================================================
박종훈 소장 레터('주가가 94% 무너질 때, 아마존은 무엇을 보고 있었나') 기준:
  1. 고객·매출 증가 추세 (35점): 매출 성장률(YoY) + 이익 성장률
  2. 겨울을 버틸 현금 체력 (35점): 순현금(현금/부채 비율) + 잉여현금흐름(FCF) + 유동비율
  3. 가격 결정력·독점력 (30점): 매출총이익률(Gross Margin) + 영업이익률 + ROE
  + 폭락장 할인도(52주 고점 대비 낙폭 · 200일선 괴리) 결합해 1순위 기회 종목 도출
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
import datetime
import json
import os
import warnings

warnings.filterwarnings("ignore")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UNIVERSE_PATH = os.path.join(BASE_DIR, "data", "screener_universe.json")


def _safe_num(val):
    if val is None:
        return None
    try:
        f = float(val)
        if f != f:  # NaN
            return None
        return f
    except Exception:
        return None


def score_company_fundamentals(metrics: dict) -> dict:
    """
    재무 지표 딕셔너리를 입력받아 아마존 3대 기준 점수(100점 만점) 및 폭락장 등급 산출.
    (단위 테스트 가능하도록 순수 함수로 분리)
    """
    rev_g = _safe_num(metrics.get("revenue_growth_pct"))       # %
    earn_g = _safe_num(metrics.get("earnings_growth_pct"))     # %
    gross_m = _safe_num(metrics.get("gross_margin_pct"))       # %
    op_m = _safe_num(metrics.get("operating_margin_pct"))      # %
    roe = _safe_num(metrics.get("roe_pct"))                    # %
    fcf = _safe_num(metrics.get("free_cashflow"))              # USD
    fcf_m = _safe_num(metrics.get("fcf_margin_pct"))           # %
    cash_debt = _safe_num(metrics.get("cash_to_debt"))         # ratio
    curr_ratio = _safe_num(metrics.get("current_ratio"))       # ratio
    dd_52w = _safe_num(metrics.get("drawdown_52w_pct"))        # 음수 %
    vs_ma200 = _safe_num(metrics.get("vs_ma200_pct"))          # %
    fwd_pe = _safe_num(metrics.get("forward_pe"))              # 배수
    mkt_cap_b = _safe_num(metrics.get("market_cap_b"))         # 십억 달러

    # 1. 고객·매출 증가 추세 (35점)
    s_growth = 0
    if rev_g is not None:
        if rev_g >= 20:
            s_growth += 25
        elif rev_g >= 12:
            s_growth += 21
        elif rev_g >= 6:
            s_growth += 15
        elif rev_g > 0:
            s_growth += 9
        else:
            s_growth += 0
    else:
        s_growth += 10  # 데이터 결측 시 중립

    if earn_g is not None:
        if earn_g >= 15:
            s_growth += 10
        elif earn_g > 0:
            s_growth += 7
        elif earn_g >= -10:
            s_growth += 3
    else:
        s_growth += 4

    # 2. 겨울을 버틸 현금·재무 체력 (35점)
    s_cash = 0
    if cash_debt is not None:
        if cash_debt >= 1.0:
            s_cash += 15   # 순현금(현금 >= 총부채)
        elif cash_debt >= 0.5:
            s_cash += 11
        elif cash_debt >= 0.25:
            s_cash += 6
        else:
            s_cash += 2
    else:
        s_cash += 7

    if fcf is not None:
        if fcf > 0 and fcf_m is not None and fcf_m >= 18:
            s_cash += 15
        elif fcf > 0 and fcf_m is not None and fcf_m >= 8:
            s_cash += 12
        elif fcf > 0:
            s_cash += 8
        else:
            s_cash += 0
    else:
        s_cash += 7

    if curr_ratio is not None:
        if curr_ratio >= 1.5:
            s_cash += 5
        elif curr_ratio >= 1.0:
            s_cash += 3
        else:
            s_cash += 1
    else:
        s_cash += 2

    # 3. 가격 결정력·독점력 (30점)
    s_moat = 0
    if gross_m is not None:
        if gross_m >= 60:
            s_moat += 14
        elif gross_m >= 45:
            s_moat += 11
        elif gross_m >= 30:
            s_moat += 7
        else:
            s_moat += 3
    else:
        s_moat += 6

    if op_m is not None:
        if op_m >= 25:
            s_moat += 10
        elif op_m >= 15:
            s_moat += 7
        elif op_m >= 8:
            s_moat += 4
        else:
            s_moat += 1
    else:
        s_moat += 4

    if roe is not None:
        if roe >= 20:
            s_moat += 6
        elif roe >= 12:
            s_moat += 4
        elif roe > 0:
            s_moat += 2
    else:
        s_moat += 2

    total_score = min(100, s_growth + s_cash + s_moat)

    # 폭락장 할인도 판정 (52주 고점 대비 -15% 이상 눌림 또는 200일선 -5% 이하)
    is_discounted = (
        (dd_52w is not None and dd_52w <= -15.0)
        or (vs_ma200 is not None and vs_ma200 <= -5.0)
    )

    # 고평가(밸류에이션) 경고 판정
    if fwd_pe is not None and fwd_pe >= 50:
        valuation_status = "overvalued"
        valuation_badge = f"🔥 고평가 주의 (PER {fwd_pe:.0f}x)"
    elif fwd_pe is not None and fwd_pe >= 35:
        valuation_status = "elevated"
        valuation_badge = f"🟡 밸류 다소 높음 (PER {fwd_pe:.0f}x)"
    elif fwd_pe is not None and fwd_pe > 0:
        valuation_status = "reasonable"
        valuation_badge = f"🟢 적정 밸류 (PER {fwd_pe:.0f}x)"
    else:
        valuation_status = "na"
        valuation_badge = "⚪ PER 산출불가"

    if total_score >= 75 and is_discounted:
        tier = "top_pick"
        verdict = "🏆 폭락장 1순위 후보"
        if valuation_status == "overvalued":
            action_note = f"3대 기준 최상급+조정 구간이나 선행 PER({fwd_pe:.0f}x)이 높아 고평가 경고 — 급락 시 소액 분할 접근 권장"
        else:
            action_note = "고객·현금·가격결정력 3대 기준 최상급 + 주가 조정 구간 — 분할 매수 최우선 점검 대상"
    elif total_score >= 75:
        tier = "core_watch"
        verdict = "✅ 핵심 우량 (분할 관찰)"
        if valuation_status == "overvalued":
            action_note = f"3대 기준 최상위이나 선행 PER({fwd_pe:.0f}x) 고평가 구간 — 추격 매수 자제 및 큰 조정 대기"
        else:
            action_note = "3대 기준 모두 최상위이나 현재 주가가 강세·고점권 — 조정 시 우선 편입 대기"
    elif total_score >= 55:
        tier = "selective"
        verdict = "🟡 선별 관찰"
        action_note = "일부 기준(현금/마진/성장 중 1~2개) 보완 필요 — 실적 추이와 밸류에이션 확인 후 접근"
    else:
        tier = "caution"
        verdict = "⚠️ 재무·사이클 주의"
        action_note = "현금 체력·가격 결정력 또는 성장성이 기준 미달 — 폭락장 방어력 취약 주의"

    # 핵심 요약 포인트 자동 생성
    highlights = []
    if rev_g is not None:
        highlights.append(f"매출성장 {rev_g:+.1f}%")
    if cash_debt is not None:
        highlights.append("순현금 구조" if cash_debt >= 1.0 else f"현금/부채 {cash_debt:.2f}x")
    if gross_m is not None:
        highlights.append(f"매출총이익률 {gross_m:.1f}%")
    if dd_52w is not None:
        highlights.append(f"52주 고점대비 {dd_52w:.1f}%")

    return {
        "score_growth": s_growth,
        "score_cash": s_cash,
        "score_moat": s_moat,
        "total_score": total_score,
        "is_discounted": is_discounted,
        "valuation_status": valuation_status,
        "valuation_badge": valuation_badge,
        "tier": tier,
        "verdict": verdict,
        "action_note": action_note,
        "highlights": " · ".join(highlights),
    }


def _fetch_single_company(item: dict) -> dict:
    ticker = item["ticker"]
    try:
        import yfinance as yf
        t = yf.Ticker(ticker)
        info = t.info or {}
        hist = t.history(period="1y")

        current = _safe_num(info.get("currentPrice") or info.get("regularMarketPrice"))
        high_52w = _safe_num(info.get("fiftyTwoWeekHigh"))
        vs_ma200 = None
        if not hist.empty and "Close" in hist:
            closes = hist["Close"].dropna()
            if not closes.empty:
                if current is None:
                    current = float(closes.iloc[-1])
                ma200 = float(closes.iloc[-200:].mean()) if len(closes) >= 200 else float(closes.mean())
                if ma200 > 0:
                    vs_ma200 = round(((current - ma200) / ma200) * 100, 1)
                if high_52w is None:
                    high_52w = float(closes.max())

        dd_52w = round(((current - high_52w) / high_52w) * 100, 1) if (current and high_52w and high_52w > 0) else None

        rev_g = _safe_num(info.get("revenueGrowth"))
        earn_g = _safe_num(info.get("earningsGrowth"))
        gross_m = _safe_num(info.get("grossMargins"))
        op_m = _safe_num(info.get("operatingMargins"))
        roe = _safe_num(info.get("returnOnEquity"))
        fcf = _safe_num(info.get("freeCashflow"))
        total_rev = _safe_num(info.get("totalRevenue"))
        total_cash = _safe_num(info.get("totalCash"))
        total_debt = _safe_num(info.get("totalDebt"))
        curr_ratio = _safe_num(info.get("currentRatio"))
        fwd_pe = _safe_num(info.get("forwardPE"))
        mkt_cap = _safe_num(info.get("marketCap"))

        cash_to_debt = round(total_cash / total_debt, 2) if (total_cash is not None and total_debt and total_debt > 0) else (2.0 if (total_cash and total_cash > 0) else None)
        fcf_margin_pct = round((fcf / total_rev) * 100, 1) if (fcf is not None and total_rev and total_rev > 0) else None

        metrics = {
            "current_price": round(current, 2) if current is not None else None,
            "high_52w": round(high_52w, 2) if high_52w is not None else None,
            "drawdown_52w_pct": dd_52w,
            "vs_ma200_pct": vs_ma200,
            "forward_pe": round(fwd_pe, 1) if fwd_pe is not None else None,
            "market_cap_b": round(mkt_cap / 1e9, 1) if mkt_cap is not None else None,
            "revenue_growth_pct": round(rev_g * 100, 1) if rev_g is not None else None,
            "earnings_growth_pct": round(earn_g * 100, 1) if earn_g is not None else None,
            "gross_margin_pct": round(gross_m * 100, 1) if gross_m is not None else None,
            "operating_margin_pct": round(op_m * 100, 1) if op_m is not None else None,
            "roe_pct": round(roe * 100, 1) if roe is not None else None,
            "free_cashflow": fcf,
            "free_cashflow_b": round(fcf / 1e9, 2) if fcf is not None else None,
            "fcf_margin_pct": fcf_margin_pct,
            "total_cash_b": round(total_cash / 1e9, 2) if total_cash is not None else None,
            "total_debt_b": round(total_debt / 1e9, 2) if total_debt is not None else None,
            "cash_to_debt": cash_to_debt,
            "current_ratio": round(curr_ratio, 2) if curr_ratio is not None else None,
        }

        scored = score_company_fundamentals(metrics)
        return {
            "ticker": ticker,
            "name": item["name"],
            "size_tier": item.get("size_tier", "next_gen"),
            "group": item["group"],
            "group_label": item["group_label"],
            "role_note": item.get("role_note", ""),
            "metrics": metrics,
            **scored,
        }
    except Exception as e:
        return {
            "ticker": ticker,
            "name": item["name"],
            "size_tier": item.get("size_tier", "next_gen"),
            "group": item["group"],
            "group_label": item["group_label"],
            "role_note": item.get("role_note", ""),
            "error": str(e)[:80],
            "total_score": 0,
            "valuation_status": "na",
            "valuation_badge": "",
            "tier": "error",
            "verdict": "⚠️ 수집 실패",
        }


def run_screener(max_workers: int = 6) -> dict:
    """유니버스 전체 기업을 병렬로 수집·채점해 요약 및 정렬된 목록 반환"""
    if not os.path.exists(UNIVERSE_PATH):
        return {"generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), "companies": [], "error": "유니버스 파일 없음"}

    with open(UNIVERSE_PATH, "r", encoding="utf-8") as f:
        uni = json.load(f)
    items = uni.get("companies", [])

    print(f"  🔎 아마존 3대 기준 기업 발굴 스크리닝 중 ({len(items)}개 기업)...")
    results = []
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        fut_map = {ex.submit(_fetch_single_company, it): it for it in items}
        for fut in as_completed(fut_map):
            res = fut.result()
            results.append(res)

    # 기본 정렬: 폭락장 1순위 우선 → 종합 점수 내림차순
    tier_order = {"top_pick": 0, "core_watch": 1, "selective": 2, "caution": 3, "error": 4}
    results.sort(key=lambda x: (tier_order.get(x.get("tier"), 9), -(x.get("total_score") or 0)))

    valid = [r for r in results if not r.get("error")]
    top_picks = [r for r in valid if r.get("tier") == "top_pick"]
    core_list = [r for r in valid if (r.get("total_score") or 0) >= 75]
    next_gen_list = [r for r in valid if r.get("size_tier") == "next_gen"]
    next_gen_top = [r for r in next_gen_list if r.get("tier") == "top_pick"]
    overvalued_cnt = len([r for r in valid if r.get("valuation_status") == "overvalued"])
    dds = [r["metrics"]["drawdown_52w_pct"] for r in valid if r.get("metrics", {}).get("drawdown_52w_pct") is not None]
    avg_dd = round(sum(dds) / len(dds), 1) if dds else None

    print(f"    └─ 완료: {len(valid)}/{len(items)}개 수집 · 🚀 차세대 중형 {len(next_gen_list)}개(1순위 {len(next_gen_top)}개) · 🔥 고평가경고 {overvalued_cnt}개")
    return {
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "criteria_summary": "초대형 기준 5종 + 차세대 중형 독점 15종 · ① 매출·고객(35) + ② 현금(35) + ③ 가격결정력(30) + 고평가(PER 50x↑) 경고",
        "total_count": len(valid),
        "mega_count": len([r for r in valid if r.get("size_tier") == "mega"]),
        "next_gen_count": len(next_gen_list),
        "next_gen_top_count": len(next_gen_top),
        "top_pick_count": len(top_picks),
        "core_count": len(core_list),
        "overvalued_count": overvalued_cnt,
        "avg_drawdown_52w_pct": avg_dd,
        "companies": results,
    }


if __name__ == "__main__":
    out = run_screener()
    for c in out["companies"][:10]:
        m = c.get("metrics", {})
        print(f"  [{c['verdict']}] {c['ticker']:5s} {c['name']:10s} | 총점 {c['total_score']:3d} (성장{c.get('score_growth',0)}/현금{c.get('score_cash',0)}/독점{c.get('score_moat',0)}) | 고점대비 {m.get('drawdown_52w_pct')}%")
