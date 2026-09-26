请基于当前 Alpaca 市场监控项目继续修改，不要推倒重做。

目标：把当前“固定股票池 + 静态 HTML 日报”升级成“市场 → 板块/主题 → 股票 → 日内信号”的动态量化监控框架。

1. 动态 Dashboard
- 当前 dashboard.html 是静态快照，请改成 Python 后端持续提供数据。
- Alpaca API Key/Secret 只能保存在后端，不能暴露在前端。
- 日/周/月数据可定时刷新；日内 IEX 数据支持实时或几秒级刷新。
- 页面显示数据时间戳和数据源，区分 SIP 与 IEX。

2. 扩展板块分类
保留现有 11 个 GICS 行业 ETF，同时增加 Ace 风格的主题/子行业层：

- Semiconductor
- Space
- Aerospace & Defense
- AI Infrastructure
- Software
- Biotech
- Digital Health
- Banks
- Clean Energy
- Oil & Gas Exploration
- Homebuilders
- Retail
- Gold
- Silver
- Crypto

允许一只股票拥有：
primary_sector + sub_industry + 多个 theme_tags。

先建立可维护的 universe 配置文件，例如：
RKLB → Industrials / Aerospace / Space
NVDA → Technology / Semiconductor / AI Infrastructure
HIMS → Healthcare / Digital Health

3. 自动股票扫描
不要再只固定 RKLB/HIMS/GRAB/CEG/MSFT。

流程改成：
板块/主题
→ 对应成分股 universe
→ 流动性过滤
→ 自动计算指标
→ 找出候选股票。

每个主题先支持配置 10~50 只代表股票，后续再扩展。

4. 增加 Breadth 和板块评分
每个板块/主题统计：

- Return 20D / 60D / 120D
- Relative Strength vs SPY
- % stocks > MA20
- % stocks > MA50
- % stocks > MA200
- 20日新高/新低数量
- 上涨/下跌股票比例
- 成分股中位数 Return20 / Return60
- 52周位置
- ATR / realized volatility
- Volume trend

生成：
Trend Score
Relative Strength Score
Breadth Score
Volume Score
Risk Score
Cycle Score

先使用透明、可解释的规则和权重，不做机器学习。

5. 页面结构调整为：

MARKET
SPY / QQQ 市场状态

SECTOR / THEME
Semiconductor
Space
AI Infrastructure
Biotech
...
显示周期、Cycle Score、Breadth、RS

STOCK SCANNER
按主题列出：
Momentum
Low / Recovery
Breakout
Weakening
等候选股票

INTRADAY
继续保留 Alpaca IEX：
latest trade
quote
VWAP
ORB
RVOL
当日 high/low
日内候选信号

最终逻辑应为：

Market
→ Sector / Theme
→ Stock Scanner
→ Intraday Signal

要求：
- 尽量沿用现有代码和页面样式；
- 配置、数据获取、指标计算、评分、Web API、前端展示分模块；
- 所有评分规则写入 README；
- 对缺失数据、休市和 API 权限做好处理；
- 修改后实际运行测试；
- 汇报哪些数据是真实时、延迟数据和历史数据。