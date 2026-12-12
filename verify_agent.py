"""
박종훈 지식한방 강의 검증 에이전트 (v2.2)
=========================================
1. 정규강의 정리본 서두의 실제 작성 일자(Baseline) 대비 변화 추적
2. 최근 추세(3개월 / 6개월 / 1년 / 200일 이동평균선) + 14일 최소 숙성 분리 평가
3. FRED 공개 CSV(미국+한국) + yfinance + KRX 금 김치프리미엄 실시간 정량 검증
4. 2027~2028년 중기 방향성 · 선행지표 · 반대 시나리오(Counter-thesis) 연동
5. 실행 누적 히스토리 영구 보존(history_index.json) 및 오래된 결과 파일 자동 정리

사용법:
    python verify_agent.py              # 전체 주제 검증
    python verify_agent.py --theme 5    # Part 5 (AI) 만 검증
    python verify_agent.py --list       # 주제 목록 보기
"""

import argparse
import csv
import datetime
import glob
import io
import json
import os
import time
import warnings

warnings.filterwarnings("ignore")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
RESULTS_DIR = os.path.join(BASE_DIR, "results")


# ─────────────────────────────────────────
# 유틸리티 & 데이터 수집 함수
# ─────────────────────────────────────────

def _pct(new_val: float, old_val: float):
    if old_val is None or old_val == 0 or new_val is None:
        return None
    return round(((new_val - old_val) / old_val) * 100, 2)


def get_stock_data(ticker: str, baseline_dates: list) -> dict:
    """yfinance로 2년 히스토리를 수집하고 다중 기간 수익률, 200일선, 강의일 기준 변화를 계산"""
    try:
        import yfinance as yf
        t = yf.Ticker(ticker)
        hist = t.history(period="2y")
        if hist.empty:
            return {"error": "데이터 없음"}

        closes = hist["Close"].dropna()
        if closes.empty:
            return {"error": "종가 없음"}

        latest = float(closes.iloc[-1])
        latest_date = closes.index[-1].strftime("%Y-%m-%d")

        # 3개월(~63일), 6개월(~126일), 1년(~252일) 수익률
        idx_3m = max(0, len(closes) - 63)
        idx_6m = max(0, len(closes) - 126)
        idx_1y = max(0, len(closes) - 252)

        p_3m = float(closes.iloc[idx_3m])
        p_6m = float(closes.iloc[idx_6m])
        p_1y = float(closes.iloc[idx_1y])

        # 200일 이동평균선
        ma200 = float(closes.iloc[-200:].mean()) if len(closes) >= 200 else float(closes.mean())
        vs_ma200 = _pct(latest, ma200)

        # 각 강의 기준일(baseline_date) 대비 변화율 계산
        index_dates = [d.strftime("%Y-%m-%d") for d in closes.index]
        baselines = {}
        for bdate in baseline_dates:
            # 기준일 당일 또는 그 이후 가장 가까운 거래일 찾기
            matched_idx = None
            for i, dstr in enumerate(index_dates):
                if dstr >= bdate:
                    matched_idx = i
                    break
            if matched_idx is None:
                matched_idx = len(index_dates) - 1
            base_price = float(closes.iloc[matched_idx])
            baselines[bdate] = {
                "matched_date": index_dates[matched_idx],
                "price": round(base_price, 2),
                "change_pct": _pct(latest, base_price),
            }

        return {
            "ticker": ticker,
            "current": round(latest, 2),
            "latest_date": latest_date,
            "1y_ago": round(p_1y, 2),
            "change_pct_3m": _pct(latest, p_3m),
            "change_pct_6m": _pct(latest, p_6m),
            "change_pct_1y": _pct(latest, p_1y),
            "ma200": round(ma200, 2),
            "vs_ma200_pct": vs_ma200,
            "baselines": baselines,
            "timestamp": datetime.datetime.now().isoformat(),
        }
    except ImportError:
        return {"error": "yfinance 미설치 - pip install yfinance"}
    except Exception as e:
        return {"error": str(e)}


def get_fred_csv(series_id: str, meta: dict) -> dict:
    """API 키 없이 FRED 공개 CSV(fredgraph.csv)에서 실시간 시계열 수집"""
    fallback = {
        "FEDFUNDS": {"value": 3.88, "date": "2026-11-01", "name": "미 기준금리(%)", "unit": "%"},
        "CPIAUCSL": {"value": 3.0, "date": "2026-10-01", "name": "미국 CPI YoY(%)", "unit": "%"},
        "T10Y2Y": {"value": 0.21, "date": "2026-12-02", "name": "10년-2년 금리 스프레드(%)", "unit": "%"},
        "UNRATE": {"value": 4.1, "date": "2026-10-01", "name": "미국 실업률(%)", "unit": "%"},
        "WALCL": {"value": 6732.0, "date": "2026-11-25", "name": "연준 대차대조표(십억$)", "unit": "십억$"},
        "M2SL": {"value": 23532.8, "date": "2026-10-01", "name": "M2 통화량(십억$)", "unit": "십억$"},
        "T5YIFR": {"value": 2.13, "date": "2026-12-02", "name": "5년뒤 5년 기대인플레(%)", "unit": "%"},
        "BAMLH0A0HYM2": {"value": 3.51, "date": "2026-12-01", "name": "하이일드 신용스프레드(%)", "unit": "%"},
        "GFDEGDQ188S": {"value": 121.19, "date": "2026-04-01", "name": "미 연방부채/GDP(%)", "unit": "%"},
        "IRSTCI01KRM156N": {"value": 3.03, "date": "2026-10-01", "name": "한국 단기금리(%)", "unit": "%"},
        "IRLTLT01KRM156N": {"value": 4.21, "date": "2026-10-01", "name": "한국 10년 국채금리(%)", "unit": "%"},
    }

    try:
        import requests
        url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
        resp = requests.get(url, timeout=12)
        resp.raise_for_status()

        rows = []
        reader = csv.reader(io.StringIO(resp.text))
        next(reader, None)  # 헤더 스킵
        for row in reader:
            if len(row) >= 2 and row[1] not in ("", "."):
                try:
                    rows.append((row[0], float(row[1])))
                except ValueError:
                    continue

        if not rows:
            raise ValueError("유효한 관측치 없음")

        latest_date, latest_val = rows[-1]
        prev_date, prev_val = rows[-2] if len(rows) >= 2 else (latest_date, latest_val)

        # 약 1년 전 관측치 찾기 (365일 전 근접)
        dt_latest = datetime.datetime.strptime(latest_date, "%Y-%m-%d")
        target_1y = (dt_latest - datetime.timedelta(days=365)).strftime("%Y-%m-%d")
        val_1y = None
        for d, v in rows:
            if d >= target_1y:
                val_1y = v
                break
        if val_1y is None:
            val_1y = rows[0][1]

        yoy_pct = _pct(latest_val, val_1y)
        diff_1y = round(latest_val - val_1y, 2) if val_1y is not None else None

        # 단위 변환 및 YoY 처리
        display_val = round(latest_val, 2)
        if series_id == "CPIAUCSL":
            # CPI 지수 레벨 -> YoY % 로 변환
            display_val = yoy_pct if yoy_pct is not None else 0.0
        elif series_id == "WALCL":
            # 백만달러 -> 십억달러로 정규화
            display_val = round(latest_val / 1000.0, 1)
            prev_val = round(prev_val / 1000.0, 1)

        return {
            "series_id": series_id,
            "name": meta["name"],
            "unit": meta["unit"],
            "value": display_val,
            "raw_latest": round(latest_val, 3),
            "prev_value": round(prev_val, 2),
            "yoy_pct": yoy_pct,
            "diff_1y": diff_1y,
            "date": latest_date,
            "source": "FRED 실시간 CSV",
            "is_fallback": False,
        }
    except Exception as e:
        fb = fallback.get(series_id, {"value": None, "date": "N/A", "name": series_id, "unit": ""}).copy()
        fb["series_id"] = series_id
        fb["source"] = f"기준값 폴백 ({str(e)[:40]})"
        fb["is_fallback"] = True
        return fb


def get_market_snapshot(baseline_dates: list) -> dict:
    """주요 시장 지표 및 FRED 거시지표 스냅샷 수집"""
    print("  📡 시장 데이터 수집 중 (2년 히스토리 + 실시간 FRED)...")
    snapshot = {}

    tickers = {
        "DXY": "DX-Y.NYB",        # 달러 인덱스
        "GOLD": "GC=F",           # 금 선물
        "SILVER": "SI=F",         # 은 선물
        "COPPER": "HG=F",         # 구리 선물
        "CL": "CL=F",             # WTI 원유 선물
        "NG": "NG=F",             # 천연가스 선물
        "NVDA": "NVDA",           # 엔비디아
        "SOXX": "SOXX",           # 미국 반도체 ETF
        "MAGS": "MAGS",           # 매그니피센트7 빅테크 ETF
        "RSP": "RSP",             # 동일가중 S&P500 ETF
        "KWEB": "KWEB",           # 중국 인터넷/테크 ETF
        "SPY": "SPY",             # S&P500 ETF
        "QQQ": "QQQ",             # 나스닥100 ETF
        "XLI": "XLI",             # 미국 산업재 ETF
        "XLU": "XLU",             # 미국 전력/유틸리티 ETF
        "KOSPI": "^KS11",         # KOSPI
        "USD_KRW": "KRW=X",       # 달러/원 환율
        "USD_JPY": "JPY=X",       # 달러/엔 환율
        "BTC": "BTC-USD",         # 비트코인
        "VIX": "^VIX",            # 공포지수
        "URA": "URA",             # 우라늄 ETF
        "LIT": "LIT",             # 리튬/배터리 ETF
        "REMX": "REMX",           # 희토류/전략광물 ETF
        "US10Y": "^TNX",          # 미 10년 국채금리
        "TLT": "TLT",             # 미 20년+ 장기국채 ETF
        "HYG": "HYG",             # 하이일드 채권 ETF
        "SGOV": "SGOV",           # 미국 초단기국채 ETF (수량 자동평가)
        "SAMSUNG": "005930.KS",   # 삼성전자 (한국 반도체·수량 자동평가)
        "HYNIX": "000660.KS",     # SK하이닉스 (한국 반도체·수량 자동평가)
        "KRX_GOLD_ETF": "411060.KS",  # ACE KRX금현물 ETF
        "KODEX200": "069500.KS",      # KODEX 200 ETF
        "TIGER_SP500": "360750.KS",   # TIGER 미국S&P500 ETF
        "TIGER_NDX": "133690.KS",     # TIGER 미국나스닥100 ETF
    }

    for name, ticker in tickers.items():
        print(f"    └─ {name:8s} ({ticker:8s})...", end=" ", flush=True)
        data = get_stock_data(ticker, baseline_dates)
        snapshot[name] = data
        if "error" not in data:
            print(f"✓ {data['current']} (1Y {data.get('change_pct_1y', '--')}%)")
        else:
            print(f"✗ {data['error']}")
        time.sleep(0.15)

    fred_meta = {
        "FEDFUNDS": {"name": "미 기준금리(%)", "unit": "%"},
        "CPIAUCSL": {"name": "미국 CPI YoY(%)", "unit": "%"},
        "T10Y2Y": {"name": "10년-2년 금리 스프레드(%)", "unit": "%"},
        "UNRATE": {"name": "미국 실업률(%)", "unit": "%"},
        "WALCL": {"name": "연준 대차대조표(십억$)", "unit": "십억$"},
        "M2SL": {"name": "M2 통화량(십억$)", "unit": "십억$"},
        "T5YIFR": {"name": "5년뒤 5년 기대인플레(%)", "unit": "%"},
        "BAMLH0A0HYM2": {"name": "하이일드 신용스프레드(%)", "unit": "%"},
        "GFDEGDQ188S": {"name": "미 연방부채/GDP(%)", "unit": "%"},
        "IRSTCI01KRM156N": {"name": "한국 단기금리(%)", "unit": "%"},
        "IRLTLT01KRM156N": {"name": "한국 10년 국채금리(%)", "unit": "%"},
    }

    print("  🏛️ FRED 거시경제 지표 수집 중...")
    for series_id, meta in fred_meta.items():
        res = get_fred_csv(series_id, meta)
        snapshot[f"FRED_{series_id}"] = res
        print(f"    └─ {meta['name']}: {res.get('value')}{meta.get('unit','')} ({res.get('date')})")

    # KRX 금현물 실시간 시세 및 김치프리미엄(괴리율) 계산
    snapshot["KRX_GOLD_KP"] = get_krx_gold_kimchi_premium(snapshot)
    kp = snapshot["KRX_GOLD_KP"]
    if kp.get("kimchi_premium_pct") is not None:
        print(f"  🥇 KRX 금 김치프리미엄: 국내 {kp['krx_krw_per_g']:,}원/g vs 국제환산 {kp['intl_krw_per_g']:,}원/g → {kp['kimchi_premium_pct']:+.2f}% ({kp['signal']})")
    else:
        print(f"  ⚠️ KRX 금 김치프리미엄 계산 불가: {kp.get('error', '데이터 부족')}")

    return snapshot


def get_krx_gold_kimchi_premium(snapshot: dict) -> dict:
    """네이버 금융 KRX 금현물 시세(원/g)와 국제 금(GC=F)×환율 환산가를 비교해 실시간 김치프리미엄 산출"""
    gold_usd = (snapshot.get("GOLD") or {}).get("current")
    usd_krw = (snapshot.get("USD_KRW") or {}).get("current")
    if not gold_usd or not usd_krw:
        return {"error": "국제 금 또는 환율 데이터 누락"}

    intl_krw_per_g = round((gold_usd * usd_krw) / 31.1034768)
    try:
        import requests
        url = "https://m.stock.naver.com/front-api/marketIndex/productDetail?category=metals&reutersCode=M04020000"
        resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
        resp.raise_for_status()
        res = resp.json().get("result", {})
        raw_price = str(res.get("closePrice", "")).replace(",", "").strip()
        krx_krw_per_g = int(round(float(raw_price)))
        traded_at = str(res.get("localTradedAt", ""))[:16].replace("T", " ")
        kp_pct = round(((krx_krw_per_g - intl_krw_per_g) / intl_krw_per_g) * 100, 2)

        if kp_pct >= 5.0:
            signal = "🔴 김프 과열 (추격 매수 주의)"
        elif kp_pct >= 2.0:
            signal = "🟡 김프 다소 높음 (분할 접근)"
        elif kp_pct >= -2.0:
            signal = "🟢 정상 괴리 (KRX 금 매수 적합)"
        else:
            signal = "🟢 역프리미엄 (KRX 금 매수 유리)"

        return {
            "krx_krw_per_g": krx_krw_per_g,
            "intl_krw_per_g": intl_krw_per_g,
            "kimchi_premium_pct": kp_pct,
            "signal": signal,
            "traded_at": traded_at,
            "source": "네이버 금융 KRX 금현물",
        }
    except Exception as e:
        return {
            "intl_krw_per_g": intl_krw_per_g,
            "error": f"KRX 금현물 조회 실패 ({str(e)[:40]})",
        }


