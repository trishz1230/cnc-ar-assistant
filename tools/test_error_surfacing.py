"""Error-surfacing checks (offline). A failed graph connection or pre-run check
must reach the user as a named error, not a forever spinner or a bare 500.
Run: python tools/test_error_surfacing.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
checks = []


def check(name, ok):
    checks.append((name, bool(ok)))
    print(("PASS" if ok else "FAIL"), name)


sched = (ROOT / "pipeline" / "scheduler.py").read_text()
check("graph failure emits a named error event",
      'stage="knowledge graph connection"' in sched and 'self.emit("error"' in sched)
check("pre-run failure emits a named error event", 'stage="pre-run check"' in sched)
kg = (ROOT / "pipeline" / "kg_neo4j.py").read_text()
check("Neo4j driver has bounded timeouts", "connection_timeout=20" in kg and "max_transaction_retry_time=30" in kg)
server = (ROOT / "server.py").read_text()
ask_handler = server.split("async def ask")[1].split("def _sched")[0]
check("Ask before a job answers via the standalone mentor engine",
      "mentor.ask_general" in ask_handler and "start a run first" not in ask_handler)
check("Ask failures return the error text", "ask failed:" in server and "status=503" in server)
ar = (ROOT / "ui" / "ar.html").read_text()
check("AR page shows the error", "case 'error'" in ar and "lastError" in ar)
eng = (ROOT / "ui" / "index.html").read_text()
check("engineering view shows the error", "e.kind=='error'" in eng and "STOPPED at" in eng)

failed = [n for n, ok in checks if not ok]
print(f"\n{len(checks) - len(failed)}/{len(checks)} passed")
sys.exit(1 if failed else 0)
