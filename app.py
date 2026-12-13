"""
TDS P2 overnight agent (Hugging Face Spaces + Gemini free tier).
Secrets (set as Space secrets, never in code):
  TG_API_ID, TG_API_HASH, TG_SESSION, GEMINI_API_KEY
Optional: GEMINI_MODEL
"""
import os, re, asyncio, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from telethon import TelegramClient, events
from telethon.sessions import StringSession
from google import genai
from google.genai import types

BOT = "tdsiitmbot"
MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
MAX_RETRIES = 2

tg = TelegramClient(StringSession(os.environ["TG_SESSION"]),
                    int(os.environ["TG_API_ID"]), os.environ["TG_API_HASH"])
ai = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

SYSTEM = ("You solve short quiz tasks posted by a course bot. Use code execution "
          "for any calculation. Reply with ONLY the final answer text, exactly in "
          "the format the question asks for. No explanation.")

def solve(question: str, feedback: str = "") -> str:
    prompt = SYSTEM + "\n\n" + question
    if feedback:
        prompt += f"\n\nYour previous attempt was wrong ({feedback}). Try again."
    resp = ai.models.generate_content(
        model=MODEL, contents=prompt,
        config=types.GenerateContentConfig(
            tools=[types.Tool(code_execution=types.ToolCodeExecution())]))
    parts = resp.candidates[0].content.parts if resp.candidates else []
    texts = [p.text for p in parts if getattr(p, "text", None)]
    return texts[-1].strip() if texts else ""

pending = {}  # question msg id -> [key, question, attempts]

@tg.on(events.NewMessage(chats=BOT))
async def on_bot(event):
    text = event.raw_text or ""
    m = re.search(r"/answer\s+(\S+)\s+ANSWER", text)
    if m and "Reply to this message to submit" in text:
        prev = await tg.get_messages(BOT, limit=3)
        question = "\n\n".join(p.raw_text for p in reversed(prev) if p.raw_text)
        pending[event.id] = [m.group(1), question, 0]
        await submit(event.id, event)
        return
    if text.startswith("Incorrect") and pending:
        mid = max(pending)
        if pending[mid][2] <= MAX_RETRIES:
            msg = await tg.get_messages(BOT, ids=mid)
            await submit(mid, msg, feedback=text)

async def submit(mid, msg, feedback=""):
    key, q, n = pending[mid]
    answer = await asyncio.to_thread(solve, q, feedback)
    if not answer:
        return
    pending[mid][2] = n + 1
    await msg.reply(f"/answer {key} {answer}")
    print(f"[{key}] attempt {n+1}: {answer[:80]}", flush=True)

@tg.on(events.NewMessage(func=lambda e: e.is_group))
async def on_group(event):
    print("[group]", (event.raw_text or "")[:120], flush=True)  # placeholder

class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"agent alive")
    def log_message(self, *a): pass

def serve():
    HTTPServer(("0.0.0.0", int(os.environ.get("PORT", 7860))), H).serve_forever()

async def main():
    threading.Thread(target=serve, daemon=True).start()
    await tg.start()
    print("Agent running", flush=True)
    await tg.run_until_disconnected()

asyncio.run(main())