# ─────────────────────────────────────────
# 기준일/추세 · 시계 분류 · 데이터 건전성 헬퍼
# ─────────────────────────────────────────

MATURITY_MIN_DAYS = 14
RULES_FROZEN_VERSION = "v2.3"
RULES_FROZEN_SINCE = "2026-12-12"
RULES_FROZEN_UNTIL = "2027-03-12"


def _days_elapsed(date_str: str, ref_date: datetime.date = None):
    """기준일로부터 경과 일수 계산"""
    if not date_str:
        return None
    try:
        dt = datetime.datetime.strptime(date_str[:10], "%Y-%m-%d").date()
        ref = ref_date or datetime.date.today()
        return (ref - dt).days
    except Exception:
        return None


def _classify_horizon(horizon: str) -> str:
    """예측 시계 문자열을 short_mid / mid / long 3개 버킷으로 분류"""
    h = (horizon or "").strip()
    if h.startswith("단기"):
        return "short_mid"
    if h.startswith("장기") or h.startswith("중장기"):
        return "long"
    return "mid"


def build_data_health(snapshot: dict) -> dict:
    """yfinance 수집 실패 및 FRED 폴백 발생 여부를 점검해 대시보드 경고용 메타데이터 생성"""
    yf_failed = []
    fred_fallback = []
    total_yf = 0
    total_fred = 0

    for k, v in snapshot.items():
        if not isinstance(v, dict) or k == "KRX_GOLD_KP":
            continue
        if k.startswith("FRED_"):
            total_fred += 1
            if v.get("is_fallback") or "폴백" in str(v.get("source", "")):
                fred_fallback.append({
                    "key": k,
                    "name": v.get("name", k),
                    "date": v.get("date", "N/A"),
                    "source": v.get("source", "폴백"),
                })
        else:
            total_yf += 1
            if "error" in v or v.get("current") is None:
                yf_failed.append({
                    "key": k,
                    "error": v.get("error", "종가 없음"),
                })

    is_healthy = (len(yf_failed) == 0 and len(fred_fallback) == 0)
    warnings_list = []
    if fred_fallback:
        names = ", ".join(x["name"] for x in fred_fallback[:4])
        extra = f" 외 {len(fred_fallback) - 4}건" if len(fred_fallback) > 4 else ""
        warnings_list.append(f"FRED 거시지표 {len(fred_fallback)}건이 실시간이 아닌 기준값 폴백으로 대체됨 ({names}{extra})")
    if yf_failed:
        names = ", ".join(x["key"] for x in yf_failed[:5])
        extra = f" 외 {len(yf_failed) - 5}건" if len(yf_failed) > 5 else ""
        warnings_list.append(f"시장 티커 {len(yf_failed)}건 수집 실패 ({names}{extra})")

    return {
        "is_healthy": is_healthy,
        "total_yf": total_yf,
        "ok_yf": total_yf - len(yf_failed),
        "total_fred": total_fred,
        "ok_fred": total_fred - len(fred_fallback),
        "yfinance_failed": yf_failed,
        "fred_fallback": fred_fallback,
        "warning_message": " · ".join(warnings_list) if warnings_list else "모든 실시간 시장·FRED 지표가 정상 수집되었습니다.",
    }


# ─────────────────────────────────────────
# 시점 경과 · 선반영 · 후속 국면 전환 자동 해석
# ─────────────────────────────────────────

CLAIM_PRIMARY_TICKER = {
    "c1_2": "DXY",
    "c1_3": "GOLD",
    "c1_4": "BTC",
    "c2_2": "USD_KRW",
    "c2_3": "SPY",
    "c3_2": "XLI",
    "c4_1": "TLT",
    "c4_2": "US10Y",
    "c4_3": "USD_JPY",
    "c5_1": "SOXX",
    "c5_2": "QQQ",
    "c5_4": "MAGS",
    "c6_1": "REMX",
    "c6_2": "COPPER",
    "c6_3": "URA",
    "c6_4": "SILVER",
    "c6_5": "CL",
    "c7_1": "KOSPI",
    "c7_3": "SOXX",
    "c7_5": "SOXX",
    "c8_1": "KOSPI",
    "c8_2": "MAGS",
    "c8_3": "US10Y",
    "c8_4": "KOSPI",
    "c8_5": "MAGS",
}

# 초기 강의 이후 후속 칼럼·레터에서 국면 전환/보완이 제시된 주장 매핑
SUPERSEDED_BY_MAP = {
    "c5_1": {
        "ref_id": "c8_2",
        "ref_date": "2026-12-07",
        "note": "후속 칼럼(c8_2, 12/7)에서 'AI 곡괭이 가격 하락 시 이익이 플랫폼·희소성 기업으로 이동'하는 다음 국면이 제시되었습니다.",
    },
    "c2_3": {
        "ref_id": "c7_5",
        "ref_date": "2026-12-11",
        "note": "후속 강의(c7_5, 12/11)에서 단순 국가 비교를 넘어 '설비투자 사이클(반도체) vs 복리 플랫폼' 분리 대응으로 정교화되었습니다.",
    },
    "c8_1": {
        "ref_id": "c8_4",
        "ref_date": "2026-12-01",
        "note": "후속 레터(c8_4)의 2월 MSCI 정기변경·자사주 소진 이후 '와야 할 돈(금리 하락)' 유입 여부와 함께 추적해야 합니다.",
    },
}


def _build_timing_context(cid: str, claim_date: str, days_elapsed, raw_verdict: str, snapshot: dict) -> dict:
    """모든 주장에 대해 시점 경과·선반영 후 조정·후속 국면 전환 맥락을 자동 산출"""
    is_refuted = "❌" in (raw_verdict or "")
    is_partial = "🟡" in (raw_verdict or "")
    sup = SUPERSEDED_BY_MAP.get(cid)

    pkey = CLAIM_PRIMARY_TICKER.get(cid)
    p_snap = snapshot.get(pkey, {}) if pkey else {}
    c1y = p_snap.get("change_pct_1y") if isinstance(p_snap, dict) else None
    cur = p_snap.get("current") if isinstance(p_snap, dict) else None

    # 구조적 고점대(선반영) 여부 판별
    high_level_priced_in = False
    if cid == "c1_3" and cur is not None and cur > 2500:
        high_level_priced_in = True
    elif cid == "c6_2" and cur is not None:
        c_ton = (cur / 100.0 if cur >= 100 else cur) * 2204.62
        if c_ton > 10000:
            high_level_priced_in = True
    elif cid == "c6_4" and cur is not None and cur > 35:
        high_level_priced_in = True
    elif c1y is not None and c1y >= 15.0:
        high_level_priced_in = True

    timing_badge = ""
    timing_type = "normal"
    timing_note = ""

    if sup and (is_refuted or is_partial):
        timing_type = "phase_shift"
        timing_badge = "🔄 후속 강의로 국면 전환"
        y1_txt = f" ({pkey} 1년 누적 {c1y:+.1f}%로 선행 상승 후 조정)" if c1y is not None else ""
        timing_note = f"강의일({claim_date}) 이후 기준으로는 조정 구간이나{y1_txt}, {sup['note']}"
    elif (is_refuted or is_partial) and high_level_priced_in:
        timing_type = "priced_in"
        timing_badge = "⏳ 선반영 후 조정"
        y1_txt = f" (1년 누적 {c1y:+.1f}%)" if c1y is not None else ""
        timing_note = f"강의 시점에 이미 구조적 고점대에 진입해 있어 강의일 이후 기준으로는 조정 구간이나{y1_txt}, 절대 가격대 자체는 고강세 레벨을 유지 중입니다. 이론 반증이 아닌 고점 선반영 후 조정으로 해석해야 합니다."
    elif is_refuted:
        timing_type = "trend_miss"
        timing_badge = "📉 추세 자체 엇갈림"
        y1_txt = f" ({pkey} 1년 {c1y:+.1f}%)" if c1y is not None else ""
        timing_note = f"강의일 이후뿐 아니라 중기 추세{y1_txt}에서도 주장 방향과 엇갈리고 있습니다. 반대 시나리오 점검이 필요합니다."
    elif sup:
        timing_type = "phase_shift"
        timing_badge = f"🔗 후속 보완({sup['ref_id']})"
        timing_note = sup["note"]
    elif days_elapsed is not None and days_elapsed >= 180:
        timing_type = "aged"
        timing_badge = "🕒 6개월+ 경과"
        timing_note = f"작성 후 {days_elapsed}일이 경과한 초기 강의입니다. 시장 국면 변화 여부를 최신 Part 7~8 및 유튜브 검증과 함께 확인하세요."

    return {
        "timing_type": timing_type,
        "timing_badge": timing_badge,
        "timing_note": timing_note,
        "superseded_by": sup["ref_id"] if sup else None,
    }


def _base_info(snap_item: dict, claim_date: str):
    """특정 자산의 강의 기준일 대비 수익률 반환"""
    if not snap_item or "baselines" not in snap_item:
        return None
    return snap_item["baselines"].get(claim_date)


def _fmt_trend(label: str, snap_item: dict, claim_date: str) -> str:
    if not snap_item or "current" not in snap_item:
        return f"{label}: 데이터 없음"
    b = _base_info(snap_item, claim_date)
    base_txt = f"강의일({b['matched_date']}) 대비 {b['change_pct']:+.1f}%" if b and b["change_pct"] is not None else "강의일 대비 N/A"
    m3 = snap_item.get("change_pct_3m")
    m3_txt = f"최근 3개월 {m3:+.1f}%" if m3 is not None else ""
    ma_txt = f"200일선 대비 {snap_item['vs_ma200_pct']:+.1f}%" if snap_item.get("vs_ma200_pct") is not None else ""
    parts = [p for p in [base_txt, m3_txt, ma_txt] if p]
    return f"{label} 현재 {snap_item['current']:,} (" + " · ".join(parts) + ")"


# ─────────────────────────────────────────
# 검증 판단 엔진 (25개 전체 정량 평가)
# ─────────────────────────────────────────

