"""Interactive (AR) mode checks, offline (local graph, no LLM). A fake machinist reacts to issue events
by turning the simulated machine's knobs; the system must infer the action from machine data alone."""
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline.kg_neo4j import KG  # noqa: E402
from pipeline.scheduler import Scheduler  # noqa: E402

KGX = KG()


def run(key, prog, react, wear=1.0):
    """react(sched, ev) is called on every event; returns the scheduler."""
    box = {}

    def on(ev):
        if ev["kind"] == "ready":
            threading.Timer(0.05, box["s"].go.set).start()
        react(box["s"], ev)
    s = Scheduler(key, Path("programs") / f"{prog}.nc", kg=KGX, use_llm=False, wear=wear,
                  machinist_choice="interactive", on_event=on)
    box["s"] = s
    s.run()
    return s


def kinds(s, k):
    return [e for e in s.events if e["kind"] == k]


def follow(s, ev):  # picks option 1 and does exactly that
    if ev["kind"] == "issue_options" and s.assist.issue:
        o = ev["options"][0]
        s.assist.choose(ev["id"], o["id"])
        apply(s, o)


def deviate(s, ev):  # picks the RPM option but lowers the feed instead
    if ev["kind"] == "issue_options" and s.assist.issue:
        o = next(x for x in ev["options"] if x["cat"] == "change_rpm")
        s.assist.choose(ev["id"], o["id"])
        s.mill.command("feed_override", 0.7)


def silent(s, ev):  # no click at all: raises Z on the machine
    if ev["kind"] == "issue_options" and s.assist.issue:
        s.mill.command("z_lift", 1.0)


def apply(s, o):
    if o["cat"] == "change_rpm":
        s.mill.command("spindle_override", float(o["steps"][0].split("to ")[1].rstrip("%.")) / 100)
    elif o["cat"] == "lower_feed":
        s.mill.command("feed_override", 0.6)
    elif o["cat"] == "reduce_depth":
        s.mill.command("z_lift", 1.0)
    elif o["cat"] == "fresh_tool":
        s.mill.command("fresh_tool")


checks = []


def check(name, ok, info=""):
    checks.append(ok)
    print(("PASS " if ok else "FAIL ") + name, info)


s = run("A", "demo_slots", follow)
ad, cl = kinds(s, "action_detected"), kinds(s, "issue_closed")
check("follow: chatter issue opened", bool(kinds(s, "issue")), [e["headline"] for e in kinds(s, "issue")])
check("follow: action inferred and matches choice", bool(ad) and ad[0]["matches_choice"], ad[0]["text"] if ad else "")
check("follow: resolved", any(c["outcome"] == "resolved" for c in cl), [c["outcome"] for c in cl])
check("feedback record + proposed cypher", bool(s.assist.log) and "MERGE (ca)-[r:RESOLVES]->(fm)" in (s.assist.log[0]["proposed_cypher"] or ""))
check("tool summary emitted", bool(kinds(s, "tool_done")), kinds(s, "tool_done")[:1])

s = run("A", "demo_slots", deviate)
ad = kinds(s, "action_detected")
check("deviate: detected lower feed, flagged as different", bool(ad) and not ad[0]["matches_choice"]
      and ad[0]["actions"][0]["cat"] == "lower_feed", ad[0]["note"] if ad else "")
check("deviate: outcome recorded", bool(s.assist.log), [r["outcome"] for r in s.assist.log])

s = run("A", "demo_slots", silent)
ad = kinds(s, "action_detected")
check("no click: Z raise inferred from data", bool(ad) and ad[0]["actions"][0]["cat"] == "reduce_depth", ad[0]["note"] if ad else "")

s = run("A", "face_plate_big_tool", follow)
check("overload issue + resolved by feed 60%", any(e["problem"] == "overload" for e in kinds(s, "issue")) and
      any(c["problem"] == "overload" and c["outcome"] == "resolved" for c in kinds(s, "issue_closed")),
      [(c["problem"], c["outcome"]) for c in kinds(s, "issue_closed")])

s = run("A", "production_slots", follow, wear=1.7)
check("wear issue + resolved by tool swap", any(c["problem"] == "wear" and c["outcome"] == "resolved" for c in kinds(s, "issue_closed")),
      [(c["problem"], c["outcome"]) for c in kinds(s, "issue_closed")])

print(f"{sum(checks)}/{len(checks)} passed")
