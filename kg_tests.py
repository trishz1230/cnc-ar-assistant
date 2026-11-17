"""Knowledge-graph test cases (real Aura graph, READ-ONLY). python kg_tests.py
Part 1 runs each query test twice: with the team's LLM_KG.py code as written ("team") and with the
simulator's 5 fixes ("fixed"). Part 2 checks the graph content itself (same for both modes).
Writes results/kg_tests.md and results/kg_tests.json."""
import json
import os
from pathlib import Path

from pipeline.kg_neo4j import FIXED_NS, KG, TEAM_NS

ROOT = Path(__file__).resolve().parent
kg = KG.real(mode="fixed")
kg.llm_enabled = False
results = []


def q(cypher, params=None):
    """Run read-only; return (rows, error)."""
    try:
        return kg.run(cypher, params or {}, "kg test"), None
    except Exception:
        return [], kg.log[-1]["error"]


def record(test, mode, ok, expected, got, cypher="", params=None, rows=None, error=None, note=""):
    results.append(dict(test=test, mode=mode, passed=bool(ok), expected=expected, got=got, cypher=cypher.strip(),
                        params=params or {}, rows=(rows or [])[:10], error=error, note=note))
    print(f"{'PASS' if ok else 'FAIL'} [{mode:5}] {test}: {got}")


def embed_text(word):
    return kg._embed([word])[0]


VEC = embed_text("chatter")
VEC_P = lambda ns: {"index_name": ns["VECTOR_INDEX_NAME"], "embedding": VEC, "threshold": ns["VECTOR_SCORE_THRESHOLD"]}
SHOW = lambda p: {**p, "embedding": f"<{len(VEC)} numbers for 'chatter'>"} if "embedding" in p else p
causes = [r["p"] for r in q("MATCH (p:DomainEntity)-[:CAN_CAUSE*1..2]->(:DomainEntity {name:'Chatter'}) "
                             "RETURN DISTINCT p.name AS p LIMIT 15")[0]]

for mode, ns in [("team", TEAM_NS), ("fixed", FIXED_NS)]:
    # Q1 keyword search
    rows, err = q(ns["DIRECT_CYPHER"], {"keywords": ["chatter"]})
    names = sorted({r["name"] for r in rows})
    record("Q1 keyword search for 'chatter' finds the Chatter node", mode, "Chatter" in names and not err,
           "no error; rows include 'Chatter'", err or f"{len(rows)} rows: {names[:6]}", ns["DIRECT_CYPHER"],
           {"keywords": ["chatter"]}, rows, err)
    # Q2 fix template
    p = {"fm_list": ["Chatter"], "param_list": causes}
    rows, err = q(ns["HARDCODED_CYPHER_WITH_PARAMS"], p)
    fixes = sorted({r["CorrectiveAction"] for r in rows if r.get("FailureMode") == "Chatter"})
    record("Q2 fix template returns corrective actions for Chatter", mode, bool(fixes) and not err,
           ">= 1 CorrectiveAction row for FailureMode 'Chatter'", err or f"{len(rows)} rows, chatter fixes: {fixes[:6]}",
           ns["HARDCODED_CYPHER_WITH_PARAMS"], p, rows, err,
           note="params = graph nodes that CAN_CAUSE Chatter" + (
               "; rows for other failure modes are also returned (mixed results)" if len(rows) > len(fixes) else ""))
    # Q3 vector syntax
    rows, err = q(ns["VECTOR_CYPHER_MODERN"], VEC_P(ns))
    record("Q3 primary vector query runs on Aura", mode, not err, "no syntax error",
           err or "ran" + (" (fixed mode uses the legacy CALL db.index.vector.queryNodes form)" if mode == "fixed" else ""),
           ns["VECTOR_CYPHER_MODERN"], SHOW(VEC_P(ns)), rows, err)
    # Q4 vector threshold
    rows, err = q(ns["VECTOR_CYPHER_LEGACY"], VEC_P(ns))
    top, _ = q("CALL db.index.vector.queryNodes($index_name, 3, $embedding) YIELD node, score "
               "RETURN node.name AS name, round(score, 3) AS score", VEC_P(ns))
    record(f"Q4 vector search for 'chatter' passes the {ns['VECTOR_SCORE_THRESHOLD']} cutoff", mode, bool(rows) and not err,
           ">= 1 row", err or f"{len(rows)} rows; best scores in graph: {[(t['name'], t['score']) for t in top]}",
           ns["VECTOR_CYPHER_LEGACY"], SHOW(VEC_P(ns)), rows, err)
    # Q5 embedding request format (LangChain default sends token IDs)
    if os.getenv("PARLEY_API_KEY"):
        from langchain_openai import OpenAIEmbeddings
        emb = OpenAIEmbeddings(model=os.getenv("PARLEY_EMBED_MODEL", "text-embedding-3-small"), api_key=os.getenv("PARLEY_API_KEY"),
                               base_url=os.getenv("PARLEY_BASE_URL", "https://parley.api.mit.edu/v1"),
                               check_embedding_ctx_length=(mode == "team"))
        nn, err = q("CALL db.index.vector.queryNodes($index_name, 1, $embedding) YIELD node, score "
                    "RETURN node.name AS name, round(score, 3) AS score",
                    {"index_name": ns["VECTOR_INDEX_NAME"], "embedding": emb.embed_query("chatter")})
        record("Q5 embedding 'chatter' the team's way lands nearest a chatter node", mode,
               nn and "chatter" in str(nn[0]["name"]).lower(), "nearest node name contains 'chatter'",
               err or f"nearest: {nn[0]['name']} ({nn[0]['score']})", note="seen via Parley; may not happen on OpenAI directly (less certain)")
    # Q6 end to end, without the Claude-written-Cypher fallback (that step varies run to run)
    kg.mode = mode
    out = kg._team_exact("How do I fix chatter?", ["chatter", "spindle speed", "axial depth of cut"])
    fx = [r for r in out["rows"] if isinstance(r, dict) and r.get("CorrectiveAction")]
    record("Q6 query_kg('How do I fix chatter?') returns fixes from the graph (no LLM fallback)", mode, bool(fx),
           ">= 1 CorrectiveAction row", f"{len(out['rows'])} rows; steps: " + " | ".join(
               f"{s['label'][:40]}{' ERROR' if s.get('error') else ''} ({len(s['rows'])})" for s in out["steps"]),
           note="with the team code, the real system then asks Claude to write Cypher; results vary and can fail")