def evaluate_claim(claim: dict, snapshot: dict, part_baseline: str) -> dict:
    """각 주장을 강의 기준일(Baseline)과 최근 추세로 검증"""
    cid = claim["id"]
    category = claim["category"]
    claim_date = claim.get("claim_date", part_baseline)

    verdict = "🟡 판단유보"
    score = 50
    evidence = []
    notes = []
    baseline_change_pct = None

    # ── Part 1: 화폐/달러/금 ──────────────────────
    if cid == "c1_1":  # 고물가 뉴노멀
        cpi = snapshot.get("FRED_CPIAUCSL", {})
        t5 = snapshot.get("FRED_T5YIFR", {})
        val = cpi.get("value")
        t5_val = t5.get("value")
        if val is not None:
            evidence.append(f"미국 CPI YoY = {val}% ({cpi.get('date')}, {cpi.get('source')})")
        if t5_val is not None:
            evidence.append(f"5년 뒤 5년 기대인플레(T5YIFR) = {t5_val}%")
        if val is not None:
            if val >= 3.0 or (t5_val is not None and t5_val >= 2.5):
                verdict, score = "✅ 확인됨", 85
                notes.append("물가 3%대 이상 고착 또는 장기 기대인플레 상승 상태")
            elif val >= 2.2:
                verdict, score = "🟡 부분확인", 60
                notes.append("연준 목표(2.0%)는 상회하나 3% 미만으로 둔화 중")
            else:
                verdict, score = "❌ 반증됨", 25
                notes.append("물가가 2% 목표 이하로 안착")

    elif cid == "c1_2":  # 달러 패권 약화
        dxy = snapshot.get("DXY", {})
        gold = snapshot.get("GOLD", {})
        if "current" in dxy:
            b = _base_info(dxy, claim_date)
            baseline_change_pct = b["change_pct"] if b else None
            evidence.append(_fmt_trend("DXY 달러인덱스", dxy, claim_date))
            if dxy["current"] < 100:
                verdict, score = "✅ 확인됨", 82
            elif dxy["current"] < 105:
                verdict, score = "🟡 부분확인", 55
                notes.append("달러인덱스 100~105 박스권, 추세 전환 여부 주시")
            else:
                verdict, score = "❌ 반증됨", 28
                notes.append("DXY 105 이상 강달러 지속(단기 반증)")
        if "current" in gold:
            evidence.append(_fmt_trend("금 선물(GC=F)", gold, claim_date))

    elif cid == "c1_3":  # 금 가격 상승 (절대 레벨 편향 제거: 방향성 + 레벨 병행)
        gold = snapshot.get("GOLD", {})
        if "current" in gold:
            b = _base_info(gold, claim_date)
            baseline_change_pct = b["change_pct"] if b else None
            evidence.append(_fmt_trend("금 선물(GC=F)", gold, claim_date))
            g_cur = gold["current"]
            if g_cur > 2500 and baseline_change_pct is not None and baseline_change_pct >= 5:
                verdict, score = "✅ 확인됨", 90
                notes.append("고가격대 유지 및 강의일 이후 뚜렷한 상승(+5% 이상) 모두 충족")
            elif g_cur > 2500 and (baseline_change_pct is None or baseline_change_pct >= 0):
                verdict, score = "✅ 확인됨", 80
                notes.append("절대 가격 강세 및 강의일 대비 상승 유지")
            elif g_cur > 2500 and baseline_change_pct >= -5:
                verdict, score = "🟡 부분확인", 66
                notes.append("절대 가격은 고점권($2,500+)이나 강의일 대비 보합·소폭 조정 구간")
            elif g_cur > 2500:
                verdict, score = "🟡 부분확인", 54
                notes.append("절대 가격은 구조적 강세권($2,500+) 유지 중이나 강의일(고점) 대비 조정 — 반증이 아닌 숨고르기")
            elif g_cur > 2200:
                verdict, score = "🟡 부분확인", 50
            else:
                verdict, score = "❌ 반증됨", 28
                notes.append("금 가격 $2,200 하회 — 구조적 강세 논리 반증")

    elif cid == "c1_4":  # 디지털 화폐 성장
        btc = snapshot.get("BTC", {})
        if "current" in btc:
            b = _base_info(btc, claim_date)
            baseline_change_pct = b["change_pct"] if b else None
            evidence.append(_fmt_trend("비트코인(BTC-USD)", btc, claim_date))
            ma_gap = btc.get("vs_ma200_pct") or 0
            if (baseline_change_pct is not None and baseline_change_pct > 10) or ma_gap > 5:
                verdict, score = "✅ 확인됨", 82
            elif (baseline_change_pct is not None and baseline_change_pct > -15):
                verdict, score = "🟡 부분확인", 55
                notes.append("디지털 자산 변동성 구간, 200일선 회복 여부 주시")
            else:
                verdict, score = "❌ 반증됨", 30

    # ── Part 2: 금리/환율 ──────────────────────────
    elif cid == "c2_1":  # 고금리 지속
        rate = snapshot.get("FRED_FEDFUNDS", {})
        us10y = snapshot.get("US10Y", {})
        val = rate.get("value")
        y10 = us10y.get("current")
        if val is not None:
            evidence.append(f"미 기준금리(FEDFUNDS) = {val}% ({rate.get('date')}, 1년 전 대비 {rate.get('diff_1y', '--'):+}%p)")
        if y10 is not None:
            evidence.append(_fmt_trend("미 10년 국채금리", us10y, claim_date))
        if val is not None:
            if val >= 4.0 or (y10 is not None and y10 >= 4.5):
                verdict, score = "✅ 확인됨", 84
                notes.append("기준금리 인하에도 장기 시장금리(10년물)가 높은 수준 유지")
            elif val >= 3.25:
                verdict, score = "🟡 부분확인", 62
                notes.append("기준금리는 점진 인하 중이나 과거 저금리 복귀는 아님")
            else:
                verdict, score = "❌ 반증됨", 25

    elif cid == "c2_2":  # 원화 약세 (절대 환율 + 강의일 대비 방향성 병행)
        krw = snapshot.get("USD_KRW", {})
        if "current" in krw:
            b = _base_info(krw, claim_date)
            baseline_change_pct = b["change_pct"] if b else None
            evidence.append(_fmt_trend("USD/KRW 환율", krw, claim_date))
            r = krw["current"]
            if r >= 1350 and (baseline_change_pct is None or baseline_change_pct >= -2.0):
                verdict, score = "✅ 확인됨", 88
                notes.append("1,350원 이상 고환율 및 강의일 대비 약세 기조 유지")
            elif r >= 1300 and (baseline_change_pct is not None and baseline_change_pct >= 0):
                verdict, score = "✅ 확인됨", 80
                notes.append("1,300원대 고환율 고착 및 강의일 대비 추가 원화 약세")
            elif r >= 1300 and (baseline_change_pct is not None and baseline_change_pct < -3.0):
                verdict, score = "🟡 부분확인", 56
                notes.append("절대 환율은 1,300원대이나 강의일 대비 원화 강세(환율 하락) 진행 중")
            elif r >= 1300:
                verdict, score = "🟡 부분확인", 64
                notes.append("1,300원대 유지 중이나 강의일 대비 소폭 하락·박스권")
            elif r >= 1230:
                verdict, score = "🟡 부분확인", 50
            else:
                verdict, score = "❌ 반증됨", 25
                notes.append("환율 1,230원 하회 — 원화 약세 논리 반증")

    elif cid == "c2_3":  # 달러 자산 우위
        spy = snapshot.get("SPY", {})
        kospi = snapshot.get("KOSPI", {})
        if "current" in spy and "current" in kospi:
            b_spy = _base_info(spy, claim_date)
            b_kos = _base_info(kospi, claim_date)
            p_spy = b_spy["change_pct"] if b_spy else spy.get("change_pct_1y")
            p_kos = b_kos["change_pct"] if b_kos else kospi.get("change_pct_1y")
            evidence.append(_fmt_trend("SPY(미국 S&P500)", spy, claim_date))
            evidence.append(_fmt_trend("KOSPI", kospi, claim_date))
            if p_spy is not None and p_kos is not None:
                diff = p_spy - p_kos
                baseline_change_pct = round(diff, 2)
                evidence.append(f"강의일({claim_date}) 대비 격차(SPY - KOSPI): {diff:+.1f}%p")
                if diff > 5:
                    verdict, score = "✅ 확인됨", 85
                elif diff > -5:
                    verdict, score = "🟡 부분확인", 55
                else:
                    verdict, score = "❌ 반증됨", 28
                    notes.append("강의 기준일 이후 한국 증시가 미국 증시를 아웃퍼폼")

    # ── Part 3: 경기사이클 ─────────────────────────
    elif cid == "c3_1":  # 역커브 → 침체
        spread = snapshot.get("FRED_T10Y2Y", {})
        unrate = snapshot.get("FRED_UNRATE", {})
        val = spread.get("value")
        u_val = unrate.get("value")
        u_diff = unrate.get("diff_1y")
        if val is not None:
            evidence.append(f"10년-2년 금리 스프레드 = {val:+.2f}% ({spread.get('date')})")
        if u_val is not None:
            evidence.append(f"미국 실업률 = {u_val}% (1년 변화: {u_diff:+.2f}%p)" if u_diff is not None else f"미국 실업률 = {u_val}%")
        if val is not None:
            if val > 0 and u_diff is not None and u_diff >= 0.5:
                verdict, score = "⚠️ 경고 진행중", 78
                notes.append("역커브 정상화 이후 실업률 상승 → 침체 시차 경보 점등")
            elif val > 0:
                verdict, score = "🟡 부분확인", 58
                notes.append("역커브 해소(정상화) 구간 진입 — 향후 12개월 고용 지표 주시 필요")
            else:
                verdict, score = "⚠️ 경고 진행중", 70

    elif cid == "c3_2":  # 비선형 경기사이클 (XLI 산업재 + SPY)
        xli = snapshot.get("XLI", {})
        spy = snapshot.get("SPY", {})
        if "current" in xli:
            b = _base_info(xli, claim_date)
            baseline_change_pct = b["change_pct"] if b else None
            evidence.append(_fmt_trend("XLI(미국 산업재)", xli, claim_date))
            if "current" in spy:
                evidence.append(_fmt_trend("SPY(S&P500)", spy, claim_date))
            ma_gap = xli.get("vs_ma200_pct") or 0
            m3 = xli.get("change_pct_3m") or 0
            if ma_gap > 3 and (baseline_change_pct is None or baseline_change_pct > 5):
                verdict, score = "✅ 확인됨", 80
                notes.append("실물 산업재가 200일선을 상회하며 J커브 확장 국면 유지")
            elif ma_gap >= -3:
                verdict, score = "🟡 부분확인", 58
                notes.append(f"산업재 최근 3개월 {m3:+.1f}% — 변곡점 통과 중")
            else:
                verdict, score = "⚠️ 경고 진행중", 68
                notes.append("산업재 200일선 하회 — 경기 수축 구간 진입 경계")

    elif cid == "c3_3":  # 위기 전조 (VIX + 하이일드 스프레드)
        vix = snapshot.get("VIX", {})
        hy = snapshot.get("FRED_BAMLH0A0HYM2", {})
        hyg = snapshot.get("HYG", {})
        v = vix.get("current")
        hy_val = hy.get("value")
        if v is not None:
            evidence.append(f"VIX 공포지수 = {v} (200일선 대비 {vix.get('vs_ma200_pct', '--')}%)")
        if hy_val is not None:
            evidence.append(f"미국 하이일드 신용스프레드 = {hy_val}% ({hy.get('date')})")
        if "current" in hyg:
            evidence.append(_fmt_trend("HYG(하이일드 ETF)", hyg, claim_date))
        if (v is not None and v >= 28) or (hy_val is not None and hy_val >= 4.5):
            verdict, score = "✅ 확인됨", 85
        elif (v is not None and v >= 19) or (hy_val is not None and hy_val >= 3.3):
            verdict, score = "🟡 부분확인", 58
            notes.append("경계 구간(VIX 19~28 / 하이일드 3.3~4.5%) — 신용 리스크 상시 추적")
        else:
            verdict, score = "❌ 반증됨", 30
            notes.append("변동성·신용스프레드 안정 상태")

    # ── Part 4: 부채/금리 반란 ─────────────────────
    elif cid == "c4_1":  # 미국 부채/GDP & 채권 불안
        debt = snapshot.get("FRED_GFDEGDQ188S", {})
        tlt = snapshot.get("TLT", {})
        d_val = debt.get("value")
        if d_val is not None:
            evidence.append(f"미국 연방부채/GDP = {d_val}% ({debt.get('date')})")
        if "current" in tlt:
            b = _base_info(tlt, claim_date)
            baseline_change_pct = b["change_pct"] if b else None
            evidence.append(_fmt_trend("TLT(미 20년+ 국채 ETF)", tlt, claim_date))
        if d_val is not None:
            tlt_drop = (baseline_change_pct is not None and baseline_change_pct < -2)
            if d_val >= 120 and tlt_drop:
                verdict, score = "✅ 확인됨", 88
                notes.append("부채 비율 120% 상회 + 장기국채 가격 하락(금리 불안 현실화)")
            elif d_val >= 120:
                verdict, score = "🟡 부분확인", 68
                notes.append("부채/GDP 120% 초과 지속, 장기채 가격 반등 여부 주시")
            else:
                verdict, score = "❌ 반증됨", 30

    elif cid == "c4_2":  # 장기금리 상승 (금리 반란 — 레벨 + 방향성 병행)
        us10y = snapshot.get("US10Y", {})
        if "current" in us10y:
            b = _base_info(us10y, claim_date)
            baseline_change_pct = b["change_pct"] if b else None
            evidence.append(_fmt_trend("미 10년 국채금리(^TNX)", us10y, claim_date))
            r = us10y["current"]
            if r >= 5.0:
                verdict, score = "✅ 확인됨", 92
                notes.append("10년물 5.0% 돌파 — 금리 반란 시나리오 현실화")
            elif r >= 4.5 and (baseline_change_pct is None or baseline_change_pct >= 0):
                verdict, score = "✅ 확인됨", 80
                notes.append("10년물 4.5% 이상 고금리 유지 및 강의일 대비 상승")
            elif r >= 4.2:
                verdict, score = "🟡 부분확인", 62 if (baseline_change_pct is None or baseline_change_pct >= -3) else 54
                notes.append("4.2% 이상 고금리 구간이나 5% 돌파 전 공방")
            else:
                verdict, score = "❌ 반증됨", 25
                notes.append("미 10년 금리 4.2% 하회 — 장기금리 안정화")

    elif cid == "c4_3":  # 일본 엔화 충격
        jpy = snapshot.get("USD_JPY", {})
        if "current" in jpy:
            b = _base_info(jpy, claim_date)
            baseline_change_pct = b["change_pct"] if b else None
            evidence.append(_fmt_trend("USD/JPY 환율", jpy, claim_date))
            if jpy["current"] < 140:
                verdict, score = "✅ 확인됨", 85
                notes.append("엔화 강세 전환 — 글로벌 엔 캐리 청산 압력 현실화")
            elif jpy["current"] > 155:
                verdict, score = "🟡 부분확인", 52
                notes.append("엔 약세 극심(155+) — BOJ 추가 개입·금리 인상 리스크 잠복")
            else:
                verdict, score = "🟡 부분확인", 58

    # ── Part 5: AI 혁명 ───────────────────────────
    elif cid == "c5_1":  # AI 인프라(곡괭이) 우위
        nvda = snapshot.get("NVDA", {})
        soxx = snapshot.get("SOXX", {})
        xlu = snapshot.get("XLU", {})
        if "current" in nvda:
            b_n = _base_info(nvda, claim_date)
            baseline_change_pct = b_n["change_pct"] if b_n else None
            evidence.append(_fmt_trend("NVDA", nvda, claim_date))
        if "current" in soxx:
            b_s = _base_info(soxx, claim_date)
            evidence.append(_fmt_trend("SOXX(반도체 ETF)", soxx, claim_date))
        if "current" in xlu:
            evidence.append(_fmt_trend("XLU(전력 유틸리티)", xlu, claim_date))

        # 강의 기준일 대비(혹은 200일선)로 종합 판단
        soxx_base = _base_info(soxx, claim_date)["change_pct"] if _base_info(soxx, claim_date) else None
        nvda_base = baseline_change_pct
        ref_vals = [v for v in [nvda_base, soxx_base] if v is not None]
        avg_base = sum(ref_vals) / len(ref_vals) if ref_vals else 0
        if avg_base > 10 or (soxx.get("vs_ma200_pct") or 0) > 5:
            verdict, score = "✅ 확인됨", 82
            notes.append("강의일 이후 반도체/AI 인프라 상승세 또는 200일선 상회")
        elif avg_base > -10:
            verdict, score = "🟡 부분확인", 56
            notes.append("NVDA 단기 조정 속 반도체·전력 인프라 동향 혼조")
        else:
            verdict, score = "❌ 반증됨", 30
            notes.append("강의일 이후 AI 인프라 주가 약세 전환")

    elif cid == "c5_2":  # 미중 AI 패권 (QQQ/SOXX vs KWEB)
        qqq = snapshot.get("QQQ", {})
        kweb = snapshot.get("KWEB", {})
        if "current" in qqq and "current" in kweb:
            b_q = _base_info(qqq, claim_date)
            b_k = _base_info(kweb, claim_date)
            pq = b_q["change_pct"] if b_q else qqq.get("change_pct_1y")
            pk = b_k["change_pct"] if b_k else kweb.get("change_pct_1y")
            evidence.append(_fmt_trend("QQQ(미국 나스닥100)", qqq, claim_date))
            evidence.append(_fmt_trend("KWEB(중국 테크 ETF)", kweb, claim_date))
            if pq is not None and pk is not None:
                gap = pq - pk
                baseline_change_pct = round(gap, 2)
                evidence.append(f"미국 vs 중국 테크 격차(QQQ - KWEB): {gap:+.1f}%p")
                if gap > 10:
                    verdict, score = "✅ 확인됨", 88
                elif gap > 0:
                    verdict, score = "🟡 부분확인", 65
                else:
                    verdict, score = "❌ 반증됨", 32
                    notes.append("중국 테크가 미국 대비 강세 — 패권 격차 축소 신호 주시")

    elif cid == "c5_3":  # AI 고용 양극화
        unrate = snapshot.get("FRED_UNRATE", {})
        mags = snapshot.get("MAGS", {})
        val = unrate.get("value")
        diff_1y = unrate.get("diff_1y")
        if val is not None:
            evidence.append(f"미국 실업률 = {val}% (1년 변화: {diff_1y:+.2f}%p)" if diff_1y is not None else f"미국 실업률 = {val}%")
        if "current" in mags:
            evidence.append(_fmt_trend("MAGS(빅테크7 ETF)", mags, claim_date))
        mags_base = _base_info(mags, claim_date)["change_pct"] if _base_info(mags, claim_date) else 0
        if diff_1y is not None and diff_1y >= 0.4 and mags_base > 0:
            verdict, score = "✅ 확인됨", 78
            notes.append("빅테크 성장 속 실업률 상승 — 고용 양극화 가시화")
        elif val is not None:
            verdict, score = "🟡 부분확인", 54
            notes.append(f"전체 실업률({val}%)은 안정적이나 직무별 양극화는 추가 추적 필요")

    elif cid == "c5_4":  # AI 독점 심화 (MAGS vs RSP)
        mags = snapshot.get("MAGS", {})
        rsp = snapshot.get("RSP", {})
        if "current" in mags and "current" in rsp:
            bm = _base_info(mags, claim_date)
            br = _base_info(rsp, claim_date)
            pm = bm["change_pct"] if bm else mags.get("change_pct_1y")
            pr = br["change_pct"] if br else rsp.get("change_pct_1y")
            evidence.append(_fmt_trend("MAGS(빅테크7)", mags, claim_date))
            evidence.append(_fmt_trend("RSP(동일가중 S&P500)", rsp, claim_date))
            if pm is not None and pr is not None:
                gap = pm - pr
                baseline_change_pct = round(gap, 2)
                evidence.append(f"소수 빅테크 초과성과(MAGS - RSP): {gap:+.1f}%p")
                if gap > 5:
                    verdict, score = "✅ 확인됨", 84
                elif gap > -3:
                    verdict, score = "🟡 부분확인", 56
                else:
                    verdict, score = "❌ 반증됨", 32
                    notes.append("빅테크 집중도가 완화되고 시장 전반(RSP)으로 수익 분산")

    # ── Part 6: 원자재 ────────────────────────────
    elif cid == "c6_1":  # 광물 무기화 (REMX, LIT)
        remx = snapshot.get("REMX", {})
        lit = snapshot.get("LIT", {})
        if "current" in remx:
            b = _base_info(remx, claim_date)
            baseline_change_pct = b["change_pct"] if b else None
            evidence.append(_fmt_trend("REMX(희토류/전략광물)", remx, claim_date))
        if "current" in lit:
            evidence.append(_fmt_trend("LIT(리튬/배터리)", lit, claim_date))
        r_ma = remx.get("vs_ma200_pct") or 0
        l_ma = lit.get("vs_ma200_pct") or 0
        if (baseline_change_pct is not None and baseline_change_pct > 5) or (r_ma > 3 and l_ma > 0):
            verdict, score = "✅ 확인됨", 80
        elif r_ma > -5 or l_ma > -5:
            verdict, score = "🟡 부분확인", 56
        else:
            verdict, score = "❌ 반증됨", 32

    elif cid == "c6_2":  # 구리 수요 급증 (레벨 + 강의일 대비 방향성 병행)
        copper = snapshot.get("COPPER", {})
        if "current" in copper:
            b = _base_info(copper, claim_date)
            baseline_change_pct = b["change_pct"] if b else None
            c_val = copper["current"]
            c_usd_lb = c_val / 100.0 if c_val >= 100 else c_val
            c_ton = c_usd_lb * 2204.62
            evidence.append(_fmt_trend("구리 선물(HG=F)", copper, claim_date))
            evidence.append(f"톤당 환산 가격 ≈ ${c_ton:,.0f}/t (기준 $10,000/t)")
            cop_ma = copper.get("vs_ma200_pct") or 0
            if c_ton > 10000 and (baseline_change_pct is None or baseline_change_pct >= 0):
                verdict, score = "✅ 확인됨", 88
                notes.append("톤당 $10,000 돌파 및 강의일 대비 상승세 유지")
            elif c_ton > 10000 and baseline_change_pct >= -5:
                verdict, score = "✅ 확인됨", 78
                notes.append("톤당 $10,000 상회 유지 (강의일 대비 소폭 숨고르기)")
            elif c_ton > 10000:
                verdict, score = "🟡 부분확인", 58
                notes.append("톤당 $10,000 이상 초고가격대(공급 타이트) 유지 중이나 강의일(고점) 대비 조정")
            elif c_ton > 8500:
                verdict, score = "🟡 부분확인", 52
                notes.append("구리 가격 $8,500~$10,000 박스권 조정")
            else:
                verdict, score = "❌ 반증됨", 30
                notes.append("구리 가격 톤당 $8,500 하회 — 공급 부족 강세 논리 반증")

    elif cid == "c6_3":  # 우라늄 상승
        ura = snapshot.get("URA", {})
        if "current" in ura:
            b = _base_info(ura, claim_date)
            baseline_change_pct = b["change_pct"] if b else None
            evidence.append(_fmt_trend("우라늄 ETF(URA)", ura, claim_date))
            ma_gap = ura.get("vs_ma200_pct") or 0
            if (baseline_change_pct is not None and baseline_change_pct > 10) or ma_gap > 5:
                verdict, score = "✅ 확인됨", 84
            elif (baseline_change_pct is not None and baseline_change_pct > -10) or (ura.get("change_pct_3m") or 0) > 0:
                verdict, score = "🟡 부분확인", 55
                notes.append("1년 전 고점 대비 조정 이후 강의 기준일 대비 추세 점검 구간")
            else:
                verdict, score = "❌ 반증됨", 30

    elif cid == "c6_4":  # 은 가격 상승 (레벨 + 방향성 병행)
        silver = snapshot.get("SILVER", {})
        gold = snapshot.get("GOLD", {})
        if "current" in silver:
            b = _base_info(silver, claim_date)
            baseline_change_pct = b["change_pct"] if b else None
            evidence.append(_fmt_trend("은 선물(SI=F)", silver, claim_date))
            sil_ma = silver.get("vs_ma200_pct") or 0
            if silver["current"] > 35 and (baseline_change_pct is None or baseline_change_pct >= 0):
                verdict, score = "✅ 확인됨", 88
            elif silver["current"] > 35 and baseline_change_pct >= -5:
                verdict, score = "✅ 확인됨", 76
                notes.append("은 $35 이상 유지 중 (강의일 대비 소폭 조정)")
            elif silver["current"] > 35:
                verdict, score = "🟡 부분확인", 55
                notes.append("은 절대 가격은 강세권($35+) 유지 중이나 강의일(고점) 대비 조정")
            elif silver["current"] > 25:
                verdict, score = "🟡 부분확인", 50
            else:
                verdict, score = "❌ 반증됨", 30
                notes.append("은 가격 $25 하회 — 은 강세 논리 반증")
        if "current" in silver and "current" in gold and silver["current"] > 0:
            ratio = gold["current"] / silver["current"]
            evidence.append(f"금은비 = {ratio:.1f} (Gold ${gold['current']} / Silver ${silver['current']})")
            if ratio < 70:
                notes.append("금은비 70 이하 → 은 상대 강세")
            elif ratio > 85:
                notes.append("금은비 85 이상 → 금 대비 은 저평가 구간")

    elif cid == "c6_5":  # 에너지 비용 상승
        cl = snapshot.get("CL", {})
        ng = snapshot.get("NG", {})
        xlu = snapshot.get("XLU", {})
        if "current" in cl:
            b = _base_info(cl, claim_date)
            baseline_change_pct = b["change_pct"] if b else None
            evidence.append(_fmt_trend("WTI 원유(CL=F)", cl, claim_date))
        if "current" in ng:
            evidence.append(_fmt_trend("천연가스(NG=F)", ng, claim_date))
        if "current" in xlu:
            evidence.append(_fmt_trend("XLU(전력 ETF)", xlu, claim_date))
        wti = cl.get("current", 0)
        ng_p = ng.get("current", 0)
        wti_strong = (wti >= 78 and (baseline_change_pct is None or baseline_change_pct >= -5)) or (baseline_change_pct is not None and baseline_change_pct > 10)
        ng_base = _base_info(ng, claim_date)["change_pct"] if _base_info(ng, claim_date) else None
        ng_strong = (ng_p >= 3.5 and (ng_base is None or ng_base >= 0))
        if wti_strong and ng_strong:
            verdict, score = "✅ 확인됨", 84
            notes.append("WTI 원유·천연가스 동반 강세 — 에너지 비용 바닥 상승 확인")
        elif wti_strong or ng_strong:
            verdict, score = "🟡 부분확인", 62
            notes.append("천연가스와 WTI 원유의 방향성이 엇갈리는 혼조 구간 (에너지 품목별 차별화)")
        elif wti >= 65:
            verdict, score = "🟡 부분확인", 54
            notes.append("원유는 중립 박스권, 에너지 인플레 압력 제한적")
        else:
            verdict, score = "❌ 반증됨", 30
            notes.append("WTI 원유·천연가스 동반 약세")

    # ── Part 7: 종합 전망 ─────────────────────────
    elif cid == "c7_1":  # 한국 반도체 취약성 (단기 반등 + 3개월/200일선 하방 리스크 종합 평가)
        kospi = snapshot.get("KOSPI", {})
        spy = snapshot.get("SPY", {})
        soxx = snapshot.get("SOXX", {})
        if "current" in kospi and "current" in spy:
            bk = _base_info(kospi, claim_date)
            bs = _base_info(spy, claim_date)
            pk = bk["change_pct"] if bk else kospi.get("change_pct_1y")
            ps = bs["change_pct"] if bs else spy.get("change_pct_1y")
            k_3m = kospi.get("change_pct_3m")
            s_3m = spy.get("change_pct_3m")
            k_ma = kospi.get("vs_ma200_pct")
            s_ma = spy.get("vs_ma200_pct")
            soxx_ma = soxx.get("vs_ma200_pct")

            evidence.append(_fmt_trend("KOSPI", kospi, claim_date))
            evidence.append(_fmt_trend("SPY(미국 S&P500)", spy, claim_date))
            if "current" in soxx:
                evidence.append(_fmt_trend("SOXX(반도체 ETF)", soxx, claim_date))

            gap_base = (ps - pk) if (pk is not None and ps is not None) else None
            gap_3m = (s_3m - k_3m) if (k_3m is not None and s_3m is not None) else None
            gap_ma = (s_ma - k_ma) if (k_ma is not None and s_ma is not None) else None

            if gap_base is not None:
                baseline_change_pct = round(-gap_base, 2)
                evidence.append(f"강의일({claim_date}) 이후 SPY - KOSPI 격차: {gap_base:+.1f}%p")
            if gap_3m is not None and gap_ma is not None:
                evidence.append(f"중기 하방 방어 격차(SPY - KOSPI): 최근 3개월 {gap_3m:+.1f}%p · 200일선 {gap_ma:+.1f}%p")

            structural_weak = (
                (gap_ma is not None and gap_ma >= 10 and k_ma is not None and k_ma < -10)
                or (gap_3m is not None and gap_3m >= 10 and k_3m is not None and k_3m < -10)
            )
            if structural_weak and (gap_base is None or gap_base >= 0):
                verdict, score = "✅ 확인됨", 88
                notes.append("반도체 조정 속 코스피가 미국(SPY) 대비 강의일·3개월·200일선 모두 크게 부진 — 구조적 취약성 확인")
            elif structural_weak:
                verdict, score = "✅ 확인됨", 80
                notes.append("강의일 이후 단기 반등이 있으나 3개월·200일선 기준 반도체(SOXX)와 동반 급락하며 미국 대비 하방 취약성 뚜렷")
            elif gap_base is not None and gap_base > 8:
                verdict, score = "✅ 확인됨", 82
                notes.append("강의일 이후 미국(SPY)이 한국(KOSPI)을 뚜렷하게 아웃퍼폼")
            elif (gap_base is not None and gap_base < -5) and (gap_3m is None or gap_3m < 0) and (gap_ma is None or gap_ma < 0):
                verdict, score = "❌ 반증됨", 28
                notes.append("강의일·최근 3개월·200일선 모두 한국 증시가 미국 증시를 상회 (취약성 논리 반증)")
            else:
                verdict, score = "🟡 부분확인", 58
                notes.append("단기 반등과 중기 추세가 혼조 — 반도체 사이클과 코스피 상대 강도 추가 관찰 필요")

    elif cid == "c7_2":  # 돈 풀기(QE) 재개 → 인플레·실물자산 반격
        walcl = snapshot.get("FRED_WALCL", {})
        m2 = snapshot.get("FRED_M2SL", {})
        t5 = snapshot.get("FRED_T5YIFR", {})
        cpi_val = snapshot.get("FRED_CPIAUCSL", {}).get("value")
        m2_yoy = m2.get("yoy_pct")
        walcl_yoy = walcl.get("yoy_pct")
        t5_val = t5.get("value")
        if "value" in walcl:
            evidence.append(f"연준 대차대조표(WALCL) = ${walcl['value']:,.1f}십억 (1년 변화: {walcl_yoy:+.2f}%)" if walcl_yoy is not None else f"연준 대차대조표 = ${walcl['value']:,.1f}십억")
        if "value" in m2:
            evidence.append(f"M2 통화량 = ${m2['value']:,.1f}십억 (1년 증가율 YoY: {m2_yoy:+.2f}%)" if m2_yoy is not None else f"M2 = ${m2['value']:,.1f}십억")
        if "value" in t5:
            evidence.append(f"기대인플레(T5YIFR) = {t5_val}%")
        if cpi_val is not None:
            evidence.append(f"미국 CPI YoY = {cpi_val}%")

        liq_expanding = (m2_yoy is not None and m2_yoy >= 5.0) and (walcl_yoy is not None and walcl_yoy > 0)
        inf_rebound = (cpi_val is not None and cpi_val >= 3.0) or (t5_val is not None and t5_val >= 2.4)
        if liq_expanding and inf_rebound:
            verdict, score = "✅ 확인됨", 84
            notes.append("유동성(M2+연준 자산) 동반 팽창 속 고물가(CPI 3%+) 지속 — 다만 기대인플레·실물 반등 강도는 추가 점검")
        elif liq_expanding or (m2_yoy is not None and m2_yoy >= 3.0):
            verdict, score = "🟡 부분확인", 64
            notes.append("유동성 증가 조짐은 있으나 본격적인 기대인플레·실물자산 반격은 아직 제한적")
        else:
            verdict, score = "🟡 판단유보", 48
            notes.append("아직 본격 QE 재개 전 단계 — 연준 대차대조표 방향 주시")

    elif cid == "c7_3":  # AI 주가 변동성 속 인프라 투자 지속
        qqq = snapshot.get("QQQ", {})
        soxx = snapshot.get("SOXX", {})
        copper = snapshot.get("COPPER", {})
        vix = snapshot.get("VIX", {})
        if "current" in qqq:
            b = _base_info(qqq, claim_date)
            baseline_change_pct = b["change_pct"] if b else None
            evidence.append(_fmt_trend("QQQ(나스닥100)", qqq, claim_date))
        if "current" in soxx:
            evidence.append(_fmt_trend("SOXX(반도체)", soxx, claim_date))
        if "current" in copper:
            evidence.append(_fmt_trend("구리(인프라 실물수요)", copper, claim_date))
        if "current" in vix:
            evidence.append(f"VIX = {vix['current']}")

        soxx_ma = soxx.get("vs_ma200_pct") or 0
        cop_ma = copper.get("vs_ma200_pct") or 0
        if soxx_ma > 0 and cop_ma > 0:
            verdict, score = "✅ 확인됨", 82
            notes.append("주가 변동성에도 반도체와 실물 인프라(구리) 모두 200일선 상회")
        elif soxx_ma > -5 or cop_ma > 0:
            verdict, score = "🟡 부분확인", 60
        else:
            verdict, score = "❌ 반증됨", 30

    elif cid == "c7_4":  # 부동산·재건축 공사비 압박 & 2027 하반기 변화 (한국 국채금리 직접 반영)
        cpi = snapshot.get("FRED_CPIAUCSL", {}).get("value")
        copper = snapshot.get("COPPER", {})
        krw = snapshot.get("USD_KRW", {})
        us10y = snapshot.get("US10Y", {})
        kr10y = snapshot.get("FRED_IRLTLT01KRM156N", {}).get("value")
        kr_short = snapshot.get("FRED_IRSTCI01KRM156N", {}).get("value")
        if kr10y is not None:
            evidence.append(f"한국 10년 국채금리 = {kr10y}% (주담대·PF 조달금리 기준)")
        if kr_short is not None:
            evidence.append(f"한국 단기금리 = {kr_short}%")
        if cpi is not None:
            evidence.append(f"미국 CPI YoY = {cpi}% (글로벌 인플레 압력)")
        if "current" in copper:
            c_usd_lb = copper["current"] / 100.0 if copper["current"] >= 100 else copper["current"]
            c_ton = c_usd_lb * 2204.62
            evidence.append(f"구리(건축·전기 원자재) ≈ ${c_ton:,.0f}/t")
        if "current" in krw:
            evidence.append(f"USD/KRW = {krw['current']:,.0f}원 (수입 원자재·공사비 환율 변수)")
        if "current" in us10y:
            evidence.append(f"미 10년 국채금리 = {us10y['current']}%")

        pressure = 0
        if (kr10y is not None and kr10y >= 3.5) or us10y.get("current", 0) >= 4.3:
            pressure += 1
        if krw.get("current", 0) >= 1300:
            pressure += 1
        if cpi is not None and cpi >= 3.0:
            pressure += 1
        if pressure >= 2:
            verdict, score = "✅ 확인됨", 84
            notes.append("한국 고금리·고환율·글로벌 인플레 동반 유지 → 재건축 공사비·분담금 압박 지속")
        elif pressure == 1:
            verdict, score = "🟡 부분확인", 60
        else:
            verdict, score = "❌ 반증됨", 32

    elif cid == "c7_5":  # 설비투자(반도체) vs 복리 기업 차별화
        kospi = snapshot.get("KOSPI", {})
        soxx = snapshot.get("SOXX", {})
        mags = snapshot.get("MAGS", {})
        qqq = snapshot.get("QQQ", {})
        if "current" in kospi:
            evidence.append(_fmt_trend("KOSPI(설비투자 비중↑)", kospi, claim_date))
        if "current" in soxx:
            evidence.append(_fmt_trend("SOXX(반도체 설비투자)", soxx, claim_date))
        if "current" in mags:
            evidence.append(_fmt_trend("MAGS(빅테크 복리후보)", mags, claim_date))
        if "current" in qqq:
            evidence.append(_fmt_trend("QQQ(나스닥100)", qqq, claim_date))

        k_ma = kospi.get("vs_ma200_pct")
        s_ma = soxx.get("vs_ma200_pct")
        m_ma = mags.get("vs_ma200_pct")
        if k_ma is not None and s_ma is not None and m_ma is not None:
            if (k_ma < 0 and s_ma < 0) and (m_ma > k_ma and m_ma > s_ma):
                verdict, score = "✅ 확인됨", 88
                notes.append("반도체·코스피가 200일선을 크게 하회하는 사이클 조정 중이며 복리 플랫폼(MAGS)이 상대 방어")
            elif k_ma < 0 or s_ma < 0:
                verdict, score = "🟡 부분확인", 65
                notes.append("설비투자 사이클 변동성 확인 — CAPEX 회수 및 복리 전환 여부 추적")
            else:
                verdict, score = "❌ 반증됨", 32

    # ── Part 8: 2027 실전 워밍업 · 12월 칼럼 ──────────
    elif cid == "c8_1":  # 코스피 데드캣 바운스 vs 추세 전환 (5,500 / 6,300 / 6,800+)
        kospi = snapshot.get("KOSPI", {})
        vix = snapshot.get("VIX", {})
        if "current" in kospi:
            b = _base_info(kospi, claim_date)
            baseline_change_pct = b["change_pct"] if b else None
            evidence.append(_fmt_trend("KOSPI", kospi, claim_date))
            k = kospi["current"]
            ma_gap = kospi.get("vs_ma200_pct") or 0
            if k >= 6800 and ma_gap > 0:
                verdict, score = "❌ 반증됨", 25
                notes.append(f"KOSPI {k:,.0f} (6,800+ 돌파 및 200일선 안착 → 데드캣 아닌 추세 전환)")
            elif k < 6300 and ma_gap < 0:
                verdict, score = "✅ 확인됨", 84
                notes.append(f"KOSPI {k:,.0f} (12월 칼럼 기준선 6,300 및 200일선 하회 → 데드캣 바운스 경계 유효)")
            else:
                verdict, score = "🟡 부분확인", 62
                notes.append(f"KOSPI {k:,.0f} (5,500~6,800 공방 구간 — 외국인 1개월 연속 순매수 여부 주시)")
        if "current" in vix:
            evidence.append(f"VIX 변동성 = {vix['current']}")

    elif cid == "c8_2":  # AI 곡괭이 가격 하락 → 플랫폼/희소성 이동
        mags = snapshot.get("MAGS", {})
        qqq = snapshot.get("QQQ", {})
        nvda = snapshot.get("NVDA", {})
        soxx = snapshot.get("SOXX", {})
        if "current" in mags:
            evidence.append(_fmt_trend("MAGS(AI 플랫폼/빅테크7)", mags, claim_date))
        if "current" in qqq:
            evidence.append(_fmt_trend("QQQ(나스닥100)", qqq, claim_date))
        if "current" in nvda:
            b = _base_info(nvda, claim_date)
            baseline_change_pct = b["change_pct"] if b else None
            evidence.append(_fmt_trend("NVDA(AI 곡괭이)", nvda, claim_date))
        if "current" in soxx:
            evidence.append(_fmt_trend("SOXX(반도체 곡괭이)", soxx, claim_date))

        m_ma = mags.get("vs_ma200_pct")
        n_ma = nvda.get("vs_ma200_pct")
        if m_ma is not None and n_ma is not None:
            gap = m_ma - n_ma
            evidence.append(f"200일선 상대 강도(MAGS - NVDA): {gap:+.1f}%p")
            if gap > 10:
                verdict, score = "✅ 확인됨", 86
                notes.append("곡괭이(NVDA) 조정 속 플랫폼(MAGS) 상대 방어 → 이익 이동 흐름 포착")
            elif gap > 0:
                verdict, score = "🟡 부분확인", 64
            else:
                verdict, score = "❌ 반증됨", 32

    elif cid == "c8_3":  # 2027년 AI '그날' 매수 신호 (금리 하락 + 이익 확인)
        us10y = snapshot.get("US10Y", {})
        fed = snapshot.get("FRED_FEDFUNDS", {})
        qqq = snapshot.get("QQQ", {})
        y10 = us10y.get("current")
        f_val = fed.get("value")
        if y10 is not None:
            evidence.append(_fmt_trend("미 10년 국채금리(^TNX)", us10y, claim_date))
        if f_val is not None:
            evidence.append(f"미 기준금리(FEDFUNDS) = {f_val}%")
        if "current" in qqq:
            evidence.append(_fmt_trend("QQQ(나스닥100)", qqq, claim_date))

        if y10 is not None:
            if y10 >= 4.3:
                verdict, score = "✅ 확인됨", 82
                notes.append(f"미 10년 금리 {y10}% 고공행진 → 아직 '그날' 전, 단기채로 실탄을 지키는 대기 구간")
            elif y10 < 4.0 and (qqq.get("vs_ma200_pct") or 0) > 0:
                verdict, score = "🟡 매수신호 점등", 75
                notes.append("금리 4% 하회 + 나스닥 200일선 회복 → 2027년 AI 매수 시그널 활성화")
            else:
                verdict, score = "🟡 부분확인", 60

    elif cid == "c8_4":  # 급등의 영수증 (MSCI·자사주 vs 와야 할 돈)
        kospi = snapshot.get("KOSPI", {})
        us10y = snapshot.get("US10Y", {})
        krw = snapshot.get("USD_KRW", {})
        k_base = None
        if "current" in kospi:
            b = _base_info(kospi, claim_date)
            k_base = b["change_pct"] if b else None
            baseline_change_pct = k_base
            evidence.append(_fmt_trend("KOSPI", kospi, claim_date))
        y10 = us10y.get("current")
        if y10 is not None:
            evidence.append(f"미 10년 국채금리 = {y10}% ('와야 할 돈' 핵심 조건)")
        if "current" in krw:
            evidence.append(f"USD/KRW = {krw['current']:,.0f}원")

        if k_base is not None and k_base <= 2.0 and (y10 is not None and y10 >= 4.3):
            verdict, score = "✅ 확인됨", 85
            notes.append("12/1 레터 이후 코스피 정체/하락 + 미 금리 고공행진 → 정해진 돈 소진 후 새 돈 대기 구간")
        elif k_base is not None and k_base >= 10.0 and (y10 is not None and y10 < 4.0):
            verdict, score = "❌ 반증됨", 30
            notes.append("금리 하락과 함께 코스피 +10% 이상 돌파 — 진짜 추세 유입 신호")
        else:
            verdict, score = "🟡 부분확인", 62
            notes.append("2월 MSCI 정기변경 전까지 외국인 장중 연속 매수 여부 확인 필요")

    elif cid == "c8_5":  # 아마존 3대 기준 (독점 현금흐름 vs 고변동 테마 차별화)
        mags = snapshot.get("MAGS", {})
        spy = snapshot.get("SPY", {})
        kweb = snapshot.get("KWEB", {})
        remx = snapshot.get("REMX", {})
        if "current" in mags:
            evidence.append(_fmt_trend("MAGS(독점 대형)", mags, claim_date))
        if "current" in spy:
            evidence.append(_fmt_trend("SPY(미국 대표)", spy, claim_date))
        if "current" in kweb:
            evidence.append(_fmt_trend("KWEB(중국 테마)", kweb, claim_date))
        if "current" in remx:
            evidence.append(_fmt_trend("REMX(희토류 변동)", remx, claim_date))

        m_ma = mags.get("vs_ma200_pct")
        s_ma = spy.get("vs_ma200_pct")
        k_ma = kweb.get("vs_ma200_pct")
        r_ma = remx.get("vs_ma200_pct")
        strong_vals = [v for v in [m_ma, s_ma] if v is not None]
        weak_vals = [v for v in [k_ma, r_ma] if v is not None]
        if strong_vals and weak_vals:
            gap = (sum(strong_vals) / len(strong_vals)) - (sum(weak_vals) / len(weak_vals))
            evidence.append(f"200일선 방어 격차(독점대형 - 고변동테마): {gap:+.1f}%p")
            if gap >= 10:
                verdict, score = "✅ 확인됨", 86
                notes.append("조정장에서 고객·현금·가격결정력이 강한 대형 독점주가 압도적 방어력 입증")
            elif gap >= 0:
                verdict, score = "🟡 부분확인", 64
            else:
                verdict, score = "❌ 반증됨", 32

    days_elapsed = _days_elapsed(claim_date)
    is_maturing = (days_elapsed is not None and days_elapsed < MATURITY_MIN_DAYS)
    horizon_str = claim.get("horizon", "중기(2026~2028)")
    horizon_bucket = _classify_horizon(horizon_str)
    raw_verdict = verdict
    timing_ctx = _build_timing_context(cid, claim_date, days_elapsed, raw_verdict, snapshot)
    if is_maturing:
        verdict = f"⏳ 관찰중 ({raw_verdict})"
        notes.append(f"작성 후 {days_elapsed}일 경과({MATURITY_MIN_DAYS}일 미만) — 단기 노이즈 배제를 위해 성숙 신뢰도 집계에서 분리")

    return {
        "claim_id": cid,
        "claim_text": claim["claim"],
        "category": category,
        "claim_date": claim_date,
        "days_elapsed": days_elapsed,
        "is_maturing": is_maturing,
        "horizon": horizon_str,
        "horizon_bucket": horizon_bucket,
        "baseline_change_pct": baseline_change_pct,
        "verdict": verdict,
        "raw_verdict": raw_verdict,
        "score": score,
        "timing_type": timing_ctx["timing_type"],
        "timing_badge": timing_ctx["timing_badge"],
        "timing_note": timing_ctx["timing_note"],
        "superseded_by": timing_ctx["superseded_by"],
        "evidence": evidence if evidence else ["해당 지표 수집 실패"],
        "notes": notes,
        "predicted_direction": claim.get("predicted_direction", ""),
        "threshold_bullish": claim.get("threshold_bullish", ""),
        "threshold_bearish": claim.get("threshold_bearish", ""),
        "verified_at": datetime.datetime.now().isoformat(),
    }


