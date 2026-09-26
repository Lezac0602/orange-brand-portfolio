import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from service import MarketMonitor


ROOT = Path(__file__).parent


class Handler(BaseHTTPRequestHandler):
    monitor: MarketMonitor

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/dashboard.html"):
            self._send((ROOT / "dashboard_template.html").read_bytes(), "text/html; charset=utf-8")
        elif path == "/api/dashboard":
            self._send(json.dumps(self.monitor.snapshot(), ensure_ascii=False).encode(), "application/json; charset=utf-8")
        elif path == "/api/health":
            state = self.monitor.snapshot()
            self._send(json.dumps({"status": state["status"], "updated_at": state["updated_at"]}).encode(), "application/json")
        else:
            self.send_error(404)

    def _send(self, body: bytes, content_type: str):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        print(f"{self.address_string()} - {format % args}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Alpaca 动态市场监控")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    try:
        monitor = MarketMonitor()
    except ValueError as error:
        print(error)
        return 2
    Handler.monitor = monitor
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    monitor.start()
    print(f"动态 Dashboard：http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        monitor.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
