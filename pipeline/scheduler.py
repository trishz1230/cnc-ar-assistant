"""Scheduler / agent loop: setup -> pre-run review -> run, with two live triggers
(chatter detected, user question). Every event is recorded, including the exact Cypher,
its parameters and rows, and the exact LLM prompt."""
import json
import threading
import time
from pathlib import Path

import pandas as pd

from . import mentor
from .assist import Assist
from .kg_neo4j import KG
from .llm import LLM
from .mill import FakeMill, parse_blocks, toolpath_segments
from .ml_computer import MLComputer
from .setup import TOOLS, run_setup

ROOT = Path(__file__).resolve().parents[1]
CHATTER_KEYWORDS = ["chatter", "spindle speed", "axial depth of cut", "stickout", "workholding"]
OVERLOAD_KEYWORDS = ["spindle load", "tool breakage", "feed rate", "axial depth of cut", "tool diameter"]
WEAR_KEYWORDS = ["tool wear", "worn tool", "spindle load", "surface finish", "cutting edge"]


def _fixes(rows):
    """Corrective-action names in graph rows. In team mode Claude writes the Cypher, so column names vary;
    take any string column whose row is typed CorrectiveAction."""
    named = sorted({r.get("CorrectiveAction") or "" for r in rows} - {""}) or \
        sorted({f for r in rows for f in r.get("Fixes", [])})
    if named:
        return named
    out = []
    for r in rows:
        if "CorrectiveAction" in [v for k, v in r.items() if "type" in k.lower()]:
            name = next((v for k, v in r.items() if isinstance(v, str) and "type" not in k.lower()), None)
            if name and name not in out:
                out.append(name)
    return out


