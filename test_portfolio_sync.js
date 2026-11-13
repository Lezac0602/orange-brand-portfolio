const fs = require('fs');
const vm = require('vm');

const html = fs.readFileSync('index_orange_brand.html', 'utf8');
if (!html.includes("categories.filter((item) => item.name !== '现金' && toCurrencyNumber(item.total) > 0)")) {
  throw Error('Sector cards do not exclude cash');
}
const data = JSON.parse(fs.readFileSync('.webull-positions.json', 'utf8'));
data.positions = data.positions.filter((item) => !item.instrument_type || item.instrument_type === 'EQUITY');
const futuLines = fs.readFileSync('futu.md', 'utf8').split(/\r?\n/);
data.futu_positions = futuLines.slice(1)
  .map((line) => line.trim().split(/\s+/))
  .filter((parts) => parts.length === 4)
  .map(([symbol, quantity, last_price, cost_price]) => ({ symbol, quantity, last_price, cost_price }));
data.futu_cash_usd = (fs.readFileSync('futu.md', 'utf8').match(/现金金额：\s*\$([0-9,.]+)/) || [])[1] || '0';
const expectedShares = (symbol) => Number(Number((data.positions || [])
  .filter((item) => item.symbol === symbol)
  .reduce((sum, item) => sum + Number(item.quantity || 0), 0)
  + (data.futu_positions || [])
    .filter((item) => item.symbol === symbol)
    .reduce((sum, item) => sum + Number(item.quantity || 0), 0)).toFixed(4)).toString();
