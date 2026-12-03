"""Demo mode: `python -m callbot serve --demo`. No API keys, no real calls.

A canned brief, and a scripted fake call that plays out over ~40 seconds, asks you one
question mid-call, and ends with a summary. Good for trying the app and for tests."""
import asyncio
import os
import time

import httpx

SCRIPT = [
    (2, "user", "Thank you for calling Xfinity. Para español, oprima nueve. Please tell me what you're calling about."),
    (5, "agent", "Cancel service."),
    (8, "user", "Thanks for waiting. This is Dana. Who am I speaking with?"),
    (11, "agent", "Hi Dana, I'm an AI assistant calling on behalf of Calvin, the account holder. He's authorized me to handle this. This call may be recorded. I'm calling to cancel his internet service."),
    (16, "user", "Okay. For security, can you verify the four digit PIN on the account?"),
    (19, "agent", "One moment while I check with Calvin."),
    # question is asked here; the script waits for your answer
    (None, "agent", "Thanks for waiting. The PIN is ••••."),
    (4, "user", "Got it. Before I do that, I can offer you 50% off for twelve months if you stay."),
    (8, "agent", "Thanks, but Calvin has decided. Please go ahead with the cancellation at the end of the billing cycle."),
    (13, "user", "Understood. It's cancelled effective December 31st. Your confirmation number is X F 4 4 8 2 1 7."),
    (18, "agent", "Let me read that back: X, F, 4, 4, 8, 2, 1, 7, effective December 31st. Is there equipment to return?"),
    (22, "user", "Yes, drop the modem at any Xfinity store or UPS location within 30 days."),
    (25, "agent", "Great, thank you Dana. Have a good day."),
]


def demo_brief(task: str, phone: str | None = None) -> dict:
    time.sleep(1.2)
    return {
        "company": "Xfinity",
        "phone_number": phone or "+18009346489",
        "goal": "Cancel Calvin's Xfinity internet service with no retention offers accepted.",
        "heads_up": "Expect a phone menu, a hold, then a retention push (usually a discount). Ask for a confirmation number and equipment return steps.",
        "details": [
            {"key": "account_number", "label": "Account number", "likelihood": "required", "sensitive": False, "value": None, "why": "Locates the account"},
            {"key": "service_address", "label": "Service address", "likelihood": "required", "sensitive": False, "value": None, "why": "Second identity check"},
            {"key": "phone_on_account", "label": "Phone number on the account", "likelihood": "likely", "sensitive": False, "value": None, "why": "Phone menu uses it to find you"},
            {"key": "security_pin", "label": "Security PIN", "likelihood": "likely", "sensitive": True, "value": "ASK_LIVE", "why": "Verifies you're authorized"},
            {"key": "ssn_last4", "label": "Last 4 of SSN", "likelihood": "maybe", "sensitive": True, "value": "ASK_LIVE", "why": "Backup verification"},
        ],
        "decisions": [
            {"key": "when", "question": "When should service end?", "options": ["End of billing cycle", "Immediately (prorated)"], "default": "End of billing cycle", "choice": "End of billing cycle"},
            {"key": "offers", "question": "If they offer a discount to stay?", "options": ["Decline everything", "Text me the offer first"], "default": "Decline everything", "choice": "Decline everything"},
        ],
        "acceptable_outcomes": ["Internet service cancelled with a confirmation number"],
        "must_refuse": ["New charges or fees", "Plan changes, upgrades, or downgrades", "Making any payment", "Sharing info not in this brief"],
        "get_before_hanging_up": ["Confirmation number", "Effective cancellation date", "Final bill amount", "Equipment return instructions"],
        "ivr_tips": "Saying 'cancel service' usually routes to retention.",
        "notes": "",
        "max_call_minutes": 45,
    }


async def demo_summary(call: dict, transcript: list) -> str:
    return ("Result: Done\nInternet cancelled effective Dec 31. Confirmation XF448217.\n"
            "To do: return the modem to an Xfinity store or UPS within 30 days.\n"
            "Declined a 50%-off retention offer.")


class DemoTelephony:
    def __init__(self, port: int = 8000):
        self.port = port
        self.calls: dict[str, dict] = {}

    async def dial(self, to_number: str, dyn: dict) -> dict:
        conv = f"demo_{int(time.time() * 1000)}"
        self.calls[conv] = {"status": "initiated", "transcript": [], "dyn": dyn}
        asyncio.create_task(self._run(conv))
        return {"conversation_id": conv, "call_sid": f"CA{conv}", "raw": {}}

    async def _run(self, conv: str):
        c = self.calls[conv]
        start = time.time()
        await asyncio.sleep(1.5)
        c["status"] = "in-progress"
        offset = 0.0
        for delay, role, msg in SCRIPT:
            if c["status"] == "done":
                return
            if delay is None:
                await self._ask(c)
                offset = time.time() - start
                delay = 0
            await asyncio.sleep(max(0, start + offset + delay - time.time()))
            c["transcript"].append({"role": role, "message": msg, "time_in_call_secs": int(time.time() - start)})
        await asyncio.sleep(2)
        c["status"] = "done"

    async def _ask(self, c: dict):
        body = {"question": "The rep is asking for the 4-digit security PIN on the account.",
                "call_id": c["dyn"]["call_id"], "conversation_id": None}
        headers = {"X-Callbot-Secret": os.environ.get("TOOL_SECRET", "")}
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{self.port}", timeout=60) as h:
            r = (await h.post("/tools/ask_calvin", json=body, headers=headers)).json()
            while r.get("status") == "no_reply_yet" and c["status"] != "done":
                r = (await h.post("/tools/check_calvin_reply", json=body, headers=headers)).json()

    async def conversation(self, conversation_id: str) -> dict | None:
        c = self.calls.get(conversation_id)
        return {"status": c["status"], "transcript": list(c["transcript"])} if c else None

    async def hang_up(self, call_sid: str) -> None:
        for conv, c in self.calls.items():
            if call_sid == f"CA{conv}":
                c["transcript"].append({"role": "agent", "message": "(You hung up.)"})
                c["status"] = "done"
