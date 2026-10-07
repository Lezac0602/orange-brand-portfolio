const stockMetadata = {
  ASML: { name: 'ASML', category: 'AI基建', note: '半导体设备' },
  NVDA: { name: '英伟达', category: 'AI基建', note: 'AI算力核心' },
  LITE: { name: 'Lumentum', category: '光通讯', note: '光通讯组件' },
  UFO: { name: 'Procure Space ETF', category: '太空主题', note: 'Webull 自动新增' }
};

const categoryMetadata = {
  'AI基建': { icon: '⚙', color: 'linear-gradient(135deg, #7a73ff, #46c8ff)' },
  '光通讯': { icon: '◈', color: 'linear-gradient(135deg, #2dd4bf, #60a5fa)' }
};

let webullSyncPromise;
const isGitHubPages = location.hostname.endsWith('.github.io');
const localPortfolioUrl = 'http://127.0.0.1:8000/index.html?webull=1';

function openLocalPortfolio(status) {
  if (!isGitHubPages) return false;
  if (status) status.textContent = 'GitHub Pages 仅展示静态快照；请先运行 python server.py，再使用本地实时同步页。';
  window.open(localPortfolioUrl, '_blank', 'noopener');
  return true;
}

function brokerParts(text) {
  const [shares = '0', cost = '0'] = String(text || '0').split('/');
  return { shares: toNumber(shares), cost: toCurrencyNumber(cost) };
}

function shareText(value) {
  return Number(Number(value).toFixed(4)).toString();
}

function money(value, approximate = false) {
  return `${approximate ? '~' : ''}$${Number(value).toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2
  })}`;
}

function rebuildPortfolioIndexes() {
  for (const [name, metadata] of Object.entries(categoryMetadata)) {
    if (!categories.some((item) => item.name === name)) {
      categories.push({ name, ...metadata, share: '0.0%', total: '$0.00', holdings: [] });
      categoryColorMap.set(name, metadata.color);
      categoryFillMap.set(name, name === 'AI基建' ? '#659cff' : '#35c9c0');
    }
  }

  mapHoldings.splice(0, mapHoldings.length, ...holdings
    .filter((item) => item.category !== '现金' && toCurrencyNumber(item.marketValue) > 0)
    .map((item) => ({
      ...item,
      value: toCurrencyNumber(item.marketValue),
      color: categoryColorMap.get(item.category) || 'linear-gradient(135deg, rgba(255, 116, 216, 0.95), rgba(161, 123, 255, 0.95))',
      fill: categoryFillMap.get(item.category) || '#a17bff'
    }))
    .sort((left, right) => right.value - left.value));

  stockValueLookup.clear();
  holdings.forEach((item) => stockValueLookup.set(item.symbol, toCurrencyNumber(item.marketValue)));
  stockValueLookup.set('Webull', 1824.81);
  stockValueLookup.set('Futu', 501.42);

  const investedTotal = mapHoldings.reduce((sum, item) => sum + item.value, 0);
  categories.forEach((category) => {
    const items = holdings.filter((item) => item.category === category.name && toCurrencyNumber(item.marketValue) > 0);
    const total = items.reduce((sum, item) => sum + toCurrencyNumber(item.marketValue), 0);
    category.total = money(total);
    category.share = investedTotal ? toPercentText(total / investedTotal * 100) : '0.0%';
    category.holdings = items.map((item) => ({
      symbol: item.symbol,
      name: item.name,
      share: `${item.totalShares} 股`,
      cost: item.mergedCost
    }));
  });

  const activeCategories = categories.filter(
    (item) => item.name !== '现金' && toCurrencyNumber(item.total) > 0
  );
  if (activeCategories.length) {
    const displayedTotal = activeCategories.reduce((sum, item) => sum + parseFloat(item.share), 0);
    const largest = activeCategories.reduce((left, right) =>
      toCurrencyNumber(left.total) >= toCurrencyNumber(right.total) ? left : right
    );
    largest.share = toPercentText(parseFloat(largest.share) + 100 - displayedTotal);
  }
}

