"""Run the mentor repo's actual pipeline (ekanem-o/inm-knowledge-graph), unchanged.

The decision path is the mentor's, end to end:
  LLM_manager.process_query      (route the question to tools)
  LLM_KG.query_kg                (ground + vector search + fix template / Claude Cypher)
  stability_margin.analyze_stability
  claude_llm_synth.ask_claude    (synthesis, mentor MODEL in that file)
  LLM_manager.filter/format_*    (context assembly, as in LLM_manager.main)

Config is the mentor code's own: it reads NEO4J_URI/NEO4J_URL, NEO4J_USER,
NEO4J_PASSWORD, NEO4J_DATABASE, ANTHROPIC_API_KEY, ANTHROPIC_MODEL and
PARLEY_API_KEY/API_KEY/OPENAI_API_KEY (+ *_BASE_URL) from the environment or
LLMs/.env. No key values live in this repo; NEO4J_USERNAME (Render's name) is
bridged to NEO4J_USER (the mentor code's name) in-process only.

Synthetic inputs stay outside this module: the fake mill and the stand-in
chatter detector only PRODUCE the payload below (the mentor repo expects a
"Chatter Detection" tool payload from someone else; it contains no detector).
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_MODULES = None


def mentor_root():
    for cand in (os.getenv("MENTOR_REPO"), os.getenv("UROP_REPO"),
                 str(Path.home() / "inm-knowledge-graph"), str(ROOT / "teamcode"), str(ROOT / "urop")):
        if cand and (Path(cand) / "LLMs" / "LLM_manager.py").exists():
            return Path(cand)
    return None


def load():
    """Import the mentor modules once. Returns None (with reason) if unavailable."""
    global _MODULES
    if _MODULES is not None:
        return _MODULES
    root = mentor_root()
    if root is None:
        _MODULES = (None, "mentor repo not found (set MENTOR_REPO or add teamcode/LLMs/LLM_manager.py)")
        return _MODULES
    for p in (str(root / "LLMs"), str(root)):
        if p not in sys.path:
            sys.path.insert(0, p)
    try:
        import importlib
        import LLM_KG, LLM_manager, claude_llm_synth
        stability_margin = importlib.import_module("stability_script.stability_margin")
        _MODULES = (dict(root=root, manager=LLM_manager, kg=LLM_KG, synth=claude_llm_synth,
                         stability=stability_margin), None)
    except Exception as e:  # missing deps etc: caller falls back and labels it
        _MODULES = (None, f"mentor code import failed: {type(e).__name__}: {e}")
    return _MODULES


def config_status():
    """Which of the mentor code's own env vars are present (names only, never values)."""
    if os.getenv("NEO4J_USERNAME") and not os.getenv("NEO4J_USER"):
        os.environ["NEO4J_USER"] = os.environ["NEO4J_USERNAME"]  # mentor code reads NEO4J_USER
    embed = any(os.getenv(k) for k in ("PARLEY_API_KEY", "API_KEY", "OPENAI_API_KEY"))
    return dict(ANTHROPIC_API_KEY=bool(os.getenv("ANTHROPIC_API_KEY")),
                embeddings_key=embed,
                NEO4J_URI=bool(os.getenv("NEO4J_URI") or os.getenv("NEO4J_URL")),
                NEO4J_PASSWORD=bool(os.getenv("NEO4J_PASSWORD")))


_DB_CHECKED = False


def ensure_database():
    """Mentor code reads NEO4J_DATABASE (set in their .env); Render doesn't have it.
    Discover the Aura database's real name once, the same way pipeline/kg_neo4j.py does."""
    global _DB_CHECKED
    if os.getenv("NEO4J_DATABASE") or _DB_CHECKED:
        return
    _DB_CHECKED = True
    config_status()  # bridges NEO4J_USERNAME -> NEO4J_USER first
    try:
        from neo4j import GraphDatabase
        uri = os.getenv("NEO4J_URI") or os.getenv("NEO4J_URL")
        driver = GraphDatabase.driver(uri, auth=(os.getenv("NEO4J_USER", "neo4j"),
                                                 os.getenv("NEO4J_PASSWORD", "")),
                                      connection_timeout=20)
        with driver.session(default_access_mode="READ") as s:
            name = s.run("CALL db.info() YIELD name RETURN name").single()["name"]
        driver.close()
        if name:
            os.environ["NEO4J_DATABASE"] = name
    except Exception:
        pass  # mentor code will report the graph error with its own message


