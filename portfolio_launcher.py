import http.client
import json
import subprocess
import sys
import tempfile
import time
import webbrowser
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


ROOT = Path(__file__).resolve().parent
LOCAL_URL = "http://127.0.0.1:8000/index.html?webull=1"
PROTOCOL = "invest-portfolio"
PYTHON = Path(sys.executable).with_name("pythonw.exe")
if not PYTHON.exists():
    PYTHON = Path(sys.executable)


def install_protocol():
    import winreg

    command = subprocess.list2cmdline([str(PYTHON), str(ROOT / "portfolio_launcher.py")]) + ' "%1"'
    key_path = rf"Software\Classes\{PROTOCOL}"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "URL:持仓地图")
        winreg.SetValueEx(key, "URL Protocol", 0, winreg.REG_SZ, "")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path + r"\shell\open\command") as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, command)
    print("设置完成。以后在网页点击同步，允许浏览器打开持仓地图，即可自动启动服务并完成验证流程。")


def service_ready():
    connection = http.client.HTTPConnection("127.0.0.1", 8000, timeout=0.5)
    try:
        connection.request("GET", "/health")
        response = connection.getresponse()
        data = json.loads(response.read())
        return (response.status == 200 and isinstance(data, dict)
                and data.get("service") == "invest-portfolio" and data.get("version") == 3)
    except (OSError, ValueError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def launch(period=None):
    if not service_ready():
        log_path = Path(tempfile.gettempdir()) / "invest-portfolio-launcher.log"
        with log_path.open("ab") as log:
            process = subprocess.Popen(
                [str(PYTHON), "-u", str(ROOT / "server.py"), "--no-browser"],
                cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        deadline = time.monotonic() + 20
        while not service_ready():
            if process.poll() is not None or time.monotonic() >= deadline:
                raise RuntimeError(f"同步服务启动失败，可能有旧服务占用 8000 端口。详细记录：{log_path}")
            time.sleep(0.2)
    webbrowser.open(LOCAL_URL + (f"&period={period}" if period else ""))


def main(arguments):
    if arguments == ["--install"]:
        install_protocol()
    elif not arguments or arguments in ([f"{PROTOCOL}://sync"], [f"{PROTOCOL}://sync/"]):
        launch()
    elif len(arguments) == 1:
        url = urlsplit(arguments[0])
        query = parse_qs(url.query, keep_blank_values=True)
        if (url.scheme == PROTOCOL and url.netloc == "sync" and url.path in {"", "/"}
                and not url.fragment and set(query) == {"period"} and len(query["period"]) == 1
                and query["period"][0] in {"3m", "6m", "1y", "all"}):
            launch(period=query["period"][0])
        else:
            raise ValueError("不支持的启动请求，请从持仓地图网页点击同步。")
    else:
        raise ValueError("不支持的启动请求，请从持仓地图网页点击同步。")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception as error:
        if Path(sys.executable).name.lower() == "pythonw.exe":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, str(error), "持仓地图", 0x10)
        else:
            print(str(error), file=sys.stderr)
        sys.exit(1)
