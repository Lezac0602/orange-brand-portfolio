import json
import os
import threading
from http.client import HTTPConnection
from unittest.mock import patch

os.environ["PORTFOLIO_VIEW_PASSWORD"] = "test-password"

from server import Handler, Server


server = Server(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
connection = HTTPConnection("127.0.0.1", server.server_port)

connection.request("GET", "/health")
response = connection.getresponse()
assert response.status == 200
assert json.loads(response.read()) == {"service": "invest-portfolio", "version": 3}

connection.request("GET", "/index.html")
response = connection.getresponse()
assert response.status == 303 and response.getheader("Location") == "/login"
response.read()

connection.request("GET", "/api/portfolio/positions")
response = connection.getresponse()
assert response.status == 401
assert "application/json" in response.getheader("Content-Type", "")
assert "登录" in json.loads(response.read())["error"]

connection.request("POST", "/api/portfolio/dividends", "{}", {"Content-Type": "application/json"})
response = connection.getresponse()
assert response.status == 401
response.read()

connection.request("POST", "/login", "password=test-password", {"Content-Type": "application/x-www-form-urlencoded"})
response = connection.getresponse()
cookie = response.getheader("Set-Cookie")
assert response.status == 303 and cookie and "HttpOnly" in cookie
response.read()

connection.request("GET", "/index.html", headers={"Cookie": cookie})
response = connection.getresponse()
assert response.status == 200 and "持仓全景图" in response.read().decode()

with patch("server.get_positions", return_value={"sync_state": "awaiting_webull", "message": "Webull App"}):
    connection.request("GET", "/api/portfolio/positions", headers={"Cookie": cookie})
    response = connection.getresponse()
    assert response.status == 202
    assert json.loads(response.read())["sync_state"] == "awaiting_webull"

with patch("server.get_futu_positions", return_value={"futu_source": "snapshot", "futu_sync_state": "awaiting_futu"}):
    connection.request("GET", "/api/futu/positions", headers={"Cookie": cookie})
    response = connection.getresponse()
    assert response.status == 202
    assert json.loads(response.read())["futu_sync_state"] == "awaiting_futu"

with patch("server.get_portfolio_analytics", return_value={"rows": [], "brokers": ["Webull", "Futu"]}):
    connection.request("GET", "/api/portfolio/analytics", headers={"Cookie": cookie})
    response = connection.getresponse()
    assert response.status == 200
    assert json.loads(response.read())["brokers"] == ["Webull", "Futu"]

with patch("server.get_portfolio_analytics", return_value={"rows": [], "period": "3m"}) as analytics:
    connection.request("GET", "/api/portfolio/analytics?period=3m", headers={"Cookie": cookie})
    response = connection.getresponse()
    assert response.status == 200 and json.loads(response.read())["period"] == "3m"
    analytics.assert_called_once_with(period="3m")

with patch("server.get_portfolio_analytics", side_effect=ValueError("统计区间无效")):
    connection.request("GET", "/api/portfolio/analytics?period=invalid", headers={"Cookie": cookie})
    response = connection.getresponse()
    assert response.status == 400
    response.read()

with patch("server.import_webull_dividends", return_value={"imported": 2}) as importer:
    payload = json.dumps({"csv": "date,symbol,amount,currency\n", "period_start": "2026-07-19", "as_of": "2026-11-13"})
    connection.request("POST", "/api/portfolio/dividends", payload, {"Content-Type": "application/json", "Cookie": cookie})
    response = connection.getresponse()
    assert response.status == 200
    assert json.loads(response.read())["imported"] == 2
    importer.assert_called_once()

connection.request("POST", "/api/portfolio/dividends", "{}", {"Content-Type": "application/json", "Cookie": cookie})
response = connection.getresponse()
assert response.status == 400
response.read()

server.shutdown()
print("access control check passed")
