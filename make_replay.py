"""Build one self-contained HTML replay from recorded runs (no server needed)."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
runs = {}
LONG = [("LONG JOB A: face plate with 2in face mill (spindle overload)", "runs/long_A_face_plate_big_tool_real_fixed_llm"),
        ("LONG JOB A: pocket at S12000 (above machine max rpm)", "runs/long_A_pocket_high_rpm_real_fixed_llm"),
        ("LONG JOB A: contour with long-reach tool (chatter, no stable lobe)", "runs/long_A_contour_long_reach_real_fixed_llm"),
        ("LONG JOB A: 12-slot batch with a worn tool (wear alert)", "runs/long_A_production_slots_worn_real_fixed_llm"),
        ("LONG JOB A: 3-op bracket (untested tool + depth typo)", "runs/long_A_bracket_job_mixed_real_fixed_llm")]
for name, d in LONG + [("Machine A - REAL team graph, team query code unchanged (what the system does today)", "runs/A_demo_real_graph_team_llm"),
                ("Machine A - REAL team graph, team query code with the 5 bug fixes", "runs/A_demo_real_graph_fixed_llm"),
                ("Machine A - demo program, practice graph", sys.argv[1] if len(sys.argv) > 1 else "runs/A_demo_llm"),
                ("Machine B - same program", "runs/scenarios/same_gcode_B"),
                ("Machine C - same program", "runs/scenarios/same_gcode_C"),
                ("Machine A - tool with no tap test", "runs/scenarios/no_tap_test_T3"),
                ("Machine A - part too big for the bed", "runs/scenarios/bed_too_small_A")]:
    p = ROOT / d / "events.json"
    if p.exists():
        runs[name] = json.loads(p.read_text())
html = (ROOT / "ui" / "index.html").read_text()
html = html.replace("<script>", "<script>window.RUNS=" + json.dumps(runs, default=str).replace("</", "<\\/") + ";</script>\n<script>", 1)
out = ROOT / "results" / "cnc_sim_replay.html"
out.write_text(html)
print(out, f"{out.stat().st_size/1e6:.2f} MB", list(runs))
