"""Knowledge-graph access for the simulation.

Loads the stand-in graph (data/mini_graph.json) into a LOCAL Neo4j and runs the team's own
Cypher templates from LLMs/LLM_KG.py against it. Every query is logged with its exact text,
parameters and rows so the demo can show "what the query looks like".
Writes are refused unless the URI points at localhost, so the shared Aura graph can't be changed.
With SIM_GRAPH=real (or KG.real()), it connects to the team's Aura graph from NEO4J_URI /
NEO4J_USERNAME / NEO4J_PASSWORD and runs every query in a READ transaction.
"""
import contextlib
import io
import json
import os
import time
from pathlib import Path

from neo4j import GraphDatabase

from . import teamcode

ROOT = Path(__file__).resolve().parents[1]
URI = os.getenv("SIM_NEO4J_URI", "bolt://localhost:7687")
USER = os.getenv("SIM_NEO4J_USER", "neo4j")
PASSWORD = os.getenv("SIM_NEO4J_PASSWORD", "simpassword123")
ALLOWED_RELS = {"CAN_CAUSE", "RESOLVES", "ADDRESSES", "CHANGES", "INCREASES", "DECREASES",
                "WHEN_INCREASED_INCREASES", "WHEN_INCREASED_DECREASES"}
REPAIR_WORDS = ["fix", "resolve", "correct", "prevent", "reduce", "stop", "troubleshoot",
                "action", "solve", "how do i"]  # same list as LLM_KG.query_kg

TEAM = teamcode.llm_kg_cypher()
TEAM_NS = teamcode.load("LLMs/LLM_KG.py")

# "fixed" mode: a second, separate copy of the team's LLM_KG.py with only the broken pieces repaired.
# query_kg() itself is the team's function; it just sees these four constants instead of the originals.
FIXED_NS = teamcode.load("LLMs/LLM_KG.py")
FIXES = {
    "DIRECT_CYPHER": ("length(clean_kw)", "size(clean_kw)"),
    "HARDCODED_CYPHER_WITH_PARAMS": ("(ca:DomainEntity {entity_type: 'CorrectiveAction'})<-[:ADDRESSES|CHANGES|INCREASES|DECREASES*1..2]-(p)",
                                     "(ca:DomainEntity {entity_type: 'CorrectiveAction'})-[:ADDRESSES|CHANGES|INCREASES|DECREASES*1..2]->(p)"),
}
for _k, (_old, _new) in FIXES.items():
    assert _old in FIXED_NS[_k], f"team {_k} changed; update FIXES"
    FIXED_NS[_k] = FIXED_NS[_k].replace(_old, _new)
FIXED_NS["VECTOR_CYPHER_MODERN"] = FIXED_NS["VECTOR_CYPHER_LEGACY"]  # Aura 5.27 has no VECTOR SEARCH syntax
FIXED_NS["VECTOR_SCORE_THRESHOLD"] = 0.72  # exact-name matches score 0.725-0.84 on the real graph; 0.85 lets none through
DIRECT_CYPHER_SIZE = TEAM["DIRECT_CYPHER"].replace("length(clean_kw)", "size(clean_kw)")

# extractor.py declares CorrectiveAction -[:ADDRESSES|...]-> property, but the team's
# HARDCODED_CYPHER_WITH_PARAMS walks it as property -> CorrectiveAction, so it returns no rows.
# This copy follows the extractor's direction.
SCHEMA_DIRECTION_CYPHER = """
MATCH (fm:DomainEntity {entity_type: 'FailureMode'}) WHERE fm.name IN $fm_list
MATCH (p:DomainEntity) WHERE p.name IN $param_list
MATCH (p)-[:CAN_CAUSE*1..2]->(fm)
MATCH (ca:DomainEntity {entity_type: 'CorrectiveAction'})-[:ADDRESSES|CHANGES|INCREASES|DECREASES]->(p)
OPTIONAL MATCH (ca)-[r:RESOLVES]->(fm)
RETURN DISTINCT ca.name AS CorrectiveAction, p.name AS Parameter, fm.name AS FailureMode,
       CASE WHEN r IS NULL THEN 0 ELSE 1 END AS hasResolves
ORDER BY hasResolves DESC
"""


