import os
from pathlib import Path

from dotenv import load_dotenv


def credentials():
    load_dotenv(Path(__file__).with_name(".env"))
    key = os.getenv("ALPACA_API_KEY", "").strip()
    secret = os.getenv("ALPACA_API_SECRET", "").strip()
    if not key or not secret:
        raise ValueError("缺少 Alpaca API Key：请复制 .env.example 为 .env，填写 ALPACA_API_KEY 和 ALPACA_API_SECRET")
    return key, secret
