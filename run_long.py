"""Record the long 'real use case' jobs on the real graph (fixed mode, read-only) with the LLM, for the replay.
python run_long.py [--team]"""
import sys

from pipeline.kg_neo4j import KG
from pipeline.scheduler import Scheduler

MODE = "team" if "--team" in sys.argv else "fixed"
kg = KG.real(mode=MODE)
JOBS = [("A", "face_plate_big_tool", 1.0, [(60, "Why is the spindle load so high?")]),
        ("A", "pocket_high_rpm", 1.0, [(30, "What happens if the rpm is higher than the machine max?")]),
        ("A", "contour_long_reach", 1.0, [(40, "Why is this tool chattering?")]),
        ("A", "production_slots", 1.7, [(120, "How do I know if the tool is worn?")]),
        ("A", "bracket_job_mixed", 1.0, [(95, "Is this depth right for this slot?")])]
for key, prog, wear, qs in JOBS:
    s = Scheduler(key, f"programs/{prog}.nc", kg=kg, wear=wear, questions=qs).run()
    out = s.save(f"runs/long_{key}_{prog}{'_worn' if wear > 1 else ''}_real_{MODE}_llm")
    print(out, f"{s.t:.0f}s", [e["kind"] for e in s.events if e["kind"].endswith(("alert", "answer", "limited"))])