# ─────────────────────────────────────────
# 2027~2028년 중기 방향성 & 선행지표 분석
# ─────────────────────────────────────────

def build_outlook_2027_2028(snapshot: dict) -> list:
    """선행지표 기반 2027~2028년 방향성 4대 축 분석"""
    axes = []

    # 1. 경기침체 시차 경보 (T10Y2Y + 실업률 변화 + 하이일드 스프레드 + 산업재 XLI)
    t10y2y = snapshot.get("FRED_T10Y2Y", {}).get("value")
    unrate = snapshot.get("FRED_UNRATE", {}).get("value")
    unrate_diff = snapshot.get("FRED_UNRATE", {}).get("diff_1y")
    hy = snapshot.get("FRED_BAMLH0A0HYM2", {}).get("value")
    xli_ma = snapshot.get("XLI", {}).get("vs_ma200_pct")

    recession_risk = 0
    if t10y2y is not None and t10y2y > 0:
        recession_risk += 1  # 역전 해소 후 시차 주의
    if unrate_diff is not None and unrate_diff >= 0.4:
        recession_risk += 2
    if hy is not None and hy >= 4.2:
        recession_risk += 2
    if xli_ma is not None and xli_ma < 0:
        recession_risk += 1

    if recession_risk >= 4:
        r_status, r_signal = "🔴 경보 (침체 진입 가능성↑)", "강의 시나리오(역커브 후 시차 침체) 강화"
    elif recession_risk >= 2:
        r_status, r_signal = "🟡 주시 (완만한 둔화·연착륙 갈림길)", "고용·신용스프레드 추가 악화 여부 관찰"
    else:
        r_status, r_signal = "🟢 순항 (연착륙 우위)", "실물 산업·신용시장 견조 — 침체론 시차 더 지연"

    axes.append({
        "id": "axis_recession",
        "title": "1. 경기침체 시차 경보 (2027 상반기 핵심 변수)",
        "status": r_status,
        "direction_27_28": r_signal,
        "indicators": [
            f"장단기 금리차(10Y-2Y): {t10y2y:+.2f}%" if t10y2y is not None else "장단기 금리차: N/A",
            f"미국 실업률: {unrate}% (1년 변화: {unrate_diff:+.2f}%p)" if unrate is not None and unrate_diff is not None else "실업률: N/A",
            f"하이일드 스프레드: {hy}%" if hy is not None else "하이일드 스프레드: N/A",
            f"미국 산업재(XLI) 200일선 괴리: {xli_ma:+.1f}%" if xli_ma is not None else "XLI: N/A",
        ],
        "checkpoint": "실업률 1년 상승폭 +0.5%p 도달 또는 하이일드 4.5% 돌파 시 2027년 침체 확률 급상승",
    })

    # 2. 물가·유동성 재점화 방향성
    cpi = snapshot.get("FRED_CPIAUCSL", {}).get("value")
    t5 = snapshot.get("FRED_T5YIFR", {}).get("value")
    m2_yoy = snapshot.get("FRED_M2SL", {}).get("yoy_pct")
    walcl_yoy = snapshot.get("FRED_WALCL", {}).get("yoy_pct")
    us10y = snapshot.get("US10Y", {}).get("current")

    inf_score = 0
    if cpi is not None and cpi >= 2.8:
        inf_score += 1
    if m2_yoy is not None and m2_yoy >= 4.0:
        inf_score += 1
    if us10y is not None and us10y >= 4.5:
        inf_score += 1
    if t5 is not None and t5 >= 2.4:
        inf_score += 1

    if inf_score >= 3:
        i_status, i_signal = "🔴 고물가·금리반란 압력 우위", "2027~2028년 고물가 뉴노멀·장기금리 부담 지속"
    elif inf_score >= 1:
        i_status, i_signal = "🟡 혼조 (M2 증가 vs 기대인플레 안정)", "돈 풀기(M2) 확대가 실제 물가로 번지는지 관찰"
    else:
        i_status, i_signal = "🟢 디스인플레이션 우위", "물가 안정 시 연준 완화 여력 확보(고물가 논리 약화)"

    axes.append({
        "id": "axis_liquidity",
        "title": "2. 물가·유동성 재점화 방향 (2027~2028 통화환경)",
        "status": i_status,
        "direction_27_28": i_signal,
        "indicators": [
            f"미국 CPI YoY: {cpi}%" if cpi is not None else "CPI: N/A",
            f"5년뒤 5년 기대인플레(T5YIFR): {t5}%" if t5 is not None else "기대인플레: N/A",
            f"M2 통화량 1년 증가율: {m2_yoy:+.2f}%" if m2_yoy is not None else "M2 YoY: N/A",
            f"연준 자산(WALCL) 1년 변화: {walcl_yoy:+.2f}%" if walcl_yoy is not None else "WALCL: N/A",
            f"미 10년 국채금리: {us10y}%" if us10y is not None else "10년 금리: N/A",
        ],
        "checkpoint": "기대인플레(T5YIFR) 2.5% 돌파 + M2 증가 가속 시 '돈의 반격(인플레 2차 파동)' 확인",
    })

    # 3. AI 사이클 지속 vs 피크아웃
    soxx_ma = snapshot.get("SOXX", {}).get("vs_ma200_pct")
    nvda_ma = snapshot.get("NVDA", {}).get("vs_ma200_pct")
    cop_ma = snapshot.get("COPPER", {}).get("vs_ma200_pct")
    xlu_ma = snapshot.get("XLU", {}).get("vs_ma200_pct")

    ai_up = sum(1 for v in [soxx_ma, cop_ma, xlu_ma] if v is not None and v > 0)
    if ai_up == 3:
        a_status, a_signal = "🟢 AI 인프라 슈퍼사이클 유효", "반도체·구리·전력 동반 200일선 상회 — 2027 CAPEX 지속"
    elif ai_up >= 1:
        a_status, a_signal = "🟡 종목/섹터 차별화 (선별 장세)", "단기 주가 숨고르기 속 구리·전력 실물 병목 여부 확인"
    else:
        a_status, a_signal = "🔴 AI 사이클 피크아웃 경계", "반도체·구리·전력 동반 200일선 이탈 — 투자 축소 신호"

    axes.append({
        "id": "axis_ai",
        "title": "3. AI 인프라 사이클 지속성 (반도체·전력·구리 동행성)",
        "status": a_status,
        "direction_27_28": a_signal,
        "indicators": [
            f"SOXX(반도체) 200일선 괴리: {soxx_ma:+.1f}%" if soxx_ma is not None else "SOXX: N/A",
            f"NVDA 200일선 괴리: {nvda_ma:+.1f}%" if nvda_ma is not None else "NVDA: N/A",
            f"구리(HG=F) 200일선 괴리: {cop_ma:+.1f}%" if cop_ma is not None else "구리: N/A",
            f"전력(XLU) 200일선 괴리: {xlu_ma:+.1f}%" if xlu_ma is not None else "XLU: N/A",
        ],
        "checkpoint": "NVDA가 흔들려도 구리·전력(XLU)·SOXX가 200일선을 지키면 '일시 조정 후 지속' 시나리오",
    })

    # 4. 달러 패권 · 원화 · 한국 증시 상대 방향성
    dxy = snapshot.get("DXY", {}).get("current")
    dxy_ma = snapshot.get("DXY", {}).get("vs_ma200_pct")
    krw = snapshot.get("USD_KRW", {}).get("current")
    spy_3m = snapshot.get("SPY", {}).get("change_pct_3m")
    kos_3m = snapshot.get("KOSPI", {}).get("change_pct_3m")
    gold_ma = snapshot.get("GOLD", {}).get("vs_ma200_pct")

    if krw is not None and krw >= 1300 and (dxy_ma is not None and dxy_ma > 0):
        k_status, k_signal = "🟡 고환율·강달러 압력 지속", "원화 약세 고착화 vs 한국 증시 단기 모멘텀 괴리 확인 필요"
    elif dxy is not None and dxy < 100 and (gold_ma is not None and gold_ma > 0):
        k_status, k_signal = "🟠 달러 약세 전환 · 금 강세", "달러 패권 약화 및 비달러/실물자산 선호 국면 이동"
    else:
        k_status, k_signal = "🟢 균형·관망 구간", "달러 박스권 속 한·미 증시 상대 강도 추적"

    axes.append({
        "id": "axis_korea_fx",
        "title": "4. 달러 패권 · 원화 · 한국 경제 상대 모멘텀",
        "status": k_status,
        "direction_27_28": k_signal,
        "indicators": [
            f"DXY: {dxy} (200일선 대비 {dxy_ma:+.1f}%)" if dxy is not None and dxy_ma is not None else "DXY: N/A",
            f"USD/KRW: {krw:,.0f}원" if krw is not None else "USD/KRW: N/A",
            f"최근 3개월 성과: SPY {spy_3m:+.1f}% vs KOSPI {kos_3m:+.1f}%" if spy_3m is not None and kos_3m is not None else "3개월 성과: N/A",
            f"금(GOLD) 200일선 괴리: {gold_ma:+.1f}%" if gold_ma is not None else "GOLD: N/A",
        ],
        "checkpoint": "KOSPI 강세가 이어지는데도 USD/KRW가 1,300원 밑으로 내려오지 못하면 구조적 원화 약세 지속 의미",
    })

    return axes


