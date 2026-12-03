"""ElevenLabs + Twilio calls. Kept behind a small class so tests can swap in a fake."""
import httpx

from .config import env

EL = "https://api.elevenlabs.io/v1/convai"


class Telephony:
    async def dial(self, to_number: str, dynamic_variables: dict) -> dict:
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.post(
                f"{EL}/twilio/outbound-call",
                headers={"xi-api-key": env("ELEVENLABS_API_KEY", required=True)},
                json={
                    "agent_id": env("ELEVENLABS_AGENT_ID", required=True),
                    "agent_phone_number_id": env("ELEVENLABS_PHONE_NUMBER_ID", required=True),
                    "to_number": to_number,
                    "conversation_initiation_client_data": {"dynamic_variables": dynamic_variables},
                },
            )
            r.raise_for_status()
            data = r.json()
        return {
            "conversation_id": data.get("conversation_id"),
            "call_sid": data.get("callSid") or data.get("call_sid"),
            "raw": data,
        }

    async def conversation(self, conversation_id: str) -> dict | None:
        """Live status + transcript so far. Returns None if unavailable."""
        try:
            async with httpx.AsyncClient(timeout=10) as c:
                r = await c.get(f"{EL}/conversations/{conversation_id}",
                                headers={"xi-api-key": env("ELEVENLABS_API_KEY", required=True)})
                if r.status_code != 200:
                    return None
                return r.json()
        except httpx.HTTPError:
            return None

    async def hang_up(self, call_sid: str) -> None:
        import anyio
        from twilio.rest import Client

        client = Client(env("TWILIO_ACCOUNT_SID", required=True), env("TWILIO_AUTH_TOKEN", required=True))
        await anyio.to_thread.run_sync(lambda: client.calls(call_sid).update(status="completed"))