function updateAccountSummary(data) {
  const stockValue = mapHoldings.reduce((sum, item) => sum + item.value, 0);
  const webullCash = data.webull_cash_usd == null
    ? stockValueLookup.get('Webull') || 0
    : Number(data.webull_cash_usd) || 0;
  const futuCash = Number(data.futu_cash_usd) || 0;
  const cash = webullCash + futuCash;
  const total = stockValue + cash;

  stockValueLookup.set('Webull', webullCash);
  stockValueLookup.set('Futu', futuCash);

  const cashCategory = categories.find((item) => item.name === '现金');
  if (cashCategory) {
    cashCategory.total = money(cash);
    cashCategory.share = total ? toPercentText(cash / total * 100) : '0.0%';
    cashCategory.holdings = [
      { symbol: 'Webull', name: '现金', share: money(webullCash), cost: 'API 账户余额' },
      { symbol: 'Futu', name: '现金', share: money(futuCash, true), cost: '现有记录' }
    ];
  }

  const values = document.querySelectorAll('.hero-stats .metric-value');
  if (values.length >= 3) {
    values[0].textContent = money(total);
    values[1].textContent = money(stockValue);
    values[2].textContent = money(cash);
  }
  const cashHint = document.querySelectorAll('.hero-stats .metric-hint')[2];
  if (cashHint) cashHint.textContent = total ? `约占总资产 ${toPercentText(cash / total * 100)}` : '';

  const badge = [...document.querySelectorAll('.section-badge')]
    .find((item) => item.textContent.includes('总仓位'));
  if (badge) badge.textContent = '股票仓位 100%';

  document.querySelectorAll('.section-note').forEach((item) => {
    if (item.textContent.includes('占股票总仓位')) {
      item.textContent = '板块占股票 / ETF 总市值的比重，合计 100%。';
    }
  });

  const summary = document.querySelector('.asset-summary');
  if (summary) {
    summary.innerHTML = categories
      .filter((item) => item.name !== '现金' && toCurrencyNumber(item.total) > 0)
      .map((item) => `<span class="pill">${item.name} ${item.share}</span>`)
      .concat(`<span class="pill">现金 ${cashCategory?.share || '0.0%'}</span>`)
      .join('');
  }

  if (typeof cashCards !== 'undefined' && cashCards.length >= 3) {
    cashCards[0] = { label: '股票 / ETF 市值', value: money(stockValue), sub: 'Webull + Futu 合并持仓市值。' };
    cashCards[1] = { label: '现金', value: money(cash), sub: `Webull ${money(webullCash)} + Futu ${money(futuCash, true)}。` };
    cashCards[2] = { label: '账户总资产', value: money(total), sub: '股票 / ETF 市值与现金合计。' };
  }
}

function renderLiveDetailCards() {
  if (!detailCards) return;
  detailCards.innerHTML = '';
  categories
    .filter((group) => group.name !== '现金' && group.holdings.length)
    .forEach((group) => {
      const card = document.createElement('article');
      card.className = 'card';
      card.innerHTML = `
        <div class="card-head">
          <div class="card-title-wrap">
            <div class="card-icon">${group.icon}</div>
            <div>
              <h3 class="card-title">${group.name}</h3>
              <div class="card-subtitle">${group.total}</div>
            </div>
          </div>
          <div class="card-share">${group.share}</div>
        </div>
        <div class="holdings">
          ${group.holdings.map((item) => {
            const value = getHoldingValue(item.symbol);
            const total = toCurrencyNumber(group.total);
            const percent = total ? value / total * 100 : 0;
            return `
              <div class="holding holding-with-bar">
                <div class="holding-bar-track">
                  <div class="holding-bar-fill" style="width:${Math.max(8, percent)}%; background:${group.color};"></div>
                </div>
                <div class="holding-top">
                  <div class="holding-symbol">${item.symbol}</div>
                  <div class="table-pill">${toPercentText(percent)}</div>
                </div>
                <div class="holding-meta"><span>${item.name}</span><span>${item.cost}</span></div>
                <div class="holding-bar-meta"><span>${item.share}</span><span>${toPercentText(percent)} of ${group.name}</span></div>
              </div>`;
          }).join('')}
        </div>`;
      detailCards.appendChild(card);
    });
}

