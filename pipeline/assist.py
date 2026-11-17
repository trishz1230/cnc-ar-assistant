"""Interactive (AR) mode: the machinist picks an option, or does something else on the machine.
The system infers what was actually done from machine data (spindle/feed override, Z, hold, tool swap),
keeps monitoring until the problem is gone or comes back, and logs every outcome as a PROPOSED
knowledge-graph update (file only; the Aura graph is never written). Simulator-only addition, not team code."""
import json
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FB_JSONL, FB_CYPHER = ROOT / "results" / "kg_feedback.jsonl", ROOT / "results" / "kg_feedback_proposed.cypher"

FAILURE_MODE = {"chatter": "Chatter", "overload": "Spindle Overload", "wear": "Excessive Tool Wear"}
FM_IN_GRAPH = {"Chatter", "Excessive Tool Wear"}  # checked read-only on the real graph
# what the machinist actually did -> the graph's CorrectiveAction node for it
ACTION_NODE = {("change_rpm", "up"): "Increase Spindle Speed", ("change_rpm", "down"): "Decrease Spindle Speed",
               ("lower_feed", None): "Lower Feed Rate", ("raise_feed", None): "Increase Feed Rate",
               ("reduce_depth", None): "Reduce Axial Depth Of Cut", ("fresh_tool", None): "Change Cutter",
               ("pause", None): "Feed Hold"}
ACTION_NODE_IN_GRAPH = {"Increase Spindle Speed", "Decrease Spindle Speed", "Lower Feed Rate",
                        "Reduce Axial Depth Of Cut", "Change Cutter", "Feed Hold"}
SAFETY = re.compile(r"coolant|feed hold|stop|inspect", re.I)  # safety steps stored as fixes (graph test C1)
OK = {"chatter": lambda r: not r["detector"]["chatter"],
      "overload": lambda r: r["spindle_load_pct"] < 95,
      "wear": lambda r: r["load_vs_sharp"] < 1.1}
CLEAN_TO_RESOLVE, BAD_TO_FAIL, REMIND_AFTER = 2, 4, 6


def categorize(name):
    n = name.lower()
    if "spindle speed" in n or "rpm" in n:
        return "change_rpm", ("down" if re.search(r"decrease|reduce|lower", n) else "up")
    if "depth" in n or "stepover" in n:
        return "reduce_depth", None
    if "feed" in n or "chip load" in n:
        return "lower_feed", None
    if re.search(r"stick ?out|overhang|shorter", n):
        return "shorten_stickout", None
    if re.search(r"cutter|tool change|new tool|replace", n):
        return "fresh_tool", None
    return "other", None


def describe(acts):
    return ", ".join(a["text"] for a in acts)


