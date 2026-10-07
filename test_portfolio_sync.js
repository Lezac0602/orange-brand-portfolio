const fs = require('fs');
const vm = require('vm');

const html = fs.readFileSync('index_orange_brand.html', 'utf8');
const data = JSON.parse(fs.readFileSync('.webull-positions.json', 'utf8'));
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
  let openedUrl = '';
  const location = { hostname: 'lezac0602.github.io' };
  const window = { open: (url) => { openedUrl = url; } };
  function toNumber(value) { return Number(String(value).replace(/[^0-9.]/g, '')) || 0; }
  function toCurrencyNumber(value) { return Number(String(value).replace(/[$,~]/g, '').replace(/[^0-9.]/g, '')) || 0; }
  function toPercentText(value) { return value.toFixed(1) + '%'; }
  function renderStack() {}
  function renderSectorCards() {}
  function renderTacticalTable() {}
`;
const checks = `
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
  const staticStatus = { textContent: '' };
  if (!openLocalPortfolio(staticStatus)) throw Error('GitHub Pages guard failed');
  if (openedUrl !== 'http://127.0.0.1:8000/index.html?webull=1') throw Error('Local sync URL failed');
  if (!staticStatus.textContent.includes('GitHub Pages')) throw Error('Static sync guidance failed');
`;

vm.runInNewContext([
  grab('const categories =', 'const tacticalHoldings ='),
  grab('const tacticalHoldings =', 'const holdings ='),
  grab('const holdings =', 'const cashCards ='),
  mocks,
  fs.readFileSync('portfolio-sync.js', 'utf8'),
  checks
].join('\n'), {
  console,
  document: {
    getElementById: () => null,
    querySelector: () => null,
    querySelectorAll: () => []
  },
  fetch: () => Promise.reject()
});

console.log('portfolio sync check passed');
