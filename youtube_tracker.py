"""
박종훈의 지식한방 유튜브 채널(@kpunch) 자동 수집 · 자막 요약 · 시장 검증 모듈
==========================================================================
1. 채널 RSS에서 최신 영상 목록을 가져와 data/youtube_videos.json에 누적 저장
2. 신규 영상은 한국어 자막(Transcript)을 추출해 핵심 주제·예측 방향·요약을 생성
3. verify_agent.py의 시장 스냅샷과 결합해 영상 업로드일(Baseline) 대비 실제 시장 검증
"""

import datetime
import json
import os
import re
import xml.etree.ElementTree as ET

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
YT_DB_PATH = os.path.join(DATA_DIR, "youtube_videos.json")

CHANNEL_ID = "UCOB62fKRT7b73X7tRxMuN2g"
CHANNEL_RSS = f"https://www.youtube.com/feeds/videos.xml?channel_id={CHANNEL_ID}"


def load_youtube_db() -> list:
    if not os.path.exists(YT_DB_PATH):
        return []
    try:
        with open(YT_DB_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception:
        return []


def save_youtube_db(videos: list):
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(YT_DB_PATH, "w", encoding="utf-8") as f:
        json.dump(videos, f, ensure_ascii=False, indent=2)


def fetch_transcript_text(video_id: str) -> str:
    """youtube-transcript-api로 한국어/영어 자막 텍스트 추출"""
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
        ytt = YouTubeTranscriptApi()
        tr = ytt.fetch(video_id, languages=["ko", "en"])
        return " ".join(s.text.strip() for s in tr if getattr(s, "text", "").strip())
    except Exception:
        return ""


def summarize_transcript(text: str, max_sentences: int = 3) -> list:
    """자막에서 경제/시장 핵심 키워드가 포함된 대표 문장 발췌"""
    if not text:
        return []
    # 문장 분리 (한국어 종결어미/마침표 기준)
    cleaned = re.sub(r"\s+", " ", text).strip()
    raw_sents = re.split(r"(?<=[.?!요다])\s+", cleaned)
    keywords = [
        "금리", "연준", "물가", "인플레", "환율", "달러", "원화", "코스피", "주가",
        "반도체", "엔비디아", "AI", "부채", "국채", "금값", "은", "구리", "침체",
        "바닥", "데드캣", "반등", "폭락", "매수", "매도", "버핏", "2027", "2028",
    ]
    scored = []
    for idx, s in enumerate(raw_sents):
        s = s.strip()
        if len(s) < 25 or len(s) > 220:
            continue
        score = sum(2 for k in keywords if k in s)
        # 앞부분 도입부와 후반부 결론에 약간의 가중치
        if idx < 8 or idx > len(raw_sents) * 0.7:
            score += 1
        if score > 0:
            scored.append((score, idx, s))

    scored.sort(key=lambda x: (-x[0], x[1]))
    top = sorted(scored[:max_sentences], key=lambda x: x[1])
    if not top:
        return [cleaned[:180] + "..."] if len(cleaned) > 180 else [cleaned]
    return [item[2] for item in top]


def infer_topic_and_direction(title: str, transcript: str) -> dict:
    """제목과 자막을 분석해 검증 대상 지표·예측 방향 도출"""
    text = f"{title} {transcript[:4000]}"
    t_title = title

    bearish_words = ["폭락", "하락", "데드캣", "반토막", "악재", "거품", "경고", "위험", "끝낼까", "여기까지", "고금리", "인상", "몰락", "약세"]
    bullish_words = ["상승", "급등", "호재", "기회", "바닥", "매수", "부자", "반등", "돌파", "수혜", "독점"]

    # 한국어 부정 표현(예: '폭락 아니다', '거품 아니다')에 의한 오카운트 보정
    neg_bear_patterns = ["폭락 아니", "폭락은 아니", "폭락하지 않", "거품 아니", "거품은 아니", "하락하지 않", "무너지지 않", "끝나지 않"]
    neg_bull_patterns = ["상승 아니", "반등 아니", "기회 아니", "바닥 아니", "바닥은 아니", "매수하지 마", "사지 마"]

    bear_cnt = sum(1 for w in bearish_words if w in t_title) * 2 + sum(1 for w in bearish_words if w in text[:2000])
    bull_cnt = sum(1 for w in bullish_words if w in t_title) * 2 + sum(1 for w in bullish_words if w in text[:2000])

    for pat in neg_bear_patterns:
        if pat in text[:2000]:
            bear_cnt = max(0, bear_cnt - 2)
            bull_cnt += 1
    for pat in neg_bull_patterns:
        if pat in text[:2000]:
            bull_cnt = max(0, bull_cnt - 2)
            bear_cnt += 1

    # 주제 매핑 (우선순위 순)
    if any(k in t_title for k in ["코스피", "증시", "증안펀드", "데드캣", "국장", "삼성전자", "하이닉스"]) or ("코스피" in text[:1500] and "반등" in t_title):
        direction = "bearish" if any(k in t_title for k in ["데드캣", "여기까지", "끝낼까", "폭락", "반토막"]) or bear_cnt >= bull_cnt else "bullish"
        return {
            "topic": "한국 증시 · 코스피",
            "primary_key": "KOSPI",
            "secondary_key": "SOXX",
            "direction": direction,
            "hypothesis": "코스피 변동성·데드캣 바운스 경계(추세 전환 확인 필요)" if direction == "bearish" else "한국 증시 반등 및 저점 통과 모색",
        }

    if any(k in t_title for k in ["연준", "금리", "국채", "물가", "인플레", "대출"]):
        direction = "high_rate" if any(k in text[:2000] for k in ["오르", "인상", "고금리", "물가", "반란", "5%"]) else "low_rate"
        return {
            "topic": "금리 · 연준 · 물가",
            "primary_key": "US10Y",
            "secondary_key": "TLT",
            "direction": direction,
            "hypothesis": "고금리·장기금리 상승 압력 지속(장기채 주의)" if direction == "high_rate" else "금리 하향 안정 기대",
        }

    if any(k in t_title for k in ["환율", "달러", "원화"]):
        direction = "bullish" if any(k in text[:2000] for k in ["약세", "상승", "1400", "달러 매수", "몰락"]) else "bearish"
        return {
            "topic": "원/달러 환율 · 달러",
            "primary_key": "USD_KRW",
            "secondary_key": "DXY",
            "direction": direction,
            "hypothesis": "원화 약세(고환율)·달러 방어 필요" if direction == "bullish" else "원화 강세 전환(달러 분할 매수 기회)",
        }

    if any(k in t_title for k in ["젠슨황", "엔비디아", "AI", "반도체", "나스닥", "버핏", "주식"]):
        if any(k in t_title for k in ["악재", "폭락", "거품", "바닥", "반토막"]):
            direction = "caution"
            hyp = "단기 변동성·조정 경계(바닥 확인 후 분할 대응)"
        else:
            direction = "bullish" if bull_cnt >= bear_cnt else "caution"
            hyp = "미국 AI·핵심 기업 중장기 주목" if direction == "bullish" else "밸류에이션·사이클 조정 경계"
        return {
            "topic": "AI · 반도체 · 미국주식",
            "primary_key": "NVDA" if ("엔비디아" in text[:1500] or "젠슨황" in t_title) else "QQQ",
            "secondary_key": "SOXX",
            "direction": direction,
            "hypothesis": hyp,
        }

    if any(k in t_title for k in ["금", "은", "구리", "우라늄", "원전", "원유", "유가", "에너지", "광물"]):
        key = "GOLD"
        if "은" in t_title:
            key = "SILVER"
        elif "구리" in t_title:
            key = "COPPER"
        elif "우라늄" in t_title or "원전" in t_title:
            key = "URA"
        elif "원유" in t_title or "유가" in t_title:
            key = "CL"
        return {
            "topic": "금 · 원자재 · 에너지",
            "primary_key": key,
            "secondary_key": "GOLD",
            "direction": "bullish",
            "hypothesis": "실물·원자재 구조적 가치 방어 및 수급 중요성",
        }

    if any(k in t_title for k in ["비트코인", "코인", "스테이블"]):
        return {
            "topic": "디지털자산 · 비트코인",
            "primary_key": "BTC",
            "secondary_key": "DXY",
            "direction": "bullish" if bull_cnt >= bear_cnt else "caution",
            "hypothesis": "디지털 화폐·비트코인 변동성 및 대안자산 흐름",
        }

    return {
        "topic": "거시경제 종합",
        "primary_key": "SPY",
        "secondary_key": "US10Y",
        "direction": "caution",
        "hypothesis": "거시 지표(미국 증시·금리) 동향 모니터링",
    }


def sync_youtube_videos(max_videos: int = 15) -> list:
    """유튜브 RSS에서 최신 영상을 확인하고 신규 영상 자막/주장을 누적 저장"""
    existing = load_youtube_db()
    by_id = {v["video_id"]: v for v in existing if v.get("video_id")}

    try:
        import requests
        resp = requests.get(CHANNEL_RSS, timeout=15)
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        ns = {"atom": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
        entries = root.findall("atom:entry", ns)[:max_videos]
    except Exception as e:
        print(f"  ⚠️ 유튜브 RSS 조회 실패 (기존 캐시 {len(existing)}개 유지): {e}")
        return existing

    new_count = 0
    for entry in entries:
        vid_el = entry.find("yt:videoId", ns)
        title_el = entry.find("atom:title", ns)
        pub_el = entry.find("atom:published", ns)
        if vid_el is None or title_el is None or pub_el is None:
            continue

        vid = vid_el.text.strip()
        title = title_el.text.strip()
        pub_date = pub_el.text.strip()[:10]

        if vid in by_id and (by_id[vid].get("manual_override") or by_id[vid].get("transcript_extracted")):
            continue

        transcript = fetch_transcript_text(vid)
        summary_sents = summarize_transcript(transcript)
        analysis = infer_topic_and_direction(title, transcript)

        by_id[vid] = {
            "video_id": vid,
            "title": title,
            "url": f"https://www.youtube.com/watch?v={vid}",
            "published_date": pub_date,
            "transcript_extracted": bool(transcript),
            "summary_sentences": summary_sents if summary_sents else ["자막 미추출(제목 기준 분류 적용)"],
            "topic": analysis["topic"],
            "primary_key": analysis["primary_key"],
            "secondary_key": analysis["secondary_key"],
            "direction": analysis["direction"],
            "hypothesis": analysis["hypothesis"],
            "synced_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
        new_count += 1

    merged = sorted(by_id.values(), key=lambda x: x.get("published_date", ""), reverse=True)
    save_youtube_db(merged)
    print(f"  📺 유튜브(@kpunch) 동기화: 총 {len(merged)}개 영상 보유 (신규 분석 {new_count}개)")
    return merged


MATURITY_MIN_DAYS = 14


def _yt_days_elapsed(date_str: str, ref_date: datetime.date = None):
    if not date_str:
        return None
    try:
        dt = datetime.datetime.strptime(date_str[:10], "%Y-%m-%d").date()
        ref = ref_date or datetime.date.today()
        return (ref - dt).days
    except Exception:
        return None


def evaluate_youtube_videos(snapshot: dict) -> list:
    """저장된 유튜브 영상 주장들을 업로드일(Baseline) 대비 현재 시장 데이터로 검증 (caution 반증 가능화 + 숙성 분리)"""
    videos = load_youtube_db()
    results = []
    vix_cur = (snapshot.get("VIX") or {}).get("current")

    for v in videos:
        pub = v.get("published_date", "")
        pkey = v.get("primary_key", "SPY")
        skey = v.get("secondary_key", "US10Y")
        direction = v.get("direction", "caution")

        p_data = snapshot.get(pkey, {})
        s_data = snapshot.get(skey, {})

        base_info = (p_data.get("baselines") or {}).get(pub) if isinstance(p_data, dict) else None
        pct_since = base_info.get("change_pct") if base_info else None
        matched_date = base_info.get("matched_date") if base_info else pub
        ma200_gap = p_data.get("vs_ma200_pct") if isinstance(p_data, dict) else None
        current_val = p_data.get("current") if isinstance(p_data, dict) else None

        verdict = "🟡 주시·혼조"
        score = 55

        if current_val is not None and pct_since is not None:
            if direction == "bearish":
                if pct_since < -2.0 or (ma200_gap is not None and ma200_gap < -5.0):
                    verdict, score = "✅ 예측 부합", 85
                elif pct_since <= 3.0:
                    verdict, score = "🟡 주시·혼조", 60
                else:
                    verdict, score = "❌ 엇갈림", 32
            elif direction == "bullish":
                if pct_since > 2.0 or (ma200_gap is not None and ma200_gap > 3.0):
                    verdict, score = "✅ 예측 부합", 85
                elif pct_since >= -3.0:
                    verdict, score = "🟡 주시·혼조", 60
                else:
                    verdict, score = "❌ 엇갈림", 32
            elif direction == "high_rate":
                if current_val >= 4.5 or (current_val >= 4.2 and pct_since >= 0):
                    verdict, score = "✅ 예측 부합", 84
                elif current_val >= 4.0:
                    verdict, score = "🟡 주시·혼조", 58
                else:
                    verdict, score = "❌ 엇갈림", 35
            elif direction == "low_rate":
                if current_val < 4.0 or pct_since < -3.0:
                    verdict, score = "✅ 예측 부합", 84
                elif current_val <= 4.3:
                    verdict, score = "🟡 주시·혼조", 55
                else:
                    verdict, score = "❌ 엇갈림", 34
            elif direction == "caution":
                # 반증 가능화: 경계 논지는 실제 하락·200일선 이탈·고변동성 약세일 때만 부합, 뚜렷한 상승(+4%↑)은 엇갈림 처리
                if pct_since <= -3.0 or (ma200_gap is not None and ma200_gap < -5.0) or (vix_cur is not None and vix_cur >= 25 and pct_since <= 0):
                    verdict, score = "✅ 조정·변동성 경계 부합", 82
                elif pct_since < 4.0:
                    verdict, score = "🟡 주시·혼조", 58
                else:
                    verdict, score = "❌ 엇갈림 (경계 대비 상승)", 34

        days_elapsed = _yt_days_elapsed(pub)
        is_maturing = (days_elapsed is not None and days_elapsed < MATURITY_MIN_DAYS)
        raw_verdict = verdict
        if is_maturing:
            verdict = f"⏳ 관찰중 ({raw_verdict})"

        evidence = []
        if current_val is not None:
            pct_str = f"{pct_since:+.1f}%" if pct_since is not None else "N/A"
            ma_str = f" · 200일선 {ma200_gap:+.1f}%" if ma200_gap is not None else ""
            evidence.append(f"{pkey} 현재 {current_val:,} (영상일 {matched_date} 대비 {pct_str}{ma_str})")
        if isinstance(s_data, dict) and s_data.get("current") is not None:
            s_base = (s_data.get("baselines") or {}).get(pub)
            s_pct = f"{s_base['change_pct']:+.1f}%" if s_base and s_base.get("change_pct") is not None else "N/A"
            evidence.append(f"보조지표 {skey} 현재 {s_data['current']:,} (영상일 대비 {s_pct})")

        results.append({
            "video_id": v["video_id"],
            "title": v["title"],
            "url": v["url"],
            "published_date": pub,
            "days_elapsed": days_elapsed,
            "is_maturing": is_maturing,
            "topic": v["topic"],
            "direction": direction,
            "hypothesis": v["hypothesis"],
            "primary_key": pkey,
            "pct_since_publish": pct_since,
            "verdict": verdict,
            "raw_verdict": raw_verdict,
            "score": score,
            "evidence": evidence,
            "summary_sentences": v.get("summary_sentences", []),
            "transcript_extracted": v.get("transcript_extracted", False),
        })

    return results
