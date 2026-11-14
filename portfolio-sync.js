const stockMetadata = {
  ASML: { name: 'ASML', category: 'AI基建', note: '半导体设备' },
  NVDA: { name: '英伟达', category: 'AI基建', note: 'AI算力核心' },
  LITE: { name: 'Lumentum', category: '光通讯', note: '光通讯组件' },
  UFO: { name: 'Procure Space ETF', category: '太空主题', note: 'Webull 自动新增' },
  SPCX: { name: 'Space ETF', category: 'AI基建', note: 'AI基建主题 ETF' },
  RKLB: { name: 'Rocket Lab', category: '太空主题', note: '太空个股主仓' },
  RKLX: { name: '2倍做多RKLB', category: '杠杆战术', note: 'RKLB 杠杆仓' },
  TQQQ: { name: '3倍做多纳指100', category: '杠杆战术', note: '纳指杠杆仓' },
  NVDX: { name: '2倍做多NVDA', category: '杠杆战术', note: 'NVDA 杠杆仓' },
  LITX: { name: '2倍做多光通讯相关', category: '杠杆战术', note: '光通讯杠杆仓' }
};

const categoryMetadata = {
  'AI基建': { icon: '⚙', color: 'linear-gradient(135deg, #7a73ff, #46c8ff)' },
  '光通讯': { icon: '◈', color: 'linear-gradient(135deg, #2dd4bf, #60a5fa)' },
  '太空主题': { icon: '🛰', color: 'linear-gradient(135deg, #4bd4ff, #38e4ff)' },
  '杠杆战术': { icon: '📈', color: 'linear-gradient(135deg, #ff8d6c, #ffcd66)' }
};

const legacyCategories = new Set([
  '太空主题正股/ETF', '太空杠杆战术', '其他杠杆/短线战术', '杠杆/短线战术'
]);

let webullSyncPromise;
const isGitHubPages = location.hostname.endsWith('.github.io');
const localPortfolioProtocol = 'invest-portfolio://sync';