function applyWebullPortfolio(data) {
  const current = new Map(holdings.map((item) => [item.symbol, item]));
  const futuSymbols = new Set();
  for (const position of data.futu_positions || []) {
    const symbol = position.symbol;
    const metadata = stockMetadata[symbol] || {};
    const item = current.get(symbol) || {
      category: metadata.category || '未分类',
      name: metadata.name || symbol,
      symbol,
      webull: '0',
      note: metadata.note || 'Futu 自动新增'
    };
    if (!current.has(symbol)) {
      holdings.push(item);
      current.set(symbol, item);
    }
    if (metadata.category) item.category = metadata.category;
    if (metadata.name) item.name = metadata.name;
    if (metadata.note) item.note = metadata.note;
    futuSymbols.add(symbol);
    item.futu = `${shareText(position.quantity)} / ${money(position.cost_price, true)}`;
    item.futuLastPrice = Number(position.last_price) || 0;
  }
  holdings.forEach((item) => {
    if (!futuSymbols.has(item.symbol)) item.futu = '0';
  });

  const liveSymbols = new Set();

  for (const position of data.positions || []) {
    const symbol = position.symbol;
    if (!symbol) continue;
    liveSymbols.add(symbol);

    const metadata = stockMetadata[symbol] || {};
    const item = current.get(symbol) || {
      category: metadata.category || '未分类',
      name: metadata.name || symbol,
      symbol,
      futu: '0',
      note: metadata.note || 'Webull 自动新增'
    };
    if (!current.has(symbol)) {
      holdings.push(item);
      current.set(symbol, item);
    }
    if (metadata.category) item.category = metadata.category;
    if (metadata.name) item.name = metadata.name;
    if (metadata.note) item.note = metadata.note;

    const futu = brokerParts(item.futu);
    const webullShares = Number(position.quantity) || 0;
    const webullCost = Number(position.cost_price) || 0;
    const lastPrice = Number(position.last_price) || 0;
    const totalShares = webullShares + futu.shares;
    const mergedCost = totalShares
      ? (webullShares * webullCost + futu.shares * futu.cost) / totalShares
      : 0;

    item.totalShares = shareText(totalShares);
    item.webull = `${shareText(webullShares)} / ${money(webullCost, true)}`;
    item.mergedCost = money(mergedCost, true);
    item.marketValue = money(webullShares * lastPrice + futu.shares * (item.futuLastPrice || lastPrice));
    item.lastPrice = lastPrice;
    item.unrealizedProfitLoss = Number(position.unrealized_profit_loss) || 0;
  }

  holdings.forEach((item) => {
    if (liveSymbols.has(item.symbol)) return;
    const futu = brokerParts(item.futu);
    if (brokerParts(item.webull).shares <= 0) return;
    item.webull = '0';
    item.totalShares = shareText(futu.shares);
    item.mergedCost = futu.shares ? money(futu.cost, true) : '$0.00';
    item.marketValue = money(futu.shares * (item.futuLastPrice || 0));
  });

  holdings.forEach((item) => {
    if (liveSymbols.has(item.symbol) || brokerParts(item.webull).shares > 0) return;
    const futu = brokerParts(item.futu);
    item.totalShares = shareText(futu.shares);
    item.mergedCost = futu.shares ? money(futu.cost, true) : '$0.00';
    item.marketValue = money(futu.shares * (item.futuLastPrice || 0));
  });

  rebuildPortfolioIndexes();
  updateAccountSummary(data);
}