def build_counter_thesis_alerts(claim_results: list) -> list:
    """성숙 주장 중 '반증됨' 상태인 항목을 자산배분 논리와 연결해 반대 시나리오 경고 생성"""
    if not claim_results:
        return []

    by_id = {r["claim_id"]: r for r in claim_results if not r.get("is_maturing")}
    is_refuted = lambda cid: cid in by_id and "❌" in (by_id[cid].get("raw_verdict") or by_id[cid].get("verdict") or "")

    alerts = []

    if is_refuted("c2_3") or is_refuted("c7_1"):
        ref_ids = [c for c in ["c2_3", "c7_1"] if is_refuted(c)]
        alerts.append({
            "id": "ct_korea_vs_us",
            "severity": "high",
            "title": "한국 증시 vs 미국 증시 상대 성과 반증 중",
            "related_claims": ref_ids,
            "message": "강의 원론은 '미국 증시 우위 · 한국 비중 최소화'이나, 강의 기준일 이후 한국 증시(KOSPI)가 미국(SPY)을 아웃퍼폼 중입니다. 원화·한국주 일괄 축소 전 국내 반도체/수출 실적 사이클의 지속성을 함께 점검하세요.",
        })

    if is_refuted("c1_2"):
        alerts.append({
            "id": "ct_dollar_strong",
            "severity": "medium",
            "title": "달러 패권 약화(약달러) 논리 단기 반증 중",
            "related_claims": ["c1_2"],
            "message": "달러인덱스(DXY)가 105 이상 강달러를 유지 중입니다. 달러 단기채(닻) 보유는 유리하나 금·비달러 자산의 추격 매수는 속도 조절이 필요합니다.",
        })

    if is_refuted("c5_1") or is_refuted("c5_4"):
        ref_ids = [c for c in ["c5_1", "c5_4"] if is_refuted(c)]
        alerts.append({
            "id": "ct_ai_concentration",
            "severity": "high",
            "title": "AI 인프라·빅테크 독점 논리 약화/조정 중",
            "related_claims": ref_ids,
            "message": "AI 반도체 또는 빅테크 독점(MAGS vs RSP) 우위가 현재 데이터에서 반증되고 있습니다. 미국 주식(돛) 내 SOXX·QQQ 편중을 줄이고 동일가중(RSP)·전력/실물 인프라로 분산하는 반대 시나리오를 병행 검토하세요.",
        })

    commodity_refs = [c for c in ["c6_1", "c6_2", "c6_3", "c6_4", "c6_5"] if is_refuted(c)]
    if len(commodity_refs) >= 2:
        alerts.append({
            "id": "ct_commodities",
            "severity": "medium",
            "title": f"원자재·에너지 상승 논리 다수 반증 ({len(commodity_refs)}건)",
            "related_claims": commodity_refs,
            "message": "에너지·전략광물 일부가 강의 예상과 달리 약세입니다. 원자재/인프라 주식 편입 시 200일선 회복 여부를 확인하며 분할 접근하세요.",
        })

    if is_refuted("c1_1") or is_refuted("c2_1") or is_refuted("c4_2"):
        ref_ids = [c for c in ["c1_1", "c2_1", "c4_2"] if is_refuted(c)]
        alerts.append({
            "id": "ct_disinflation",
            "severity": "medium",
            "title": "고물가·고금리 지속 논리 약화 신호",
            "related_claims": ref_ids,
            "message": "물가·금리가 예상보다 빠르게 안정될 경우, '장기채 전면 배제' 원칙을 재검토하고 중기채/성장주 비중 확대 시나리오를 열어둘 필요가 있습니다.",
        })

    return alerts


