"""Turn "cancel my Xfinity internet" into a structured call brief, and a brief into agent variables."""
import copy

from .config import claude_model, my_name

ASK_LIVE = "ASK_LIVE"  # the agent must ask you during the call instead of having it up front

BRIEF_TOOL = {
    "name": "write_call_brief",
    "description": "Write the brief a voice agent will use on a customer service call.",
    "input_schema": {
        "type": "object",
        "properties": {
            "company": {"type": "string"},
            "phone_number": {"type": "string", "description": "E.164 if confidently known, else empty string"},
            "goal": {"type": "string", "description": "One sentence, concrete outcome"},
            "details": {
                "type": "array",
                "description": "Info the rep will probably ask for or the agent needs.",
                "items": {
                    "type": "object",
                    "properties": {
                        "key": {"type": "string", "description": "snake_case"},
                        "label": {"type": "string"},
                        "likelihood": {"type": "string", "enum": ["required", "likely", "maybe"]},
                        "sensitive": {
                            "type": "boolean",
                            "description": "True for SSN digits, PINs, passwords, card numbers, security answers",
                        },
                        "value": {"type": ["string", "null"], "description": "Null unless the user stated it"},
                        "why": {"type": "string", "description": "Short reason the rep asks for it"},
                    },
                    "required": ["key", "label", "likelihood", "sensitive", "value", "why"],
                },
            },
            "decisions": {
                "type": "array",
                "description": "Choices the user should make before the call (e.g. cancel now vs end of cycle).",
                "items": {
                    "type": "object",
                    "properties": {
                        "key": {"type": "string"},
                        "question": {"type": "string"},
                        "options": {"type": "array", "items": {"type": "string"}},
                        "default": {"type": "string"},
                    },
                    "required": ["key", "question", "options", "default"],
                },
            },
            "acceptable_outcomes": {"type": "array", "items": {"type": "string"}},
            "must_refuse": {"type": "array", "items": {"type": "string"}},
            "get_before_hanging_up": {"type": "array", "items": {"type": "string"}},
            "ivr_tips": {"type": "string", "description": "Known phone-menu shortcuts, or empty"},
            "heads_up": {
                "type": "string",
                "description": "One or two sentences for the user: what to expect on this call (hold times, retention push, equipment returns)",
            },
            "max_call_minutes": {"type": "integer"},
        },
        "required": [
            "company", "phone_number", "goal", "details", "decisions", "acceptable_outcomes",
            "must_refuse", "get_before_hanging_up", "ivr_tips", "heads_up", "max_call_minutes",
        ],
    },
}


def system_prompt() -> str:
    return f"""You prepare briefs for an AI voice agent that phones companies on behalf of {my_name()}.
Think like someone who has made this exact call many times: what the phone menu will ask, what
identity verification requires, what retention tactics the rep will use, what proof to leave with.
Rules:
- Only fill a detail's value if the user actually said it. Otherwise null.
- Mark anything secret (PINs, SSN digits, passwords, security answers, card numbers) sensitive=true.
- Never request a full SSN. If last-4 might be asked, include it as a sensitive 'maybe'.
- must_refuse always includes: new charges, plan changes or upgrades, payments, sharing info not in the brief.
- Only give a phone_number if you are confident it is the company's official customer service line.
- Keep it tight: 4 to 10 details, 0 to 3 decisions."""


def generate(task: str, phone: str | None = None) -> dict:
    import anthropic

    client = anthropic.Anthropic()
    user = f"Task: {task}" + (f"\nPhone number to call: {phone}" if phone else "")
    msg = client.messages.create(
        model=claude_model(),
        max_tokens=2500,
        system=system_prompt(),
        tools=[BRIEF_TOOL],
        tool_choice={"type": "tool", "name": "write_call_brief"},
        messages=[{"role": "user", "content": user}],
    )
    brief = dict(next(b for b in msg.content if b.type == "tool_use").input)
    if phone:
        brief["phone_number"] = phone
    for d in brief.get("details", []):
        if d.get("sensitive") and not d.get("value"):
            d["value"] = ASK_LIVE
    for dec in brief.get("decisions", []):
        dec["choice"] = dec.get("default", "")
    brief.setdefault("notes", "")
    return brief


def redact(brief: dict) -> dict:
    """Copy safe to store after dialing: sensitive values you typed are not kept."""
    b = copy.deepcopy(brief)
    for d in b.get("details", []):
        if d.get("sensitive") and d.get("value") and d["value"] != ASK_LIVE:
            d["value"] = "•••• (provided, not stored)"
    return b


def _bullets(items) -> str:
    return "\n".join(f"- {i}" for i in items if i) or "- (none)"


def to_dynamic_variables(brief: dict, call_id: str) -> dict:
    known, live = [], []
    for d in brief.get("details", []):
        v = (d.get("value") or "").strip()
        if v == ASK_LIVE:
            live.append(d["label"])
        elif v:
            known.append(f"- {d['label']}: {v}")
    decisions = [
        f"- {d['question']} -> {d.get('choice') or d.get('default', '')}" for d in brief.get("decisions", [])
    ]
    return {
        "principal_name": my_name(),
        "company": brief.get("company", ""),
        "goal": brief.get("goal", ""),
        "known_details": "\n".join(known) or "- (none)",
        "ask_live_details": ", ".join(live) or "(none)",
        "decisions": "\n".join(decisions) or "- (none)",
        "acceptable_outcomes": _bullets(brief.get("acceptable_outcomes", [])),
        "must_refuse": _bullets(brief.get("must_refuse", [])),
        "get_before_hanging_up": _bullets(brief.get("get_before_hanging_up", [])),
        "ivr_tips": brief.get("ivr_tips") or "(none known)",
        "notes": brief.get("notes") or "(none)",
        "max_call_minutes": str(brief.get("max_call_minutes") or 45),
        "call_id": call_id,
    }