function refreshPortfolioViews() {
  renderStack();
  if (typeof renderSectorCards === 'function' && sectorCards) {
    sectorCards.innerHTML = '';
    renderSectorCards();
  }
  if (typeof renderTacticalTable === 'function' && tacticalTable) {
    tacticalTable.innerHTML = '';
    tacticalHoldings.forEach((item) => {
      const holding = holdings.find((candidate) => candidate.symbol === item.symbol);
      if (!holding) return;
      item.totalShares = holding.totalShares;
      item.broker = `Webull ${brokerParts(holding.webull).shares} / Futu ${brokerParts(holding.futu).shares}`;
      item.cost = holding.mergedCost;
      item.value = holding.marketValue;
    });
    renderTacticalTable();
  }
  if (typeof renderHoldingsTable === 'function' && holdingsTable) {
    holdingsTable.innerHTML = '';
    renderHoldingsTable();
  }
  renderLiveDetailCards();
  if (typeof renderCashGrid === 'function' && cashGrid) {
    cashGrid.innerHTML = '';
    renderCashGrid();
  }
}

function syncWebullPortfolio() {
  webullSyncPromise ||= fetch('/api/portfolio/positions', { cache: 'no-store' })
    .then(async (response) => {
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
      applyWebullPortfolio(data);
      refreshPortfolioViews();
      return data;
    })
    .finally(() => { webullSyncPromise = null; });
  return webullSyncPromise;
}

function ensurePortfolioAnalyticsSection() {
  const main = document.querySelector('main');
  if (!main) return null;
  const existing = document.getElementById('portfolioAnalyticsSection');
  if (existing) return existing;

  const style = document.createElement('style');
  style.textContent = `
    .analytics-actions { display:flex; flex-wrap:wrap; gap:12px; align-items:center; margin:18px 0; }
    .analytics-status { color:var(--muted); min-height:1.5em; }
    .analytics-positive { color:#63e6a5; }
    .analytics-negative { color:#ff7b8b; }
    .analytics-warning { color:#ffd166; }
    .analytics-table tfoot { font-weight:700; }
    .analytics-table small { display:block; color:var(--muted); margin-top:3px; }
  `;
  document.head.appendChild(style);

  const section = document.createElement('section');
  section.className = 'section';
  section.id = 'portfolioAnalyticsSection';
  section.innerHTML = `
    <div class="section-head">
      <div>
        <h2 class="section-title">Webull 盈亏统计</h2>
        <p class="section-note">持仓成本为当前每股均价，历史成本为期初仓位加后续买入的加权均价；手续费暂未计入。</p>
      </div>
      <div class="section-badge">实时 API</div>
    </div>
    <div class="analytics-actions">
      <button class="btn" type="button" id="refreshPortfolioButton">实时更新持仓地图</button>
      <button class="btn btn-primary" type="button" id="calculatePortfolioButton">计算盈亏统计</button>
      <span class="analytics-status" id="portfolioAnalyticsStatus" role="status"></span>
    </div>
    <div class="table-wrap" id="portfolioAnalyticsTable" hidden>
      <table class="analytics-table">
        <thead><tr>
          <th>股票</th><th>仓位</th><th>股数</th><th>持仓成本</th><th>历史成本</th>
          <th>最新股价</th><th>持仓盈亏</th><th>已实现盈亏</th><th>总盈亏</th>
        </tr></thead>
        <tbody></tbody><tfoot></tfoot>
      </table>
    </div>`;
  main.appendChild(section);
  return section;
}

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (character) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  })[character]);
}

function pnlText(value) {
  const amount = Number(value) || 0;
  const className = amount > 0 ? 'analytics-positive' : amount < 0 ? 'analytics-negative' : '';
  return `<span class="${className}">${amount > 0 ? '+' : ''}${money(amount)}</span>`;
}