function openLocalPortfolio(status, period) {
  if (!isGitHubPages) return false;
  if (status) status.textContent = '正在从 GitHub Pages 启动本机同步；浏览器若询问是否打开外部程序，请选择允许。首次使用请在 Invest 文件夹双击“设置一键同步.cmd”。';
  const suffix = ['3m', '6m', '1y', 'all'].includes(period) ? `?period=${period}` : '';
  window.open(localPortfolioProtocol + suffix, '_self');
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

function normalizePortfolioClassification() {
  holdings.forEach((item) => {
    const metadata = stockMetadata[item.symbol];
    if (metadata?.category) item.category = metadata.category;
    if (metadata?.name) item.name = metadata.name;
    if (metadata?.note) item.note = metadata.note;
  });
  tacticalHoldings.forEach((item) => { item.type = '杠杆战术'; });
  for (let index = categories.length - 1; index >= 0; index -= 1) {
    if (legacyCategories.has(categories[index].name)) categories.splice(index, 1);
  }
}

function rebuildPortfolioIndexes() {
  normalizePortfolioClassification();
  for (const [name, metadata] of Object.entries(categoryMetadata)) {
    if (holdings.some((item) => item.category === name) && !categories.some((item) => item.name === name)) {
      categories.push({ name, ...metadata, share: '0.0%', total: '$0.00', holdings: [] });
      categoryColorMap.set(name, metadata.color);
      categoryFillMap.set(name, name === '杠杆战术' ? '#ff9f5a' : name === '太空主题' ? '#58d9ff' : '#659cff');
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
    if (category.name === '现金') return;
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
  const stockValue = holdings.reduce((sum, item) => sum + toCurrencyNumber(item.marketValue), 0);
  const webullCash = data.webull_cash_usd == null
    ? stockValueLookup.get('Webull') || 0
    : Number(data.webull_cash_usd) || 0;
  const futuCash = Number(data.futu_cash_usd) || 0;
  const cash = webullCash + futuCash;
  const optionValue = [...(data.positions || []), ...(data.futu_positions || [])]
    .filter((item) => item.instrument_type === 'OPTION')
    .reduce((sum, item) => sum + Number(item.market_value || 0), 0);
  const total = stockValue + cash + optionValue;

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
    cashCards[2] = { label: '账户总资产', value: money(total), sub: `股票 / ETF、现金及期权净市值 ${money(optionValue)} 合计；卖出期权按负债计入。` };
  }
}

function renderLiveDetailCards() {
  if (!detailCards?.isConnected) return;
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
    if (position.instrument_type && position.instrument_type !== 'EQUITY') continue;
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
    if (position.instrument_type && position.instrument_type !== 'EQUITY') continue;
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
    item.webull = '0';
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

async function fetchPortfolioJson(path, timeoutMs = 60000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(path, { cache: 'no-store', signal: controller.signal });
    if (response.status === 401) {
      window.location.assign('/login');
      throw new Error('网页登录已失效，正在打开登录页；登录后会自动继续同步。');
    }
    if (!response.headers.get('content-type')?.includes('application/json')) {
      throw new Error('服务未返回同步数据，请刷新并确认已登录；如使用云端页面，请先启动 Codespaces。');
    }
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    return data;
  } catch (error) {
    if (controller.signal.aborted) throw new Error('请求超时，请检查连接后重新同步；如 Webull 要求验证，请先在 App 完成。');
    if (error.name === 'TypeError') throw new Error('无法连接同步服务，请启动“启动持仓地图.cmd”后重试。');
    throw error;
  } finally {
    clearTimeout(timer);
  }
}

function portfolioSyncStatus(data) {
  const webull = data.sync_state === 'awaiting_webull'
    ? `Webull：${data.message || '请在手机 App 完成验证，验证后自动继续同步。'}`
    : data.warning || 'Webull 持仓已实时更新';
  const futu = !data.futu_source ? '' : data.futu_sync_state === 'awaiting_futu'
    ? `Futu：${data.futu_warning || '请在 FutuOpenD 完成登录验证，登录后自动继续同步。'}`
    : data.futu_source === 'live' ? (Array.isArray(data.positions) ? 'Futu 持仓已实时更新' : 'Futu 实时数据已获取，Webull 数据就绪后更新合并地图')
    : `Futu 使用缓存：${data.futu_warning || 'FutuOpenD 未连接'}`;
  return [webull, futu].filter(Boolean).join('；');
}

async function fetchSynchronizedPortfolio(path, onProgress, timeoutMs = 60000) {
  const deadline = Date.now() + Math.max(300000, timeoutMs);
  let data = await fetchPortfolioJson(path, timeoutMs);
  while (data.sync_state === 'awaiting_webull' || data.futu_sync_state === 'awaiting_futu') {
    if (onProgress) onProgress(portfolioSyncStatus(data), data);
    if (Date.now() >= deadline) throw new Error(`${portfolioSyncStatus(data)}；等待验证已超时，请完成验证后重新同步。`);
    await new Promise((resolve) => setTimeout(resolve, 5000));
    if (path.split('?')[0].endsWith('/analytics')) {
      data = await fetchPortfolioJson(path, timeoutMs);
      continue;
    }
    const requests = [];
    if (data.sync_state === 'awaiting_webull') {
      const webullPath = path === '/api/portfolio/positions' ? '/api/webull/positions' : path;
      requests.push(fetchPortfolioJson(webullPath, timeoutMs).then(
        (result) => { data = { ...data, sync_state: 'ready', message: '', warning: '', ...result }; },
        (error) => { data = { ...data, sync_state: 'failed', warning: `Webull 同步失败：${error.message}` }; }
      ));
    }
    if (data.futu_sync_state === 'awaiting_futu') {
      requests.push(fetchPortfolioJson('/api/futu/positions', timeoutMs).then(
        (result) => { data = { ...data, futu_sync_state: 'ready', futu_warning: '', ...result }; },
        (error) => { data = { ...data, futu_sync_state: 'failed', futu_warning: `Futu 同步失败：${error.message}` }; }
      ));
    }
    await Promise.all(requests);
  }
  return data;
}

function syncWebullPortfolio(onProgress) {
  webullSyncPromise ||= fetchSynchronizedPortfolio('/api/portfolio/positions', onProgress)
    .then((data) => {
      if (Array.isArray(data.positions)) {
        applyWebullPortfolio(data);
        refreshPortfolioViews();
      }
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
    .analytics-return-summary { display:grid; grid-template-columns:repeat(auto-fit,minmax(190px,1fr)); gap:12px; margin:14px 0; }
    .analytics-return-card { padding:14px; border:1px solid var(--line); border-radius:12px; background:rgba(255,255,255,.03); }
    .analytics-return-card strong { display:block; font-size:1.2rem; margin-top:5px; }
    .analytics-return-card small { color:var(--muted); }
    .analytics-table tfoot { font-weight:700; }
    .analytics-table small { display:block; color:var(--muted); margin-top:3px; }
    .analytics-table { min-width:1250px; }
    .analytics-table details { font-size:.8rem; min-width:150px; }
    .analytics-import { margin:12px 0; color:var(--muted); }
    .analytics-import label { display:inline-block; margin:8px 12px 8px 0; }
    .analytics-import input { max-width:100%; }
    .analytics-actions select { margin-left:8px; padding:10px 14px; border:1px solid var(--line); border-radius:10px; background:#171b2b; color:inherit; font:inherit; }
    .analytics-options-table { min-width:850px; margin-bottom:24px; }
  `;
  document.head.appendChild(style);

  const section = document.createElement('section');
  section.className = 'section';
  section.id = 'portfolioAnalyticsSection';
  section.innerHTML = `
    <div class="section-head">
      <div>
        <h2 class="section-title">Webull + 富途 合并盈亏统计</h2>
        <p class="section-note">通过 API 合并统计 Webull 与富途的美股、ETF 及期权。同一股票、同一期权合约分别合并，历史平仓获利与当前浮盈亏均计入。分红目前仅统计富途实际到账的税后金额，暂不计入 Webull 分红。</p>
      </div>
      <div class="section-badge">实时 API</div>
    </div>
    <p class="section-note" id="portfolioAnalyticsScope" hidden></p>
    <details class="analytics-import">
      <summary>查看计算口径</summary>
      <p>区间总盈亏 = 当前持仓盈亏 + 区间已实现交易盈亏 + 区间净分红 − 期初持仓浮盈亏。期初价格取开始日前最近交易日收盘价；当前持仓盈亏仍按持仓成本显示。简单收益率以区间总盈亏除以期初成本加区间新开仓金额；做空按开仓金额绝对值计算，期权按合约乘数计算，不代表保证金收益率。拆股只调整股数与每股成本；已核实的零成本赠股增加股数，不增加买入资金，收益计入对应股票。总资金占比含实际美元现金及期权净市值，卖出期权记为负债。交易盈亏暂未计手续费，港股不在本次范围内。</p>
      <p>总盈亏与简单收益率暂不含 Webull 分红。加权收益按实际账户净资产计算，现金包含已到账收入，含账户费用，均未年化。资金加权按两家合并后的期初、期末美元净资产及每笔资金进出时间重新求解区间 IRR。排除某只股票时，其买卖本金和净分红按统计范围的资金进出处理，现金仍计入；资金占比分母继续使用完整账户净资产。Webull 期初现金取已对账记录；如所选区间更早，收益卡片会标明实际可计算的开始日期。精确时间加权需要每次资金进出时的账户净值；标为“估算”的数值使用 Modified Dietz 按资金占用时间近似计算，波动大或资金进出较多时可能偏离精确值。</p>
    </details>
    <details class="analytics-import" hidden>
      <summary>导入 Webull 分红账单</summary>
      <p>在 Webull「历史记录 → 资金流水」筛选「分红」，核对所选日期内的美元到账记录和相关预扣税，再整理为净分红 CSV。表头为 date,symbol,amount,currency，例如 2026-10-30,SPY,0.36,USD。税前分红和预扣税可分别列为正数和负数，已是税后金额的记录请勿重复扣税。请包含覆盖期间内的全部美股分红；每次导入将替换此前的导入记录。空记录模板可用于确认该期间没有分红。</p>
      <a href="data:text/csv;charset=utf-8,date%2Csymbol%2Camount%2Ccurrency%0A" download="webull-dividends.csv">下载 CSV 模板</a><br>
      <label>覆盖起始 <input id="dividendPeriodStart" type="date" required></label>
      <label>覆盖截至 <input id="dividendPeriodEnd" type="date" required></label>
      <label>CSV 文件 <input id="dividendCsvFile" type="file" accept=".csv,text/csv"></label>
      <button class="btn" type="button" id="importDividendsButton">导入并重新计算</button>
    </details>
    <div class="analytics-actions">
      <div><label for="portfolioAnalyticsPeriod">统计区间</label><select id="portfolioAnalyticsPeriod">
        <option value="3m">3个月</option><option value="6m">6个月</option><option value="1y">一年</option><option value="all" selected>全部（2025年10月起）</option>
      </select></div>
      <button class="btn" type="button" id="refreshPortfolioButton">实时更新持仓地图</button>
      <button class="btn btn-primary" type="button" id="calculatePortfolioButton">计算盈亏统计</button>
      <span class="analytics-status" id="portfolioAnalyticsStatus" role="status"></span>
    </div>
    <div class="analytics-return-summary" id="portfolioReturnSummary" hidden></div>
    <div id="portfolioOptionsTable" hidden>
      <h3>期权历史交易及持仓盈亏</h3>
      <p class="section-note">所选区间内的已实现盈亏与当前浮盈亏均已计入下方总表。区间总盈亏另扣除期初浮盈亏；交易手续费暂未计入。</p>
      <div class="table-wrap"><table class="analytics-table analytics-options-table">
        <thead><tr><th>券商</th><th>期权合约</th><th>当前持仓</th><th>区间已实现盈亏</th><th>当前浮盈亏</th><th>区间总盈亏</th></tr></thead>
        <tbody></tbody><tfoot></tfoot>
      </table></div>
    </div>
    <div class="table-wrap" id="portfolioAnalyticsTable" hidden>
      <table class="analytics-table">
        <thead><tr>
          <th>股票 / 期权合约</th><th>总资金占比</th><th>股数 / 张数</th><th>持仓成本 / 权利金</th><th>历史成本 / 权利金</th>
          <th>最新价格</th><th>当前持仓盈亏</th><th>区间已实现交易盈亏</th><th>富途净分红 / 比例</th><th>区间总盈亏（含富途分红）</th>
        </tr></thead>
        <tbody></tbody><tfoot></tfoot>
      </table>
    </div>`;
  main.appendChild(section);
  const requestedPeriod = new URLSearchParams(location.search).get('period');
  if (['3m', '6m', '1y', 'all'].includes(requestedPeriod)) document.getElementById('portfolioAnalyticsPeriod').value = requestedPeriod;
  return section;
}

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (character) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  })[character]);
}

function pnlText(value) {
  if (value == null) return '<span class="analytics-warning">待补齐</span>';
  const amount = Number(value) || 0;
  const className = amount > 0 ? 'analytics-positive' : amount < 0 ? 'analytics-negative' : '';
  return `<span class="${className}">${amount > 0 ? '+' : ''}${money(amount)}</span>`;
}

function pnlWithPercent(value, percent) {
  return `${pnlText(value)}<small>${percent == null ? '—' : `${Number(percent).toFixed(2)}%`}</small>`;
}

function positionQuantity(row) {
  if (row.instrument_type !== 'OPTION') return `${shareText(row.quantity)} 股`;
  const qty = Number(row.quantity);
  return qty ? `${qty < 0 ? '卖出' : '买入'} ${shareText(Math.abs(qty))} 张` : '已平仓';
}

function renderPortfolioAnalytics(data) {
  const wrapper = document.getElementById('portfolioAnalyticsTable');
  if (!wrapper) return;
  const body = wrapper.querySelector('tbody');
  const foot = wrapper.querySelector('tfoot');
  const summary = document.getElementById('portfolioReturnSummary');
  const excluded = data.excluded_symbols || [];
  const excludedDividends = data.dividends_excluded_brokers || [];
  const scope = document.getElementById('portfolioAnalyticsScope');
  if (scope) {
    scope.textContent = (excluded.length ? `本次盈亏、成本、分红及简单收益率均不含 ${excluded.join('、')}；加权收益也排除该股票的资产与收益。资金占比仍以完整账户美元净资产为分母。` : '')
      + (excludedDividends.length ? `总盈亏和简单收益率暂不含 ${excludedDividends.join('、')} 分红；分红栏仅显示纳入统计的金额。` : '');
    scope.hidden = !scope.textContent;
  }
  const methods = data.return_methods || {};
  const options = data.option_summary || {};
  const optionBrokerText = Object.entries(options.by_broker || {}).map(([broker, item]) => `${broker === 'Futu' ? '富途' : broker} ${item.realized_pnl == null ? '待核对' : money(item.realized_pnl)}`).join('；');
  const dividendSources = Object.entries(data.broker_dividends || {}).map(([broker, amount]) => `${broker === 'Futu' ? '富途' : broker} ${excludedDividends.includes(broker) ? '暂不统计' : amount == null ? '待补齐' : `${money(amount)}（税后）`}`).join('；');
  const simple = methods.simple || {};
  const partialSimple = simple.rate_pct == null && simple.verified_rate_pct != null && simple.excluded_symbols?.length;
  const simpleRate = partialSimple ? simple.verified_rate_pct : simple.rate_pct;
  const returnText = (rate) => `${Number(rate) > 0 ? '+' : ''}${Number(rate).toFixed(2)}%`;
  const weightedCard = (label, key) => {
    const combined = methods[key] || {};
    const suffix = combined.estimated ? ' · 估算' : '';
    if (combined.rate_pct != null) return [label + suffix, returnText(combined.rate_pct), combined.reason || 'Webull + 富途合并；区间收益未年化'];
    const futu = data.broker_return_methods?.Futu?.[key];
    if (futu?.rate_pct != null) return [`${label} · 富途`, returnText(futu.rate_pct), `仅富途美股及美元现金。${futu.reason}。${combined.reason || ''}`];
    return [label, '待补齐', [combined.reason, futu?.reason].filter(Boolean).join('；') || '缺少完整现金流或历史净值'];
  };
  if (summary) {
    summary.innerHTML = [
      [partialSimple ? '简单收益率 · 已核对部分' : `简单收益率${excluded.length ? ` · 不含 ${excluded.join('、')}` : ''}`, simpleRate == null ? '待核对' : returnText(simpleRate), partialSimple ? `已核对盈亏 ${money(simple.verified_pnl)} ÷ 对应投入 ${money(simple.verified_cost)}；暂不含 ${(simple.excluded_symbols || []).join('、')}，非完整账户收益率` : (simple.reason || '区间总盈亏 ÷ 累计投入成本；未年化')],
      ['期权已实现盈亏', options.realized_pnl == null ? '待核对' : money(options.realized_pnl), `所选区间平仓盈亏，已计入总表${optionBrokerText ? `；${optionBrokerText}` : ''}`],
      [excludedDividends.includes('Webull') ? '已到账净分红 · 富途' : '已到账净分红', data.total_dividends == null ? (Number(data.known_dividends) ? `已核实 ${money(data.known_dividends)}` : '待补齐') : money(data.total_dividends), dividendSources || (data.total_dividends == null ? '分红尚未补齐，含分红总盈亏暂不完整' : `占统计成本 ${data.total_dividend_pct == null ? '—' : `${Number(data.total_dividend_pct).toFixed(2)}%`}`)],
      weightedCard('资金加权收益率', 'money_weighted'),
      weightedCard('时间加权收益率', 'time_weighted')
    ].map(([label, value, note]) => `<div class="analytics-return-card"><small>${escapeHtml(label)}</small><strong>${escapeHtml(value)}</strong><small>${escapeHtml(note)}</small></div>`).join('');
    summary.hidden = false;
  }
  const optionWrapper = document.getElementById('portfolioOptionsTable');
  if (optionWrapper) {
    const contracts = data.rows.filter((row) => row.instrument_type === 'OPTION');
    optionWrapper.querySelector('tbody').innerHTML = contracts.flatMap((row) => (row.brokers || []).map((item) => `
      <tr><td>${escapeHtml(item.broker === 'Futu' ? '富途' : item.broker)}</td>
        <td>${escapeHtml(row.display_name || row.symbol)}</td><td>${positionQuantity(item)}</td>
        <td>${pnlText(item.realized_pnl)}</td><td>${pnlText(item.unrealized_pnl)}<small>期初 ${pnlText(item.opening_unrealized_pnl)}</small></td>
        <td>${pnlText(item.total_pnl)}</td></tr>`)).join('');
    optionWrapper.querySelector('tfoot').innerHTML = `<tr><td colspan="3">期权合计（已计入总表）</td>
      <td>${pnlText(options.realized_pnl)}</td><td>${pnlText(options.unrealized_pnl)}</td><td>${pnlText(options.total_pnl)}</td></tr>`;
    optionWrapper.hidden = contracts.length === 0;
  }
  body.innerHTML = data.rows.map((row) => `
    <tr>
      <td>${escapeHtml(row.display_name || row.symbol)}${row.reconciled ? '' : ' <span class="analytics-warning" title="数量或成本未完全对账，交易盈亏待核对">*</span>'}
        ${row.instrument_type === 'OPTION' ? `<small>合约乘数 ×${escapeHtml(row.multiplier)}；价格为每单位权利金</small>` : ''}
        <details><summary>${escapeHtml([...new Set((row.brokers || []).map((item) => item.broker))].join(' · '))}</summary>${(row.brokers || []).map((item) => `<p>${escapeHtml(item.broker)} · ${positionQuantity(item)}<br>持仓盈亏 ${pnlText(item.unrealized_pnl)}<br>期初浮盈亏 ${pnlText(item.opening_unrealized_pnl)}<br>区间已实现交易盈亏 ${pnlText(item.realized_pnl)}<br>净分红 ${item.dividends_included === false ? '暂不统计' : pnlWithPercent(item.dividends, item.dividend_pct)}</p>`).join('')}</details></td>
      <td>${Number(row.fund_weight_pct).toFixed(2)}%<small>${money(row.market_value)}</small></td>
      <td>${positionQuantity(row)}</td>
      <td>${row.position_cost == null ? '—' : money(row.position_cost)}</td>
      <td>${row.historical_cost == null ? '—' : money(row.historical_cost)}</td>
      <td>${row.last_price == null ? '—' : money(row.last_price)}</td>
      <td>${pnlWithPercent(row.unrealized_pnl, row.unrealized_pnl_pct)}</td>
      <td>${pnlText(row.realized_pnl)}</td>
      <td>${pnlWithPercent(row.dividends, row.dividend_pct)}${row.dividends == null ? (row.brokers || []).filter((item) => item.dividends != null).map((item) => `<small>${escapeHtml(item.broker)} 已核实 ${money(item.dividends)}</small>`).join('') : ''}</td>
      <td>${pnlWithPercent(row.total_pnl, row.total_pnl_pct)}</td>
    </tr>`).join('');
  foot.innerHTML = `<tr>
    <td>合计</td><td>${Number(data.invested_fund_weight_pct).toFixed(2)}%<small>${money(data.total_market_value)}</small></td><td colspan="4">—</td>
    <td>${pnlText(data.total_unrealized_pnl)}</td>
    <td>${pnlText(data.total_realized_pnl)}</td>
    <td>${pnlWithPercent(data.total_dividends, data.total_dividend_pct)}</td>
    <td>${pnlText(data.total_pnl)}</td>
  </tr>`;
  wrapper.hidden = false;
  const startInput = document.getElementById('dividendPeriodStart');
  const endInput = document.getElementById('dividendPeriodEnd');
  if (startInput && !startInput.value) startInput.value = (data.history_start || data.period_start).slice(0, 10);
  if (endInput && !endInput.value) endInput.value = data.as_of.slice(0, 10);
}

async function runPortfolioSync(button, status) {
  button.disabled = true;
  if (status) status.textContent = '正在同时同步 Webull 和 Futu，检查授权与连接…';
  try {
    const data = await syncWebullPortfolio((message, partial) => {
      if (status) status.textContent = message;
      if (partial?.futu_source && Array.isArray(partial.positions)) {
        applyWebullPortfolio(partial);
        refreshPortfolioViews();
      }
    });
    if (status) status.textContent = portfolioSyncStatus(data);
  } catch (error) {
    if (status) status.textContent = `同步失败：${error.message}`;
  } finally {
    button.disabled = false;
  }
}

ensurePortfolioAnalyticsSection();

const syncButton = document.getElementById('syncWebullButton');
if (syncButton) {
  syncButton.addEventListener('click', () => {
    const status = document.getElementById('webullStatus');
    if (!openLocalPortfolio(status)) runPortfolioSync(syncButton, status);
  });
}

const refreshButton = document.getElementById('refreshPortfolioButton');
if (refreshButton) {
  refreshButton.addEventListener('click', () => {
    const status = document.getElementById('portfolioAnalyticsStatus');
    if (!openLocalPortfolio(status)) runPortfolioSync(refreshButton, status);
  });
}

const calculateButton = document.getElementById('calculatePortfolioButton');
if (calculateButton) {
  calculateButton.addEventListener('click', async () => {
    const status = document.getElementById('portfolioAnalyticsStatus');
    const periodControl = document.getElementById('portfolioAnalyticsPeriod');
    const period = periodControl?.value || 'all';
    if (openLocalPortfolio(status, period)) return;
    calculateButton.disabled = true;
    if (periodControl) periodControl.disabled = true;
    if (status) status.textContent = '正在通过 API 读取两家持仓和成交、富途分红；首次补读较早历史可能需要十多分钟，之后使用历史缓存。Webull 分红暂不统计…';
    try {
      const data = await fetchSynchronizedPortfolio(`/api/portfolio/analytics?period=${encodeURIComponent(period)}`, (message) => {
        if (status) status.textContent = message;
      }, 900000);
      renderPortfolioAnalytics(data);
      const start = new Date(data.period_start).toLocaleDateString('zh-CN', { timeZone: 'America/New_York' });
      const warnings = data.rows.filter((row) => !row.reconciled).map((row) => row.display_name || row.symbol);
      const coverage = data.coverage_limited ? '所选区间早于可用历史，以下仅统计实际覆盖部分。' : '';
      if (status) status.textContent = `统计区间：${data.period_label || '全部'}；${coverage}实际自 ${start}（美东时间）起，截至 ${new Date(data.as_of).toLocaleString('zh-CN')}，共 ${data.filled_orders} 笔成交${warnings.length ? `；${warnings.join('、')} 未完全对账` : ''}。${(data.warnings || []).join('；')}`;
    } catch (error) {
      if (status) status.textContent = `计算失败：${error.message}`;
    } finally {
      calculateButton.disabled = false;
      if (periodControl) periodControl.disabled = false;
    }
  });
}

document.getElementById('portfolioAnalyticsPeriod')?.addEventListener('change', () => {
  const table = document.getElementById('portfolioAnalyticsTable');
  const summary = document.getElementById('portfolioReturnSummary');
  const options = document.getElementById('portfolioOptionsTable');
  if (table) table.hidden = true;
  if (summary) summary.hidden = true;
  if (options) options.hidden = true;
  calculateButton?.click();
});

document.getElementById('importDividendsButton')?.addEventListener('click', async () => {
  const status = document.getElementById('portfolioAnalyticsStatus');
  if (openLocalPortfolio(status)) return;
  const button = document.getElementById('importDividendsButton');
  button.disabled = true;
  try {
    if (calculateButton?.disabled) throw new Error('正在计算盈亏，请完成后再导入账单。');
    const file = document.getElementById('dividendCsvFile').files[0];
    if (!file) throw new Error('请先选择净分红 CSV 文件并填写账单覆盖日期。');
    if (file.size > 800000) throw new Error('CSV 文件请控制在 800 KB 以内。');
    const response = await fetch('/api/portfolio/dividends', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ csv: await file.text(), period_start: document.getElementById('dividendPeriodStart').value,
        as_of: document.getElementById('dividendPeriodEnd').value }) });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || '导入失败');
    if (status) status.textContent = `已导入 ${result.imported} 条 Webull 分红记录，正在重新计算…`;
    calculateButton?.click();
  } catch (error) {
    if (status) status.textContent = `分红导入失败：${error.message}`;
  } finally {
    button.disabled = false;
  }
});

detailCards?.closest('section')?.remove();
rebuildPortfolioIndexes();
refreshPortfolioViews();

if (syncButton && (location.hostname === '127.0.0.1' || location.hostname === 'localhost')) {
  const initialSync = runPortfolioSync(syncButton, document.getElementById('webullStatus'));
  if (new URLSearchParams(location.search).has('period')) initialSync.finally(() => calculateButton?.click());
}
