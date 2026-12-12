/**
 * dashboard.html 핵심 프론트엔드 로직 회귀 테스트 (Node.js)
 * 실행: node tests/test_dashboard_logic.js
 */

const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert');

const htmlPath = path.join(__dirname, '..', 'dashboard.html');
const html = fs.readFileSync(htmlPath, 'utf8');
const matches = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)];
assert(matches.length > 0, 'dashboard.html에서 <script> 블록을 찾을 수 없습니다.');
const jsCode = matches[matches.length - 1][1];

// 최소 브라우저 스텁 환경
const sandbox = {
  console,
  Math,
  Date,
  JSON,
  Number,
  String,
  Array,
  Object,
  RegExp,
  parseFloat,
  parseInt,
  isNaN,
  localStorage: {
    _map: {},
    getItem(k) { return this._map[k] ?? null; },
    setItem(k, v) { this._map[k] = String(v); },
  },
  document: {
    addEventListener() {},
    getElementById() { return null; },
    querySelectorAll() { return []; },
  },
  window: {},
};

vm.createContext(sandbox);
vm.runInContext(jsCode, sandbox);

// 1. 티커 자동 분류 회귀 테스트
const tickerCases = [
  ['NVDA', 'us_ai_tech'],
  ['SGOV', 'us_short_bond'],
  ['KODEX 미국달러SOFR금리액티브', 'us_short_bond'],
  ['TLT', 'us_long_bond'],
  ['ACE 미국30년국채액티브', 'us_long_bond'],
  ['NAVER', 'kr_general'],
  ['KB금융', 'kr_general'],
  ['KODEX 200', 'kr_general'],
  ['TIGER 미국S&P500 (360750)', 'kr_us_etf'],
  ['TIGER 미국배당다우존스', 'kr_us_etf'],
  ['삼성전자 (005930)', 'kr_semi'],
  ['HD현대일렉트릭 (267260)', 'kr_power_infra'],
  ['ACE KRX금현물 (411060)', 'gold_silver'],
  ['IBIT', 'leverage_spec'],
  ['KWEB', 'china_em'],
];

for (const [ticker, expected] of tickerCases) {
  const actual = sandbox.detectStyleFromTicker(ticker);
  assert.strictEqual(actual, expected, `티커 분류 오류: "${ticker}" -> ${actual} (기대값: ${expected})`);
}

// 2. 보유 수량(주) 기반 실시간 자동 평가 테스트 (let globalData는 vm 스코프 내에서 주입)
vm.runInContext(`
  globalData = {
    market_snapshot: {
      USD_KRW: { current: 1300 },
      NVDA: { current: 100 },
      SAMSUNG: { current: 100000 },
      TIGER_SP500: { current: 20000 },
    },
  };
`, sandbox);

assert.strictEqual(
  sandbox.getEffectiveHoldingAmount({ ticker: 'NVDA', qty: 100, amount: 0 }),
  1300,
  '미국 주식 수량 자동평가 오류 (100주 × $100 × 1300원 = 1300만원)'
);
assert.strictEqual(
  sandbox.getEffectiveHoldingAmount({ ticker: '삼성전자 (005930)', qty: 50, amount: 0 }),
  500,
  '한국 주식 수량 자동평가 오류 (50주 × 10만원 = 500만원)'
);
assert.strictEqual(
  sandbox.getEffectiveHoldingAmount({ ticker: 'TIGER 미국S&P500 (360750)', qty: 200, amount: 0 }),
  400,
  '국내상장 미국 ETF 수량 자동평가 오류 (200주 × 2만원 = 400만원)'
);
assert.strictEqual(
  sandbox.getEffectiveHoldingAmount({ ticker: 'UNKNOWN_STOCK', qty: 0, amount: 750 }),
  750,
  '수동 금액 입력 폴백 오류'
);

// 3. 계좌 합계 및 버킷 집계 정합성 테스트
const totals = sandbox.getAccountTotals(
  { stock_usd_bond: 1000, stock_gold: 500, cma_krw: 300, cma_usd: 200, isa_cash: 100, pension_safe: 400 },
  [
    { account: 'stock', ticker: 'NVDA', style: 'us_ai_tech', qty: 100, amount: 0 }, // 1300만
    { account: 'isa', ticker: 'TIGER 미국S&P500', style: 'kr_us_etf', qty: 200, amount: 0 }, // 400만
    { account: 'stock', ticker: 'TLT', style: 'us_long_bond', qty: 0, amount: 300 }, // 300만 (other_risk)
  ]
);
assert.strictEqual(totals.grandTotal, 4500, '총 금융자산 합계 오류');
assert.strictEqual(totals.buckets.usd_cash, 1200, '달러 현금성 합계 오류');
assert.strictEqual(totals.buckets.gold_silver, 500, '금 합계 오류');
assert.strictEqual(totals.buckets.us_stocks, 1700, '미국 주식 합계 오류');
assert.strictEqual(totals.buckets.krw_assets, 800, '원화 자산 합계 오류');
assert.strictEqual(totals.buckets.other_risk, 300, '역행 자산 합계 오류');

console.log(`✅ dashboard.html 프론트엔드 회귀 테스트 통과 (${tickerCases.length}종 티커 + 자동평가 + 계좌집계)`);
