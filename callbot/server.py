"""callbot server: the web app API, the agent's mid-call tools, and the webhooks.

Route groups
  /api/*        the web app (passcode-protected session cookie)
  /tools/*      called by the ElevenLabs agent during a call (X-Callbot-Secret header)
  /telegram/*   your Telegram replies (Telegram secret header)
  /sms/*        your SMS replies (Twilio signature)
  /webhooks/*   ElevenLabs post-call events (HMAC signature)
"""
import asyncio
import hashlib
import hmac
import json
import re
import time
from pathlib import Path

import anyio
from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import brief as briefs
from .config import claude_model, env, my_name, my_phone
from .db import DB
from .notify import Notifier, make_notifier
from .telephony import Telephony

STATIC = Path(__file__).parent / "static"
E164 = re.compile(r"^\+[1-9]\d{7,14}$")
ACTIVE = ("dialing", "in_progress")
COOKIE = "callbot_session"


def create_app(
    db: DB | None = None,
    notifier: Notifier | None = None,
    telephony: Telephony | None = None,
    brief_generator=None,
    summarizer=None,
    wait_seconds: float | None = None,
) -> FastAPI:
    app = FastAPI(title="callbot", docs_url=None, redoc_url=None)
    db = db or DB()
    notifier = notifier or make_notifier()
    tel = telephony or Telephony()
    gen = brief_generator or briefs.generate
    wait = wait_seconds if wait_seconds is not None else float(env("ASK_WAIT_SECONDS", "20"))
    events: dict[int, asyncio.Event] = {}
    live_cache: dict[str, tuple[float, dict | None]] = {}

    def app_link(call_id: str) -> str:
        base = env("PUBLIC_BASE_URL").rstrip("/")
        return f"\n{base}/#/call/{call_id}" if base else ""

    # ------------------------------------------------------------------ auth
    def session_token() -> str:
        passcode = env("APP_PASSCODE")
        if not passcode:
            raise HTTPException(500, "Set APP_PASSCODE in .env")
        key = (env("SESSION_SECRET") or env("TOOL_SECRET") or "callbot").encode()
        return hmac.new(key, passcode.encode(), hashlib.sha256).hexdigest()

    def require_session(request: Request):
        tok = request.cookies.get(COOKIE)
        if not tok or not hmac.compare_digest(tok, session_token()):
            raise HTTPException(401, "login required")

    @app.post("/api/login")
    async def login(request: Request, response: Response):
        body = await request.json()
        if not hmac.compare_digest(str(body.get("passcode", "")), env("APP_PASSCODE") or "\0"):
            await asyncio.sleep(1)
            raise HTTPException(401, "wrong passcode")
        response.set_cookie(COOKIE, session_token(), httponly=True, samesite="lax", max_age=60 * 60 * 24 * 90)
        return {"ok": True}

    @app.post("/api/logout")
    async def logout(response: Response):
        response.delete_cookie(COOKIE)
        return {"ok": True}

    auth = [Depends(require_session)]

    @app.get("/api/me", dependencies=auth)
    async def me():
        p = my_phone()
        return {"name": env("MY_NAME") or None, "phone_hint": f"•••{p[-4:]}" if p else None}

    # ------------------------------------------------------------------ calls
    @app.get("/api/calls", dependencies=auth)
    async def list_calls():
        return db.list_calls()

    @app.post("/api/calls", dependencies=auth)
    async def new_call(request: Request):
        body = await request.json()
        task = (body.get("task") or "").strip()
        phone = (body.get("phone") or "").strip() or None
        if not task:
            raise HTTPException(400, "Describe the call first")
        if phone and not E164.match(phone):
            raise HTTPException(400, "Phone must look like +18005551234")
        try:
            b = await anyio.to_thread.run_sync(gen, task, phone)
        except Exception as e:
            raise HTTPException(502, f"Couldn't write the brief: {e}")
        return db.create_call(task, b)

    def strip_sensitive(b: dict) -> dict:
        b = json.loads(json.dumps(b))
        for d in b.get("details", []):
            if d.get("sensitive") and d.get("value") not in (None, "", briefs.ASK_LIVE):
                d["value"] = ""
        return b

    @app.put("/api/calls/{cid}/brief", dependencies=auth)
    async def save_brief(cid: str, request: Request):
        call = db.get_call(cid)
        if not call:
            raise HTTPException(404)
        if call["status"] != "draft":
            raise HTTPException(409, "Call already placed")
        b = strip_sensitive((await request.json())["brief"])  # typed secrets stay on your phone until dial
        db.update_call(cid, brief=b, company=b.get("company"), goal=b.get("goal"), phone=b.get("phone_number"))
        return {"ok": True}

    @app.post("/api/calls/{cid}/dial", dependencies=auth)
    async def dial(cid: str, request: Request):
        call = db.get_call(cid)
        if not call:
            raise HTTPException(404)
        if call["status"] != "draft":
            raise HTTPException(409, "Already dialed. Start a new call to retry.")
        body = await request.json()
        b = body.get("brief") or call["brief"]
        rehearsal = bool(body.get("rehearsal"))
        to = my_phone() if rehearsal else (b.get("phone_number") or "").strip()
        if not to or not E164.match(to):
            raise HTTPException(400, "Set MY_PHONE in .env for rehearsals" if rehearsal else "Add a valid phone number (+1...)")
        dyn = briefs.to_dynamic_variables(b, cid)
        db.update_call(cid, status="dialing", rehearsal=int(rehearsal), to_number=to, brief=briefs.redact(b),
                       company=b.get("company"), goal=b.get("goal"), phone=b.get("phone_number"))
        try:
            res = await tel.dial(to, dyn)
        except Exception as e:
            db.update_call(cid, status="failed", error=str(e)[:500])
            raise HTTPException(502, f"Dial failed: {e}")
        db.update_call(cid, conversation_id=res.get("conversation_id"), call_sid=res.get("call_sid"))
        return db.get_call(cid)

    @app.post("/api/calls/{cid}/hangup", dependencies=auth)
    async def hangup(cid: str):
        call = db.get_call(cid)
        if not call or not call.get("call_sid"):
            raise HTTPException(400, "No live call to hang up")
        await tel.hang_up(call["call_sid"])
        return {"ok": True}

    @app.delete("/api/calls/{cid}", dependencies=auth)
    async def delete(cid: str):
        call = db.get_call(cid)
        if call and call["status"] in ACTIVE:
            raise HTTPException(409, "Hang up first")
        db.delete_call(cid)
        return {"ok": True}

    async def refresh_live(call: dict) -> list:
        """Poll ElevenLabs for status + transcript while a call is active (cached 2s)."""
        conv_id = call.get("conversation_id")
        if call["status"] not in ACTIVE or not conv_id:
            return call.get("transcript") or []
        ts, conv = live_cache.get(conv_id, (0, None))
        if time.time() - ts > 2:
            conv = await tel.conversation(conv_id)
            live_cache[conv_id] = (time.time(), conv)
        if not conv:
            return []
        st = conv.get("status")
        if st == "in-progress" and call["status"] == "dialing":
            db.update_call(call["id"], status="in_progress")
        elif st == "done":
            await finalize(call["id"], conv)  # in case the webhook isn't set up
        elif st == "failed":
            db.update_call(call["id"], status="failed", error="Call failed", ended_at=time.time())
        return conv.get("transcript") or []

    @app.get("/api/calls/{cid}", dependencies=auth)
    async def get_call(cid: str):
        call = db.get_call(cid)
        if not call:
            raise HTTPException(404)
        transcript = await refresh_live(call)
        call = db.get_call(cid)
        call["transcript"] = [
            {"role": t.get("role"), "message": t.get("message"), "t": t.get("time_in_call_secs")}
            for t in (call.get("transcript") or transcript) if t.get("message")
        ]
        call["questions"] = db.questions_for(cid)
        return call

    @app.post("/api/calls/{cid}/answer", dependencies=auth)
    async def answer(cid: str, request: Request):
        body = await request.json()
        qid, text = int(body["question_id"]), (body.get("answer") or "").strip()
        if not text:
            raise HTTPException(400, "Empty answer")
        q = db.get_question(qid)
        if not q or q["call_id"] != cid:
            raise HTTPException(404)
        deliver(qid, text)
        return {"ok": True}

    # ------------------------------------------------------------------ agent tools
    def check_tool_secret(secret: str | None):
        expected = env("TOOL_SECRET")
        if not expected or not secret or not hmac.compare_digest(secret, expected):
            raise HTTPException(401, "bad tool secret")

    def resolve_call(body: dict) -> dict | None:
        cid = body.get("call_id")
        if cid and (c := db.get_call(cid)):
            return c
        conv = body.get("conversation_id")
        return db.get_call_by_conversation(conv) if conv else None

    def deliver(qid: int, text: str) -> bool:
        ok = db.answer_question(qid, text)
        if ok and qid in events:
            events[qid].set()
        return ok

    async def wait_for(qid: int) -> dict:
        q = db.get_question(qid)
        if q["answer"] is None:
            ev = events.setdefault(qid, asyncio.Event())
            try:
                await asyncio.wait_for(ev.wait(), timeout=wait)
            except asyncio.TimeoutError:
                pass
            q = db.get_question(qid)
        if q["answer"] is not None:
            events.pop(qid, None)
            return {"status": "answered", "answer": q["answer"]}
        return {
            "status": "no_reply_yet",
            "instruction": (f"{my_name()} hasn't replied yet. Ask the representative for a moment, then call "
                            "check_calvin_reply. After about 3 tries, offer to call back or continue without it."),
        }

    @app.post("/tools/ask_calvin")
    async def tool_ask(request: Request, x_callbot_secret: str | None = Header(None)):
        check_tool_secret(x_callbot_secret)
        body = await request.json()
        question = (body.get("question") or "").strip()
        call = resolve_call(body)
        if not question:
            raise HTTPException(400, "question required")
        if not call:
            return {"status": "error", "instruction": "Couldn't reach the account holder. Continue without it."}
        if call["status"] == "dialing":
            db.update_call(call["id"], status="in_progress")
        qid = db.add_question(call["id"], question)
        events[qid] = asyncio.Event()
        await notifier.send(f"📞 {call.get('company') or 'Call'} needs you:\n{question}\n\nReply here or in the app.{app_link(call['id'])}")
        return await wait_for(qid)

    @app.post("/tools/check_calvin_reply")
    async def tool_check(request: Request, x_callbot_secret: str | None = Header(None)):
        check_tool_secret(x_callbot_secret)
        call = resolve_call(await request.json())
        q = db.latest_question(call["id"]) if call else None
        if not q:
            return {"status": "no_question_pending"}
        return await wait_for(q["id"])

    # ------------------------------------------------------------------ your replies
    async def reply_from_phone(text: str):
        q = db.latest_open_question()
        if not q:
            await notifier.send("Nothing is waiting on you right now.")
            return
        deliver(q["id"], text.strip())

    @app.post("/telegram/inbound")
    async def telegram_inbound(request: Request, x_telegram_bot_api_secret_token: str | None = Header(None)):
        expected = env("TELEGRAM_WEBHOOK_SECRET")
        if not expected or x_telegram_bot_api_secret_token != expected:
            raise HTTPException(401)
        msg = (await request.json()).get("message") or {}
        if str(msg.get("chat", {}).get("id")) == env("TELEGRAM_CHAT_ID") and msg.get("text"):
            await reply_from_phone(msg["text"])
        return {"ok": True}

    @app.post("/sms/inbound")
    async def sms_inbound(request: Request, x_twilio_signature: str | None = Header(None)):
        from twilio.request_validator import RequestValidator

        form = dict(await request.form())
        url = env("PUBLIC_BASE_URL").rstrip("/") + "/sms/inbound"
        if not RequestValidator(env("TWILIO_AUTH_TOKEN")).validate(url, form, x_twilio_signature or ""):
            raise HTTPException(401)
        if form.get("From") == my_phone() and form.get("Body"):
            await reply_from_phone(form["Body"])
        return Response('<?xml version="1.0" encoding="UTF-8"?><Response/>', media_type="application/xml")

    # ------------------------------------------------------------------ after the call
    def verify_elevenlabs(raw: bytes, header: str | None):
        secret = env("ELEVENLABS_WEBHOOK_SECRET")
        if not secret or not header:
            raise HTTPException(401, "missing signature")
        try:
            parts = dict(p.split("=", 1) for p in header.split(","))
            ts, sig = parts["t"], parts["v0"]
        except (ValueError, KeyError):
            raise HTTPException(401, "malformed signature")
        if int(ts) < time.time() - 30 * 60:
            raise HTTPException(401, "stale")
        mac = hmac.new(secret.encode(), f"{ts}.{raw.decode()}".encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(mac, sig):
            raise HTTPException(401, "bad signature")

    def call_for_event(data: dict) -> dict | None:
        dyn = (data.get("conversation_initiation_client_data") or {}).get("dynamic_variables") or {}
        return resolve_call({"call_id": dyn.get("call_id"), "conversation_id": data.get("conversation_id")})

    @app.post("/webhooks/elevenlabs")
    async def elevenlabs_webhook(request: Request, background: BackgroundTasks,
                                 elevenlabs_signature: str | None = Header(None)):
        raw = await request.body()
        verify_elevenlabs(raw, elevenlabs_signature)
        event = json.loads(raw)
        data = event.get("data", {})
        call = call_for_event(data)
        if not call:
            return {"ok": True, "note": "unknown call"}
        if event.get("type") == "post_call_transcription":
            background.add_task(finalize, call["id"], data)
        elif event.get("type") == "call_initiation_failure":
            db.update_call(call["id"], status="failed", error=json.dumps(data)[:500], ended_at=time.time())
            background.add_task(notifier.send, f"❌ Call to {call.get('company')} didn't connect.{app_link(call['id'])}")
        return {"ok": True}

    finalizing: set[str] = set()

    async def finalize(cid: str, data: dict):
        call = db.get_call(cid)
        if not call or call["status"] == "done" or cid in finalizing:
            return
        finalizing.add(cid)
        try:
            transcript = [t for t in data.get("transcript", []) if t.get("message")]
            db.update_call(cid, status="done", transcript=transcript, ended_at=time.time())
            for q in db.questions_for(cid):  # release anything still waiting
                if q["answer"] is None and q["id"] in events:
                    events[q["id"]].set()
            fallback = (data.get("analysis") or {}).get("transcript_summary")
            summary = await summarize(call, transcript) or fallback or "Call ended. No summary available."
            db.update_call(cid, summary=summary)
            await notifier.send(f"✅ {call.get('company') or 'Call'} finished\n\n{summary}{app_link(cid)}")
        finally:
            finalizing.discard(cid)

    async def summarize(call: dict, transcript: list) -> str | None:
        if summarizer:
            return await summarizer(call, transcript)
        if not env("ANTHROPIC_API_KEY") or not transcript:
            return None
        try:
            import anthropic

            text = "\n".join(f"{'AGENT' if t['role'] == 'agent' else 'REP'}: {t['message']}" for t in transcript)
            b = call.get("brief") or {}
            msg = await anthropic.AsyncAnthropic().messages.create(
                model=claude_model(), max_tokens=600,
                messages=[{"role": "user", "content": (
                    f"Goal: {call.get('goal')}\nMust collect: {b.get('get_before_hanging_up')}\n\n"
                    f"Transcript:\n{text}\n\nWrite a short summary for the account holder. First line: "
                    "'Result: Done', 'Result: Partly done' or 'Result: Not done'. Then confirmation numbers, "
                    "effective dates, amounts, what they still need to do, and anything the agent agreed to "
                    "that looks wrong. Plain text, no markdown, under 120 words.")}],
            )
            return msg.content[0].text
        except Exception as e:
            print(f"summary failed: {e}")
            return None

    # ------------------------------------------------------------------ web app
    @app.get("/health")
    async def health():
        return {"ok": True}

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/")
    async def index():
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/manifest.webmanifest")
    async def manifest():
        return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")

    return app
