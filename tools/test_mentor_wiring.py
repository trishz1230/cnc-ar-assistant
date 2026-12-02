"""Mentor-wiring checks (offline; no keys, no graph, no API calls).

The simulation's decisions must come from ekanem-o/inm-knowledge-graph:
LLM_manager routes, LLM_KG queries the real graph, stability_margin analyses,
claude_llm_synth synthesises. This guards the wiring and the mentor code's own
env-var names. Run: python tools/test_mentor_wiring.py
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["MENTOR_REPO"] = str(ROOT / "teamcode")  # the read-only copy ships with the repo

from pipeline import mentor  # noqa: E402

checks = []


def check(name, ok):
    checks.append((name, bool(ok)))
    print(("PASS" if ok else "FAIL"), name)


check("mentor root found (teamcode copy)", mentor.mentor_root() == ROOT / "teamcode")
for rel in ("LLMs/LLM_manager.py", "LLMs/LLM_KG.py", "LLMs/claude_llm_synth.py",
            "stability_script/stability_margin.py", "stability_script/gcode_stability.py",
            "Annotation_script/annotation.py"):
    check(f"mentor file present: {rel}", (ROOT / "teamcode" / rel).exists())

st = mentor.config_status()
check("config status reports mentor env names (no values)",
      set(st) == {"ANTHROPIC_API_KEY", "embeddings_key", "NEO4J_URI", "NEO4J_PASSWORD"}
      and all(isinstance(v, bool) for v in st.values()))

sched = (ROOT / "pipeline" / "scheduler.py").read_text()
check("Ask path calls mentor.ask before any fallback", "mentor.ask(q, payload" in sched
      and sched.index("mentor.ask(q, payload") < sched.index("kw = self.llm.keywords(text)"))
llm = (ROOT / "pipeline" / "llm.py").read_text()
check("alert/pre-run synthesis uses mentor ask_claude", "ask_claude" in llm and "ANTHROPIC_API_KEY" in llm)
check("keywords use mentor process_query", "process_query" in llm)

render = (ROOT / "render.yaml").read_text()
check("Render asks for the mentor code's ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY" in render)
check("no mentor module calls its hardcoding main()",
      "synth.main(" not in (ROOT / "pipeline" / "mentor.py").read_text())
check("live service can report mentor status (names only)",
      "engine_status" in (ROOT / "server.py").read_text() and "status_report" in (ROOT / "pipeline" / "mentor.py").read_text())
check("stability module loads by its mentor package path",
      'import_module("stability_script.stability_margin")' in (ROOT / "pipeline" / "mentor.py").read_text())
mentor_py = (ROOT / "pipeline" / "mentor.py").read_text()
check("Aura database name is discovered for the mentor code",
      "ensure_database" in mentor_py and "CALL db.info()" in mentor_py
      and mentor_py.index("ensure_database()") < mentor_py.index('kgmod.query_kg'))
check("retired mentor default model falls back to their synth MODEL",
      "ANTHROPIC_MODEL" in mentor_py and 'getattr(synth, "MODEL"' in mentor_py)
check("Ask works with no job running", "def ask_general" in mentor_py)
check("UI never tells the user to pick a program before asking",
      "Choose a program in Setup first" not in (ROOT / "ui" / "ar.html").read_text())
ar = (ROOT / "ui" / "ar.html").read_text()
check("every Ask carries the current interface state",
      "function uiContext" in ar and "CURRENT INTERFACE STATE" in mentor_py
      and "ui:uiContext()" in ar and "ui_context" in (ROOT / "server.py").read_text())

failed = [n for n, ok in checks if not ok]
print(f"\n{len(checks) - len(failed)}/{len(checks)} passed")
sys.exit(1 if failed else 0)