def build_horizon_breakdown(claim_results: list) -> dict:
    """예측 시계(단기~중기 / 중기 / 중장기·장기)별 성숙 주장 적중률 분리 집계"""
    labels = {
        "short_mid": "단기~중기 (2026~2027)",
        "mid": "중기 (2026~2027/28)",
        "long": "중장기 · 장기 (2026~2028+)",
    }
    out = {}
    for key, label in labels.items():
        subset = [r for r in claim_results if r.get("horizon_bucket") == key]
        mature = [r for r in subset if not r.get("is_maturing")]
        maturing = [r for r in subset if r.get("is_maturing")]
        avg = round(sum(r["score"] for r in mature) / len(mature), 1) if mature else None
        out[key] = {
            "label": label,
            "total": len(subset),
            "mature_count": len(mature),
            "maturing_count": len(maturing),
            "confirmed": len([r for r in mature if "✅" in r.get("raw_verdict", r.get("verdict", ""))]),
            "partial": len([r for r in mature if "🟡" in r.get("raw_verdict", r.get("verdict", ""))]),
            "warning": len([r for r in mature if "⚠️" in r.get("raw_verdict", r.get("verdict", ""))]),
            "refuted": len([r for r in mature if "❌" in r.get("raw_verdict", r.get("verdict", ""))]),
            "average_score": avg,
        }
    return out


# ─────────────────────────────────────────
# 강의 원칙 + 현재 시장 연동 자산배분 종합 제안
# ─────────────────────────────────────────

