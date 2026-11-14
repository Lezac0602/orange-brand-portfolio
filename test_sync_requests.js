const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync('portfolio-sync.js', 'utf8');
const requestCode = source.slice(source.indexOf('async function fetchPortfolioJson('), source.indexOf('function ensurePortfolioAnalyticsSection('));
const buttonCode = source.slice(source.indexOf('async function runPortfolioSync('), source.indexOf('ensurePortfolioAnalyticsSection();'));

function setup(fetch) {
  const timers = new Map();
  let nextTimer = 0;
  let now = 0;
  let redirectedTo;
  let updates = 0;
  const context = vm.createContext({
    fetch, AbortController,
    Date: { now: () => now },
    setTimeout: (callback, delay) => { timers.set(++nextTimer, { callback, delay }); return nextTimer; },
    clearTimeout: (id) => { timers.delete(id); },
    window: { location: { assign: (url) => { redirectedTo = url; } } },
    applyWebullPortfolio: () => { updates += 1; },
    refreshPortfolioViews: () => {},
  });
  vm.runInContext(`let webullSyncPromise;\n${requestCode}\n${buttonCode}`, context);
  return {
    context, updates: () => updates, redirectedTo: () => redirectedTo,
    setNow: (value) => { now = value; },
    expire: (delay = 60000) => {
      const timer = [...timers].find(([, value]) => value.delay === delay);
      assert.ok(timer, `expected a ${delay}ms timer`);
      timers.delete(timer[0]);
      now += delay;
      timer[1].callback();
    },
  };
}

function response(data, status = 200, type = 'application/json') {
  return { status, ok: status >= 200 && status < 300, headers: { get: () => type }, json: async () => data };
}

