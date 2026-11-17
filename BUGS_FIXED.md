# Bugs fixed in `--fixed` mode (simulator only)

`--fixed` runs the team's own `LLM_KG.query_kg()` on a second in-memory copy of `LLMs/LLM_KG.py`
with only the 5 changes below. The UROP repo is not edited; the Aura graph is only read.
Default `--real-graph` mode still runs the team code unchanged, for comparison.

All results below come from the real Aura graph (1,273 nodes, 3,352 relationships).
The machine, tap tests, G-code, mill, sensors and chatter detector are still simulated.

## 1. Keyword search: `length()` -> `size()`  (`DIRECT_CYPHER`)
```cypher
-- before
WHERE clean_name = clean_kw OR (clean_name CONTAINS clean_kw AND length(clean_kw) > 3)
-- after
WHERE clean_name = clean_kw OR (clean_name CONTAINS clean_kw AND size(clean_kw) > 3)
```
- Goal of the line: allow partial name matches only for keywords longer than 3 letters.
- In Neo4j 5, `length()` only accepts a path, so Aura returns
  `Type mismatch: expected Path but was String` and the whole query fails.
- `query_kg` catches the error and prints a warning, so it fails silently.
- After: "How do I fix chatter?" grounds 48 keyword rows (Chatter, Tool Chatter, Spindle Speed, ...).

## 2. Fix query arrow direction  (`HARDCODED_CYPHER_WITH_PARAMS`)
```cypher
-- before
(ca:DomainEntity {entity_type:'CorrectiveAction'})<-[:ADDRESSES|CHANGES|INCREASES|DECREASES*1..2]-(p)
-- after
(ca:DomainEntity {entity_type:'CorrectiveAction'})-[:ADDRESSES|CHANGES|INCREASES|DECREASES*1..2]->(p)
```
- The extractor schema and the real graph store fix -> property (~95 edges that way, 3 the other way).
- Before: 0 rows even when the template runs. In unchanged team mode it usually doesn't run at all,
  because it needs grounded nodes from steps 1-2, which both return nothing.
- After: the template runs and returns 20 rows for "How do I fix chatter?": 7 fixes for Chatter and 13 for
  Tool Breakage (spindle speed is linked to both).

## 3. Vector search syntax  (`VECTOR_CYPHER_MODERN`)
- `VECTOR SEARCH INDEX ... FOR $embedding` is rejected by Aura 5.27 (`Invalid input 'VECTOR'`).
- The team code already falls back to `CALL db.index.vector.queryNodes(...)` on every keyword.
- Fixed mode uses that legacy query directly. Only a fix for this Aura version; newer Neo4j may accept the new syntax.

## 4. Vector cutoff 0.85 -> 0.72  (`VECTOR_SCORE_THRESHOLD`)
- Best real scores: "chatter" -> Chatter Vibration 0.730, Chatter 0.725; "spindle speed" -> 0.838;
  "coolant" -> 0.794. Nothing reaches 0.85, so vector search always returned 0 rows.
- 0.72 is a demo value picked to let the exact chatter matches through. It is NOT tuned; the graph owner
  should pick it from a labeled set of questions.

## 5. Embedding settings  (`get_llm_and_embeddings`)
- The team builds `OpenAIEmbeddings(...)` with LangChain's default `check_embedding_ctx_length=True`, which
  sends token IDs instead of the text. Through the Parley endpoint this gives wrong vectors: "chatter" lands
  nearest "B Datum" (0.615).
- Fixed mode passes `check_embedding_ctx_length=False` (sends plain text): "chatter" -> Chatter Vibration 0.73.
- Caveat: seen with Parley's OpenAI-compatible endpoint. With the real OpenAI API, token IDs may work fine,
  so ask which endpoint the team uses.

## Results, machine A demo (real graph, fixed mode)
| Question | Graph path used | Graph rows |
|---|---|---|
| How do I fix chatter? | fix template (bug 2) | 20 (7 for Chatter, e.g. Increase Spindle Speed, Lower Feed Rate, Reduce Stepovers With More Radial And Less Axial Depth) |
| What causes chatter on this machine? | Claude-written Cypher (template needs a fix question) | 13 causes, e.g. Axial Depth Of Cut, Spindle Speed, Flute Length |
| How do I stop coolant foaming? | fix template | 3 unrelated rows (Tool Wear fixes); Claude correctly said the graph has no foaming info |
| 3 chatter alerts | fix template | 8 each |

Scenario suite in fixed mode: 10/10 passed (plus 1 informational case).

## Still not fixed (not query bugs)
- Fixes for other failure modes (Tool Breakage) are mixed into chatter answers.
- Unrelated questions can still match loosely related rows (coolant foaming -> tool wear).
- Claude-written Cypher (used for "why" questions) still varies run to run.
- Graph content: "Shut Off Coolant" listed as a chatter fix.
