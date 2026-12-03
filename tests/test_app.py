"""Run: python -m pytest tests -q   (no API keys or network needed)"""
import asyncio
import hashlib
import hmac
import json
import os
import re
import time
from pathlib import Path

import httpx
import pytest

os.environ.update(APP_PASSCODE="pass", TOOL_SECRET="tool", ELEVENLABS_WEBHOOK_SECRET="whsec",
                  TELEGRAM_WEBHOOK_SECRET="tg", TELEGRAM_CHAT_ID="42", MY_PHONE="+18475550100",
                  ANTHROPIC_API_KEY="", PUBLIC_BASE_URL="https://example.test")

from callbot.brief import ASK_LIVE, to_dynamic_variables  # noqa: E402
from callbot.db import DB  # noqa: E402
from callbot.demo import demo_summary  # noqa: E402
from callbot.notify import ConsoleNotifier  # noqa: E402
from callbot.server import create_app  # noqa: E402


class FakeTel:
    def __init__(self):
        self.dialed, self.conv, self.hung = [], {}, []

    async def dial(self, to, dyn):
        self.dialed.append((to, dyn))
        self.conv["c1"] = {"status": "in-progress", "transcript": [{"role": "user", "message": "Hello?"}]}
        return {"conversation_id": "c1", "call_sid": "CA1"}

    async def conversation(self, cid):
        return self.conv.get(cid)

    async def hang_up(self, sid):
        self.hung.append(sid)


@pytest.fixture
def env(tmp_path):
    tel, note = FakeTel(), ConsoleNotifier()
    app = create_app(db=DB(tmp_path / "t.db"), notifier=note, telephony=tel,
                     brief_generator=_brief,
                     summarizer=demo_summary, wait_seconds=0.5)
    return app, tel, note


def _brief(t, p):
    import callbot.demo as d
    orig = d.time.sleep
    d.time.sleep = lambda s: None
    try:
        return d.demo_brief(t, p)
    finally:
        d.time.sleep = orig


def client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def sign(body: str):
    ts = str(int(time.time()))
    return f"t={ts},v0=" + hmac.new(b"whsec", f"{ts}.{body}".encode(), hashlib.sha256).hexdigest()


