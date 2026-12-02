"""Live demo: web page standing in for the iPad / Apple Vision Pro. python server.py [--no-llm]
Open http://localhost:8080 . The simulation streams events over a websocket."""
import asyncio
import os
import json
import sys
import threading
import time
from pathlib import Path

from aiohttp import web

from pipeline import mentor
from pipeline.kg_neo4j import KG
from pipeline.scheduler import Scheduler

ROOT = Path(__file__).resolve().parent
USE_LLM = "--no-llm" not in sys.argv
clients, state = set(), {"sched": None, "running": False, "run_id": 0, "wear": 1.0}


class Superseded(Exception):
    """Raised inside an old run's event callback when a newer run was started, to stop that thread."""
LOOP = None
KGX = (KG.real(mode="fixed" if "--fixed" in sys.argv else None) if "--real-graph" in sys.argv
       else KG())


def push(ev, run_id=None):
    if run_id is not None and run_id != state["run_id"]:
        raise Superseded
    data = json.dumps({k: v for k, v in ev.items()}, default=str)
    for ws in list(clients):
        asyncio.run_coroutine_threadsafe(ws.send_str(data), LOOP)
    if ev["kind"] in ("sensor", "status"):  # pace by simulated machine time (1x = real time)
        dt = ev["t"] - state.get("last_t", ev["t"])
        state["last_t"] = ev["t"]
        if dt > 0:
            time.sleep(min(dt, 5) / state.get("speed", 1.0))


def run_sim(machine, program, wear, run_id, ar=False):
    state["running"] = True
    try:
        s = Scheduler(machine, ROOT / "programs" / f"{program}.nc", kg=KGX, wear=wear, use_llm=USE_LLM,
                      machinist_choice="interactive" if ar else "lobe", on_event=lambda ev: push(ev, run_id))
        state["sched"] = s
        s.run()
        s.save(ROOT / "runs" / f"live_{'ar_' if ar else ''}{machine}_{program}")
    except Superseded:
        pass
    finally:
        if run_id == state["run_id"]:
            state["running"] = False


DEMO_KEY = os.environ.get("DEMO_KEY")  # set when the demo is shared publicly: link must carry ?key=...
LIMITS = {"/ask": 40, "/start": 80}  # max calls per hour when shared
calls = {k: [] for k in LIMITS}


@web.middleware
async def gate(req, handler):
    if DEMO_KEY and req.path != "/healthz":
        if req.query.get("key") != DEMO_KEY and req.cookies.get("demo_key") != DEMO_KEY:
            return web.Response(status=403, text="This demo needs the full link (with ?key=...).")
        if req.path in LIMITS:
            now = time.time()
            calls[req.path] = [t for t in calls[req.path] if now - t < 3600] + [now]
            if len(calls[req.path]) > LIMITS[req.path]:
                return web.json_response({"ok": False, "error": "hourly demo limit reached, try later"}, status=429)
    resp = await handler(req)
    if DEMO_KEY and req.query.get("key") == DEMO_KEY and isinstance(resp, web.StreamResponse) and not resp.prepared:
        resp.set_cookie("demo_key", DEMO_KEY, max_age=30 * 86400, httponly=True, secure=True, samesite="Lax")
    return resp


async def index(_):
    return web.FileResponse(ROOT / "ui" / "index.html")


async def ar_page(_):
    return web.FileResponse(ROOT / "ui" / "ar.html")


async def healthz(_):
    return web.Response(text="ok")


async def engine_status(_):
    return web.json_response(mentor.status_report())


async def console_page(_):
    return web.FileResponse(ROOT / "ui" / "console.html")


async def simcfg(req):
    """Settings for the stand-in machine (console page): tool wear for the next run."""
    if "wear" in req.query:
        state["wear"] = float(req.query["wear"])
    return web.json_response({"ok": True, "wear": state["wear"], "speed": state.get("speed", 1.0)})


async def ws_handler(req):
    ws = web.WebSocketResponse()
    await ws.prepare(req)
    clients.add(ws)
    async for _ in ws:
        pass
    clients.discard(ws)
    return ws


