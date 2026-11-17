import sys, time, collections
from pipeline.kg_neo4j import KG
from pipeline.scheduler import Scheduler
kg = KG()
for key, prog, wear in [a.split(":") for a in sys.argv[1:]]:
    t0 = time.time()
    s = Scheduler(key, f"programs/{prog}.nc", kg=kg, use_llm=False, wear=float(wear)).run()
    pf = [e for e in s.events if e["kind"] == "preflight"][0]
    c = collections.Counter(e["kind"] for e in s.events)
    w = s.windows
    print(f"== {key} {prog} wear={wear}: sim {s.t:.0f}s, {len(w)} windows, wall {time.time()-t0:.0f}s")
    print("  issues:", [(i["kind"], i.get("line"), i.get("est_load_pct")) for i in pf["issues"]])
    print("  cuts:", [(c_["line"], c_["tool"], c_["depth_mm"], c_["status"], c_.get("est_spindle_load_pct")) for c_ in pf["cuts"]][:8])
    print("  events:", {k: v for k, v in c.items() if k not in ("sensor", "status")}, "status", c["status"])
    print("  truth chatter", sum(x["truth_chatter"] for x in w), "det", sum(x["detector"]["chatter"] for x in w),
          "acc", round(sum(x["detector"]["chatter"] == x["truth_chatter"] for x in w) / max(len(w), 1), 2),
          "max load", max((x["spindle_load_pct"] for x in w), default=0), "max wear ratio", max((x["load_vs_sharp"] for x in w), default=0),
          "depths", sorted({x["depth_mm"] for x in w})[:6])
    for e in s.events:
        if e["kind"] in ("chatter_alert", "overload_alert", "wear_alert", "machinist_action", "chatter_cleared"):
            print("   ", e["t"], e["kind"], e.get("line"), e.get("action", "")[:90])
