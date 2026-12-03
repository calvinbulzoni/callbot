# callbot

A mobile web app that makes the phone calls you don't want to make.

1. **New call**: "Cancel my Xfinity internet." Claude preps the call: what they'll ask for, the decisions you need to make, what the agent will refuse, and what it must get before hanging up.
2. **Fill in what you know.** Secrets (PIN, SSN digits) default to "ask me during the call" and are never saved.
3. **Place the call** or **rehearse** (it calls your phone and you play the rep).
4. **Watch it live.** The transcript streams in. When the rep asks something the agent doesn't know, your phone buzzes (Telegram) and a card pops up in the app. Answer, tap *Transfer me*, or *Hang up*.
5. **Summary**: result, confirmation number, dates, and anything you still need to do.

Runs on your laptop. ngrok gives it a public HTTPS address so your phone, ElevenLabs, and Telegram can reach it. A passcode guards the app.

```
phone (web app) ─┐
Telegram ────────┼──► ngrok ──► your laptop: python -m callbot serve ──► Claude (briefs, summaries)
ElevenLabs ──────┘                         │                            
   ▲                                       └──► ElevenLabs outbound call ──► Twilio ──► the company
   └── agent calls /tools/ask_calvin mid-call; post-call webhook when done
```

## Try it in 1 minute (no accounts needed)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m callbot serve --demo
```

Open http://localhost:8000, passcode `demo`. You get a canned brief and a scripted fake call that asks you for a PIN halfway through. Nothing is dialed.

## Real setup (about 45 minutes)

1. **`.env`**: `cp .env.example .env`, then fill it in as you go.
2. **ngrok**: create a free account and claim your free static domain, so the URL doesn't change every restart. Put it in `PUBLIC_BASE_URL`.
   ```bash
   ngrok http --url=your-name.ngrok-free.app 8000
   ```
3. **Twilio**: buy a voice-capable number. Copy the Account SID and Auth Token (the app's *Hang up now* button uses them).
4. **ElevenLabs**
   - Phone Numbers → import the Twilio number. Copy its ID into `ELEVENLABS_PHONE_NUMBER_ID`.
   - Create an agent and paste `agent/system_prompt.md` as its prompt. **Leave the first message empty** so it lets the phone menu talk first.
   - Enable system tools: `play_keypad_touch_tone`, `transfer_to_number` (your cell only), `end_call`, `voicemail_detection`.
   - Add the two webhook tools described in `agent/tools.json`: header `X-Callbot-Secret` = your `TOOL_SECRET`, and body params `call_id` (from the dynamic variable `call_id`), `conversation_id` (`system__conversation_id`), and `question` (from the LLM, ask tool only).
   - Raise **max conversation duration** to 45 to 60 min and lengthen or turn off any **end call on silence** timeout, or long holds will kill the call.
   - Agents settings → post-call webhook → `https://your-name.ngrok-free.app/webhooks/elevenlabs` with HMAC. Secret goes in `ELEVENLABS_WEBHOOK_SECRET`. (If you skip this, the app still finishes calls by polling. The webhook is just faster.)
5. **Telegram**: @BotFather → `/newbot` → token in `.env`. Message your bot once, then:
   ```bash
   python -m callbot telegram-setup   # prints your chat ID → put in TELEGRAM_CHAT_ID
   python -m callbot telegram-setup   # registers the webhook
   ```
6. **Run**: `python -m callbot serve`, open your ngrok URL on your phone, and add it to your home screen (Share → Add to Home Screen) so it opens like an app.

## Testing order

1. `--demo` mode: click through everything.
2. A real brief (needs only `ANTHROPIC_API_KEY`): check that the questions make sense.
3. ElevenLabs dashboard "test agent": talk to it in the browser and tune the prompt.
4. **Rehearsal** toggle: it calls your cell. Play a tough rep: phone menu, hold music, ask for a PIN, push a discount, say "account holder only."
5. A harmless real call, like asking a store for holiday hours.
6. The real thing.

`python -m pytest tests -q` runs the backend tests (no keys or network needed).

## Notes

- **Cost**: ElevenLabs and Twilio both bill per minute, hold time included.
- **Disclosure**: the agent says it's an AI assistant and that the call may be recorded. Illinois requires every party's consent to record, so keep that line.
- **Secrets**: sensitive fields you type stay in your browser until you dial, go to the agent for that call only, and are stored as `•••• (provided, not stored)`.
- **Data**: everything lives in `data/callbot.db` on your laptop.

## Code map

| Path | What |
|---|---|
| `callbot/server.py` | All routes: app API, agent tools, Telegram/SMS replies, post-call webhook |
| `callbot/brief.py` | Claude → call brief; brief → agent variables; redaction |
| `callbot/telephony.py` | ElevenLabs outbound call + live status, Twilio hang-up |
| `callbot/db.py` | SQLite (calls, questions) |
| `callbot/notify.py` | Telegram / SMS / console pings |
| `callbot/demo.py` | Fake brief + scripted call for `--demo` |
| `callbot/static/` | The mobile web app (plain HTML/CSS/JS, no build step) |
| `agent/` | ElevenLabs agent prompt + tool config |
