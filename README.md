# 박종훈 지식한방 · 강의 검증 모니터링 시스템

강의에서 제시된 경제 예측들을 현재 시점의 시장 데이터로 **자동 검증**하는 시스템입니다.

---

## 📂 폴더 구조

```
모니터링_대시보드/
├── dashboard.html          ← 모니터링 대시보드 (브라우저로 열기)
├── verify_agent.py         ← 검증 에이전트 메인 스크립트
├── requirements.txt        ← Python 의존성
├── 검증실행.bat            ← 윈도우 더블클릭 실행 파일
├── data/
│   └── themes.json         ← 대주제별 핵심 주장 데이터베이스
└── results/
    ├── latest.json         ← 가장 최근 검증 결과 (대시보드가 읽음)
    └── summary_YYYYMMDD_HHMMSS.json  ← 과거 검증 이력
```

---

## 🚀 빠른 시작

### 1. 의존성 설치 (최초 1회)
```bash
pip install yfinance requests
```

### 2. 검증 실행
```bash
# 전체 검증
python verify_agent.py

# 특정 파트만 검증
python verify_agent.py --theme 5   # AI 파트
python verify_agent.py --theme 1   # 화폐/달러 파트

# 주제 목록 보기
python verify_agent.py --list
```

또는 `검증실행.bat`을 더블클릭하세요.

### 3. 대시보드 열기
`dashboard.html` 파일을 크롬/엣지 브라우저로 열면 결과가 표시됩니다.

---

## 📊 대주제별 분류

| Part | 주제 | 핵심 검증 항목 |
|------|------|----------------|
| Part 1 | 💵 화폐의 미래·달러 패권 | 고물가 뉴노멀, DXY, 금 가격, 스테이블코인 |
| Part 2 | 📊 금리·달러·물가 메커니즘 | 연준 금리, USD/KRW, S&P vs KOSPI |
| Part 3 | 🌊 경제 사이클·위기 독해 | 장단기 금리 역전, PMI, VIX |
| Part 4 | 💣 글로벌 부채·금리 반란 | 미 부채/GDP, 10년 국채, USD/JPY |
| Part 5 | 🤖 AI 혁명·투자 전략 | NVDA, 미중 AI 격차, 고용 양극화 |
| Part 6 | ⚡ 에너지·원자재·귀금속 | 광물 가격, 구리, 우라늄, 은, 에너지 |
| Part 7 | 🇰🇷 2026 종합 전망·한국 | 반도체 수출, KOSPI, 연준 QE |

---

## 🔄 정기 검증 자동화

### Windows 작업 스케줄러 (매주 월요일 오전 9시)
```
schtasks /create /sc WEEKLY /d MON /st 09:00 /tn "지식한방_강의검증" ^
  /tr "\"C:\Users\godnj\anti\박종훈_지식한방\모니터링_대시보드\검증실행.bat\""
```

---

## 🌐 FRED 실시간 데이터 (선택)

FRED API 키를 발급받으면 더 정확한 경제 지표를 사용할 수 있습니다.

1. [FRED API 키 무료 발급](https://fred.stlouisfed.org/docs/api/api_key.html)
2. 환경변수 설정:
   ```
   set FRED_API_KEY=your_key_here
   python verify_agent.py
   ```

---

## 📋 검증 판정 기준

| 판정 | 의미 | 점수 |
|------|------|------|
| ✅ 확인됨 | 주장이 현재 시장 데이터와 일치 | 75~100점 |
| 🟡 부분확인 | 방향은 맞지만 강도 미약 | 50~74점 |
| ⚠️ 경고 진행중 | 위험 신호 감지, 주시 필요 | 60~80점 |
| ❌ 반증됨 | 주장과 반대 방향 진행 | 0~35점 |
| 🟡 판단유보 | 단일 지표로 판단 불가 | ~50점 |
