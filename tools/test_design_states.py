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

STATES = ["setup", "ready", "running", "dryrun", "clean", "chatter", "overload", "wear",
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
check("gauge is labelled", "Chatter" in HTML and "Current Status" in HTML)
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
check("AI answers render markdown", "function md(" in HTML and "md(answer.a)" in HTML)
check("voice control says what it does", "Voice ${speak?'on':'off'}" in HTML and "reads alerts and answers out loud" in HTML)
check("setup title has no subtitle sentence", "Get the job ready" not in HTML)
check("tool library mapping exists", "page=='library'" in HTML and "setToolMap" in HTML)
check("pre-run check replaced by auto dry run", "Pre-run check" not in HTML and "startDryRun" in HTML and "Dry run finished" in HTML)
check("dry run pauses at the problem and leaves results up",
      "dryPaused" in HTML and "Continue dry run" in HTML and "results stay here" in HTML and "950" in HTML
      and "margin:2px auto 0" in HTML)
check("scroll position survives dry-run refreshes", "keepScroll" in HTML and "C.scrollTop=keepScroll" in HTML)
check("tools are listed without a tick-off step", "toggleTool" not in HTML and "Tick each tool" not in HTML)
check("dry run finding shows the exact problem lines",
      "problemContext" in HTML and "problem here" in HTML and "cur.line=22" in HTML)
check("stability analysis wording", "Stability analysis" in HTML and "Speed guide" not in HTML and "speed guide" not in HTML)
check("whiteboard layout: help corner, 3 tabs, sensor strip",
      'id="helpbtn"' in HTML and "CNC Program" in HTML and "AI Assistant" in HTML and 'id="sense"' in HTML)
check("ask suggestions are categorised", "Fix a problem" in HTML and "Learn in plain words" in HTML and "This job" in HTML)
visible = HTML.replace("'Tap Tested'", "").replace('"Tap Tested"', "")
check("novice copy does not cite its sources",
      "knowledge graph" not in visible.lower() and "from your tap test" not in visible.lower()
      and "no tap test" not in visible.lower() and "has no tap test" not in visible.lower())

failed = [n for n, ok in checks if not ok]
print(f"\n{len(checks) - len(failed)}/{len(checks)} passed")
sys.exit(1 if failed else 0)
