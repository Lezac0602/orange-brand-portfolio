请帮我搭建一个最小可运行的 Alpaca 美股行情读取框架，先不要做自动交易，只验证 Market Data API 能正常工作。

要求：

1. 使用 Python + 官方 `alpaca-py`
   - 创建 requirements.txt
   - 至少包含：
     alpaca-py
     pandas
     python-dotenv

2. API Key 不要写死在代码中
   - 使用 `.env`
   - 变量：
     ALPACA_API_KEY=
     ALPACA_API_SECRET=
   - 提供 `.env.example`
   - 将 `.env` 加入 `.gitignore`

3. 项目先保持简单：
   project/
   ├── main.py
   ├── config.py
   ├── market_data.py
   ├── requirements.txt
   ├── .env.example
   └── .gitignore

4. 第一阶段只测试 RKLB：
   - 使用 `StockHistoricalDataClient`
   - 优先读取 Alpaca 免费 Basic 可用的数据
   - 获取 RKLB 最近一个交易日的 1-minute bars
   - 尽量指定 IEX feed
   - 输出为 pandas DataFrame
   - 显示：
     timestamp
     open
     high
     low
     close
     volume
     trade_count
     vwap

5. 再尝试读取 RKLB 的：
   - latest trade
   - latest quote
   - latest 1-minute bar
   并打印结果。

6. 如果当前处于美股交易时段，再测试 IEX 是否能返回当天最新行情；
   如果休市，则正常返回最近可获得的数据，不要把休市误判成程序错误。

7. 做基本错误处理：
   - API Key 缺失
   - 401/403 权限问题
   - symbol 无数据
   - IEX/SIP feed 权限问题
   - 网络请求失败

8. 首次运行后给我汇报：
   - 哪些接口成功
   - 返回的数据时间
   - 使用的是 IEX 还是 SIP
   - RKLB 最新价格
   - 获取了多少根 1-minute bars
   - 是否存在延迟
   - 如果失败，给出具体原因和修复方法

暂时不要：
- 下单
- 接 Trading API
- 做策略
- 接 Tushare
- 接 robin_stocks

目标只是先完整跑通：
API Key → Alpaca → RKLB 行情 → pandas DataFrame。

写完代码后请实际运行测试，不要只生成代码；发现报错就继续修复，直到能正常获取可用行情或明确确认是账号/API权限问题。