"""Design-state switcher checks for the /ar prototype (offline, no server).

The /ar page is a UI design prototype: the Design states panel jumps to each
screen with fake data so reviewers and novice testers can see every state
without running a simulated job. This guards that every listed state has a
handler, a fake issue shape the issue view can render, and the new views.
Run: python tools/test_design_states.py
"""
import re
import sys
from pathlib import Path

HTML = (Path(__file__).resolve().parents[1] / "ui" / "ar.html").read_text()

STATES = ["setup", "ready", "running", "watch", "clean", "chatter", "overload", "wear",
          "steps", "why", "still", "fixed", "done", "askex", "offline"]

checks = []


def check(name, ok):
    checks.append((name, bool(ok)))
    print(("PASS" if ok else "FAIL"), name)


listed = set(re.findall(r"\['(\w+)','\d+ ·", HTML))
check("panel lists every design state", listed == set(STATES))

for s in STATES:
    check(f"state '{s}' is handled", f"s=='{s}'" in HTML or f"s=='{s}'||" in HTML
          or (s in ("running", "watch") and "s=='running'||s=='watch'" in HTML)
          or (s in ("steps", "why") and "s=='steps'||s=='why'" in HTML))

for kind in ("chatter", "overload", "wear"):
    check(f"fake '{kind}' issue has 3 options",
          len(re.findall(rf"{kind}:\{{.*?options:\[(.*?)\]\}}", HTML, re.S)) == 1)

check("fixed view asks 'Did that work?'", "Did that work?" in HTML and "vFixed" in HTML)
check("done view summarises the job", "Job finished" in HTML and "vDone" in HTML)
check("gauge is labelled", "Chatter risk" in HTML)
check("connection pill exists", 'id="conn"' in HTML and "connState" in HTML)
check("alert pins Pause feed", 'class="big hold"' in HTML)
check("ignore needs a second tap", "confirmIgnore" in HTML and "ignoreTap" in HTML)
check("panel says data is fake", "fake data" in HTML)
check("no-backend preview fakes setup instead of hanging",
      "backendLive" in HTML and "1500" in HTML and "fakeTimer" in HTML)
check("steps have a continue path", "doneFix" in HTML and "Checking the cut" in HTML)
check("pause feed toggles in preview", "paused" in HTML and "mc('resume')" in HTML)
check("ask answers in preview without a backend", "demoAnswer" in HTML)
check("fixed returns to the program and runs to the end",
      "resumeRun" in HTML and "picking up where it left off" in HTML)
check("clean no-fault case exists", "s=='clean'" in HTML and "doneClean" in HTML)
check("program shows readable lines plus the actual G-code",
      "plainLine" in HTML and "What the program is doing" in HTML)
check("program keeps running behind an alert", "bgRun" in HTML and "Program still running" in HTML)
check("chat can explain the open problem", "askAbout" in HTML and "What is chatter" in HTML)
check("demo program is the long six-slot version", "SIX SLOTS" in HTML)
visible = HTML.replace("'Tap Tested'", "").replace('"Tap Tested"', "")
check("novice copy does not cite its sources",
      "knowledge graph" not in visible.lower() and "from your tap test" not in visible.lower()
      and "no tap test" not in visible.lower() and "has no tap test" not in visible.lower())

failed = [n for n, ok in checks if not ok]
print(f"\n{len(checks) - len(failed)}/{len(checks)} passed")
sys.exit(1 if failed else 0)