def ready():
    mods, err = load()
    st = config_status()
    return mods is not None and all(st.values()), (err or st)


def status_report():
    """Names-only diagnostic for the live service: can the mentor code load,
    and are its env vars present? Never returns key values."""
    mods, err = load()
    return dict(mentor_root=str(mentor_root()), loaded=mods is not None, load_error=err,
                config=config_status(), ready=bool(mods is not None and all(config_status().values())))


def ask_general(question, ui_context=""):
    """Ask with no job running: actual Claude synthesis + graph query, generic context.
    Questions before a program is loaded (or while it loads) go here."""
    payload = {"question": question,
               "GCode Parser": {},
               "IO Sender": {"machine_state": "Waiting for job", "active_alarms": [],
                             "current_tool": "Unknown",
                             "live_metrics": {"current_rpm": 0, "feed_rate": 0, "spindle_load": 0}},
               "Chatter Detection": {"status": "No active run", "dominant_frequency_hz": None,
                                     "severity": "Low"},
               "Stability Analysis": {"current_adoc": 0, "lobe_speeds": [], "lobe_adocs": []}}
    return ask(question, payload, extra_context=ui_context)


def ask(question, payload, extra_context=""):
    """payload: the mentor manager's ROS2-style dict (see LLMs/test_manager.py).
    Returns dict(answer, routing, kg_rows, stability, tools, engine)."""
    mods, err = load()
    if mods is None:
        raise RuntimeError(err)
    mgr, kgmod, synth = mods["manager"], mods["kg"], mods["synth"]
    if not os.getenv("ANTHROPIC_MODEL"):
        # Mentor default (claude-3-5-sonnet-latest) was retired; their synth file's MODEL is current.
        os.environ["ANTHROPIC_MODEL"] = getattr(synth, "MODEL", "claude-sonnet-4-6")
    routing = mgr.process_query(question)
    active = {e["Tool"] for e in routing}

    kg_rows, stability_text = [], ""
    if "Knowledge Graph LLM" in active:
        ensure_database()
        # Mentor manager calls query_kg with the raw question as Subquery.
        kg_rows = kgmod.query_kg({"Subquery": question, "Keywords": []}) or []
    if "Stability Analysis" in active:
        io_m, stab = payload.get("IO Sender", {}).get("live_metrics", {}), payload.get("Stability Analysis", {})
        raw = mods["stability"].analyze_stability({
            "current_rpm": io_m.get("current_rpm", 0), "current_adoc": stab.get("current_adoc", 0),
            "lobe_speeds": stab.get("lobe_speeds", []), "lobe_adocs": stab.get("lobe_adocs", [])})
        stability_text = mgr.format_stability_results(raw)
    else:
        raw = None

    context = "\n\n".join(x for x in (mgr.filter_machine_context(payload, active),
                                      mgr.format_kg_results(kg_rows), stability_text,
                                      ("=== CURRENT INTERFACE STATE ===\n" + extra_context) if extra_context else "") if x)
    from anthropic import Anthropic
    client = Anthropic(api_key=os.environ.get("ANTHROPIC_API_KEY"))
    prompt = (f"Original Issue: {question}\n\nBased on the provided machine context, stability analysis, "
              "and knowledge graph references, provide up to 4 prioritized solution options to address "
              "the user's issue. Rank the most viable option first and rely explicitly on the machine "
              "context provided.")
    answer = synth.ask_claude(client=client, history={"conversation": [], "selected_solutions": []},
                              question=prompt, machine_context=context)
    return dict(answer=answer, routing=routing, kg_rows=kg_rows, stability=raw, prompt=prompt,
                tools=sorted(active), engine=f"mentor LLM_manager + LLM_KG + claude_llm_synth ({mods['root']})")
