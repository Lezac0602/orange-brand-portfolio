const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync('portfolio-sync.js', 'utf8');
const body = { innerHTML: '' }, foot = { innerHTML: '' };
const optionBody = { innerHTML: '' }, optionFoot = { innerHTML: '' };
const nodes = {
  portfolioAnalyticsTable: { hidden: true, querySelector: (tag) => tag === 'tbody' ? body : foot },
  portfolioOptionsTable: { hidden: true, querySelector: (tag) => tag === 'tbody' ? optionBody : optionFoot },
  portfolioReturnSummary: { hidden: true, innerHTML: '' }
};
const context = vm.createContext({
  document: { getElementById: (id) => nodes[id] || null },
  money: (value) => '$' + Number(value).toFixed(2),
  shareText: (value) => String(Number(value))
});
vm.runInContext(source.slice(source.indexOf('function escapeHtml('), source.indexOf('async function runPortfolioSync(')), context);
const row = {
  symbol: 'TEST270617P00010000', instrument_type: 'OPTION', display_name: 'TEST 2027-06-17 $10 看跌',
  multiplier: '100', quantity: '-1', market_value: '-400', reconciled: true,
  realized_pnl: '200', unrealized_pnl: '100', total_pnl: '300',
  brokers: [
    { broker: 'Futu', instrument_type: 'OPTION', quantity: '0', realized_pnl: '200', unrealized_pnl: '0', opening_unrealized_pnl: '0', total_pnl: '200' },
    { broker: 'Webull', instrument_type: 'OPTION', quantity: '-1', realized_pnl: '0', unrealized_pnl: '100', opening_unrealized_pnl: '0', total_pnl: '100' }
  ]
};
const data = {
  rows: [row], total_pnl: null, period_start: '2026-07-19T16:00:00Z', as_of: '2026-11-13T06:00:00Z',
  option_summary: { realized_pnl: '200', unrealized_pnl: '100', total_pnl: '300',
    by_broker: { Futu: { realized_pnl: '200' }, Webull: { realized_pnl: '0' } } }
};
context.renderPortfolioAnalytics(data);
assert.match(nodes.portfolioReturnSummary.innerHTML, /期权已实现盈亏/);
assert.match(nodes.portfolioReturnSummary.innerHTML, /富途 \$200.00/);
assert.match(optionBody.innerHTML, /已平仓/);
assert.match(optionBody.innerHTML, /卖出 1 张/);
assert.match(optionBody.innerHTML, /TEST 2027-06-17/);
assert.match(optionFoot.innerHTML, /\$300.00/);
assert.equal(nodes.portfolioOptionsTable.hidden, false);
context.renderPortfolioAnalytics({ ...data, rows: [] });
assert.equal(nodes.portfolioOptionsTable.hidden, true, 'A period without options must hide the old contract rows');
context.renderPortfolioAnalytics({ ...data, option_summary: { realized_pnl: null, by_broker: {} } });
assert.match(optionFoot.innerHTML, /待补齐/, 'Missing option history must not be displayed as zero profit');
context.renderPortfolioAnalytics({ ...data, return_methods: {
  simple: { rate_pct: null, verified_rate_pct: '12.345', verified_pnl: '123.45', verified_cost: '1000', excluded_symbols: ['MISSING'] },
  money_weighted: { rate_pct: null, reason: 'Webull 资金流水暂不可用' },
  time_weighted: { rate_pct: null, reason: 'Webull 资金流水暂不可用' }
}, broker_return_methods: { Futu: {
  money_weighted: { rate_pct: '25.55', reason: '区间无外部现金流' },
  time_weighted: { rate_pct: '25.55', reason: '区间无外部现金流' }
} } });
assert.match(nodes.portfolioReturnSummary.innerHTML, /简单收益率 · 已核对部分/);
assert.match(nodes.portfolioReturnSummary.innerHTML, /12.35%/);
assert.match(nodes.portfolioReturnSummary.innerHTML, /暂不含 MISSING，非完整账户收益率/);
assert.match(nodes.portfolioReturnSummary.innerHTML, /资金加权收益率 · 富途/);
assert.match(nodes.portfolioReturnSummary.innerHTML, /时间加权收益率 · 富途/);
assert.match(nodes.portfolioReturnSummary.innerHTML, /25.55%/);
context.renderPortfolioAnalytics({ ...data, return_methods: {
  money_weighted: { rate_pct: '9.876', reason: '完整合并数据' },
  time_weighted: { rate_pct: '8.765', reason: '完整合并数据' }
} });
assert.match(nodes.portfolioReturnSummary.innerHTML, /9.88%/);
assert.match(nodes.portfolioReturnSummary.innerHTML, /8.77%/);
assert.doesNotMatch(nodes.portfolioReturnSummary.innerHTML, /资金加权收益率 · 富途/);
context.renderPortfolioAnalytics({ ...data, return_methods: {
  money_weighted: { rate_pct: '9.876', reason: '实际加权区间自 2026-08-01 起；Webull + 富途合并' },
  time_weighted: { rate_pct: '8.765', estimated: true, reason: 'Modified Dietz 近似值，非精确时间加权收益' }
} });
assert.match(nodes.portfolioReturnSummary.innerHTML, /时间加权收益率 · 估算/);
assert.match(nodes.portfolioReturnSummary.innerHTML, /实际加权区间自 2026-08-01 起/);
assert.match(nodes.portfolioReturnSummary.innerHTML, /非精确时间加权收益/);
nodes.portfolioAnalyticsScope = { hidden: true, textContent: '' };
context.renderPortfolioAnalytics({ ...data, excluded_symbols: ['SKIP'], return_methods: {
  simple: { rate_pct: '12', reason: '区间收益未年化' }
} });
assert.match(nodes.portfolioReturnSummary.innerHTML, /简单收益率 · 不含 SKIP/);
assert.match(nodes.portfolioAnalyticsScope.textContent, /盈亏、成本、分红及简单收益率均不含 SKIP/);
assert.equal(nodes.portfolioAnalyticsScope.hidden, false);
context.renderPortfolioAnalytics({ ...data, total_dividends: '1.2', dividends_excluded_brokers: ['Webull'],
  broker_dividends: { Webull: null, Futu: '1.2' }, rows: [{ ...row,
    brokers: row.brokers.map(item => ({ ...item, dividends_included: item.broker !== 'Webull' })) }] });
assert.match(nodes.portfolioReturnSummary.innerHTML, /已到账净分红 · 富途/);
assert.match(nodes.portfolioReturnSummary.innerHTML, /Webull 暂不统计/);
assert.doesNotMatch(nodes.portfolioReturnSummary.innerHTML, /Webull 待补齐/);
assert.match(nodes.portfolioAnalyticsScope.textContent, /总盈亏和简单收益率暂不含 Webull 分红/);
assert.equal(nodes.portfolioAnalyticsScope.hidden, false);
assert.match(body.innerHTML, /净分红 暂不统计/);
assert.match(source, /全部（2025年10月起）/);
console.log('historical option display checks passed');