async function main() {
  {
    const { context, redirectedTo } = setup(async () => response({ error: '请重新登录' }, 401));
    await assert.rejects(context.syncWebullPortfolio(), /登录.*自动继续/);
    assert.equal(redirectedTo(), '/login');
  }
  {
    const { context } = setup(async () => response({}, 200, 'text/html'));
    await assert.rejects(context.syncWebullPortfolio(), /登录|服务/);
  }
  {
    const { context, updates } = setup(async () => { throw new TypeError('Failed to fetch'); });
    await assert.rejects(context.syncWebullPortfolio(), /启动持仓地图/);
    assert.equal(updates(), 0);
  }
  {
    const { context, updates } = setup(async () => response({ error: 'broker unavailable' }, 500));
    await assert.rejects(context.syncWebullPortfolio(), /broker unavailable/);
    assert.equal(updates(), 0);
  }
  {
    let calls = 0;
    const { context, expire, updates } = setup((url, { signal }) => {
      calls += 1;
      if (calls > 1) return Promise.resolve(response({ positions: [] }));
      return new Promise((resolve, reject) => {
        signal.addEventListener('abort', () => reject(Object.assign(new Error('aborted'), { name: 'AbortError' })));
      });
    });
    const button = { disabled: false };
    const status = { textContent: '' };
    const pending = context.runPortfolioSync(button, status);
    assert.equal(button.disabled, true);
    const same = context.syncWebullPortfolio();
    assert.equal(calls, 1, 'simultaneous clicks share one request');
    const rejected = assert.rejects(same, /超时/);
    expire();
    await Promise.all([pending, rejected]);
    assert.equal(button.disabled, false);
    assert.match(status.textContent, /超时/);
    await context.syncWebullPortfolio();
    assert.equal(calls, 2, 'a timed out request must allow retry');
    assert.equal(updates(), 1, 'failed requests must not overwrite holdings');
  }
  {
    let calls = 0;
    const { context, expire, updates } = setup(async () => {
      calls += 1;
      return calls === 1
        ? response({ sync_state: 'awaiting_webull', message: '请在 Webull App 验证' }, 202)
        : response({ positions: [], futu_source: 'live' });
    });
    const button = { disabled: false };
    const status = { textContent: '' };
    const pending = context.runPortfolioSync(button, status);
    await new Promise(setImmediate);
    assert.match(status.textContent, /Webull App/);
    assert.equal(button.disabled, true);
    assert.equal(updates(), 0, 'pending verification must not clear holdings');
    expire(5000);
    await pending;
    assert.equal(calls, 2, 'approval resumes without another button click');
    assert.equal(button.disabled, false);
    assert.equal(updates(), 1);
    assert.match(status.textContent, /实时更新/);
  }
  {
    const { context, expire, setNow, updates } = setup(async () => response({ sync_state: 'awaiting_webull' }, 202));
    const rejected = assert.rejects(context.syncWebullPortfolio(), /验证已超时/);
    await new Promise(setImmediate);
    setNow(300000);
    expire(5000);
    await rejected;
    assert.equal(updates(), 0);
  }
  {
    let calls = 0;
    const { context, expire, setNow } = setup(async () => ++calls === 1
      ? response({ sync_state: 'awaiting_webull' }, 202)
      : response({ rows: [], period: 'all' }));
    const pending = context.fetchSynchronizedPortfolio('/api/portfolio/analytics?period=all', null, 900000);
    await new Promise(setImmediate);
    setNow(600000);
    expire(5000);
    const result = await pending;
    assert.equal(result.period, 'all', 'A long history request must retain its longer allowance while awaiting API authorization');
    assert.equal(calls, 2);
  }
  {
    const calls = [];
    const futuPositions = [{ symbol: 'FUTU-NEW', quantity: '1' }];
    const { context, expire, updates } = setup(async (path) => {
      calls.push(path);
      return path === '/api/portfolio/positions'
        ? response({ positions: [{ symbol: 'WEBULL-OLD' }], sync_state: 'awaiting_webull', message: 'Webull App', futu_positions: futuPositions, futu_source: 'live', futu_sync_state: 'ready' }, 202)
        : response({ positions: [{ symbol: 'WEBULL-NEW' }], sync_state: 'ready', webull_source: 'live' });
    });
    const status = { textContent: '' };
    const pending = context.runPortfolioSync({ disabled: false }, status);
    await new Promise(setImmediate);
    assert.match(status.textContent, /Webull App.*Futu 持仓已实时更新/);
    assert.equal(updates(), 1, 'Futu updates while Webull still awaits approval');
    expire(5000);
    await pending;
    assert.deepEqual(calls, ['/api/portfolio/positions', '/api/webull/positions']);
    assert.match(status.textContent, /Webull 持仓已实时更新.*Futu 持仓已实时更新/);
  }
  {
    const calls = [];
    const { context, expire } = setup(async (path) => {
      calls.push(path);
      return path === '/api/portfolio/positions'
        ? response({ positions: [], sync_state: 'ready', futu_source: 'snapshot', futu_sync_state: 'awaiting_futu', futu_warning: '请登录 FutuOpenD' }, 202)
        : response({ futu_positions: [], futu_source: 'live', futu_sync_state: 'ready' });
    });
    const status = { textContent: '' };
    const pending = context.runPortfolioSync({ disabled: false }, status);
    await new Promise(setImmediate);
    assert.match(status.textContent, /Webull 持仓已实时更新.*请登录 FutuOpenD/);
    expire(5000);
    await pending;
    assert.deepEqual(calls, ['/api/portfolio/positions', '/api/futu/positions']);
    assert.match(status.textContent, /Webull 持仓已实时更新.*Futu 持仓已实时更新/);
  }
  {
    const calls = [];
    let webullChecks = 0;
    const { context, expire } = setup(async (path) => {
      calls.push(path);
      if (path === '/api/portfolio/positions') return response({ sync_state: 'awaiting_webull', futu_source: 'snapshot', futu_sync_state: 'awaiting_futu' }, 202);
      if (path === '/api/futu/positions') return response({ futu_source: 'live', futu_sync_state: 'ready' });
      webullChecks += 1;
      return response({ sync_state: webullChecks === 1 ? 'awaiting_webull' : 'ready', positions: [] });
    });
    const pending = context.syncWebullPortfolio();
    await new Promise(setImmediate);
    expire(5000);
    await new Promise(setImmediate);
    assert.equal(calls.filter((path) => path === '/api/futu/positions').length, 1);
    expire(5000);
    const result = await pending;
    assert.equal(calls.filter((path) => path === '/api/futu/positions').length, 1, 'successful Futu sync must not restart during Webull polling');
    assert.equal(result.futu_source, 'live');
  }
  {
    const { context, expire } = setup(async (path) => {
      if (path === '/api/portfolio/positions') return response({ sync_state: 'awaiting_webull', futu_source: 'snapshot', futu_sync_state: 'awaiting_futu' }, 202);
      if (path === '/api/futu/positions') return response({ error: 'Futu connection interrupted' }, 500);
      return response({ positions: [], sync_state: 'ready', webull_source: 'live' });
    });
    const status = { textContent: '' };
    const pending = context.runPortfolioSync({ disabled: false }, status);
    await new Promise(setImmediate);
    expire(5000);
    await pending;
    assert.match(status.textContent, /Webull 持仓已实时更新.*Futu connection interrupted/);
  }
  {
    const { context, updates } = setup(async () => response({ sync_state: 'failed', warning: 'Webull offline', futu_source: 'live', futu_positions: [] }));
    const status = { textContent: '' };
    await context.runPortfolioSync({ disabled: false }, status);
    assert.equal(updates(), 0, 'missing Webull data must not clear current holdings');
    assert.match(status.textContent, /Webull offline.*Futu 实时数据已获取/);
  }
  {
    const warning = '实时同步失败，显示上次成功数据：请在 Webull App 完成验证';
    const { context } = setup(async () => response({ warning }));
    const status = { textContent: '' };
    await context.runPortfolioSync({ disabled: false }, status);
    assert.equal(status.textContent, warning, 'cached data must show why live sync failed');
  }
  {
    const calls = [];
    const { context, expire } = setup(async (path) => {
      calls.push(path);
      return calls.length === 1
        ? response({ futu_source: 'snapshot', futu_sync_state: 'awaiting_futu' }, 202)
        : response({ rows: [{ symbol: 'MERGED' }], brokers: ['Webull', 'Futu'] });
    });
    const pending = context.fetchSynchronizedPortfolio('/api/portfolio/analytics?period=3m');
    await new Promise(setImmediate);
    expire(5000);
    const result = await pending;
    assert.deepEqual(calls, ['/api/portfolio/analytics?period=3m', '/api/portfolio/analytics?period=3m']);
    assert.equal(result.rows[0].symbol, 'MERGED', 'after Futu login the merged analytics must be recalculated');
  }
  console.log('sync request recovery checks passed');
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
