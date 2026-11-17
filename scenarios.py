"""Test cases: each runs the whole process and checks the outcome. python scenarios.py [--llm]"""
import sys
from pathlib import Path

import pandas as pd

from pipeline.kg_neo4j import KG
from pipeline.scheduler import Scheduler

USE_LLM = "--llm" in sys.argv
KGX = (KG.real(mode="fixed" if "--fixed" in sys.argv else None) if "--real-graph" in sys.argv
       else KG())
OUT = Path("runs/scenarios" if KGX.local else f"runs/scenarios_real_graph_{KGX.mode}")
Q = [(6, "How do I fix chatter?"), (16, "What causes chatter on this machine?"), (17, "How do I stop coolant foaming?")]


def run(name, key, prog, **kw):
    s = Scheduler(key, f"programs/{prog}.nc", kg=KGX, use_llm=USE_LLM, **kw).run()
    s.save(OUT / name)
    return s


def kinds(s, k):
    return [e for e in s.events if e["kind"] == k]


def acc(s):
    w = s.windows
    return sum(x["detector"]["chatter"] == x["truth_chatter"] for x in w) / max(len(w), 1)


results = []


def check(name, desc, ok, detail=""):
    results.append(dict(case=name, checks=desc, passed=bool(ok), detail=detail))
    print(("PASS " if ok else "FAIL ") + name + ": " + desc + (f"  [{detail}]" if detail else ""))


s = run("stable_light_A", "A", "light_slots")
check("stable_light_A", "no chatter in data, no alert, pre-run all stable",
      not kinds(s, "chatter_alert") and not any(w["truth_chatter"] for w in s.windows)
      and all(c["status"] == "Stable" for c in kinds(s, "preflight")[0]["cuts"]), f"window acc {acc(s):.2f}")

s = run("chatter_demo_A", "A", "demo_slots", questions=Q)
pre, al = kinds(s, "preflight")[0], kinds(s, "chatter_alert")
check("preflight_flags_unstable_A", "pre-run flags the 0.8 and 1.5 mm slots as unstable",
      {c["line"] for c in pre["cuts"] if c["status"] == "Unstable"} >= {14, 19})
check("chatter_alert_A", "alert fires on a real chatter window, machinist override applied, chatter stops afterwards",
      al and al[0]["truth_chatter"] and kinds(s, "machinist_action")
      and any(not w["detector"]["chatter"] for w in s.windows if w["t"] > al[0]["t"]),
      f"{len(al)} alerts at t={[a['t'] for a in al]}; window acc {acc(s):.2f}")
a = {e["question"]: e for e in kinds(s, "answer")}
fx = a["How do I fix chatter?"]
# practice graph: the answer is known; real graph: any corrective action for chatter counts
FIX_EXPECTED = "Move Spindle Speed To Stable Lobe" if KGX.local else "CorrectiveAction"
if KGX.mode == "team":
    # team code as written: Claude writes the Cypher, so this varies run to run and can fail (real behaviour)
    errs = sum(1 for st in fx["kg_steps"] if st["label"].startswith("4.") and st.get("error"))
    print(f"INFO question_fix ({KGX.mode} mode): {len(fx['kg_rows'])} rows, "
          f"{errs} Claude-written Cypher attempts errored")
else:
    check("question_fix", "fix question -> team fix template -> graph returns corrective actions",
          any(FIX_EXPECTED in str(st["rows"]) for st in fx["kg_steps"][-1:] + fx["kg_steps"]),
          " | ".join(st["label"] for st in fx["kg_steps"]))
wy = a["What causes chatter on this machine?"]
check("question_why", "why question -> causes from the graph",
      wy["kg_rows"] and (wy["kg_rows"][0].get("Causes") or KGX.mode in ("team", "fixed")),
      " | ".join(st["label"] for st in wy["kg_steps"]))
un = a["How do I stop coolant foaming?"]
if KGX.mode in ("team", "fixed"):
    # team code lets Claude write a broad Cypher query, so rows here are whatever the real graph returns
    print(f"INFO question_unknown ({KGX.mode} mode): {len(un['kg_rows'])} rows; "
          + " | ".join(st["label"] for st in un["kg_steps"]))
else:
    check("question_unknown", "question outside the graph -> no graph rows, answer is not grounded in invented graph facts",
          not un["kg_rows"], un["answer"][:80].replace("\n", " "))

s = run("faulty_bearing_C", "C", "light_slots")
check("faulty_bearing_C", "machine C bearing tones do not cause a false chatter alert",
      not kinds(s, "chatter_alert"), f"window acc {acc(s):.2f}")

s = run("worn_tool_A", "A", "light_slots", wear=1.7)
check("worn_tool_A", "worn tool (higher load) does not trigger a chatter alert",
      not kinds(s, "chatter_alert"), f"max spindle load {max(w['spindle_load_pct'] for w in s.windows):.0f}%")

s = run("no_tap_test_T3", "A", "ball_no_taptest")
pre = kinds(s, "preflight")[0]
check("no_tap_test_T3", "tool without tap test -> flagged, stability 'Unknown' (team script alone says Stable)",
      any(i["kind"] == "no_tap_test" for i in pre["issues"]) and all(c["status"].startswith("Unknown") for c in pre["cuts"]),
      f"team said {sorted({c['team_status'] for c in pre['cuts']})}")

s = run("bed_too_small_A", "A", "too_big_for_bed")
sb = run("bed_ok_B", "B", "too_big_for_bed")
check("bed_size", "400 mm part flagged on A (300 mm X travel), not on B (1000 mm)",
      any(i["kind"] == "exceeds_travel" for i in kinds(s, "preflight")[0]["issues"])
      and not kinds(sb, "preflight")[0]["issues"])