class Assist:
    def __init__(self, sched):
        self.s = sched
        self.issue, self.n, self.log, self.prev_snap = None, 0, [], None
        self.last_closed = None

    # ---------- machine state the AR system can see (ioSender status + spindle power), never the click ----------
    def snap(self):
        m = self.s.mill
        return dict(rpm=round(m.rpm), so=round(m.spindle_override, 3), fo=round(m.feed_override, 3),
                    lift=round(m.z_lift, 3), wear=round(m.wear, 3),
                    held=bool(self.issue and self.issue.get("paused")))

    def diff(self, base, now):
        acts = []
        if abs(now["so"] - base["so"]) >= 0.03:
            d = "up" if now["so"] > base["so"] else "down"
            acts.append(dict(cat="change_rpm", dir=d, text=f"spindle {base['rpm']} -> {now['rpm']} rpm"))
        if now["fo"] - base["fo"] <= -0.05:
            acts.append(dict(cat="lower_feed", dir=None, text=f"feed override {round(base['fo']*100)}% -> {round(now['fo']*100)}%"))
        elif now["fo"] - base["fo"] >= 0.05:
            acts.append(dict(cat="raise_feed", dir=None, text=f"feed override {round(base['fo']*100)}% -> {round(now['fo']*100)}%"))
        if now["lift"] - base["lift"] >= 0.1:
            acts.append(dict(cat="reduce_depth", dir=None, text=f"Z raised {round(now['lift'] - base['lift'], 2)} mm (less depth)"))
        if now["wear"] < base["wear"] - 0.05:
            acts.append(dict(cat="fresh_tool", dir=None, text="tool swapped for a fresh one"))
        if now["held"] and not base["held"]:
            acts.append(dict(cat="pause", dir=None, text="machine paused (feed hold)"))
        return acts

    # ---------- options ----------
    def options(self, kind, r, rec, fixes):
        o = []
        if kind == "chatter":
            tgt = rec.get("deep_enough_lobe_rpm") if rec.get("available") else None
            if tgt:
                pct = round(100 * tgt / self.s.mill.s_prog)
                o.append(dict(label=f"Spindle to {tgt} rpm", cat="change_rpm", dir="up" if tgt > r["rpm"] else "down",
                              steps=[f"Turn the spindle override to {pct}%.", "Keep the feed the same."],
                              why=f"Tap-test curve: {tgt} rpm is stable to {rec['deep_enough_lobe_max_depth_mm']} mm here.",
                              source="stability lobe (tap test)"))
            if rec.get("available"):
                d = rec["reduce_depth_to_mm"]
                o.append(dict(label=f"Cut depth to {d} mm", cat="reduce_depth", dir=None,
                              steps=[f"Raise Z by {round(max(r['depth_mm'] - d, 0.1), 2)} mm (work offset),",
                                     "or edit the program depth and re-run this pass."],
                              why=f"At {r['rpm']} rpm the curve is stable only to {rec['depth_limit_here_mm']} mm.",
                              source="stability lobe (tap test)"))
            else:
                o.append(dict(label="Cut depth by half", cat="reduce_depth", dir=None,
                              steps=[f"Raise Z by {round(r['depth_mm'] / 2, 2)} mm (work offset).", "Tap test this tool after the job."],
                              why=f"{r['tool']} has no tap test, so there is no stable speed to suggest.", source="rule of thumb"))
        elif kind == "overload":
            o.append(dict(label="Feed to 60%", cat="lower_feed", dir=None, steps=["Turn the feed override to 60%."],
                          why=f"Spindle load is {r['spindle_load_pct']}% of rated power; cutting power scales with feed.",
                          source="spindle power estimate"))
            o.append(dict(label="Less depth", cat="reduce_depth", dir=None, steps=["Raise Z (work offset) or take two passes."],
                          why="Power also scales with depth of cut.", source="spindle power estimate"))
        elif kind == "wear":
            o.append(dict(label="Swap tool now", cat="fresh_tool", dir=None,
                          steps=["Press Feed hold.", f"Replace {r['tool']} with a sharp one, touch off.", "Resume."],
                          why=f"Spindle power is {r['load_vs_sharp']}x a sharp tool's.", source="spindle power vs sharp-tool estimate"))
            o.append(dict(label="Swap after this op", cat="defer", dir=None, steps=["Finish this operation, then replace the tool."],
                          why="Wear is gradual; finishing the op is usually safe.", source="rule of thumb"))
        have = {(x["cat"], x["dir"]) for x in o}
        for f in fixes:
            if SAFETY.search(f):
                continue
            cat, d = categorize(f)
            for x in o:
                if (x["cat"], x["dir"]) == (cat, d):
                    x.setdefault("graph", []).append(f)
            if (cat, d) not in have:
                have.add((cat, d))
                steps = {"lower_feed": ["Turn the feed override down (e.g. 70%)."],
                         "change_rpm": [f"Turn the spindle override {'up' if d == 'up' else 'down'}."],
                         "reduce_depth": ["Raise Z (work offset) or edit the program depth."],
                         "shorten_stickout": ["Feed hold, re-hold the tool shorter, touch off, resume."],
                         "fresh_tool": ["Feed hold, replace the tool, resume."]}.get(cat, ["Feed hold, then make the change."])
                o.append(dict(label=f, cat=cat, dir=d, steps=steps, why="Listed as a fix in the knowledge graph.",
                              source="knowledge graph", graph=[f]))
        for i, x in enumerate(o):
            x["id"] = str(i + 1)
        return o

    # ---------- life cycle ----------
    def open(self, kind, r, rec=None):
        self.n += 1
        mill = self.s.mill
        head = {"chatter": f"Chatter on line {r['line']}", "overload": f"Spindle overload {r['spindle_load_pct']}%",
                "wear": f"{r['tool']} looks worn"}[kind]
        self.issue = iss = dict(id=self.n, kind=kind, line=r["line"], tool=r["tool"], rpm=r["rpm"], depth_mm=r["depth_mm"],
                                machine=self.s.key, headline=head, sub=f"{r['tool']} · {r['rpm']} rpm · {r['depth_mm']} mm deep",
                                options=self.options(kind, r, rec or {}, []), chosen=None, base=self.snap(),
                                actions=[], tried=[], clean=0, bad=0, since_choice=0, reminded=False, t0=self.s.t,
                                state="open")
        self.prev_snap = iss["base"]  # changes made while the graph/LLM run still count against this baseline
        self.s.emit("issue", channel="websocket:ar", **self._pub())
        q, kws = {"chatter": ("How do I fix chatter?", "CHATTER"), "overload": ("How do I fix spindle overload?", "OVERLOAD"),
                  "wear": ("How do I know if the tool is worn?", "WEAR")}[kind]
        from . import scheduler as S
        kg = self.s.kg.query_like_team(q, getattr(S, kws + "_KEYWORDS"))
        iss["options"] = self.options(kind, r, rec or {}, S._fixes(kg["rows"]))
        self.s.emit("issue_options", channel="websocket:ar", id=iss["id"], options=iss["options"], kg_steps=kg["steps"])
        ctx = self.s.llm.context(gcode=self.s.status["block"], iosender_info=json.dumps(self.s.status, default=str),
                                 chatter_detection=json.dumps(r["detector"], default=str),
                                 stability_analysis=json.dumps(rec, default=str) if rec else None)
        task = (f"{head}. In at most 2 short sentences for an AR headset: why is this happening, and which of these options "
                f"would you pick: {[o['label'] for o in iss['options']]}?")
        msg = self.s.llm.respond(f"AR {kind} explanation", ctx, task, kg_rows=kg["rows"],
                                 offline_text=f"{head}. Options: {[o['label'] for o in iss['options']]}.")
        self.s.emit("issue_detail", channel="websocket:ar", id=iss["id"], message=msg, llm_prompt=self.s.llm.log[-1]["user"])


    def _pub(self):
        return {("problem" if k == "kind" else k): v for k, v in self.issue.items() if k != "base"}

    def choose(self, issue_id, option_id):
        iss = self.issue
        if not iss or iss["id"] != int(issue_id):
            return False
        if option_id == "ignore":
            self._close("dismissed", note="machinist chose to keep going")
            return True
        iss["chosen"] = next((o for o in iss["options"] if o["id"] == option_id), None)
        iss["since_choice"], iss["reminded"] = 0, False
        self.s.emit("choice", channel="websocket:ar", id=iss["id"], option=iss["chosen"])
        if iss["chosen"] and iss["chosen"]["cat"] == "defer":
            self._close("deferred", note="machinist will swap the tool after this operation")
        return True

    def on_hold(self):
        if self.issue:
            self.issue["paused"] = True

    def window(self, r):
        """Called on every sensor window while an issue is open."""
        iss = self.issue
        if not iss:
            return
        now = self.snap()
        good = OK[iss["kind"]](r)
        acts = self.diff(iss["base"], now)
        stable = now == self.prev_snap  # the knob stopped moving
        self.prev_snap = now
        if acts and stable and [a["text"] for a in acts] != [a["text"] for a in iss["actions"]]:
            iss["actions"], iss["bad"] = acts, 0  # clean windows since the knob moved still count
            ch = iss["chosen"]
            match = bool(ch) and any((a["cat"], a["dir"]) == (ch["cat"], ch["dir"]) for a in acts)
            self.s.emit("action_detected", channel="websocket:ar", id=iss["id"], actions=acts, text=describe(acts),
                        chosen=ch["label"] if ch else None, matches_choice=match,
                        note=("as suggested" if match else f"different from the chosen option ({ch['label']})" if ch
                              else "no option was picked; inferred from machine data"))
        if iss["chosen"] and not iss["actions"]:
            iss["since_choice"] += 1
            if iss["since_choice"] >= REMIND_AFTER and not iss["reminded"]:
                iss["reminded"] = True
                self.s.emit("reminder", channel="websocket:ar", id=iss["id"],
                            text=f"Still {iss['kind']}. To do: {iss['chosen']['steps'][0]}")
        iss["clean"] = iss["clean"] + 1 if good else 0
        iss["bad"] = 0 if good else iss["bad"] + 1
        if iss["clean"] >= CLEAN_TO_RESOLVE:
            self._close("resolved" if iss["actions"] else "cleared_without_action",
                        note=None if iss["actions"] else "problem went away without a change (e.g. lighter cut on the next line)")
        elif iss["actions"] and iss["bad"] >= BAD_TO_FAIL:
            self._record(iss, "not_resolved")
            iss["tried"].append(describe(iss["actions"]))
            iss["paused"] = False
            iss["actions"], iss["base"], iss["bad"], iss["chosen"] = [], self.snap(), 0, None
            self.s.emit("issue_persists", channel="websocket:ar", id=iss["id"], tried=iss["tried"],
                        text=f"Still {iss['kind']} after: {iss['tried'][-1]}. Try another option.")

    def _close(self, outcome, note=None):
        iss = self.issue
        if iss["actions"] or outcome in ("dismissed", "deferred"):
            self._record(iss, outcome)
        self.last_closed = dict(kind=iss["kind"], failure_mode=FAILURE_MODE[iss["kind"]], outcome=outcome,
                                did=describe(iss["actions"]) or None)
        self.s.emit("issue_closed", channel="websocket:ar", id=iss["id"], outcome=outcome, problem=iss["kind"],
                    actions=describe(iss["actions"]), note=note, seconds=round(self.s.t - iss["t0"], 1))
        self.issue = None

    def _record(self, iss, outcome):
        ch = iss["chosen"]
        acts = iss["actions"]
        nodes = [ACTION_NODE.get((a["cat"], a["dir"])) or ACTION_NODE.get((a["cat"], None)) for a in acts]
        rec = dict(time=time.strftime("%Y-%m-%d %H:%M:%S"), machine=iss["machine"], tool=iss["tool"], line=iss["line"],
                   rpm=iss["rpm"], depth_mm=iss["depth_mm"], failure_mode=FAILURE_MODE[iss["kind"]], outcome=outcome,
                   did=describe(acts) or None, action_nodes=[n for n in nodes if n],
                   suggested=ch["label"] if ch else None,
                   followed_suggestion=bool(ch) and any((a["cat"], a["dir"]) == (ch["cat"], ch["dir"]) for a in acts),
                   seconds=round(self.s.t - iss["t0"], 1), source="SIMULATED run (synthetic machine data)")
        self.log.append(rec)
        cy = self.cypher(rec)
        rec["proposed_cypher"] = cy
        FB_JSONL.parent.mkdir(exist_ok=True)
        with FB_JSONL.open("a") as f:
            f.write(json.dumps(rec) + "\n")
        if cy:
            with FB_CYPHER.open("a") as f:
                f.write(cy + "\n")
        self.s.emit("feedback", channel="internal", record=rec)

    @staticmethod
    def cypher(rec):
        """Proposed graph update for the graph owner to review. NOT run by the simulator."""
        if rec["outcome"] not in ("resolved", "not_resolved") or not rec["action_nodes"]:
            return None
        prop = "shop_resolved" if rec["outcome"] == "resolved" else "shop_not_resolved"
        out = [f"// PROPOSED, not run. {rec['time']} {rec['source']}: Mill {rec['machine']} {rec['tool']} line {rec['line']} "
               f"({rec['rpm']} rpm, {rec['depth_mm']} mm). Machinist did: {rec['did']}. Suggested: {rec['suggested']}. "
               f"Outcome: {rec['outcome']}."]
        fm = rec["failure_mode"]
        fm_clause = (f"MATCH (fm:DomainEntity {{entity_type: 'FailureMode', name: '{fm}'}})" if fm in FM_IN_GRAPH else
                     f"MERGE (fm:DomainEntity {{entity_type: 'FailureMode', name: '{fm}'}}) "
                     f"ON CREATE SET fm.needs_review = true  // '{fm}' is not in the graph yet")
        for n in rec["action_nodes"]:
            ca = (f"MATCH (ca:DomainEntity {{entity_type: 'CorrectiveAction', name: '{n}'}})" if n in ACTION_NODE_IN_GRAPH else
                  f"MERGE (ca:DomainEntity {{entity_type: 'CorrectiveAction', name: '{n}'}}) "
                  f"ON CREATE SET ca.needs_review = true  // '{n}' is not in the graph yet")
            out.append(f"{ca}\n{fm_clause}\nMERGE (ca)-[r:RESOLVES]->(fm)\n"
                       f"SET r.{prop} = coalesce(r.{prop}, 0) + 1, r.needs_review = true;")
        return "\n".join(out)