const expectedMapCount = new Set([
  ...(data.positions || []).filter((item) => Number(item.quantity) > 0).map((item) => item.symbol),
  ...(data.futu_positions || []).filter((item) => Number(item.quantity) > 0).map((item) => item.symbol)
]).size;
const grab = (start, end) => html.slice(html.indexOf(start), html.indexOf(end, html.indexOf(start)));
const mocks = `
  const categoryColorMap = new Map(categories.map((item) => [item.name, item.color]));
  const categoryFillMap = new Map();
  const mapHoldings = [];
  const stockValueLookup = new Map();
  const sectorCards = { innerHTML: '' };
  const tacticalTable = { innerHTML: '' };
  let detailRemoved = false;
  const detailCards = { isConnected: false, closest: () => ({ remove: () => { detailRemoved = true; } }) };
  const holdingsTable = null;
  const cashGrid = null;
  let openedUrl = '';
  const location = { hostname: 'lezac0602.github.io' };
  const window = { open: (url) => { openedUrl = url; } };
  function toPercentText(value) { return value.toFixed(1) + '%'; }
  function renderStack() {}
  function renderSectorCards() {}
  function renderTacticalTable() {}
`;
const checks = `
  if (brokerParts('-1 / $10.00').shares !== -1) throw Error('Short position sign was lost');
  if (toCurrencyNumber('-$100.00') !== -100) throw Error('Negative market value sign was lost');
  applyWebullPortfolio(${JSON.stringify(data)});
  if (holdings.find((item) => item.symbol === 'ENPH').totalShares !== '${expectedShares('ENPH')}') throw Error('ENPH update failed');
  if (holdings.find((item) => item.symbol === 'MSFT').totalShares !== '${expectedShares('MSFT')}') throw Error('MSFT merge failed');
  for (const symbol of ['UFO', 'LITE', 'ASML']) {
    if (!holdings.find((item) => item.symbol === symbol)) throw Error(symbol + ' creation failed');
  }
  if (holdings.find((item) => item.symbol === 'NVDA').category !== 'AI基建') throw Error('NVDA category failed');
  if (holdings.find((item) => item.symbol === 'ASML').category !== 'AI基建') throw Error('ASML category failed');
  if (holdings.find((item) => item.symbol === 'LITE').category !== '光通讯') throw Error('LITE category failed');
  if (holdings.find((item) => item.symbol === 'MSFT').totalShares !== '${expectedShares('MSFT')}') throw Error('Futu MSFT update failed');
  if (holdings.find((item) => item.symbol === 'CEG').marketValue !== '$274.34') throw Error('Futu-only pricing failed');
  const stockCategories = categories.filter((item) => item.name !== '现金' && Number(item.total.replace(/[$,]/g, '')) > 0);
  const categoryTotal = stockCategories.reduce((sum, item) => sum + Number(item.share.replace('%', '')), 0);
  if (Math.abs(categoryTotal - 100) > 0.2) throw Error('Category shares do not total 100: ' + categoryTotal);
  if (mapHoldings.length !== ${expectedMapCount}) throw Error('Expected ${expectedMapCount} map tiles, got ' + mapHoldings.length);
  if (holdings.find((item) => item.symbol === 'SPCX').category !== 'AI基建') throw Error('SPCX category failed');
  if (holdings.find((item) => item.symbol === 'RKLB').category !== '太空主题') throw Error('RKLB category failed');
  if (holdings.find((item) => item.symbol === 'RKLX').category !== '杠杆战术') throw Error('RKLX category failed');
  if (categories.some((item) => item.name.includes('太空杠杆'))) throw Error('Legacy space leverage category remains');
  if (tacticalHoldings.some((item) => item.type !== '杠杆战术')) throw Error('Tactical categories were not merged');
  if (toCurrencyNumber(categories.find((item) => item.name === '现金').total) <= 0) throw Error('Cash category was reset');
  const visibleShare = categories.filter((item) => item.name !== '现金' && toCurrencyNumber(item.total) > 0)
    .reduce((sum, item) => sum + Number(item.share.replace('%', '')), 0);
  if (Math.abs(visibleShare - 100) > 0.001) throw Error('Visible sector shares do not total 100: ' + visibleShare);
  if (!detailRemoved) throw Error('Duplicate detail section was not removed');
  const staticStatus = { textContent: '' };
  if (!openLocalPortfolio(staticStatus)) throw Error('GitHub Pages guard failed');
  if (openedUrl !== 'invest-portfolio://sync') throw Error('Local sync launch protocol failed');
  if (!staticStatus.textContent.includes('GitHub Pages')) throw Error('Static sync guidance failed');
  const beforeClose = ${JSON.stringify(data)};
  const shortSymbols = beforeClose.positions.filter((item) => Number(item.quantity) < 0).map((item) => item.symbol);
  applyWebullPortfolio({ ...beforeClose, positions: beforeClose.positions.filter((item) => Number(item.quantity) >= 0) });
  if (shortSymbols.some((symbol) => holdings.find((item) => item.symbol === symbol).webull !== '0')) throw Error('Closed short position was not cleared');
  const stockShares = holdings.find((item) => item.symbol === 'RKLB').totalShares;
  const shortOption = { symbol: 'RKLB', instrument_type: 'OPTION', quantity: '-1', market_value: '-1143', cost_price: '13.10' };
  const longOption = { ...shortOption, quantity: '1', market_value: '200' };
  applyWebullPortfolio({ ...beforeClose, positions: [...beforeClose.positions, shortOption], futu_positions: [...beforeClose.futu_positions, longOption] });
  if (holdings.find((item) => item.symbol === 'RKLB').totalShares !== stockShares) throw Error('Options were added to RKLB stock shares');
  const expectedNet = holdings.reduce((sum, item) => sum + toCurrencyNumber(item.marketValue), 0) + Number(beforeClose.webull_cash_usd) + Number(beforeClose.futu_cash_usd) - 943;
  if (Math.abs(toCurrencyNumber(metricValues[0].textContent) - expectedNet) > .01) throw Error('Option liability was not deducted from account assets');
  if (positionQuantity(shortOption) !== '卖出 1 张') throw Error('Short option label lost its direction');
`;

const metricValues = [{ textContent: '' }, { textContent: '' }, { textContent: '' }];
vm.runInNewContext([
  grab('const categories =', 'const tacticalHoldings ='),
  grab('const tacticalHoldings =', 'const holdings ='),
  grab('const holdings =', 'const cashCards ='),
  mocks,
  grab('function toNumber(', 'function toPercentText('),
  fs.readFileSync('portfolio-sync.js', 'utf8'),
  checks
].join('\n'), {
  console,
  metricValues,
  document: {
    getElementById: () => null,
    querySelector: () => null,
    querySelectorAll: (selector) => selector === '.hero-stats .metric-value' ? metricValues : []
  },
  fetch: () => Promise.reject()
});

console.log('portfolio sync check passed');