def build_allocation_proposal(snapshot: dict, claim_results: list = None) -> dict:
    """Part 4-6강(닻과 돛), Part 6-7강(원칙 변화), Part 7-5강(환전/한국)을 현재 시장 지표와 결합"""
    krw = snapshot.get("USD_KRW", {}).get("current")
    krw_ma = snapshot.get("USD_KRW", {}).get("vs_ma200_pct")
    fed_rate = snapshot.get("FRED_FEDFUNDS", {}).get("value")
    us10y = snapshot.get("US10Y", {}).get("current")
    vix = snapshot.get("VIX", {}).get("current")
    hy = snapshot.get("FRED_BAMLH0A0HYM2", {}).get("value")
    gold = snapshot.get("GOLD", {}).get("current")
    gold_ma = snapshot.get("GOLD", {}).get("vs_ma200_pct")
    soxx_ma = snapshot.get("SOXX", {}).get("vs_ma200_pct")
    nvda_ma = snapshot.get("NVDA", {}).get("vs_ma200_pct")
    xlu_ma = snapshot.get("XLU", {}).get("vs_ma200_pct")
    m2_yoy = snapshot.get("FRED_M2SL", {}).get("yoy_pct")
    kospi_ma = snapshot.get("KOSPI", {}).get("vs_ma200_pct")

    # 1. 현재 시점 시장 타이밍 시그널 계산
    # (A) 달러 환전 타이밍 (Part 7-5강: 매월 정액 + 3년/장기 평균 하회 시 집중 환전)
    if krw is not None and krw_ma is not None:
        if krw < 1300 or krw_ma < -4.0:
            fx_signal = "🟢 달러 환전 우호 구간"
            fx_action = f"현재 환율 {krw:,.0f}원 (200일선 대비 {krw_ma:+.1f}%). 장기 평균 대비 내려온 구간이므로 매달 정액 환전 외 여윳돈 분할 환전 유리."
        elif krw < 1380:
            fx_signal = "🟡 중립·분할 환전 구간"
            fx_action = f"현재 환율 {krw:,.0f}원. 일괄 환전보다는 매월 수입 일정 비율 자동 환전 원칙 유지."
        else:
            fx_signal = "🔴 고환율 경계 (추격 환전 자제)"
            fx_action = f"현재 환율 {krw:,.0f}원 고점권. 원화→달러 대규모 일괄 환전은 보수적으로 접근하고 정액 적립만 유지."
    else:
        fx_signal = "🟡 환율 데이터 확인 필요"
        fx_action = "매월 정액 달러 적립 원칙 유지."

    # (B) 현금 운용 시그널 (Part 4-6강 & 6-7강: 무이자 현금 금지 → 미국 3개월 이하 단기채 SGOV/MMF)
    cash_yield = f"약 {fed_rate:.2f}%" if fed_rate is not None else "연 3~4%대"
    cash_action = (
        f"무이자 일반 현금(원화/달러 예치금) 보유 지양 → 미국 3개월 이하 단기채(SGOV 등)·달러 MMF/RP로 "
        f"{cash_yield} 이자를 수취하며 하락장 매수 실탄(드라이파우더) 대기. "
        f"(미 10년 국채금리 {us10y if us10y is not None else '--'}% — 장기채는 방패 역할 부적합)"
    )

    # (C) 금·실물 닻 시그널 (Part 6-7강: 전체의 약 10% 기준, 단기채 > 금 유지, 실시간 김프 반영)
    kp_info = snapshot.get("KRX_GOLD_KP") or {}
    kp_pct = kp_info.get("kimchi_premium_pct")
    kp_str = f" · 실시간 KRX 김프 {kp_pct:+.2f}% ({kp_info.get('signal', '')})" if kp_pct is not None else ""
    if gold is not None and gold_ma is not None:
        if kp_pct is not None and kp_pct >= 5.0:
            gold_action = f"국제 금 ${gold:,.0f}/oz (200일선 {gold_ma:+.1f}%){kp_str}. 김프가 과열 구간이므로 KRX 금 신규 추격 매수는 보류하고 괴리 축소 시 분할 매수 권장."
        elif gold_ma < -5.0:
            gold_action = f"국제 금 ${gold:,.0f}/oz (200일선 {gold_ma:+.1f}% 조정 구간){kp_str}. KRX 금시장 비과세 계좌로 목표 비중(10~12%)까지 분할 매수 적기."
        elif gold_ma > 10.0:
            gold_action = f"국제 금 ${gold:,.0f}/oz (200일선 +{gold_ma:.1f}% 과열권){kp_str}. 신규 추격 매수는 자제하고 목표 비중 초과분 리밸런싱 검토."
        else:
            gold_action = f"국제 금 ${gold:,.0f}/oz (200일선 {gold_ma:+.1f}%){kp_str}. KRX 금시장 비과세 계좌를 통해 분할 유지."
    else:
        gold_action = "KRX 금시장(매매차익 비과세) 활용, 은은 금의 보조 비중으로 소액만 편입."

    # (D) 주식(돛) 투입 시그널 (Part 4-6강 AI 스마일 양극단 + Part 5 + Part 7)
    if soxx_ma is not None and soxx_ma < -5.0:
        stock_action = (
            f"반도체(SOXX 200일선 {soxx_ma:+.1f}% / NVDA {nvda_ma:+.1f}%) 단기 조정 중이며 전력(XLU {xlu_ma:+.1f}%)은 견조. "
            f"M2 증가율({m2_yoy:+.2f}% YoY)을 감안해 단기채 실탄으로 AI 플랫폼·반도체 + 전력·인프라에 분할 투입 적합."
            if m2_yoy is not None else
            f"반도체(SOXX 200일선 {soxx_ma:+.1f}%) 조정 구간 — 단기채 실탄을 활용해 양 극단(AI 리더 + 전력 인프라)에 분할 매수."
        )
    else:
        stock_action = "미국 AI 플랫폼·반도체 + 전력/구리 인프라 중심 분할 보유. 한국 주식(KOSPI)은 반도체 사이클 편중이 커 과도한 비중 지양."

    # 2. 시장 국면에 따른 동적 목표 비중(%) 가감 계산
    qqq_ma = snapshot.get("QQQ", {}).get("vs_ma200_pct")
    unrate_diff = snapshot.get("FRED_UNRATE", {}).get("diff_1y")

    stress_mode = (vix is not None and vix >= 25) or (hy is not None and hy >= 4.2) or (unrate_diff is not None and unrate_diff >= 0.5)
    ai_wait_mode = (soxx_ma is not None and soxx_ma < -10.0) and (us10y is not None and us10y >= 4.5)
    attack_mode = (vix is not None and vix < 18) and (us10y is not None and us10y < 4.2) and (qqq_ma is not None and qqq_ma > 0)
    gold_dip_mode = (gold_ma is not None and gold_ma < -8.0)

    stock_shift = 0  # +면 주식 확대, -면 단기채 확대
    tilt_reasons = []
    if stress_mode:
        stock_shift -= 5
        tilt_reasons.append("변동성/신용경보(VIX↑)로 단기채 +5%p")
    if ai_wait_mode:
        stock_shift -= 3
        tilt_reasons.append("고금리+반도체 200일선 하회(2027 매수대기)로 단기채 +3%p")
    if attack_mode and not stress_mode:
        stock_shift += 5
        tilt_reasons.append("저금리+저변동성+나스닥 200일선 상회로 주식 +5%p")

    gold_shift = 0
    if gold_dip_mode:
        gold_shift = 2
        tilt_reasons.append("금 200일선 하회 조정 구간으로 금 +2%p (원화 -2%p)")

    if tilt_reasons:
        tilt_note = "🔄 [시장 연동 자동 비중 조정] " + " · ".join(tilt_reasons)
    else:
        tilt_note = "✅ 특이 시장 경보 없음 — 강의 표준 바벨 비중(0%p 조정) 유지"

    # 3. 성향별 3가지 포트폴리오 모델 (강의 '닻과 돛' + 단기채:금 5:1 원칙 반영)
    profiles = {
        "conservative": {
            "name": "🛡️ 안정형 (닻 70% : 돛 30%)",
            "subtitle": "변동성 방어 및 원화 하락·고금리 리스크 최소화가 최우선인 분",
            "anchor_pct": 70,
            "sail_pct": 30,
            "buckets": [
                {
                    "id": "usd_cash",
                    "name": "달러 현금성 (미국 단기채)",
                    "pct": 55,
                    "color": "#58a6ff",
                    "vehicles": "SGOV, BIL, 달러 MMF/RP (3개월 이하)",
                    "role": "닻 (기회의 실탄 · 드라이파우더)",
                    "basis": "Part 4-6강 · Part 6-7강: 단기채:금 ≥ 5:1 원칙, 이자 수취 대기",
                    "action": cash_action,
                },
                {
                    "id": "gold_silver",
                    "name": "실물 닻 (금 · 은 소액)",
                    "pct": 15,
                    "color": "#d29922",
                    "vehicles": "KRX 금시장(비과세) 12% + 현물 은 ETF(SLV 등) 3%",
                    "role": "닻 (통화가치 하락 헷지)",
                    "basis": "Part 6-7강: 금 약 10~12% 중심, 은은 악마의 금속이므로 소액 보조",
                    "action": gold_action,
                },
                {
                    "id": "us_stocks",
                    "name": "미국 AI · 인프라 주식",
                    "pct": 25,
                    "color": "#3fb950",
                    "vehicles": "QQQ/빅테크(15%) + 전력/구리/원유기업(XLU/COPX 등 10%)",
                    "role": "돛 (AI 스마일 이론 양 극단)",
                    "basis": "Part 4-6강 · Part 5: 중간 기업 배제, AI 독점 + 물리 인프라",
                    "action": stock_action,
                },
                {
                    "id": "krw_assets",
                    "name": "원화 현금 · 한국 주식",
                    "pct": 5,
                    "color": "#bc8cff",
                    "vehicles": "원화 생활비 CMA(3%) + 한국 우량주(2%)",
                    "role": "생활 예비비 · 최소 원화 익스포저",
                    "basis": "Part 7-5강: 국내 소득·부동산 보유자는 금융자산의 원화 편중 회피",
                    "action": f"KOSPI 200일선 {kospi_ma:+.1f}%. 국내 비중 최소화 및 변동금리 대출은 고정금리/상환 검토." if kospi_ma is not None else "원화는 최소 생활비만 유지.",
                },
            ],
        },
        "balanced": {
            "name": "⚖️ 균형형 (닻 60% : 돛 40% · 강의 추천)",
            "subtitle": "박종훈 소장이 일반 투자자에게 가장 권장한 표준 바벨 구조",
            "anchor_pct": 60,
            "sail_pct": 40,
            "buckets": [
                {
                    "id": "usd_cash",
                    "name": "달러 현금성 (미국 단기채)",
                    "pct": 45,
                    "color": "#58a6ff",
                    "vehicles": "SGOV, SHV, 달러 RP/MMF",
                    "role": "닻 (기회의 실탄 · 드라이파우더)",
                    "basis": "Part 4-6강 · Part 6-7강: 단기채 45% vs 금 15% (안정적 닻 비율)",
                    "action": cash_action,
                },
                {
                    "id": "gold_silver",
                    "name": "실물 닻 (금 · 은 소액)",
                    "pct": 15,
                    "color": "#d29922",
                    "vehicles": "KRX 금시장(김프 확인) 11~12% + 현물 은 3~4%",
                    "role": "닻 (달러 약세·인플레 헷지)",
                    "basis": "Part 6-7강: 금 10% 내외 장기 구조 배분 + 은 소액",
                    "action": gold_action,
                },
                {
                    "id": "us_stocks",
                    "name": "미국 AI · 인프라 주식",
                    "pct": 32,
                    "color": "#3fb950",
                    "vehicles": "AI/반도체(QQQ·SOXX 20%) + 전력/구리/에너지주(12%)",
                    "role": "돛 (AI 스마일 양 극단 성장)",
                    "basis": "Part 4-6강 · Part 5 · Part 6: 소프트웨어/인프라 양 극단 분산",
                    "action": stock_action,
                },
                {
                    "id": "krw_assets",
                    "name": "원화 현금 · 한국 주식",
                    "pct": 8,
                    "color": "#bc8cff",
                    "vehicles": "비상금 원화 CMA(4%) + 한국 핵심주(4%)",
                    "role": "비상 예비비 · 국내 기회 포착",
                    "basis": "Part 7-5강: 반도체 사이클 쏠림 감안해 10% 이내로 제한",
                    "action": f"KOSPI 200일선 {kospi_ma:+.1f}%. 국내 주식은 단기 변동성 크므로 총 금융자산의 10% 이내 관리." if kospi_ma is not None else "원화 자산 최소화.",
                },
            ],
        },
        "aggressive": {
            "name": "🚀 공격형 (닻 40% : 돛 60%)",
            "subtitle": "변동성을 견디며 AI·전력·원자재 상승 파도에 더 크게 올라타는 구조",
            "anchor_pct": 40,
            "sail_pct": 60,
            "buckets": [
                {
                    "id": "usd_cash",
                    "name": "달러 현금성 (미국 단기채)",
                    "pct": 30,
                    "color": "#58a6ff",
                    "vehicles": "SGOV, 달러 RP/MMF",
                    "role": "최소 방어선 + 급락 매수 실탄",
                    "basis": "Part 4-6강: 공격형도 최소 40%의 닻은 반드시 유지",
                    "action": cash_action,
                },
                {
                    "id": "gold_silver",
                    "name": "실물 닻 (금 · 은)",
                    "pct": 10,
                    "color": "#d29922",
                    "vehicles": "KRX 금시장 7% + 현물 은 3%",
                    "role": "닻 (필수 통화 헷지)",
                    "basis": "Part 6-7강: 금 최소 10% 내외 구조 보유",
                    "action": gold_action,
                },
                {
                    "id": "us_stocks",
                    "name": "미국 AI · 인프라 주식",
                    "pct": 48,
                    "color": "#3fb950",
                    "vehicles": "SOXX/빅테크(30%) + 전력/우라늄/구리/원유기업(18%)",
                    "role": "돛 (적극적 수익 추구)",
                    "basis": "Part 5 · Part 6: AI 인프라 및 병목 자원 집중",
                    "action": stock_action,
                },
                {
                    "id": "krw_assets",
                    "name": "원화 현금 · 한국 주식",
                    "pct": 12,
                    "color": "#bc8cff",
                    "vehicles": "원화 비상금(4%) + 한국 반도체/전력기기(8%)",
                    "role": "국내 핵심 수혜주 · 예비비",
                    "basis": "Part 7-5강: 2027~2028년 반도체 사이클 둔화 조짐 시 비중 축소 대비",
                    "action": "국내 반도체/전력 수혜주 보유 시 2027년 사이클 피크 징후 모니터링 필수.",
                },
            ],
        },
    }

    # 4. 성향별 동적 비중(%) 적용 — 합계 100% 및 원화 최소치(3%)·단기채>금 원칙 보장
    for pkey, prof in profiles.items():
        bmap = {b["id"]: b for b in prof["buckets"]}
        for b in prof["buckets"]:
            b["base_pct"] = b["pct"]

        # 주식 <-> 단기채 이동 (주식 최소 15% 보장)
        actual_stock_shift = stock_shift
        if bmap["us_stocks"]["base_pct"] + actual_stock_shift < 15:
            actual_stock_shift = 15 - bmap["us_stocks"]["base_pct"]
        if bmap["usd_cash"]["base_pct"] - actual_stock_shift < 20:
            actual_stock_shift = bmap["usd_cash"]["base_pct"] - 20

        bmap["us_stocks"]["pct"] = bmap["us_stocks"]["base_pct"] + actual_stock_shift
        bmap["usd_cash"]["pct"] = bmap["usd_cash"]["base_pct"] - actual_stock_shift

        # 원화 <-> 금 이동 (원화 최소 3% 보장, 단기채 > 금 유지)
        actual_gold_shift = gold_shift
        if bmap["krw_assets"]["base_pct"] - actual_gold_shift < 3:
            actual_gold_shift = bmap["krw_assets"]["base_pct"] - 3
        if bmap["gold_silver"]["base_pct"] + actual_gold_shift >= bmap["usd_cash"]["pct"]:
            actual_gold_shift = 0

        bmap["gold_silver"]["pct"] = bmap["gold_silver"]["base_pct"] + actual_gold_shift
        bmap["krw_assets"]["pct"] = bmap["krw_assets"]["base_pct"] - actual_gold_shift

        for b in prof["buckets"]:
            b["delta_pct"] = b["pct"] - b["base_pct"]

        prof["anchor_pct"] = bmap["usd_cash"]["pct"] + bmap["gold_silver"]["pct"]
        prof["sail_pct"] = bmap["us_stocks"]["pct"] + bmap["krw_assets"]["pct"]
        prof["base_name"] = prof["name"]
        prof["name"] = prof["name"].split("(")[0].strip() + f" (현재 닻 {prof['anchor_pct']}% : 돛 {prof['sail_pct']}%)"

    counter_alerts = build_counter_thesis_alerts(claim_results or [])
    mature_list = [r for r in (claim_results or []) if not r.get("is_maturing")]
    lecture_trust_score = round(sum(r["score"] for r in mature_list) / len(mature_list), 1) if mature_list else None
    refuted_mature_cnt = len([r for r in mature_list if "❌" in r.get("raw_verdict", r.get("verdict", ""))])

    return {
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "framework_name": "닻(안전자산)과 돛(공격자산) 동적 바벨 포트폴리오",
        "fx_signal": fx_signal,
        "fx_action": fx_action,
        "tilt_note": tilt_note,
        "tilt_reasons": tilt_reasons,
        "lecture_trust_score": lecture_trust_score,
        "refuted_mature_count": refuted_mature_cnt,
        "counter_thesis_alerts": counter_alerts,
        "key_rules": [
            "전통적 주식 60 : 장기채 40 폐기 → 미국 3개월 이하 단기채(SGOV 등) + 금을 '닻'으로 대체",
            "이자 없는 일반 현금 보유 금지 → 달러 단기채·MMF로 이자를 받으며 폭락장 실탄(드라이파우더) 대기",
            "금(약 10%)은 KRX 금시장(비과세) 활용하되 국제시세 대비 김치프리미엄 확인 후 매수, 골드바 비추천",
            "원화 현금·한국 주식 비중은 최소화(이미 급여·부동산이 원화 자산이므로 달러 자산으로 분산)",
            "주식은 AI 스마일 이론 양 극단(미국 AI 플랫폼·반도체 + 전력·구리·에너지 기업 주식)에 집중",
        ],
        "profiles": profiles,
    }