function renderPortfolioAnalytics(data) {
  const wrapper = document.getElementById('portfolioAnalyticsTable');
  if (!wrapper) return;
  const body = wrapper.querySelector('tbody');
  const foot = wrapper.querySelector('tfoot');
  body.innerHTML = data.rows.map((row) => `
    <tr>
      <td>${escapeHtml(row.symbol)}${row.reconciled ? '' : ' <span class="analytics-warning" title="股数或成本未完全对账">*</span>'}</td>
      <td>${Number(row.weight_pct).toFixed(2)}%<small>${money(row.market_value)}</small></td>
      <td>${shareText(row.quantity)}</td>
      <td>${row.position_cost == null ? '—' : money(row.position_cost)}</td>
      <td>${row.historical_cost == null ? '—' : money(row.historical_cost)}</td>
      <td>${row.last_price == null ? '—' : money(row.last_price)}</td>
      <td>${pnlText(row.unrealized_pnl)}</td>
      <td>${pnlText(row.realized_pnl)}</td>
      <td>${pnlText(row.total_pnl)}</td>
    </tr>`).join('');
  foot.innerHTML = `<tr>
    <td>合计</td><td>100.00%<small>${money(data.total_market_value)}</small></td><td colspan="4">—</td>
    <td>${pnlText(data.total_unrealized_pnl)}</td>
    <td>${pnlText(data.total_realized_pnl)}</td>
    <td>${pnlText(data.total_pnl)}</td>
  </tr>`;
  wrapper.hidden = false;
}

async function runPortfolioSync(button, status) {
  button.disabled = true;
  if (status) status.textContent = '同步中…';
  try {
    const data = await syncWebullPortfolio();
    if (status) status.textContent = data.warning ? '已使用上次成功数据' : '持仓地图已实时更新';
    if (status && !data.warning) {
      status.textContent = data.futu_source === 'live'
        ? 'Webull + Futu 持仓已实时更新'
        : `Webull 已实时更新；Futu 使用缓存：${data.futu_warning || 'FutuOpenD 未连接'}`;
    }
  } catch (error) {
    if (status) status.textContent = `同步失败：${error.message}`;
  } finally {
    button.disabled = false;
  }
}

ensurePortfolioAnalyticsSection();

const syncButton = document.getElementById('syncWebullButton');
if (syncButton) {
  if (isGitHubPages) syncButton.textContent = '打开本地实时同步';
  syncButton.addEventListener('click', () => {
    const status = document.getElementById('webullStatus');
    if (!openLocalPortfolio(status)) runPortfolioSync(syncButton, status);
  });
}

const refreshButton = document.getElementById('refreshPortfolioButton');
if (refreshButton) {
  if (isGitHubPages) refreshButton.textContent = '打开本地实时同步';
  refreshButton.addEventListener('click', () => {
    const status = document.getElementById('portfolioAnalyticsStatus');
    if (!openLocalPortfolio(status)) runPortfolioSync(refreshButton, status);
  });
}

const calculateButton = document.getElementById('calculatePortfolioButton');
if (calculateButton) {
  calculateButton.addEventListener('click', async () => {
    const status = document.getElementById('portfolioAnalyticsStatus');
    if (openLocalPortfolio(status)) return;
    calculateButton.disabled = true;
    if (status) status.textContent = '读取实时持仓和历史成交中…';
    try {
      const response = await fetch('/api/webull/analytics', { cache: 'no-store' });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
      renderPortfolioAnalytics(data);
      const start = new Date(data.period_start).toLocaleString('zh-CN');
      const warnings = data.rows.filter((row) => !row.reconciled).map((row) => row.symbol);
      if (status) status.textContent = `统计区间：${start} 至今，共 ${data.filled_orders} 笔成交${warnings.length ? `；${warnings.join('、')} 未完全对账` : ''}。`;
    } catch (error) {
      if (status) status.textContent = `计算失败：${error.message}`;
    } finally {
      calculateButton.disabled = false;
    }
  });
}

if (location.hostname === '127.0.0.1' || location.hostname === 'localhost') {
  syncWebullPortfolio().catch((error) => console.error('Portfolio sync failed:', error));
}