def test_full_flow(env):
    app, tel, note = env

    async def run():
        async with client(app) as c:
            assert (await c.get("/api/calls")).status_code == 401
            assert (await c.post("/api/login", json={"passcode": "nope"})).status_code == 401
            assert (await c.post("/api/login", json={"passcode": "pass"})).status_code == 200

            call = (await c.post("/api/calls", json={"task": "cancel xfinity"})).json()
            cid, b = call["id"], call["brief"]
            assert call["status"] == "draft"

            # fill details; typed secret must not be persisted by autosave
            b["details"][0]["value"] = "8771-2"
            b["details"][3]["value"] = "4321"  # PIN typed in
            await c.put(f"/api/calls/{cid}/brief", json={"brief": b})
            saved = (await c.get(f"/api/calls/{cid}")).json()["brief"]
            assert saved["details"][0]["value"] == "8771-2" and saved["details"][3]["value"] == ""

            # rehearsal dial goes to MY_PHONE and secret goes to the agent, not the DB
            r = await c.post(f"/api/calls/{cid}/dial", json={"brief": b, "rehearsal": True})
            assert r.status_code == 200, r.text
            to, dyn = tel.dialed[0]
            assert to == "+18475550100" and "4321" in dyn["known_details"] and dyn["call_id"] == cid
            got = (await c.get(f"/api/calls/{cid}")).json()
            assert "4321" not in json.dumps(got) and got["status"] == "in_progress"
            assert got["transcript"][0]["message"] == "Hello?"
            assert (await c.post(f"/api/calls/{cid}/dial", json={})).status_code == 409

            # agent asks; you answer in the app while it waits
            H = {"X-Callbot-Secret": "tool"}
            assert (await c.post("/tools/ask_calvin", json={"question": "x", "call_id": cid})).status_code == 401

            async def answer_soon():
                await asyncio.sleep(0.15)
                q = (await c.get(f"/api/calls/{cid}")).json()["questions"][-1]
                await c.post(f"/api/calls/{cid}/answer", json={"question_id": q["id"], "answer": "Use 9999"})

            r, _ = await asyncio.gather(c.post("/tools/ask_calvin", json={"question": "Last 4?", "call_id": cid}, headers=H), answer_soon())
            assert r.json() == {"status": "answered", "answer": "Use 9999"}
            assert "Last 4?" in note.sent[-1] and f"#/call/{cid}" in note.sent[-1]

            # agent asks; no reply in time; you answer by Telegram; agent re-checks
            r = await c.post("/tools/ask_calvin", json={"question": "Accept 50% off?", "conversation_id": "c1"}, headers=H)
            assert r.json()["status"] == "no_reply_yet"
            await c.post("/telegram/inbound", headers={"X-Telegram-Bot-Api-Secret-Token": "tg"},
                         json={"message": {"chat": {"id": 42}, "text": "no"}})
            await c.post("/telegram/inbound", headers={"X-Telegram-Bot-Api-Secret-Token": "tg"},
                         json={"message": {"chat": {"id": 7}, "text": "yes"}})  # stranger ignored
            r = await c.post("/tools/check_calvin_reply", json={"call_id": cid}, headers=H)
            assert r.json()["answer"] == "no"

            # hang up button
            assert (await c.post(f"/api/calls/{cid}/hangup")).status_code == 200 and tel.hung == ["CA1"]

            # post-call webhook (bad sig rejected), then finalize
            body = json.dumps({"type": "post_call_transcription", "data": {
                "conversation_id": "c1", "transcript": [{"role": "agent", "message": "Done."}, {"role": "user", "message": None}],
                "conversation_initiation_client_data": {"dynamic_variables": {"call_id": cid}}}})
            assert (await c.post("/webhooks/elevenlabs", content=body, headers={"ElevenLabs-Signature": "t=1,v0=x"})).status_code == 401
            assert (await c.post("/webhooks/elevenlabs", content=body, headers={"ElevenLabs-Signature": sign(body)})).status_code == 200
            done = (await c.get(f"/api/calls/{cid}")).json()
            assert done["status"] == "done" and done["summary"].startswith("Result: Done")
            assert [t["message"] for t in done["transcript"]] == ["Done."]
            assert "finished" in note.sent[-1]

            calls = (await c.get("/api/calls")).json()
            assert len(calls) == 1 and calls[0]["status"] == "done"
            assert (await c.delete(f"/api/calls/{cid}")).status_code == 200

    asyncio.run(run())


def test_finalize_by_polling_without_webhook(env):
    app, tel, note = env

    async def run():
        async with client(app) as c:
            await c.post("/api/login", json={"passcode": "pass"})
            cid = (await c.post("/api/calls", json={"task": "x", "phone": "+18005551234"})).json()["id"]
            await c.post(f"/api/calls/{cid}/dial", json={})
            assert tel.dialed[0][0] == "+18005551234"
            tel.conv["c1"] = {"status": "done", "transcript": [{"role": "agent", "message": "Bye"}]}
            await asyncio.sleep(2.1)  # past the live cache
            got = (await c.get(f"/api/calls/{cid}")).json()
            assert got["status"] == "done" and got["summary"]

    asyncio.run(run())


def test_validation(env):
    app, _, _ = env

    async def run():
        async with client(app) as c:
            await c.post("/api/login", json={"passcode": "pass"})
            assert (await c.post("/api/calls", json={"task": ""})).status_code == 400
            assert (await c.post("/api/calls", json={"task": "x", "phone": "555-1234"})).status_code == 400

    asyncio.run(run())


def test_prompt_variables_all_supplied():
    b = _brief("x", None)
    dyn = to_dynamic_variables(b, "abc")
    prompt = (Path(__file__).parent.parent / "agent" / "system_prompt.md").read_text()
    assert set(re.findall(r"\{\{(\w+)\}\}", prompt)) <= set(dyn)
    assert "Security PIN" in dyn["ask_live_details"] and b["details"][3]["value"] == ASK_LIVE