# ---- Part 2: graph content ----
safety = ["Shut Off Coolant", "Feed Hold", "Feed Hold Machine"]
c = "MATCH (a:DomainEntity)-[:RESOLVES]->(:DomainEntity {name:'Chatter'}) WHERE a.name IN $names RETURN a.name AS fix"
rows, err = q(c, {"names": safety})
record("C1 safety steps are not stored as chatter fixes", "graph", not rows, "0 of " + str(safety),
       f"stored as fixes: {[r['fix'] for r in rows]}", c, {"names": safety}, rows, err,
       note="'Shut Off Coolant' comes from an interview: 'feed hold the machine, maybe shut the coolant off... and check'")
c = "MATCH (n:DomainEntity) WHERE toLower(n.name) CONTAINS 'chatter' RETURN n.name AS name, n.entity_type AS type"
rows, err = q(c)
record("C2 'chatter' is one concept in the graph", "graph", len(rows) <= 1, "1 node (or linked synonyms)",
       f"{len(rows)} separate nodes: {[(r['name'], r['type']) for r in rows]}", c, {}, rows, err,
       note="fix and cause links are split across these nodes, so a search that finds one misses the others")
c = "MATCH (n:DomainEntity) WHERE n.embedding IS NULL RETURN n.name AS name, n.entity_type AS type"
rows, err = q(c)
record("C3 every entity has an embedding (needed by vector search)", "graph", not rows, "0 missing",
       f"{len(rows)} missing: {[r['name'] for r in rows]}", c, {}, rows, err)
c = ("MATCH (a)-[r:ADDRESSES|CHANGES|INCREASES|DECREASES|RESOLVES]->(b) WHERE b.entity_type = 'CorrectiveAction' "
     "RETURN a.name AS source, type(r) AS rel, b.name AS action")
rows, err = q(c)
record("C4 corrective-action links all point action -> target", "graph", not rows, "0 reversed links",
       f"{len(rows)} reversed: {[(r['source'], r['rel'], r['action']) for r in rows][:5]}", c, {}, rows, err)

out = ROOT / "results"
(out / "kg_tests.json").write_text(json.dumps(results, indent=1, default=str))
md = ["# Knowledge-graph test cases (real graph, read-only)", "",
      "`team` = LLM_KG.py as written. `fixed` = simulator copy with the 5 fixes (UROP repo unchanged). `graph` = graph content.", "",
      "| Test | Mode | Result | Expected | Got |", "|---|---|---|---|---|"]
md += [f"| {r['test']} | {r['mode']} | {'PASS' if r['passed'] else 'FAIL'} | {r['expected']} | {str(r['got'])[:160].replace('|', '/')} |" for r in results]
md += ["", "## Details"]
for r in results:
    md += [f"### {r['test']} ({r['mode']}): {'PASS' if r['passed'] else 'FAIL'}", r["note"] and f"_{r['note']}_" or "",
           f"```cypher\n{r['cypher']}\n```" if r["cypher"] else "",
           f"params: `{json.dumps(SHOW(r['params']) if isinstance(r['params'], dict) else r['params'], default=str)[:400]}`" if r["params"] else "",
           f"error: `{r['error']}`" if r["error"] else "", ""]
(out / "kg_tests.md").write_text("\n".join(md))
print(f"\nteam {sum(r['passed'] for r in results if r['mode']=='team')}/{sum(r['mode']=='team' for r in results)}, "
      f"fixed {sum(r['passed'] for r in results if r['mode']=='fixed')}/{sum(r['mode']=='fixed' for r in results)}, "
      f"graph content {sum(r['passed'] for r in results if r['mode']=='graph')}/{sum(r['mode']=='graph' for r in results)}")