async def start(req):
    # starting a new run (e.g. another machine) stops the current one at its next event
    state["run_id"] += 1
    old = state["sched"]
    if old:  # release an old run that is waiting for cycle start or sitting in feed hold
        old.cancel = True
        old.go.set()
        if getattr(old, "mill", None):
            old.mill.hold = False
    q = req.query
    state["speed"], state["last_t"] = float(q.get("speed", state.get("speed", 1.0))), 0.0
    threading.Thread(target=run_sim, args=(q.get("machine", "A"), q.get("program", "demo_slots"),
                                           float(q.get("wear", state["wear"])), state["run_id"], q.get("mode") == "ar"),
                     daemon=True).start()
    return web.json_response({"ok": True})


async def speed(req):
    state["speed"] = float(req.query.get("x", 1.0))
    return web.json_response({"ok": True})


async def ask(req):
    raw = (await req.text()).strip()
    text, ui_context = raw, ""
    if raw.startswith("{"):
        try:
            body = json.loads(raw)
            text, ui_context = str(body.get("text", "")).strip(), str(body.get("ui", ""))
        except Exception:
            pass
    brief = req.query.get("brief") == "1"
    if not text:
        return web.json_response({"ok": False, "error": "ask a question first"}, status=400)
    s = state["sched"]
    # No job context yet (or it is still loading): answer directly with the actual
    # Claude-backed mentor engine. A selected/running program is not required.
    if not s or not getattr(s, "ml", None):
        ok, why = mentor.ready()
        if not ok:
            return web.json_response({"ok": False, "error": f"AI assistant is not available right now: {why}"}, status=503)
        q = text + ("\n\n(Answer in at most 3 short sentences; it is shown and read aloud on an AR headset.)" if brief else "")
        try:
            result = await asyncio.get_running_loop().run_in_executor(
                None, lambda: mentor.ask_general(q, ui_context=ui_context))
        except Exception as e:
            return web.json_response({"ok": False, "error": f"ask failed: {type(e).__name__}: {str(e)[:240]}"}, status=503)
        return web.json_response({"ok": True, "answer": result["answer"], "engine": result["engine"],
                                  "kg_rows": len(result.get("kg_rows") or [])})
    busy = state["running"] and s.in_execute and not (s.mill.hold if getattr(s, "mill", None) else False)
    s.ui_context = ui_context
    try:
        if busy:
            s.questions.append((0.0, text, brief))  # picked up at the next machine event
        else:
            await asyncio.get_running_loop().run_in_executor(None, s.on_question, text, brief)
    except Exception as e:
        return web.json_response({"ok": False, "error": f"ask failed: {type(e).__name__}: {str(e)[:200]}"}, status=503)
    return web.json_response({"ok": True})


def _sched():
    s = state["sched"]
    if not s:
        raise web.HTTPConflict(text="start a run first")
    return s


async def go(_):
    _sched().go.set()  # cycle start
    return web.json_response({"ok": True})


async def choose(req):
    ok = _sched().assist.choose(req.query["issue"], req.query["option"])
    return web.json_response({"ok": ok})


MACHINE_CMDS = {"spindle_override", "feed_override", "z_lift", "feed_hold", "resume", "fresh_tool"}


async def machine(req):
    """Simulated machine panel (the machinist's hands on the real machine). The AR system is NOT told about
    these; it has to notice the change in the machine data."""
    s, cmd = _sched(), req.query.get("cmd")
    if cmd not in MACHINE_CMDS or not getattr(s, "mill", None):
        return web.json_response({"ok": False, "error": "unknown command or machine not running"})
    s.mill.command(cmd, req.query.get("value"))
    return web.json_response({"ok": True})


async def main():
    global LOOP
    LOOP = asyncio.get_running_loop()
    app = web.Application(middlewares=[gate])
    app.add_routes([web.get("/", index), web.get("/ws", ws_handler), web.get("/start", start), web.get("/speed", speed), web.post("/ask", ask),
                    web.get("/ar", ar_page), web.get("/go", go), web.get("/choose", choose), web.get("/machine", machine),
                    web.get("/console", console_page), web.get("/simcfg", simcfg), web.get("/healthz", healthz),
                    web.get("/engine_status", engine_status)])
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else int(os.environ.get("PORT", 8080))
    await web.TCPSite(runner, "0.0.0.0", port).start()
    print(f"serving on http://localhost:{port}  (LLM:", "on" if USE_LLM else "off", ")")
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
