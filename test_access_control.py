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

server.shutdown()
print("access control check passed")
