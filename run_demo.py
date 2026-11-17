"""Run the whole simulated process once and print a readable transcript.

  python run_demo.py --machine A --program programs/demo_slots.nc \
      --question "6:How do I fix chatter?" --question "13:What causes chatter?" [--no-llm]
"""
import argparse
import json

from pipeline.kg_neo4j import KG
from pipeline.scheduler import Scheduler


def show(ev):
    k, t = ev["kind"], f"[t={ev['t']:6.1f}s]"
    if k == "setup":
        p = ev["profile"]
        print(f"{t} SETUP  {p['name']}: max {p['max_rpm']} rpm, {p['spindle_rated_power_w']} W, travel {p['travel_mm']} mm;"
              f" tap tests: {[(r['Tool'], r['fn (Hz)']) for r in ev['tap_tests']]}")
    elif k == "preflight":
        print(f"{t} PRE-RUN  issues={ev['issues']}")
        for c in ev["cuts"]:
            print(f"           line {c['line']}: {c['depth_mm']} mm @ {c['rpm']:.0f} rpm -> {c['status']}")
        print("           LLM REVIEW:", ev["review"][:700].replace("\n", "\n           "))
    elif k == "sensor":
        d = ev["detector"]
        print(f"{t} sensor line {ev['line']} {ev['rpm']} rpm {ev['depth_mm']} mm  p(chatter)={d['probability']:.2f}"
              f"  truth={'CHATTER' if ev['truth_chatter'] else 'ok'}")
    elif k == "chatter_alert":
        r = ev["recommendation"]
        print(f"{t} !!! CHATTER ALERT line {ev['line']} ({ev['rpm']} rpm, {ev['depth_mm']} mm)  lobes: team closest "
              f"{r.get('team_closest_lobe_rpm')} rpm (max {r.get('team_closest_lobe_max_depth_mm')} mm), deep-enough "
              f"{r.get('deep_enough_lobe_rpm')} rpm")
        print("           MESSAGE:", ev["message"][:700].replace("\n", "\n           "))
    elif k == "answer":
        print(f"{t} ??? QUESTION: {ev['question']}\n           keywords: {ev['keywords']}")
        for s in ev["kg_steps"]:
            print(f"           CYPHER [{s['label']}] params={json.dumps(s['params'])} -> {len(s['rows'])} rows"
                  + (f"  ERROR {s['error'][:70]}" if s["error"] else ""))
        print("           ANSWER:", ev["answer"][:700].replace("\n", "\n           "))
    elif k in ("machinist_action", "chatter_cleared", "air_cut", "done"):
        print(f"{t} {k}: {ev.get('action') or ev.get('rpm') or ''}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--machine", default="A")
    ap.add_argument("--program", default="programs/demo_slots.nc")
    ap.add_argument("--question", action="append", default=[])
    ap.add_argument("--wear", type=float, default=1.0)
    ap.add_argument("--no-llm", action="store_true")
    ap.add_argument("--out", default=None)
    ap.add_argument("--real-graph", action="store_true", help="query the team's Aura graph read-only (NEO4J_* env vars)")
    ap.add_argument("--fixed", action="store_true", help="real graph: run the team's query_kg with the 4 query bug fixes")
    a = ap.parse_args()
    qs = [(float(q.split(":", 1)[0]), q.split(":", 1)[1]) for q in a.question]
    s = Scheduler(a.machine, a.program, qs, wear=a.wear, use_llm=not a.no_llm, on_event=show,
                  kg=KG.real(mode="fixed" if a.fixed else None) if a.real_graph else KG()).run()
    print("saved to", s.save(a.out or f"runs/{a.machine}_{a.program.split('/')[-1].split('.')[0]}"))
