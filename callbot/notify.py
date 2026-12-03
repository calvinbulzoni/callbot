"""Pings to your phone when the agent needs you or a call ends.

Telegram is the default because it works instantly. SMS works too, but US long-code texting
needs A2P 10DLC registration in Twilio or messages get filtered. You can always answer in the
web app instead; the ping is just so you notice."""
import httpx

from .config import env, my_phone


class Notifier:
    async def send(self, text: str) -> None:  # pragma: no cover
        raise NotImplementedError


class TelegramNotifier(Notifier):
    async def send(self, text: str) -> None:
        token, chat = env("TELEGRAM_BOT_TOKEN", required=True), env("TELEGRAM_CHAT_ID", required=True)
        async with httpx.AsyncClient(timeout=15) as c:
            (await c.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          json={"chat_id": chat, "text": text})).raise_for_status()


class SmsNotifier(Notifier):
    async def send(self, text: str) -> None:
        import anyio
        from twilio.rest import Client

        client = Client(env("TWILIO_ACCOUNT_SID", required=True), env("TWILIO_AUTH_TOKEN", required=True))
        await anyio.to_thread.run_sync(lambda: client.messages.create(
            to=my_phone(), from_=env("TWILIO_FROM_NUMBER", required=True), body=text[:1500]))


class ConsoleNotifier(Notifier):
    def __init__(self):
        self.sent: list[str] = []

    async def send(self, text: str) -> None:
        self.sent.append(text)
        print(f"[notify] {text}")


def make_notifier() -> Notifier:
    kind = env("NOTIFIER", "telegram").lower()
    return {"telegram": TelegramNotifier, "sms": SmsNotifier, "console": ConsoleNotifier}[kind]()