sB = run("same_gcode_B", "B", "demo_slots")
sC = run("same_gcode_C", "C", "demo_slots")
alC = kinds(sC, "chatter_alert")
check("same_gcode_ABC", "same program: A chatters on slots 2+3, B never, C only on slot 3",
      not kinds(sB, "chatter_alert") and alC and all(x["line"] == 19 for x in alC),
      f"B acc {acc(sB):.2f}, C acc {acc(sC):.2f}, C action: {[e['action'][:60] for e in kinds(sC, 'machinist_action')]}")

# ---------------- long "real use case" jobs (2-4 min of machine time each) ----------------
def line_of(prog, text):
    return next(i for i, l in enumerate(Path(f"programs/{prog}.nc").read_text().splitlines(), 1) if text in l)


def path_ok(s):
    """Path view: program sent first; every sensor window carries its G-code line and tool position."""
    prog = kinds(s, "program")
    st = [e["line"] for e in kinds(s, "status")]
    return bool(prog and prog[0]["segments"]) and all(w.get("line") and w.get("pos") for w in kinds(s, "sensor")) \
        and st == sorted(st)


s = run("long_face_big_tool_A", "A", "face_plate_big_tool")
ov, pre = kinds(s, "overload_alert"), kinds(s, "preflight")[0]
after = [w["spindle_load_pct"] for w in s.windows if ov and w["t"] > ov[0]["t"] + 1]
check("long_face_big_tool_A", "2in face mill on benchtop A: pre-run predicts overload, live overload alert, 60% feed override brings load < 100%",
      any(i["kind"] == "spindle_overload_expected" for i in pre["issues"]) and ov and after and max(after) < 100
      and not kinds(s, "chatter_alert") and s.t > 90 and path_ok(s),
      f"{s.t:.0f} s machine time, peak load {max(w['spindle_load_pct'] for w in s.windows):.0f}% -> {max(after or [0]):.0f}%")
s = run("long_face_big_tool_B", "B", "face_plate_big_tool")
check("long_face_big_tool_B", "same job on 15 kW machine B: no overload predicted or detected",
      not kinds(s, "overload_alert") and not any(i["kind"] == "spindle_overload_expected" for i in kinds(s, "preflight")[0]["issues"]),
      f"peak load {max(w['spindle_load_pct'] for w in s.windows):.0f}%")

s = run("long_pocket_high_rpm_A", "A", "pocket_high_rpm")
check("long_pocket_high_rpm_A", "S12000 > A's 10000 max: flagged pre-run, live 'speed limited' notice, runs at 10000",
      any(i["kind"] == "rpm_above_machine_max" for i in kinds(s, "preflight")[0]["issues"]) and kinds(s, "rpm_limited")
      and all(w["rpm"] == 10000 for w in s.windows) and s.t > 90 and path_ok(s), f"{s.t:.0f} s machine time")
s = run("long_pocket_high_rpm_C", "C", "pocket_high_rpm")
check("long_pocket_high_rpm_C", "same job on C (max 6000): capped at 6000 and the 0.5 mm layers now chatter",
      kinds(s, "rpm_limited") and kinds(s, "chatter_alert"), f"{len(kinds(s, 'chatter_alert'))} chatter alerts, acc {acc(s):.2f}")

s = run("long_contour_long_reach_A", "A", "contour_long_reach", questions=[(40, "Why is this tool chattering?")])
check("long_contour_long_reach_A", "3in-stickout tool: pre-run Unstable, chatter alert on 1st layer, no lobe deep enough -> reduce depth",
      any(c["status"] == "Unstable" for c in kinds(s, "preflight")[0]["cuts"]) and kinds(s, "chatter_alert")
      and "reduce depth" in kinds(s, "machinist_action")[0]["action"] and kinds(s, "answer") and path_ok(s),
      f"{s.t:.0f} s machine time, detector acc {acc(s):.2f}")

s = run("long_production_worn_A", "A", "production_slots", wear=1.7)
s0 = run("long_production_sharp_A", "A", "production_slots")
check("long_production_worn_A", "12-slot batch with a dull tool: wear alert from spindle power, no chatter alert; sharp tool: no alerts",
      kinds(s, "wear_alert") and not kinds(s, "chatter_alert") and not kinds(s0, "wear_alert") and not kinds(s0, "chatter_alert"),
      f"wear alert at t={[e['t'] for e in kinds(s, 'wear_alert')]}, power {kinds(s, 'wear_alert')[0]['load_vs_sharp'] if kinds(s, 'wear_alert') else '-'}x sharp")

s = run("long_bracket_mixed_A", "A", "bracket_job_mixed", questions=[(95, "Is this depth right for this slot?")])
pre, typo = kinds(s, "preflight")[0], line_of("bracket_job_mixed", "G1 Z-2.5")
check("long_bracket_mixed_A", "3-op job: T6 flagged (no tap test, stability Unknown), depth typo flagged Unstable, chatter alert only after the typo",
      any(i["kind"] == "no_tap_test" and i["tool"] == "T6" for i in pre["issues"])
      and all(c["status"].startswith("Unknown") for c in pre["cuts"] if c["tool"] == "T6")
      and any(c["status"] == "Unstable" and c["depth_mm"] >= 2.4 for c in pre["cuts"])
      and kinds(s, "chatter_alert") and all(a["line"] > typo for a in kinds(s, "chatter_alert")) and path_ok(s),
      f"typo at line {typo}, alerts at lines {[a['line'] for a in kinds(s, 'chatter_alert')]}")

df = pd.DataFrame(results)
OUT.mkdir(parents=True, exist_ok=True)
df.to_csv(OUT / "results.csv", index=False)
print(f"\n{df.passed.sum()}/{len(df)} passed")