# ─────────────────────────────────────────
# 히스토리 인덱스 영구 보존 갱신 & 오래된 결과 파일 자동 경량화
# ─────────────────────────────────────────

def update_history_index():
    """기존 history_index.json을 보존하면서 results/summary_*.json의 신규 이력을 병합"""
    history_json = os.path.join(RESULTS_DIR, "history_index.json")
    by_ts = {}

    # 1. 기존 누적 히스토리 먼저 로드 (오래된 summary_*.json이 정리되어도 시계열 영구 보존)
    if os.path.exists(history_json):
        try:
            with open(history_json, "r", encoding="utf-8") as f:
                existing = json.load(f)
            if isinstance(existing, list):
                for item in existing:
                    ts = item.get("run_timestamp")
                    if ts:
                        by_ts[ts] = item
        except Exception:
            pass

    # 2. 남아있는 summary_*.json 스캔 및 최신 데이터 병합
    summary_files = sorted(glob.glob(os.path.join(RESULTS_DIR, "summary_*.json")))
    for path in summary_files:
        try:
            with open(path, "r", encoding="utf-8") as f:
                d = json.load(f)
            ts = d.get("run_timestamp")
            if not ts:
                continue
            snap = d.get("market_snapshot", {})
            by_ts[ts] = {
                "run_timestamp": ts,
                "run_date": d.get("run_date"),
                "total_claims": d.get("total_claims", 0),
                "confirmed": d.get("confirmed", 0),
                "partial": d.get("partial", 0),
                "warning": d.get("warning", 0),
                "refuted": d.get("refuted", 0),
                "maturing": d.get("maturing", 0),
                "average_score": d.get("average_score", 0),
                "key_markets": {
                    "DXY": snap.get("DXY", {}).get("current"),
                    "GOLD": snap.get("GOLD", {}).get("current"),
                    "US10Y": snap.get("US10Y", {}).get("current"),
                    "USD_KRW": snap.get("USD_KRW", {}).get("current"),
                    "NVDA": snap.get("NVDA", {}).get("current"),
                    "SPY": snap.get("SPY", {}).get("current"),
                    "KOSPI": snap.get("KOSPI", {}).get("current"),
                },
            }
        except Exception:
            continue

    history = [by_ts[k] for k in sorted(by_ts.keys())]

    with open(history_json, "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=2)

    history_js = os.path.join(RESULTS_DIR, "history_data.js")
    with open(history_js, "w", encoding="utf-8") as f:
        f.write("window.__HISTORY_DATA__ = ")
        json.dump(history, f, ensure_ascii=False)
        f.write(";\n")

    return history


def prune_old_results(keep_summaries: int = 15, keep_theme_runs: int = 3) -> int:
    """저장소 비대화 방지: 오래된 summary_*.json 및 result_theme_*.json 자동 정리 (히스토리는 history_index.json에 유지)"""
    removed = 0
    summary_files = sorted(glob.glob(os.path.join(RESULTS_DIR, "summary_*.json")))
    if len(summary_files) > keep_summaries:
        for old_path in summary_files[:-keep_summaries]:
            try:
                os.remove(old_path)
                removed += 1
            except OSError:
                pass

    # result_theme_X_YYYYMMDD_HHMMSS.json 은 타임스탬프 기준 최신 keep_theme_runs 회분만 유지
    theme_files = sorted(glob.glob(os.path.join(RESULTS_DIR, "result_theme_*.json")))
    ts_set = set()
    for path in theme_files:
        base = os.path.basename(path)
        parts = base.replace(".json", "").split("_")
        if len(parts) >= 5:
            ts_set.add(f"{parts[-2]}_{parts[-1]}")
    keep_ts = set(sorted(ts_set)[-keep_theme_runs:]) if ts_set else set()

    for path in theme_files:
        base = os.path.basename(path)
        parts = base.replace(".json", "").split("_")
        if len(parts) >= 5:
            file_ts = f"{parts[-2]}_{parts[-1]}"
            if file_ts not in keep_ts:
                try:
                    os.remove(path)
                    removed += 1
                except OSError:
                    pass
    return removed


# ─────────────────────────────────────────
# 메인 검증 실행
# ─────────────────────────────────────────

def run_verification(theme_filter: int = None):
    print("=" * 64)
    print("  🔍 박종훈 지식한방 강의 검증 에이전트 (v2.0)")
    print(f"  실행 시각: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 64)

    themes_path = os.path.join(DATA_DIR, "themes.json")
    with open(themes_path, "r", encoding="utf-8") as f:
        themes_data = json.load(f)

    themes = themes_data["themes"]
    if theme_filter:
        themes = [t for t in themes if f"Part {theme_filter}" in t["part"]]
        if not themes:
            print(f"⚠️  Part {theme_filter}을(를) 찾을 수 없습니다.")
            return

    # 유튜브 채널(@kpunch) 최신 영상 동기화 및 업로드 날짜 Baseline 포함
    try:
        import youtube_tracker
        yt_videos = youtube_tracker.sync_youtube_videos()
    except Exception as e:
        print(f"  ⚠️ 유튜브 모듈 로드/동기화 생략: {e}")
        youtube_tracker = None
        yt_videos = []

    # 모든 기준일 수집 (Part baseline + 개별 claim_date + 유튜브 영상 업로드일)
    baseline_dates = set()
    for t in themes:
        if t.get("baseline_date"):
            baseline_dates.add(t["baseline_date"])
        for c in t.get("key_claims", []):
            if c.get("claim_date"):
                baseline_dates.add(c["claim_date"])
    for yv in yt_videos:
        if yv.get("published_date"):
            baseline_dates.add(yv["published_date"])
    sorted_baselines = sorted(baseline_dates)

    snapshot = get_market_snapshot(sorted_baselines)

    all_results = []
    timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

    print("\n" + "=" * 64)
    print("  📋 주제별 검증 결과 (강의 작성일 Baseline + 최근 추세)")
    print("=" * 64)

    for theme in themes:
        part_base = theme.get("baseline_date", "2026-01-09")
        print(f"\n{theme['icon']} {theme['title']} ({theme['part']} · 기준기간 {theme.get('lecture_period', part_base)})")
        print(f"   {theme['description']}")
        print("   " + "─" * 56)

        theme_results = {
            "theme_id": theme["id"],
            "theme_title": theme["title"],
            "part": theme["part"],
            "baseline_date": part_base,
            "claims": [],
        }

        for claim in theme["key_claims"]:
            result = evaluate_claim(claim, snapshot, part_base)
            theme_results["claims"].append(result)
            all_results.append(result)

            print(f"\n   [{result['verdict']}] {claim['category']} (강의일 {result['claim_date']} · {result['horizon']})")
            print(f"   주장: {claim['claim'][:64]}...")
            print(f"   점수: {result['score']}/100점")
            for ev in result["evidence"]:
                print(f"   📌 {ev}")
            for nt in result["notes"]:
                print(f"   💡 {nt}")

        theme_file = os.path.join(RESULTS_DIR, f"result_{theme['id']}_{timestamp}.json")
        with open(theme_file, "w", encoding="utf-8") as f:
            json.dump(theme_results, f, ensure_ascii=False, indent=2)

    outlook = build_outlook_2027_2028(snapshot)
    allocation_proposal = build_allocation_proposal(snapshot, all_results)
    youtube_claims = youtube_tracker.evaluate_youtube_videos(snapshot) if youtube_tracker else []
    try:
        import amazon_screener
        screener_data = amazon_screener.run_screener(macro_snapshot=snapshot)
    except Exception as e:
        print(f"  ⚠️ 아마존 3기준 기업 발굴 스크리닝 생략: {e}")
        screener_data = None
    try:
        import portfolio_backtest
        backtest_data = portfolio_backtest.run_backtest()
    except Exception as e:
        print(f"  ⚠️ 포트폴리오 백테스트 생략: {e}")
        backtest_data = None
    data_health = build_data_health(snapshot)
    horizon_breakdown = build_horizon_breakdown(all_results)

    mature_results = [r for r in all_results if not r.get("is_maturing")]
    maturing_results = [r for r in all_results if r.get("is_maturing")]
    raw_avg = round(sum(r["score"] for r in all_results) / len(all_results), 1) if all_results else 0
    mature_avg = round(sum(r["score"] for r in mature_results) / len(mature_results), 1) if mature_results else raw_avg

    if not data_health["is_healthy"]:
        print(f"\n  🚨 [데이터 건전성 경고] {data_health['warning_message']}")

    if youtube_claims:
        print("\n" + "=" * 64)
        print(f"  📺 유튜브(@kpunch) 영상 검증 결과 ({len(youtube_claims)}개)")
        print("=" * 64)
        for yc in youtube_claims[:6]:
            print(f"  [{yc['verdict']}] ({yc['published_date']}) {yc['title'][:45]} -> {yc['score']}점")

    print("\n" + "=" * 64)
    print("  🧭 2027~2028년 중기 방향성 · 선행지표 분석")
    print("=" * 64)
    for ax in outlook:
        print(f"\n  {ax['title']}")
        print(f"    상태: {ax['status']}")
        print(f"    방향: {ax['direction_27_28']}")
        print(f"    체크: {ax['checkpoint']}")

    print("\n" + "=" * 64)
    print("  💼 자산배분 종합 제안 (닻과 돛 기준)")
    print("=" * 64)
    print(f"  환전 신호: {allocation_proposal['fx_signal']}")
    print(f"  운용 노트: {allocation_proposal['tilt_note']}")

    summary = {
        "run_timestamp": timestamp,
        "run_date": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "total_claims": len(all_results),
        "mature_claims": len(mature_results),
        "maturing": len(maturing_results),
        "confirmed": len([r for r in mature_results if "✅" in r.get("raw_verdict", r["verdict"])]),
        "partial": len([r for r in mature_results if "🟡" in r.get("raw_verdict", r["verdict"])]),
        "refuted": len([r for r in mature_results if "❌" in r.get("raw_verdict", r["verdict"])]),
        "warning": len([r for r in mature_results if "⚠️" in r.get("raw_verdict", r["verdict"])]),
        "average_score": mature_avg,
        "mature_average_score": mature_avg,
        "raw_average_score": raw_avg,
        "maturity_min_days": MATURITY_MIN_DAYS,
        "rules_governance": {
            "version": RULES_FROZEN_VERSION,
            "frozen_since": RULES_FROZEN_SINCE,
            "frozen_until": RULES_FROZEN_UNTIL,
            "policy": "사후 과적합(Data Snooping) 방지를 위해 32개 주장 채점 규칙을 1개 분기(3개월) 동결 유지",
        },
        "data_health": data_health,
        "horizon_breakdown": horizon_breakdown,
        "market_snapshot": snapshot,
        "outlook_2027_2028": outlook,
        "allocation_proposal": allocation_proposal,
        "youtube_claims": youtube_claims,
        "amazon_screener": screener_data,
        "portfolio_backtest": backtest_data,
        "results": all_results,
    }

    summary_file = os.path.join(RESULTS_DIR, f"summary_{timestamp}.json")
    with open(summary_file, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    latest_file = os.path.join(RESULTS_DIR, "latest.json")
    with open(latest_file, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    latest_js_file = os.path.join(RESULTS_DIR, "latest_data.js")
    with open(latest_js_file, "w", encoding="utf-8") as f:
        f.write("window.__LATEST_DATA__ = ")
        json.dump(summary, f, ensure_ascii=False)
        f.write(";\n")

    history = update_history_index()
    pruned = prune_old_results(keep_summaries=15, keep_theme_runs=3)
    if pruned > 0:
        print(f"  🧹 저장소 경량화: 오래된 결과 파일 {pruned}개 정리 (히스토리 {len(history)}건은 영구 보존)")

    print("\n" + "=" * 64)
    print("  📊 최종 요약")
    print("=" * 64)
    print(f"  검증된 주장 수: {summary['total_claims']}개 (성숙 {summary['mature_claims']}개 · ⏳ 관찰중 {summary['maturing']}개)")
    print(f"  ✅ 확인됨:   {summary['confirmed']}개")
    print(f"  🟡 부분확인: {summary['partial']}개")
    print(f"  ⚠️ 경고:     {summary['warning']}개")
    print(f"  ❌ 반증됨:   {summary['refuted']}개")
    print(f"  📈 공정 평균 점수(성숙 기준): {summary['average_score']}/100점 (전체 단순평균 {summary['raw_average_score']}점 · 누적 이력 {len(history)}건)")
    print(f"  🩺 데이터 건전성: {'정상' if data_health['is_healthy'] else '⚠️ ' + data_health['warning_message']}")
    print(f"\n  💾 결과 저장: results/summary_{timestamp}.json")
    print("  🌐 대시보드 열기: dashboard.html")
    print("=" * 64)

    return summary


def list_themes():
    themes_path = os.path.join(DATA_DIR, "themes.json")
    with open(themes_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    print("\n📚 박종훈 지식한방 강의 대주제 목록")
    print("=" * 60)
    for t in data["themes"]:
        part_num = t["part"].replace("Part ", "")
        print(f"  --theme {part_num}  │ {t['icon']} {t['title']} ({t.get('lecture_period','')})")
        print(f"           │ 강의 {len(t['lectures'])}개 | 핵심주장 {len(t['key_claims'])}개")
        print()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="박종훈 지식한방 강의 검증 에이전트")
    parser.add_argument("--theme", type=int, help="검증할 파트 번호 (1~8)")
    parser.add_argument("--list", action="store_true", help="주제 목록 출력")

    args = parser.parse_args()
    if args.list:
        list_themes()
    else:
        run_verification(args.theme)
