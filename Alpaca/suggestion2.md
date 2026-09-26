请基于现有 Alpaca 项目继续搭建“中短周期市场监控框架”，暂时只使用 Alpaca，不接 Tushare、不做自动交易。

目标：
1. 用 Alpaca Historical SIP 数据做日-周、周-月级别分析；
2. 用 Alpaca IEX 实时数据做日内监控；
3. 输出板块周期、低位股票和日内候选信号。

具体要求：

1. 市场与板块周期
- 跟踪 SPY、QQQ 和 11 个美股行业 ETF：
  XLK, XLF, XLE, XLI, XLV, XLY, XLP, XLU, XLB, XLRE, XLC
- 获取至少 1 年日线历史数据；
- 计算：
  - 20/60/120 日收益率
  - 相对 SPY 强弱
  - MA20/MA50/MA200
  - MA 斜率
  - 52 周高低点位置
  - 最大回撤
  - ATR
  - 20/60 日 realized volatility
- 根据这些指标给每个板块标记：
  上升 / 高位震荡 / 转弱 / 筑底恢复
- 输出排序表。

2. 低位股票筛选
先支持自定义股票池，测试：
RKLB, HIMS, GRAB, CEG, MSFT

计算：
- 距 52 周高点回撤
- 52 周价格百分位
- 距 MA200 偏离
- RSI14
- 最近 20 日是否创新低
- MA20 是否向上
- 最近 5/20 日相对 SPY 强弱

分别生成：
- Depressed Score：低位程度
- Recovery Score：筑底/恢复程度

重点找“低位但开始恢复”的股票，不要简单把跌得最多的股票排第一。

3. 日内监控
使用 Alpaca IEX：
- latest trade
- latest quote
- 1-minute bars
- VWAP
- 当日 high/low
- 开盘 5 分钟 Opening Range
- IEX Relative Volume

先只生成信号，不下单：
- ORB breakout candidate
- VWAP mean-reversion candidate
- unusual volume candidate

4. 数据结构
建议拆分：
data/
indicators/
strategies/
reports/

保存：
- 原始 bars
- 计算指标
- 每日结果
优先使用 Parquet 或 SQLite。

5. 输出一个简洁日报，例如：

MARKET REGIME
SPY   ...
QQQ   ...

SECTOR
XLK   上升
XLE   筑底恢复
...

LOW POINT WATCH
GRAB  depressed=88 recovery=72
...

INTRADAY
RKLB  ORB candidate
...

6. 要求
- 使用官方 alpaca-py；
- 历史分析优先用 SIP；
- 日内实时用 IEX；
- 不要用 IEX 成交量简单乘系数估算全市场成交量；
- 做好 API 权限、休市、缺失数据处理；
- 写完后实际运行测试；
- 输出 README，说明各模块和运行方式。

第一阶段不要加入：
- 自动下单
- Paper Trading
- Tushare
- robin_stocks
- 机器学习

目标是先完成：
Alpaca 数据 → 周期指标 → 低位筛选 → 日内信号 → 每日报告。