class KG:
    def __init__(self, uri=URI, user=USER, password=PASSWORD, mode=None):
        self.uri, self._auth = uri, (user, password)
        self.host = uri.split("//")[-1].split(":")[0]
        self.local = self.host in ("localhost", "127.0.0.1")
        self.driver = GraphDatabase.driver(uri, auth=(user, password), notifications_min_severity="OFF",
                                           connection_timeout=20, max_transaction_retry_time=30)
        self.log = []
        self.name = "practice graph (local Neo4j)" if self.local else f"real team graph ({self.host}, read-only)"
        self._vector = None
        # "team": run LLMs/LLM_KG.query_kg exactly as written (what the real system does).
        # "corrected": the sim's step-by-step mirror with the two fixed query copies.
        self.mode = mode or os.getenv("SIM_QUERY_MODE") or ("corrected" if self.local else "team")
        self._team_graph = None
        if self.mode == "team":
            self.name += ", team query code unchanged"
        elif self.mode == "fixed":
            self.name += ", team query code with 5 bug fixes"
        else:
            self.name += ", with corrected query copies"

    @classmethod
    def real(cls, mode=None):
        return cls(os.environ["NEO4J_URI"], os.environ.get("NEO4J_USERNAME") or os.environ.get("NEO4J_USER", "neo4j"),
                   os.environ["NEO4J_PASSWORD"], mode=mode)

    @classmethod
    def from_env(cls):
        return cls.real() if os.getenv("SIM_GRAPH") == "real" else cls()

    def prepare(self):
        """Practice graph: (re)load it. Real graph: never write, just report its size."""
        if self.local:
            return self.load_mini_graph()
        return self.run("MATCH (n) WITH count(n) AS nodes MATCH ()-[r]->() RETURN nodes, count(r) AS rels",
                        label="graph size")[0]

    def close(self):
        self.driver.close()

    def run(self, cypher, params=None, label=""):
        t0 = time.time()
        entry = dict(label=label, cypher=cypher.strip(), params=params or {}, rows=[], error=None)
        self.log.append(entry)
        try:
            with self.driver.session(default_access_mode="READ") as s:
                entry["rows"] = s.execute_read(lambda tx: [r.data() for r in tx.run(cypher, params or {})])
        except Exception as e:
            entry["error"] = f"{type(e).__name__}: {getattr(e, 'message', None) or str(e).splitlines()[0]}"
            raise
        finally:
            entry["ms"] = round(1000 * (time.time() - t0), 1)
        return entry["rows"]

    def load_mini_graph(self, path=ROOT / "data" / "mini_graph.json"):
        if not self.local:
            raise RuntimeError(f"refusing to write to non-local graph {self.host}")
        g = json.loads(Path(path).read_text())
        with self.driver.session() as s:
            s.run("MATCH (n:DomainEntity {sim: true}) DETACH DELETE n")
            for n in g["nodes"]:
                s.run("CREATE (e:DomainEntity {name: $name, entity_type: $et, sim: true, "
                      "definition: $d})", name=n["name"], et=n["entity_type"],
                      d=json.dumps(n["definition"]) if "definition" in n else None)
            for a, rel, b in g["relationships"]:
                if rel not in ALLOWED_RELS:
                    raise ValueError(rel)
                s.run(f"MATCH (a:DomainEntity {{name: $a, sim: true}}), (b:DomainEntity {{name: $b, sim: true}}) "
                      f"CREATE (a)-[:{rel}]->(b)", a=a, b=b)
        return len(g["nodes"]), len(g["relationships"])

    def _embed(self, texts):
        key = os.getenv("PARLEY_API_KEY") or os.getenv("API_KEY")
        if not key:
            return None
        from openai import OpenAI
        c = OpenAI(api_key=key, base_url=os.getenv("PARLEY_BASE_URL", "https://parley.api.mit.edu/v1"))
        model = os.getenv("PARLEY_EMBED_MODEL") or os.getenv("OPENAI_EMBED_MODEL", "text-embedding-3-small")
        return [d.embedding for d in c.embeddings.create(model=model, input=texts).data]

    def _vector_ground(self, keywords, steps):
        """LLM_KG.query_kg step 2: embed each keyword, run the team's vector Cypher.
        Only when the graph has the team's vector index (the practice graph has no embeddings)."""
        if self._vector is None:
            idx = [r["name"] for r in self.run("SHOW INDEXES YIELD name, type WHERE type = 'VECTOR' RETURN name",
                                               label="vector indexes")]
            self.log.pop()
            self._vector = TEAM["VECTOR_INDEX_NAME"] in idx
        kws = [k for k in keywords if k]
        if not self._vector or not kws:
            return []
        try:
            vecs = self._embed(kws)
        except Exception:
            vecs = None
        if not vecs:
            return []
        out = []
        for kw, vec in zip(kws, vecs):
            params = {"index_name": TEAM["VECTOR_INDEX_NAME"], "embedding": vec,
                      "threshold": TEAM["VECTOR_SCORE_THRESHOLD"]}
            try:
                rows = self.run(TEAM["VECTOR_CYPHER_MODERN"], params, f"1v. vector search '{kw}' (team VECTOR_CYPHER_MODERN)")
            except Exception:
                steps.append(self.log[-1])
                rows = self.run(TEAM["VECTOR_CYPHER_LEGACY"], params, f"1v. vector search '{kw}' (team VECTOR_CYPHER_LEGACY)")
            self.log[-1]["params"] = {**params, "embedding": f"<{len(vec)} numbers for '{kw}'>"}
            steps.append(self.log[-1])
            out += [dict(name=r.get("connected_name") or r.get("connected_id"), entity_type=r.get("connected_entity_type"))
                    for r in rows if r.get("connected_name") or r.get("connected_id")]
        return out

    def _label(self, cypher):
        c = cypher.strip()
        if self.mode == "fixed":
            fixed = {"DIRECT_CYPHER": "1. ground keywords (FIXED DIRECT_CYPHER: size())",
                     "VECTOR_CYPHER_LEGACY": "2. vector search (FIXED: legacy syntax, threshold 0.72)",
                     "HARDCODED_CYPHER_WITH_PARAMS": "3. causes + fixes (FIXED HARDCODED_CYPHER_WITH_PARAMS: arrow direction)"}
            for k, v in fixed.items():
                if c == FIXED_NS[k].strip():
                    return v
        names = {"DIRECT_CYPHER": "1. ground keywords (team DIRECT_CYPHER)",
                 "VECTOR_CYPHER_MODERN": "2. vector search (team VECTOR_CYPHER_MODERN)",
                 "VECTOR_CYPHER_LEGACY": "2. vector search (team VECTOR_CYPHER_LEGACY)",
                 "HARDCODED_CYPHER_WITH_PARAMS": "3. causes + fixes (team HARDCODED_CYPHER_WITH_PARAMS)",
                 "HARDCODED_CYPHER_FALLBACK": "3. fixes only (team HARDCODED_CYPHER_FALLBACK)"}
        for k, v in names.items():
            if c == TEAM_NS[k].strip():
                return v
        if c.startswith("SHOW INDEXES") or c.startswith("MATCH (n) RETURN count(n)"):
            return "team helper query"
        return "4. Cypher written by Claude (team CYPHER_PROMPT / REPAIR_PROMPT)"

    def _team_objects(self):
        """Graph / LLM / embeddings objects for the team's query_kg. The graph is a LangChain Neo4jGraph
        whose query() logs and runs every statement in a READ transaction, so even LLM-written Cypher can't write."""
        if self._team_graph is None:
            from langchain_neo4j import Neo4jGraph
            kg = self

            class ReadOnlyLoggedGraph(Neo4jGraph):
                def query(self, query, params=None, session_params=None):
                    if getattr(self, "_logging", False):
                        enc = {k: (f"<{len(v)} numbers>" if isinstance(v, list) and len(v) > 50 else v)
                               for k, v in (params or {}).items()}
                        rows = kg.run(query, params or {}, kg._label(query))
                        kg.log[-1]["params"] = enc
                        return rows
                    with self._driver.session(database=self._database, default_access_mode="READ") as s:
                        return s.execute_read(lambda tx: [r.data() for r in tx.run(query, params or {})])

            # LangChain defaults the database to "neo4j"; Aura's is named after the instance (the team's .env sets NEO4J_DATABASE).
            db = os.getenv("NEO4J_DATABASE") or self.run("CALL db.info() YIELD name RETURN name", label="database name")[0]["name"]
            self.log.pop()
            self._team_graph = ReadOnlyLoggedGraph(url=self.uri, username=self._auth[0], password=self._auth[1], database=db)
            self._team_graph._logging = True
        key = os.getenv("PARLEY_API_KEY")
        base = os.getenv("PARLEY_BASE_URL", "https://parley.api.mit.edu/v1")
        from langchain_openai import ChatOpenAI, OpenAIEmbeddings
        # Team constructor uses LangChain's default check_embedding_ctx_length=True, which sends token IDs instead of
        # text; Parley embeds those as something else ("chatter" lands nearest "B Datum"). Fixed mode sends text.
        emb = OpenAIEmbeddings(model=os.getenv("PARLEY_EMBED_MODEL", "text-embedding-3-small"), api_key=key, base_url=base,
                               check_embedding_ctx_length=(self.mode != "fixed"))
        # Team code uses ChatAnthropic; the Anthropic key is invalid, so the same Claude model runs via Parley.
        llm = ChatOpenAI(model=os.getenv("SIM_LLM_MODEL", "claude-sonnet-4-6"), api_key=key, base_url=base,
                         max_tokens=TEAM_NS["TOKEN_CAP_CYPHER_GEN"]) if (key and self.llm_enabled) else _NoLLM()
        return self._team_graph, llm, emb

    llm_enabled = True

    def _team_exact(self, subquery, keywords):
        graph, llm, emb = self._team_objects()
        start = len(self.log)
        out, err, rows = io.StringIO(), None, []
        with contextlib.redirect_stdout(out):
            try:
                ns = FIXED_NS if self.mode == "fixed" else TEAM_NS
                rows = ns["query_kg"]({"Subquery": subquery, "Keywords": keywords}, graph=graph,
                                           llm_query=llm, embeddings=emb)
            except Exception as e:
                err = f"{type(e).__name__}: {str(e).splitlines()[0][:300]}"
        steps = [e for e in self.log[start:] if e["label"] != "team helper query"]
        console = [l for l in out.getvalue().splitlines() if l.strip()]
        if console or err:
            steps.append(dict(label="team code console output (warnings it prints and continues past)",
                              cypher="\n".join(console[:40]), params={}, rows=[], error=err))
        return dict(graph=self.name, mode=self.mode, subquery=subquery, keywords=keywords,
                    rows=rows or [], steps=steps, error=err)

    def query_like_team(self, subquery, keywords):
        if self.mode in ("team", "fixed"):
            return self._team_exact(subquery, keywords)
        return self.query_corrected(subquery, keywords)

    def query_corrected(self, subquery, keywords):
        """Mirror of LLM_KG.query_kg: 1. direct keyword grounding, 1v. vector grounding (only if the
        graph has the team's vector index), 2. the fix template or a neighbourhood query."""
        steps = []
        try:
            grounded = self.run(TEAM["DIRECT_CYPHER"], {"keywords": keywords}, "1. ground keywords (team DIRECT_CYPHER)")
            steps.append(self.log[-1])
        except Exception:
            steps.append(self.log[-1])
            # Neo4j 5 rejects length() on strings; the team code swallows this error.
            grounded = self.run(DIRECT_CYPHER_SIZE, {"keywords": keywords},
                                "1b. ground keywords (sim copy: length(kw) -> size(kw))")
            steps.append(self.log[-1])
        grounded = list(grounded) + self._vector_ground(keywords, steps)
        fms = sorted({r["name"] for r in grounded if r["entity_type"] == "FailureMode"})
        params = sorted({r["name"] for r in grounded
                         if r["entity_type"] not in ("FailureMode", "CorrectiveAction")})
        seeking_fix = any(w in subquery.lower() for w in REPAIR_WORDS)
        rows = []
        if seeking_fix and fms:
            if params:
                rows = self.run(TEAM["HARDCODED_CYPHER_WITH_PARAMS"], {"fm_list": fms, "param_list": params},
                                "2. causes + fixes (HARDCODED_CYPHER_WITH_PARAMS)")
                steps.append(self.log[-1])
                if not rows:
                    rows = self.run(SCHEMA_DIRECTION_CYPHER, {"fm_list": fms, "param_list": params},
                                    "2a. causes + fixes (sim copy with extractor.py edge direction)")
                    steps.append(self.log[-1])
            if not rows:
                rows = self.run(TEAM["HARDCODED_CYPHER_FALLBACK"], {"fm_list": fms},
                                "2b. fixes only (HARDCODED_CYPHER_FALLBACK)")
                steps.append(self.log[-1])
        elif fms:
            # Team code asks an LLM to write Cypher here; the sim uses a fixed read-only neighbourhood query.
            rows = self.run("""
MATCH (fm:DomainEntity {entity_type:'FailureMode'}) WHERE fm.name IN $fm_list
OPTIONAL MATCH (cause:DomainEntity)-[:CAN_CAUSE]->(fm)
OPTIONAL MATCH (ca:DomainEntity)-[:RESOLVES]->(fm)
RETURN fm.name AS FailureMode, collect(DISTINCT cause.name) AS Causes, collect(DISTINCT ca.name) AS Fixes
""", {"fm_list": fms}, "2. neighbourhood (sim stand-in for LLM-written Cypher)")
            steps.append(self.log[-1])
        return dict(graph=self.name, subquery=subquery, keywords=keywords, failure_modes=fms, parameters=params,
                    seeking_fix=seeking_fix, rows=rows, steps=steps)


class _NoLLM:
    """Stand-in when the LLM is off: the team's LLM-written-Cypher step is reported as skipped."""
    def invoke(self, *a, **k):
        raise RuntimeError("LLM disabled (--no-llm): team step 'Claude writes Cypher' skipped")

    def bind(self, **k):
        return self
