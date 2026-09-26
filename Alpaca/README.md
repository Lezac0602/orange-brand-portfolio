# Alpaca 动态市场监控

只读取 Alpaca Market Data API，不包含下单或 Trading API。系统按“市场 → 板块/主题 → 股票扫描 → IEX 日内信号”工作，API Key/Secret 仅由 Python 后端从 `.env` 读取，浏览器端不会收到密钥。

## 安装与运行

在 `E:\Invest` 下运行：

```powershell
python -m venv Alpaca\.venv
Alpaca\.venv\Scripts\python.exe -m pip install -r Alpaca\requirements.txt
Copy-Item Alpaca\.env.example Alpaca\.env
Alpaca\.venv\Scripts\python.exe Alpaca\web.py
```

打开 <http://127.0.0.1:8000>。后端默认每 15 分钟刷新 SIP 日线分析，每 5 秒刷新候选股 IEX 日内数据；间隔可在 `universe.json` 的 `settings` 调整。单次日报仍可用 `Alpaca\.venv\Scripts\python.exe Alpaca\daily.py` 生成。

运行测试：

```powershell
Alpaca\.venv\Scripts\python.exe -m unittest discover -s Alpaca -p "test_*.py" -v
```

## 模块

- `universe.json` / `universe.py`：11 个 GICS ETF、15 个主题及股票的 `primary_sector`、`sub_industry`、`theme_tags`。每个主题必须配置 10~50 只股票。
- `market_data.py`：SIP 历史日线、IEX 分钟线、最新成交与报价。
- `indicators.py`：所有股票统一计算收益、相对强弱、均线、52 周位置、ATR、历史波动率和量能趋势。
- `scoring.py`：板块/主题广度与六项评分。
- `scanner.py`：流动性过滤及 Momentum、Low / Recovery、Breakout、Weakening 分类。
- `strategies.py`：IEX VWAP、Opening Range、RVOL 与日内候选信号。
- `service.py` / `web.py`：后端缓存、定时刷新、`/api/dashboard` JSON API 和动态网页。

## 指标与评分规则

板块与主题统计 Return 20D/60D/120D、相对 SPY 强弱、MA20/50/200 上方比例、20 日新高/新低数、上涨比例、成分股收益中位数、52 周位置、ATR%、20 日年化实现波动率和 20/60 日均量比。

所有分数限制在 0~100，规则如下：

- `Trend Score = (>MA20% + >MA50% + >MA200%) / 3`。
- `Relative Strength Score = 50 + 2 × RS20 + RS60`。
- `Breadth Score = 45% × >MA20% + 25% × >MA50% + 15% × 上涨比例 + 15% × 新高/新低平衡分`，其中平衡分为 `50 + 50 × (新高数 - 新低数) / 成分数`。
- `Volume Score = 50 + (20/60 日均量比 - 1) × 100 × 20 日收益方向`。上涨时放量加分，下跌时放量减分。
- `Risk Score = 100 - 1.5 × RV20% - 5 × ATR14%`。分数越高表示波动风险越低。
- `Cycle Score = 30% Trend + 25% RS + 25% Breadth + 10% Volume + 10% Risk`。
- 周期标签：`>=70 上升`、`>=55 高位震荡`、`>=40 筑底恢复`，其余为`转弱`。

行业行的 Return/RS 使用对应 ETF，Breadth 使用 universe 中同一 `primary_sector` 的股票；主题行全部使用主题成分股中位数。

## 扫描规则

先过滤股价低于 2 美元或 20 日平均成交额低于 500 万美元的股票，再应用：

- `Momentum`：Return20 > 5%、RS20 > 0，且价格同时高于 MA20/MA50。
- `Low / Recovery`：低位/恢复综合分 >= 35，且 MA20 上升。
- `Breakout`：52 周位置 >= 85%、Return20 > 0、20/60 日均量比 >= 1。
- `Weakening`：价格低于 MA20、Return20 < 0 且 RS20 < 0。

日内最多监控评分靠前的 25 只非 Weakening 候选；不足时按平均成交额补足。配置项均可在 `universe.json` 修改。

## 数据时效与异常处理

- **IEX 近实时**：最新成交、报价和分钟线每 5 秒请求一次，但只覆盖 IEX 单一交易所，事件时间取决于该股票是否刚在 IEX 成交或报价；不能视为全美综合实时价格。
- **SIP 延迟/历史**：日、周、月及所有广度、评分和扫描使用已完成的 SIP 日线。请求端保留 20 分钟安全窗口，不把未收盘日线纳入计算。
- **历史派生数据**：VWAP、ORB、RVOL 来自 IEX 分钟线；收益、均线、ATR、波动率、Breadth 和评分来自 SIP 历史日线。
- SIP 权限不足、网络错误或缺失数据会显示在页面错误区；旧缓存保留。休市或分钟线超过 5 分钟未更新时，不生成新的日内候选信号。
- `.env`、SQLite、日报和 Python 缓存已排除在 Git 之外。