class Scheduler:
    def __init__(self, key, program, questions=(), wear=1.0, machinist_choice="lobe",
                 use_llm=True, seed=0, kg=None, on_event=None, confirm_windows=2):
        self.key, self.program = key, Path(program)
        self.questions = sorted(questions)  # [(sim_time_s, text)]
        self.wear, self.choice, self.seed = wear, machinist_choice, seed
        self.llm = LLM(enabled=use_llm)
        self.kg = kg or KG.from_env()
        self.kg.llm_enabled = self.llm.enabled
        self.on_event = on_event
        self.confirm = confirm_windows
        self.events, self.windows = [], []
        self.t, self.status, self.last_det = 0.0, None, None
        # "interactive" = AR mode: wait for cycle start, offer options, infer what the machinist did
        self.interactive = machinist_choice == "interactive"
        self.go, self.cancel, self.in_execute = threading.Event(), False, False
        if not self.interactive:
            self.go.set()
        self.assist = Assist(self)

    def emit(self, kind, **p):
        ev = {"kind": kind, "t": round(self.t, 2), **p}
        self.events.append(ev)
        if self.on_event:
            self.on_event(ev)
        return ev

    # ---------------- phases ----------------
    def run(self):
        s = run_setup(self.key)
        self.emit("setup", channel="internal", profile=s["profile"], tap_tests=s["tap_tests"],
                  tool_list=TOOLS.to_dict("records"), files=s["dir"])
        text = self.program.read_text()
        self.emit("program", channel="internal", name=self.program.stem, lines=text.splitlines(),
                  segments=toolpath_segments(parse_blocks(text)), travel_mm=s["profile"]["travel_mm"])
        # Name the failing stage instead of dying silently (the UI used to spin forever here).
        try:
            size = self.kg.prepare()
        except Exception as e:
            self.emit("error", channel="websocket:ar", stage="knowledge graph connection",
                      error=f"{type(e).__name__}: {str(e)[:300]}")
            return self
        self.emit("graph", channel="internal", graph=self.kg.name, size=size)
        try:
            self.ml = MLComputer(self.key, self.program)
            self.preflight()
        except Exception as e:
            self.emit("error", channel="websocket:ar", stage="pre-run check",
                      error=f"{type(e).__name__}: {str(e)[:300]}")
            return self
        if self.interactive:
            self.emit("ready", channel="websocket:ar")
            while not self.go.wait(0.5):
                if self.cancel:
                    return self
        if self.cancel:
            return self
        self.execute()
        self.emit("done", channel="internal")
        return self

    def preflight(self):
        pf = self.ml.preflight()
        ctx = self.llm.context(
            gcode=self.ml.gcode,
            geometry_prediction="\n".join(pf["toolpaths"]) + "\nPRE-RUN ISSUES: " + json.dumps(pf["issues"]),
            stability_analysis=json.dumps(pf["cuts"], indent=1, default=str))
        unstable = [c for c in pf["cuts"] if c["status"] == "Unstable"]
        offline = (f"Issues: {pf['issues'] or 'none'}. Unstable cuts: "
                   + (", ".join(f"line {c['line']} ({c['depth_mm']} mm at {c['rpm']:.0f} rpm)" for c in unstable) or "none"))
        review = self.llm.respond("pre-run review", ctx,
                                  "Review this G-code before it runs on this machine. List problems and options.",
                                  offline_text=offline)
        self.emit("preflight", channel="websocket:ar", parsed_tools=pf["tools"], issues=pf["issues"],
                  cuts=pf["cuts"], toolpaths=pf["toolpaths"], team_stability_csv=pf["team_stability_csv"],
                  llm_prompt=self.llm.log[-1]["user"], review=review)

    def execute(self):
        mill = FakeMill(self.key, self.program.read_text(), wear_factor=self.wear, seed=self.seed)
        self.mill, streak, active = mill, 0, False
        over, over_active, worn, worn_sent = 0, False, 0, False
        self.in_execute, held, tools = True, False, {}
        for ev in mill.run():
            if self.cancel:
                return
            self.t = ev["t"]
            if ev["type"] == "hold":
                if not held:
                    held = True
                    self.assist.on_hold()
                    self.emit("status", channel="udp:iosender", **{**self.status, "state": "Hold"})
                time.sleep(0.2)
                continue
            if held:
                held = False
                self.emit("status", channel="udp:iosender", **{**self.status, "state": "Run"})
            if ev["type"] == "status":
                tl = ev["tool"]
                if tl and tl not in tools:
                    if tools:
                        self._tool_done(tools, list(tools)[-1])
                    tools[tl] = dict(t0=ev["t"], issues=[], max_load=0)
                new = {k: ev[k] for k in ("line", "block", "pos", "tool", "rpm", "feed", "state",
                                          "spindle_override_pct", "feed_override_pct")}
                if not self.status or new["line"] != self.status["line"] or new["rpm"] != self.status["rpm"]:
                    self.emit("status", channel="udp:iosender", **new)
                asked = mill.s_prog * mill.spindle_override
                if mill.spindle_on and asked > mill.m.max_rpm and not getattr(self, "_rpm_warned", False):
                    self._rpm_warned = True
                    self.emit("rpm_limited", channel="websocket:ar", line=new["line"], programmed_rpm=round(asked),
                              actual_rpm=new["rpm"], max_rpm=mill.m.max_rpm,
                              note="spindle capped at machine max; chip load per tooth is higher than the program assumed")
                self.status = new
            elif ev["type"] == "air_cut":
                self.ml.set_air_cut(ev)
                self.emit("air_cut", channel="serial:sensors", rpm=ev["rpm"], tool=ev["tool"])
            elif ev["type"] == "window":
                r = self.ml.process(ev)
                self.last_det = r
                self.windows.append(r)
                self.emit("sensor", channel="serial:sensors->ml", block=self.status["block"], **r)
                if r["tool"] in tools:
                    tools[r["tool"]]["max_load"] = max(tools[r["tool"]]["max_load"], r["spindle_load_pct"])
                if self.interactive:
                    self._interactive(r, tools)
            if ev["type"] == "window" and not self.interactive:
                over = over + 1 if r["spindle_load_pct"] > 100 else 0
                if over >= 2 and not over_active:
                    over_active = True
                    self.on_overload(r)
                elif r["spindle_load_pct"] < 90:
                    over_active = False
                worn = worn + 1 if r["load_vs_sharp"] > 1.15 else 0
                if worn >= 5 and not worn_sent:
                    worn_sent = True
                    self.on_wear(r)
                streak = streak + 1 if r["detector"]["chatter"] else 0
                if streak >= self.confirm and not active:
                    active = True
                    if self.on_chatter(r):  # machinist changed something: re-check from scratch
                        streak, active = 0, False
                elif streak == 0 and active:
                    active = False
                    self.emit("chatter_cleared", channel="websocket:ar", line=r["line"], rpm=r["rpm"])
            while self.questions and self.questions[0][0] <= self.t:
                self.on_question(*self.questions.pop(0)[1:])
        if self.assist.issue:
            self.assist._close("job_ended", note="program finished while the problem was still open")
            if tools:
                tools[list(tools)[-1]]["issues"].append(self.assist.last_closed)
        if tools:
            self._tool_done(tools, list(tools)[-1])
        for q in self.questions:
            self.on_question(*q[1:])
        self.questions = []

    def _interactive(self, r, tools):
        a = self.assist
        if a.issue:
            a.window(r)
            if not a.issue and r["tool"] in tools:
                tools[r["tool"]]["issues"].append(a.last_closed)
            return
        c = self.__dict__.setdefault("_ia", dict(ch=0, ov=0, wo=0, wear_tools=set()))
        c["ch"] = c["ch"] + 1 if r["detector"]["chatter"] else 0
        c["ov"] = c["ov"] + 1 if r["spindle_load_pct"] > 100 else 0
        c["wo"] = c["wo"] + 1 if r["load_vs_sharp"] > 1.15 else 0
        if c["ov"] >= 2:
            c["ov"] = 0
            a.open("overload", r)
        elif c["ch"] >= self.confirm:
            c["ch"] = 0
            a.open("chatter", r, self.ml.recommend(r["tool"], r["rpm"], r["depth_mm"]))
        elif c["wo"] >= 5 and r["tool"] not in c["wear_tools"]:
            c["wear_tools"].add(r["tool"])
            a.open("wear", r)

    def _tool_done(self, tools, tool):
        d = tools[tool]
        iss = d["issues"]
        self.emit("tool_done", channel="websocket:ar", tool=tool, seconds=round(self.t - d["t0"]),
                  max_load_pct=round(d["max_load"]), issues=[dict(kind=i["failure_mode"], outcome=i["outcome"], did=i.get("did"))
                                                            for i in iss])

    # ---------------- triggers ----------------
    def on_chatter(self, r):
        rec = self.ml.recommend(r["tool"], r["rpm"], r["depth_mm"])
        if rec.get("stable_now"):
            rec["disagreement"] = ("live detector says chatter but the tap-test curve predicts stable here; "
                                   "the tap test may be off, so reduce depth instead of trusting the lobe")
            rec["deep_enough_lobe_rpm"] = None
        kg = self.kg.query_like_team("How do I fix chatter?", CHATTER_KEYWORDS)
        ctx = self.llm.context(gcode=self.status["block"], iosender_info=json.dumps(self.status, default=str),
                               chatter_detection=json.dumps(r["detector"], default=str), stability_analysis=json.dumps(rec, default=str))
        offline = (f"Chatter detected (probability {r['detector']['probability']}). Graph fixes: {_fixes(kg['rows'])}. "
                   f"Stability: move to {rec.get('deep_enough_lobe_rpm')} rpm or reduce depth to "
                   f"{rec.get('reduce_depth_to_mm')} mm.")
        msg = self.llm.respond("chatter notification", ctx,
                               "The live detector just flagged chatter. Tell the machinist what is happening and the options.",
                               kg_rows=kg["rows"], offline_text=offline)
        self.emit("chatter_alert", channel="websocket:ar", line=r["line"], rpm=r["rpm"], depth_mm=r["depth_mm"],
                  detector=r["detector"], truth_chatter=r["truth_chatter"], recommendation=rec,
                  kg_steps=kg["steps"], llm_prompt=self.llm.log[-1]["user"], message=msg)
        target = rec.get("deep_enough_lobe_rpm")
        if self.choice == "lobe" and target:
            self.mill.command("spindle_override", target / self.mill.s_prog)
            self.emit("machinist_action", channel="udp:iosender", action=f"spindle override to {target} rpm",
                      override_pct=round(100 * target / self.mill.s_prog))
            return True
        elif self.choice == "lobe":
            self.emit("machinist_action", channel="websocket:ar", action="no stable lobe deep enough within "
                      f"max rpm (or curve disagrees with live data); machinist must reduce depth to {rec.get('reduce_depth_to_mm')} mm (program edit)")

    def _alert(self, kind, r, question, keywords, task, offline):
        kg = self.kg.query_like_team(question, keywords)
        ctx = self.llm.context(gcode=self.status["block"], iosender_info=json.dumps(self.status, default=str),
                               chatter_detection=json.dumps(r["detector"], default=str))
        msg = self.llm.respond(kind.replace("_", " "), ctx, task, kg_rows=kg["rows"],
                               offline_text=offline + f" Graph: {_fixes(kg['rows']) or len(kg['rows'])}.")
        return self.emit(kind, channel="websocket:ar", line=r["line"], rpm=r["rpm"], depth_mm=r["depth_mm"],
                         tool=r["tool"], spindle_load_pct=r["spindle_load_pct"], load_vs_sharp=r["load_vs_sharp"],
                         kg_steps=kg["steps"], llm_prompt=self.llm.log[-1]["user"], message=msg)

    def on_overload(self, r):
        self._alert("overload_alert", r, "How do I fix spindle overload?", OVERLOAD_KEYWORDS,
                    f"Spindle load is {r['spindle_load_pct']}% of the rated power with tool {r['tool']}. "
                    "Tell the machinist what is happening and the options.",
                    f"Spindle overload: {r['spindle_load_pct']}% of rated power. Reduce feed or depth.")
        self.mill.command("feed_override", 0.6)
        self.emit("machinist_action", channel="udp:iosender", action="feed override to 60% to bring spindle load down",
                  feed_override_pct=60)

    def on_wear(self, r):
        self._alert("wear_alert", r, "How do I know if the tool is worn?", WEAR_KEYWORDS,
                    f"Spindle power is {r['load_vs_sharp']}x what a sharp {r['tool']} should need for this cut. "
                    "Tell the machinist what this suggests and the options.",
                    f"Tool wear suspected: power {r['load_vs_sharp']}x the sharp-tool estimate. Inspect / replace the tool.")
        self.emit("machinist_action", channel="websocket:ar", action=f"machinist will replace {r['tool']} after this operation")

    def on_question(self, text, brief=False):
        # Preferred path: the mentor repo's own manager -> query_kg -> stability -> synth,
        # with the mentor code's env config. Only when that is fully configured; otherwise
        # the labelled fallback below runs (offline tests, missing keys).
        ok, why = mentor.ready()
        if ok:
            cur = self.last_det or {}
            det = cur.get("detector", {})
            s_arr, a_arr = self.ml.curves.get(cur.get("tool"), ([], []))
            payload = {
                "question": text,
                "GCode Parser": {"raw_gcode": self.ml.gcode},
                "IO Sender": {"machine_state": (self.status or {}).get("state", "Unknown"),
                              "active_alarms": [], "current_tool": cur.get("tool", "Unknown"),
                              "live_metrics": {"current_rpm": cur.get("rpm", 0),
                                               "feed_rate": cur.get("feed", 0),
                                               "spindle_load": cur.get("spindle_load_pct", 0)}},
                "Chatter Detection": {"status": "Chatter Detected" if det.get("chatter") else "No chatter",
                                      "dominant_frequency_hz": det.get("chatter_hz"),
                                      "severity": "High" if det.get("chatter") else "Low"},
                "Stability Analysis": {"current_adoc": cur.get("depth_mm", 0),
                                       "lobe_speeds": [float(x) for x in s_arr],
                                       "lobe_adocs": [float(x) for x in a_arr]},
            }
            try:
                q = text + ("\n\n(Answer in at most 3 short sentences; it is shown and read aloud on an AR headset.)" if brief else "")
                res = mentor.ask(q, payload, extra_context=getattr(self, "ui_context", ""))
                return self.emit("answer", channel="websocket:ar", question=text,
                                 keywords=dict(source="mentor LLM_manager.process_query", routing=res["routing"]),
                                 kg_steps=[], kg_rows=res["kg_rows"], llm_prompt=res["prompt"],
                                 engine=res["engine"], answer=res["answer"])
            except Exception as e:
                self.emit("answer", channel="internal", question=text, engine="mentor path failed, fell back",
                          error=f"{type(e).__name__}: {str(e)[:200]}")
        kw = self.llm.keywords(text)
        kg = self.kg.query_like_team(kw["Subquery"], kw["Keywords"])
        cur = self.last_det
        rec = self.ml.recommend(cur["tool"], cur["rpm"], cur["depth_mm"]) if cur else None
        ctx = self.llm.context(gcode=self.ml.gcode, iosender_info=json.dumps(self.status, default=str),
                               chatter_detection=json.dumps(cur["detector"], default=str) if cur else None,
                               stability_analysis=json.dumps(rec, default=str) if rec else None)
        if getattr(self, "ui_context", ""):
            ctx += "\n\n=== CURRENT INTERFACE STATE ===\n" + self.ui_context
        offline = (f"Graph results: {kg['rows'] or 'nothing found in the graph for ' + str(kw['Keywords'])}."
                   + (f" Current cut: {rec}" if rec else ""))
        q = text + ("\n\n(Answer in at most 3 short sentences; it is shown and read aloud on an AR headset.)" if brief else "")
        ans = self.llm.respond("user question", ctx, q, kg_rows=kg["rows"], offline_text=offline)
        self.emit("answer", channel="websocket:ar", question=text, keywords=kw, kg_steps=kg["steps"],
                  kg_rows=kg["rows"], llm_prompt=self.llm.log[-1]["user"], answer=ans)

    # ---------------- output ----------------
    def save(self, out_dir):
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / "events.json").write_text(json.dumps(self.events, indent=1, default=str))
        (out / "graph_queries.json").write_text(json.dumps(self.kg.log, indent=1, default=str))
        (out / "llm_calls.json").write_text(json.dumps(self.llm.log, indent=1, default=str))
        pd.DataFrame([{**{k: v for k, v in w.items() if k != "detector"}, **w["detector"]["evidence"],
                       "p_chatter": w["detector"]["probability"], "detected": w["detector"]["chatter"]}
                      for w in self.windows]).to_csv(out / "sensor_windows.csv", index=False)
        return out
