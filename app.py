"""
TDS P2 overnight agent (Render + Gemini free tier).
Secrets (set as Render environment variables, never in code):
  TG_API_ID, TG_API_HASH, TG_SESSION, GEMINI_API_KEY
Optional: GEMINI_MODEL
"""
import os, re, asyncio, threading, logging, traceback, hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from telethon import TelegramClient, events
from telethon.sessions import StringSession
from google import genai
from google.genai import types

logging.basicConfig(level=logging.WARNING)

BOT = "tdsiitmbot"
MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
MAX_RETRIES = 2

tg = TelegramClient(StringSession(os.environ["TG_SESSION"]),
                    int(os.environ["TG_API_ID"]), os.environ["TG_API_HASH"])
ai = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

SYSTEM = ("You solve short quiz tasks posted by a course bot. Use code execution "
          "for any calculation. A git blob hash of file content is "
          "sha1(b'blob ' + str(len(data)).encode() + b'\\0' + data).hexdigest(), "
          "where data is the exact bytes (respect 'no trailing newline'). "
          "Reply with ONLY the final answer text, exactly in the format the "
          "question asks for. No explanation, no quotes, no code fences.")

def local_git_hash(text: str):
    """If the task asks for a git blob hash of a given line, compute it exactly."""
    if not re.search(r"git\s+hash-object|git\s+blob\s+hash", text, re.I):
        return None
    m = re.search(r"newline\)?\s*:\s*\n\s*\n([^\n]+)", text, re.I)
    if not m:
        return None
    line = m.group(1).rstrip("\r")
    data = line.encode("utf-8")
    if not re.search(r"no trailing newline|without a newline|without newline", text, re.I):
        data += b"\n"
    return hashlib.sha1(b"blob %d\x00" % len(data) + data).hexdigest()

def solve(question: str, feedback: str = "") -> str:
    h = local_git_hash(question)
    if h:
        return h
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
    print("[bot msg]", text[:150].replace("\n", " "), flush=True)
    try:
        m = re.search(r"/answer\s+(\S+)\s+\S+", text)
        if m and "Reply to this message to submit" in text:
            if m.group(1).lower().startswith(("participation", "attendance", "split")):
                return  # leave these for me to do by hand
            pending[event.id] = [m.group(1), text, 0]
            await submit(event.id, event)
            return
        if re.search(r"Send\s+/test_agent\s+HASH", text):
            ans = (await asyncio.to_thread(solve, text)).strip().strip("`")
            if ans:
                await tg.send_message(BOT, f"/test_agent {ans}")
                print(f"[test_agent] sent {ans[:60]}", flush=True)
            else:
                print("[test_agent] empty answer from model", flush=True)
            return
        if text.startswith("Incorrect") and pending:
            mid = max(pending)
            if pending[mid][2] <= MAX_RETRIES:
                msg = await tg.get_messages(BOT, ids=mid)
                await submit(mid, msg, feedback=text)
    except Exception:
        print("[error]", traceback.format_exc(), flush=True)

async def submit(mid, msg, feedback=""):
    key, q, n = pending[mid]
    answer = (await asyncio.to_thread(solve, q, feedback)).strip().strip("`")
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
    me = await tg.get_me()
    print("Agent running as", me.first_name, flush=True)
    await tg.run_until_disconnected()

asyncio.run(main())
