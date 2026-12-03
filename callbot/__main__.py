"""
python -m callbot serve [--port 8000] [--demo]
python -m callbot telegram-setup      # finds your chat ID, then registers the bot webhook
"""
import argparse
import sys

from .config import env


def main():
    ap = argparse.ArgumentParser(prog="callbot")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--demo", action="store_true", help="Fake brief + scripted fake call, no API keys needed")
    sub.add_parser("telegram-setup")
    a = ap.parse_args()

    if a.cmd == "serve":
        import os

        import uvicorn

        from .server import create_app

        if a.demo:
            from .demo import DemoTelephony, demo_brief, demo_summary
            from .notify import ConsoleNotifier

            os.environ.setdefault("APP_PASSCODE", "demo")
            os.environ.setdefault("MY_NAME", "Calvin")
            os.environ.setdefault("TOOL_SECRET", "demo-secret")
            os.environ.setdefault("MY_PHONE", "+18475550100")
            os.environ["CALLBOT_DATA_DIR"] = os.environ.get("CALLBOT_DATA_DIR", "data/demo")
            from .db import DB
            from pathlib import Path

            Path(os.environ["CALLBOT_DATA_DIR"]).mkdir(parents=True, exist_ok=True)
            print(f"DEMO MODE: passcode is '{os.environ['APP_PASSCODE']}'. No real calls are made.")
            print(f"Open http://localhost:{a.port}")
            app = create_app(db=DB(Path(os.environ["CALLBOT_DATA_DIR"]) / "demo.db"), notifier=ConsoleNotifier(),
                             telephony=DemoTelephony(a.port), brief_generator=demo_brief, summarizer=demo_summary)
            uvicorn.run(app, host="0.0.0.0", port=a.port)
            return

        missing = [k for k in ("APP_PASSCODE", "TOOL_SECRET", "ANTHROPIC_API_KEY", "ELEVENLABS_API_KEY",
                               "ELEVENLABS_AGENT_ID", "ELEVENLABS_PHONE_NUMBER_ID") if not env(k)]
        if missing:
            print(f"Heads up, not set in .env yet: {', '.join(missing)}")
        print(f"Open http://localhost:{a.port} (or your ngrok URL on your phone)")
        uvicorn.run(create_app(), host="0.0.0.0", port=a.port)

    elif a.cmd == "telegram-setup":
        import httpx

        token = env("TELEGRAM_BOT_TOKEN", required=True)
        base = env("PUBLIC_BASE_URL", required=True).rstrip("/")
        if not env("TELEGRAM_CHAT_ID"):
            ups = httpx.get(f"https://api.telegram.org/bot{token}/getUpdates").json().get("result", [])
            ids = {u["message"]["chat"]["id"] for u in ups if "message" in u}
            print(f"Chat IDs seen (message your bot first): {ids or 'none yet'}")
            print("Put yours in TELEGRAM_CHAT_ID, then run this again.")
            sys.exit(0)
        r = httpx.post(f"https://api.telegram.org/bot{token}/setWebhook", json={
            "url": f"{base}/telegram/inbound", "secret_token": env("TELEGRAM_WEBHOOK_SECRET", required=True)})
        print(r.json())


if __name__ == "__main__":
    main()
