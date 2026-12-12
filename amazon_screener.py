"""
아마존 3대 점검 기준 기반 폭락장 승자 기업 발굴 스크리너 (v2.0)
==============================================================
박종훈 소장 레터('주가가 94% 무너질 때, 아마존은 무엇을 보고 있었나') + 비평가·소장님 피드백 반영:
  1. 고객·매출 증가 추세 (35점): 매출 성장률(YoY) + 이익 성장률 (이익 -30%↓ 급감 시 1순위 제외)
  2. 겨울을 버틸 현금 체력 (35점): 순현금(현금/부채) + OCF(영업현금흐름)·FCF 병행 (공격적 재투자 기업 보정)
  3. 가격 결정력·독점력 (30점): 매출총이익률 + 영업이익률 + ROE (금융주 별도 회계 기준 적용)
  4. 사이클 12시(피크아웃) 경고 + 고평가(PER 50x↑) 경고 + 거시 타이밍 신호등(US10Y/VIX/SOXX) 연동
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


def evaluate_macro_gate(macro_snapshot: dict = None) -> dict:
    """
    대시보드 거시 지표(미 10년 금리·VIX·반도체 200일선)로 기업 발굴 탭의 진입 신호등 결정.
    박종훈 소장 12월 레터('그날' 조건: 금리 하락 + 이익 확인)와 일치시킴.
    """
    if not macro_snapshot:
        return {
            "mode": "cautious",
            "signal": "🟡 거시 연동 대기 (분할 관찰)",
            "color": "#d29922",
            "message": "거시 스냅샷 미연동 — 단독 스크리닝 결과이므로 금리·변동성 확인 후 분할 접근하세요.",
        }

    us10y = _safe_num((macro_snapshot.get("US10Y") or {}).get("current"))
    vix = _safe_num((macro_snapshot.get("VIX") or {}).get("current"))
    soxx_ma = _safe_num((macro_snapshot.get("SOXX") or {}).get("vs_ma200_pct"))
    qqq_ma = _safe_num((macro_snapshot.get("QQQ") or {}).get("vs_ma200_pct"))

    reasons = []
    if us10y is not None and us10y >= 4.3:
        reasons.append(f"미 10년 금리 {us10y}% (≥4.3% 고금리)")
    if vix is not None and vix >= 25.0:
        reasons.append(f"VIX {vix} (변동성 경보)")
    if soxx_ma is not None and soxx_ma < -10.0:
        reasons.append(f"반도체(SOXX) 200일선 {soxx_ma:+.1f}% (조정 진행)")

    if (us10y is not None and us10y >= 4.3) or (vix is not None and vix >= 25.0):
        return {
            "mode": "wait",
            "signal": "🔴 '그날' 대기 모드 · 실탄(단기채) 보존 우선",
            "color": "#f85149",
            "us10y": us10y,
            "vix": vix,
            "message": (
                f"현재 {' · '.join(reasons)} 상태입니다. 박종훈 소장 원칙(c8_3)상 아직 본격 매수 '그날' 전이므로, "
                f"아래 1순위 기업들은 지금 성급히 몰빵하지 말고 '관심목록(워치리스트)'에 올려둔 채 단기채(SGOV) 실탄을 지키며 금리 하락 전환을 기다리세요."
            ),
        }

    if (us10y is not None and us10y < 4.0) and (vix is None or vix < 22.0) and (qqq_ma is None or qqq_ma > -3.0):
        return {
            "mode": "go",
            "signal": "🟢 '그날' 분할 투입 개시 신호",
            "color": "#3fb950",
            "us10y": us10y,
            "vix": vix,
            "message": (
                f"미 10년 금리 {us10y}% 안정화 + 변동성 진정 — 아래 1순위 우량 독점 후보들을 단기채 실탄으로 3~6개월 분할 투입하기 좋은 환경입니다."
            ),
        }

    return {
        "mode": "cautious",
        "signal": "🟡 정찰·소액 분할 구간 (금리 4.0~4.3%)",
        "color": "#d29922",
        "us10y": us10y,
        "vix": vix,
        "message": (
            f"미 10년 금리 {us10y if us10y is not None else '--'}% 과도기 구간입니다. 1순위 후보 중 고평가·사이클 12시 경고가 없는 종목 위주로 소액 정찰 분할만 권장합니다."
        ),
    }


def score_company_fundamentals(
    metrics: dict,
    *,
    is_cyclical: bool = False,
    sector_type: str = "general",
    macro_mode: str = "cautious",
) -> dict:
    """
    재무 지표 딕셔너리를 입력받아 아마존 3대 기준 점수(100점) + 리스크 플래그 + 거시 연동 등급 산출.
    """
    rev_g = _safe_num(metrics.get("revenue_growth_pct"))
    earn_g = _safe_num(metrics.get("earnings_growth_pct"))
    gross_m = _safe_num(metrics.get("gross_margin_pct"))
    op_m = _safe_num(metrics.get("operating_margin_pct"))
    roe = _safe_num(metrics.get("roe_pct"))
    fcf = _safe_num(metrics.get("free_cashflow"))
    fcf_m = _safe_num(metrics.get("fcf_margin_pct"))
    ocf = _safe_num(metrics.get("operating_cashflow"))
    ocf_m = _safe_num(metrics.get("ocf_margin_pct"))
    cash_debt = _safe_num(metrics.get("cash_to_debt"))
    curr_ratio = _safe_num(metrics.get("current_ratio"))
    dd_52w = _safe_num(metrics.get("drawdown_52w_pct"))
    vs_ma200 = _safe_num(metrics.get("vs_ma200_pct"))
    fwd_pe = _safe_num(metrics.get("forward_pe"))

    is_financial = (sector_type == "financial")
    risk_flags = []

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
        s_growth += 10

    earnings_collapse = (earn_g is not None and earn_g <= -30.0)
    if earn_g is not None:
        if earn_g >= 15:
            s_growth += 10
        elif earn_g > 0:
            s_growth += 7
        elif earn_g >= -10:
            s_growth += 3
        elif earnings_collapse:
            risk_flags.append({
                "type": "earnings_drop",
                "badge": f"📉 이익 급감 ({earn_g:.0f}%)",
                "note": "전년 대비 이익이 30% 이상 급감 중 — 경쟁 심화·AI 대체 리스크 점검 전까지 1순위 보류",
            })
    else:
        s_growth += 4

    # 2. 겨울을 버틸 현금·재무 체력 (35점) — OCF(영업현금흐름) + 공격적 재투자 보정
    s_cash = 0
    aggressive_reinvest = False
    if is_financial:
        # 금융·은행업은 현금/부채·FCF 구조가 다르므로 ROE·영업이익률 기반 자본건전성 가중
        s_cash += 12 if (cash_debt is not None and cash_debt >= 0.5) else 8
        s_cash += 13 if (op_m is not None and op_m >= 30) else (9 if (op_m is not None and op_m >= 15) else 5)
        s_cash += 4 if (roe is not None and roe >= 15) else 2
        risk_flags.append({
            "type": "financial_model",
            "badge": "🏦 금융주 별도 기준",
            "note": "은행·핀테크는 회계상 매출총이익률·FCF 대신 영업이익률·ROE·연체율 중심으로 해석해야 합니다.",
        })
    else:
        if cash_debt is not None:
            if cash_debt >= 1.0:
                s_cash += 15
            elif cash_debt >= 0.5:
                s_cash += 11
            elif cash_debt >= 0.25:
                s_cash += 7
            else:
                s_cash += 2
        else:
            s_cash += 7

        if fcf is not None and fcf > 0:
            if fcf_m is not None and fcf_m >= 18:
                s_cash += 15
            elif fcf_m is not None and fcf_m >= 8:
                s_cash += 12
            else:
                s_cash += 9
        elif ocf is not None and ocf > 0 and (ocf_m is None or ocf_m >= 12):
            # AMZN / MELI처럼 본업 현금창출(OCF)은 탄탄한데 AI·물류 독점 투자로 FCF만 일시적 마이너스인 경우
            aggressive_reinvest = True
            s_cash += 11 if (ocf_m is not None and ocf_m >= 18) else 9
            risk_flags.append({
                "type": "reinvest_capex",
                "badge": f"🏗️ 공격적 재투자 (OCF 마진 {ocf_m:.0f}%)" if ocf_m is not None else "🏗️ 공격적 재투자 (OCF 흑자)",
                "note": "본업 영업현금흐름(OCF)은 탄탄하나 미래 독점을 위한 대규모 설비투자(CAPEX)로 FCF가 일시적 음수입니다. 투자 회수율(ROIC) 추적이 핵심입니다.",
            })
        elif fcf is None and ocf is None:
            s_cash += 7
        else:
            s_cash += 0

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
    if is_financial:
        # 금융주는 Gross Margin 대신 영업이익률(18점) + ROE(12점)로 해자 평가
        if op_m is not None:
            if op_m >= 35:
                s_moat += 18
            elif op_m >= 22:
                s_moat += 14
            elif op_m >= 12:
                s_moat += 9
            else:
                s_moat += 4
        else:
            s_moat += 8
        if roe is not None:
            if roe >= 20:
                s_moat += 12
            elif roe >= 12:
                s_moat += 8
            elif roe > 0:
                s_moat += 4
        else:
            s_moat += 4
    else:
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

    # 폭락장 할인도 판정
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

    # 사이클 12시(피크아웃) 경고 판정 — 박종훈 소장 c7_5 핵심 원칙:
    # CAPEX 사이클 기업이 '초호실적 + 낮은 PER(<18x)'인데 주가가 52주 고점 대비 -30% 이상 급락 중이면 피크아웃(12시) 의심!
    cycle_peak_warning = False
    if is_cyclical and (dd_52w is not None and dd_52w <= -30.0) and (
        (earn_g is not None and earn_g >= 40.0) or (fwd_pe is not None and 0 < fwd_pe <= 18.0)
    ):
        cycle_peak_warning = True
        risk_flags.append({
            "type": "cycle_12",
            "badge": "⏰ 사이클 12시(피크아웃) 의심",
            "note": "Part 7-5강 주의: 설비투자(CAPEX) 사이클 기업은 초호실적·저PER 구간에서 주가가 먼저 크게 꺾이는 '12시(정점)' 함정이 잦습니다. 과거 실적 100점을 곧이곧대로 믿지 말고 수주·CAPEX 감축 항복(6시) 신호를 확인하세요.",
        })

    # 최종 등급(tier) & 거시 신호등 연동 라벨 결정
    if earnings_collapse:
        tier = "selective"
        verdict = "⚠️ 이익 급감 주의 (관찰)"
        action_note = f"전년 대비 이익 급감({earn_g:.0f}%) 발생 — 현금·브랜드는 좋으나 사업 모델 훼손 여부 확인 전까지 1순위 제외"
    elif total_score >= 75 and is_discounted:
        if cycle_peak_warning:
            tier = "cycle_watch"
            verdict = "⏰ 사이클 정점 점검 (대기)"
            action_note = "과거 실적·현금은 최상급이나 설비투자 사이클 피크아웃(12시) 패턴 감지 — 저PER 함정 주의, CAPEX 조정 완료 후 접근"
        elif macro_mode == "wait":
            tier = "top_pick"
            verdict = "📋 '그날' 대기 워치리스트"
            if valuation_status == "overvalued":
                action_note = f"3대 기준 최상급+조정이나 고금리('그날' 전) + 고평가(PER {fwd_pe:.0f}x) — 단기채 실탄 지키며 추가 조정 대기"
            else:
                action_note = "3대 기준 최상급+주가 조정 — 거시 신호등(고금리)이 녹색으로 바뀔 때 가장 먼저 분할 투입할 핵심 워치리스트"
        else:
            tier = "top_pick"
            verdict = "🏆 폭락장 1순위 후보"
            if valuation_status == "overvalued":
                action_note = f"3대 기준 최상급+조정 구간이나 선행 PER({fwd_pe:.0f}x)이 높아 고평가 경고 — 급락 시 소액 분할 접근 권장"
            else:
                action_note = "고객·현금·가격결정력 3대 기준 최상급 + 주가 조정 구간 — 분할 매수 최우선 점검 대상"
    elif total_score >= 75:
        tier = "core_watch"
        verdict = "✅ 핵심 우량 (조정 대기)"
        action_note = "3대 기준 모두 최상위이나 현재 주가가 강세·고점권 — 조정 시 우선 편입 대기"
    elif total_score >= 55:
        tier = "selective"
        verdict = "🟡 선별 관찰"
        if aggressive_reinvest:
            action_note = "본업 영업현금(OCF)은 탄탄하며 대규모 재투자(CAPEX) 진행 중 — 투자 회수·마진 반등 확인 시 1순위 승격 후보"
        else:
            action_note = "일부 기준(현금/마진/성장 중 1~2개) 보완 필요 — 실적 추이와 밸류에이션 확인 후 접근"
    else:
        tier = "caution"
        verdict = "⚠️ 재무·사이클 주의"
        action_note = "현금 체력·가격 결정력 또는 성장성이 기준 미달 — 폭락장 방어력 취약 주의"

    highlights = []
    if rev_g is not None:
        highlights.append(f"매출성장 {rev_g:+.1f}%")
    if ocf_m is not None:
        highlights.append(f"OCF마진 {ocf_m:.1f}%")
    if gross_m is not None and not is_financial:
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
        "cycle_peak_warning": cycle_peak_warning,
        "aggressive_reinvest": aggressive_reinvest,
        "earnings_collapse": earnings_collapse,
        "risk_flags": risk_flags,
        "tier": tier,
        "verdict": verdict,
        "action_note": action_note,
        "highlights": " · ".join(highlights),
    }


def _fetch_single_company(item: dict, macro_mode: str = "cautious") -> dict:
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
        ocf = _safe_num(info.get("operatingCashflow"))
        total_rev = _safe_num(info.get("totalRevenue"))
        total_cash = _safe_num(info.get("totalCash"))
        total_debt = _safe_num(info.get("totalDebt"))
        curr_ratio = _safe_num(info.get("currentRatio"))
        fwd_pe = _safe_num(info.get("forwardPE"))
        mkt_cap = _safe_num(info.get("marketCap"))

        cash_to_debt = round(total_cash / total_debt, 2) if (total_cash is not None and total_debt and total_debt > 0) else (2.0 if (total_cash and total_cash > 0) else None)
        fcf_margin_pct = round((fcf / total_rev) * 100, 1) if (fcf is not None and total_rev and total_rev > 0) else None
        ocf_margin_pct = round((ocf / total_rev) * 100, 1) if (ocf is not None and total_rev and total_rev > 0) else None

        sector_type = item.get("sector_type") or ("financial" if "Financial" in str(info.get("sector", "")) else "general")
        is_cyclical = bool(item.get("is_cyclical", False))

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
            "operating_cashflow": ocf,
            "operating_cashflow_b": round(ocf / 1e9, 2) if ocf is not None else None,
            "ocf_margin_pct": ocf_margin_pct,
            "total_cash_b": round(total_cash / 1e9, 2) if total_cash is not None else None,
            "total_debt_b": round(total_debt / 1e9, 2) if total_debt is not None else None,
            "cash_to_debt": cash_to_debt,
            "current_ratio": round(curr_ratio, 2) if curr_ratio is not None else None,
        }

        scored = score_company_fundamentals(
            metrics,
            is_cyclical=is_cyclical,
            sector_type=sector_type,
            macro_mode=macro_mode,
        )
        return {
            "ticker": ticker,
            "name": item["name"],
            "size_tier": item.get("size_tier", "next_gen"),
            "is_cyclical": is_cyclical,
            "sector_type": sector_type,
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
            "cycle_peak_warning": False,
            "risk_flags": [],
            "tier": "error",
            "verdict": "⚠️ 수집 실패",
        }


def run_screener(macro_snapshot: dict = None, max_workers: int = 6) -> dict:
    """유니버스 전체 기업을 병렬 수집·채점하고 거시 타이밍 신호등과 결합"""
    if not os.path.exists(UNIVERSE_PATH):
        return {"generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), "companies": [], "error": "유니버스 파일 없음"}

    with open(UNIVERSE_PATH, "r", encoding="utf-8") as f:
        uni = json.load(f)
    items = uni.get("companies", [])
    macro_gate = evaluate_macro_gate(macro_snapshot)

    print(f"  🔎 아마존 3대 기준 기업 발굴 스크리닝 중 ({len(items)}개 기업 · 거시신호: {macro_gate['mode']})...")
    results = []
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        fut_map = {ex.submit(_fetch_single_company, it, macro_gate["mode"]): it for it in items}
        for fut in as_completed(fut_map):
            results.append(fut.result())

    tier_order = {"top_pick": 0, "core_watch": 1, "cycle_watch": 2, "selective": 3, "caution": 4, "error": 5}
    results.sort(key=lambda x: (tier_order.get(x.get("tier"), 9), -(x.get("total_score") or 0)))

    valid = [r for r in results if not r.get("error")]
    top_picks = [r for r in valid if r.get("tier") == "top_pick"]
    core_list = [r for r in valid if (r.get("total_score") or 0) >= 75]
    next_gen_list = [r for r in valid if r.get("size_tier") == "next_gen"]
    next_gen_top = [r for r in next_gen_list if r.get("tier") == "top_pick"]
    overvalued_cnt = len([r for r in valid if r.get("valuation_status") == "overvalued"])
    cycle12_cnt = len([r for r in valid if r.get("cycle_peak_warning")])
    dds = [r["metrics"]["drawdown_52w_pct"] for r in valid if r.get("metrics", {}).get("drawdown_52w_pct") is not None]
    avg_dd = round(sum(dds) / len(dds), 1) if dds else None

    print(f"    └─ 완료: {len(valid)}/{len(items)}개 수집 · 워치리스트 1순위 {len(top_picks)}개(중형 {len(next_gen_top)}개) · ⏰사이클12시 {cycle12_cnt}개 · 🔥고평가 {overvalued_cnt}개")
    return {
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "macro_gate": macro_gate,
        "criteria_summary": "초대형 5종 + 차세대 중형 15종 · OCF/FCF 병행 + 사이클 12시·이익 급감·고평가(PER 50x↑) 경고 + 거시 신호등 연동",
        "total_count": len(valid),
        "mega_count": len([r for r in valid if r.get("size_tier") == "mega"]),
        "next_gen_count": len(next_gen_list),
        "next_gen_top_count": len(next_gen_top),
        "top_pick_count": len(top_picks),
        "core_count": len(core_list),
        "overvalued_count": overvalued_cnt,
        "cycle12_count": cycle12_cnt,
        "avg_drawdown_52w_pct": avg_dd,
        "companies": results,
    }
