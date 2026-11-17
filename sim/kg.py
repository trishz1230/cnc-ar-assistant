"""Step 2 (knowledge-graph query).

MiniGraph mirrors the ranked-fix query in query_script/config.py
(cause -[:CAN_CAUSE*1..2]-> failure mode, fix -[:ADDRESSES|CHANGES|INCREASES|DECREASES]-> cause,
ranked by hasResolves then path length), plus one addition: each cause is checked
against the live, normalized data and marked supported / ruled out / unknown.
"""
import json
import operator
from collections import defaultdict
from pathlib import Path

OPS = {">": operator.gt, "<": operator.lt, ">=": operator.ge, "<=": operator.le}
PARAM_RELS = {"ADDRESSES", "CHANGES", "INCREASES", "DECREASES"}

# Same query shape for the real Neo4j graph (read-only). Untested: the Aura instance
# was unreachable when this was written.
RANKED_FIX_CYPHER = """
MATCH (fm:DomainEntity {entity_type: 'FailureMode'}) WHERE fm.name = $failure_mode
MATCH path1 = (p:DomainEntity)-[:CAN_CAUSE*1..2]->(fm)
OPTIONAL MATCH path2 = (ca:DomainEntity {entity_type: 'CorrectiveAction'})
                       -[:ADDRESSES|CHANGES|INCREASES|DECREASES]->(p)
OPTIONAL MATCH (ca)-[r:RESOLVES]->(fm)
RETURN p.name AS cause, p.entity_type AS cause_type, length(path1) AS cause_len,
       ca.name AS fix, CASE WHEN r IS NULL THEN 0 ELSE 1 END AS has_resolves
"""


def ranked_fixes_neo4j(driver, failure_mode):
    with driver.session() as s:
        return s.execute_read(lambda tx: tx.run(RANKED_FIX_CYPHER, failure_mode=failure_mode).data())


class MiniGraph:
    def __init__(self, path=Path(__file__).resolve().parent.parent / "data" / "mini_graph.json"):
        data = json.loads(Path(path).read_text())
        self.nodes = {n["name"]: n for n in data["nodes"]}
        self.out = defaultdict(list)
        self.inc = defaultdict(list)
        for s, r, t in data["relationships"]:
            self.out[s].append((r, t))
            self.inc[t].append((r, s))

    def failure_modes(self):
        return [n for n, v in self.nodes.items() if v["entity_type"] == "FailureMode"]

    def _causes(self, fm, max_hops=2):
        found, frontier = {}, [fm]
        for hop in range(1, max_hops + 1):
            nxt = []
            for node in frontier:
                for r, src in self.inc[node]:
                    if r == "CAN_CAUSE" and src not in found:
                        found[src] = hop
                        nxt.append(src)
            frontier = nxt
        return found

    def check_cause(self, name, evidence):
        d = self.nodes[name].get("definition")
        if not d:
            return "unknown", "no measurable definition", None
        v = evidence.get(d["signal"])
        if v is None:
            return "unknown", f"{d['meaning']} (not measured)", d.get("ask")
        hit = OPS[d["op"]](v, d["value"])
        why = f"{d['signal']} = {v:.2f} ({'meets' if hit else 'does not meet'} rule {d['op']} {d['value']}: {d['meaning']})"
        return ("supported" if hit else "ruled_out"), why, None

    def query(self, fm, evidence):
        causes = []
        for p, hops in self._causes(fm).items():
            status, why, ask = self.check_cause(p, evidence)
            causes.append(dict(cause=p, type=self.nodes[p]["entity_type"], hops=hops,
                               status=status, why=why, ask=ask))
        fixes = {}
        for c in causes:
            if c["status"] == "ruled_out":
                continue
            for r, ca in self.inc[c["cause"]]:
                if r in PARAM_RELS and self.nodes[ca]["entity_type"] == "CorrectiveAction":
                    has_res = ("RESOLVES", fm) in self.out[ca]
                    key = (0 if c["status"] == "supported" else 1, -int(has_res), c["hops"] + 1)
                    if ca not in fixes or key < fixes[ca]["rank"]:
                        fixes[ca] = dict(fix=ca, via_cause=c["cause"], cause_status=c["status"],
                                         has_resolves=has_res, rank=key)
        for r, ca in self.inc[fm]:
            if r == "RESOLVES" and ca not in fixes:
                linked = [c for c in causes if ("ADDRESSES", c["cause"]) in self.out[ca]
                          or any((rr, c["cause"]) in self.out[ca] for rr in PARAM_RELS)]
                if linked and all(c["status"] == "ruled_out" for c in linked):
                    continue
                fixes[ca] = dict(fix=ca, via_cause=None, cause_status="direct", has_resolves=True, rank=(1, -1, 1))
        ranked = sorted(fixes.values(), key=lambda x: x["rank"])
        for f in ranked:
            f.pop("rank")
        questions = [c["ask"] for c in causes if c["status"] == "unknown" and c["ask"]]
        return dict(failure_mode=fm, causes=causes, ranked_fixes=ranked, questions_for_machinist=questions)
