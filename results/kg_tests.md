# Knowledge-graph test cases (real graph, read-only)

`team` = LLM_KG.py as written. `fixed` = simulator copy with the 5 fixes (UROP repo unchanged). `graph` = graph content.

| Test | Mode | Result | Expected | Got |
|---|---|---|---|---|
| Q1 keyword search for 'chatter' finds the Chatter node | team | FAIL | no error; rows include 'Chatter' | CypherSyntaxError: Type mismatch: expected Path but was String (line 7, column 48 (offset: 212))
"   OR (clean_name CONTAINS clean_kw AND length(clean_kw) > 3)" |
| Q2 fix template returns corrective actions for Chatter | team | FAIL | >= 1 CorrectiveAction row for FailureMode 'Chatter' | 0 rows, chatter fixes: [] |
| Q3 primary vector query runs on Aura | team | FAIL | no syntax error | CypherSyntaxError: Invalid input 'VECTOR': expected 'ALTER', 'ORDER BY', 'CALL', 'CREATE', 'LOAD CSV', 'START DATABASE', 'STOP DATABASE', 'DEALLOCATE', 'DELETE' |
| Q4 vector search for 'chatter' passes the 0.85 cutoff | team | FAIL | >= 1 row | 0 rows; best scores in graph: [('Chatter Vibration', 0.73), ('Chatter', 0.725), ('Tool Chatter', 0.719)] |
| Q5 embedding 'chatter' the team's way lands nearest a chatter node | team | FAIL | nearest node name contains 'chatter' | nearest: B Datum (0.615) |
| Q6 query_kg('How do I fix chatter?') returns fixes from the graph (no LLM fallback) | team | FAIL | >= 1 CorrectiveAction row | 0 rows; steps: 1. ground keywords (team DIRECT_CYPHER) ERROR (0) / 2. vector search (team VECTOR_CYPHER_MOD ERROR (0) / 2. vector search (team VECTOR_CYPHER_MOD |
| Q1 keyword search for 'chatter' finds the Chatter node | fixed | PASS | no error; rows include 'Chatter' | 4 rows: ['Chatter', 'Chatter Vibration', 'Tool Chatter', 'Tool Chatter/Jumping'] |
| Q2 fix template returns corrective actions for Chatter | fixed | PASS | >= 1 CorrectiveAction row for FailureMode 'Chatter' | 13 rows, chatter fixes: ['Conservative Feeds And Speeds', 'Decrease Spindle Speed', 'Increase Depth Of Cut', 'Increase Spindle Speed', 'Lower Feed Rate', 'Reduc |
| Q3 primary vector query runs on Aura | fixed | PASS | no syntax error | ran (fixed mode uses the legacy CALL db.index.vector.queryNodes form) |
| Q4 vector search for 'chatter' passes the 0.72 cutoff | fixed | PASS | >= 1 row | 5 rows; best scores in graph: [('Chatter Vibration', 0.73), ('Chatter', 0.725), ('Tool Chatter', 0.719)] |
| Q5 embedding 'chatter' the team's way lands nearest a chatter node | fixed | PASS | nearest node name contains 'chatter' | nearest: Chatter Vibration (0.73) |
| Q6 query_kg('How do I fix chatter?') returns fixes from the graph (no LLM fallback) | fixed | PASS | >= 1 CorrectiveAction row | 8 rows; steps: 1. ground keywords (FIXED DIRECT_CYPHER: (17) / 2. vector search (FIXED: legacy syntax,  (5) / 2. vector search (FIXED: legacy syntax,  (5) / 2.  |
| C1 safety steps are not stored as chatter fixes | graph | FAIL | 0 of ['Shut Off Coolant', 'Feed Hold', 'Feed Hold Machine'] | stored as fixes: ['Feed Hold Machine', 'Shut Off Coolant', 'Feed Hold'] |
| C2 'chatter' is one concept in the graph | graph | FAIL | 1 node (or linked synonyms) | 4 separate nodes: [('Chatter', 'FailureMode'), ('Tool Chatter', 'FailureMode'), ('Tool Chatter/Jumping', 'ToolState'), ('Chatter Vibration', 'ProcessState')] |
| C3 every entity has an embedding (needed by vector search) | graph | FAIL | 0 missing | 1 missing: ['Tapered Tool Geometry'] |
| C4 corrective-action links all point action -> target | graph | PASS | 0 reversed links | 0 reversed: [] |

## Details
### Q1 keyword search for 'chatter' finds the Chatter node (team): FAIL

```cypher
UNWIND $keywords AS kw
MATCH (e)
WHERE e.name IS NOT NULL
WITH e, kw, toLower(kw) AS clean_kw, toLower(toString(e.name)) AS clean_name
WHERE clean_name = clean_kw 
   OR (clean_name CONTAINS clean_kw AND length(clean_kw) > 3)
RETURN labels(e) AS labels, toString(e.name) AS name, e.entity_type AS entity_type, kw AS matched_keyword
ORDER BY CASE WHEN clean_name = clean_kw THEN 0 ELSE 1 END
LIMIT 200
```
params: `{"keywords": ["chatter"]}`
error: `CypherSyntaxError: Type mismatch: expected Path but was String (line 7, column 48 (offset: 212))
"   OR (clean_name CONTAINS clean_kw AND length(clean_kw) > 3)"
                                                ^`

### Q2 fix template returns corrective actions for Chatter (team): FAIL
_params = graph nodes that CAN_CAUSE Chatter_
```cypher
MATCH (fm:DomainEntity {entity_type: 'FailureMode'})
WHERE fm.name IN $fm_list
MATCH (p:DomainEntity)
WHERE p.name IN $param_list
MATCH path1 = (p)-[:CAN_CAUSE*1..2]->(fm) 
MATCH path2 = (ca:DomainEntity {entity_type: 'CorrectiveAction'})<-[:ADDRESSES|CHANGES|INCREASES|DECREASES*1..2]-(p) 

OPTIONAL MATCH (ca)-[r:RESOLVES]->(fm) 

WITH ca, p, fm, 
     (length(path1) + length(path2)) AS totalPathLength,
     CASE WHEN r IS NOT NULL THEN 1 ELSE 0 END AS hasResolves

RETURN DISTINCT 
  ca.name AS CorrectiveAction, 
  p.entity_type AS ParameterType, 
  p.name AS Parameter, 
  fm.name AS FailureMode,
  totalPathLength,
  hasResolves
ORDER BY hasResolves DESC, totalPathLength ASC
LIMIT 20
```
params: `{"fm_list": ["Chatter"], "param_list": ["Flute Length", "Axial Depth Of Cut", "Struggling Sound", "Spindle Speed", "Feeds And Speeds", "Depth Of Cut", "Tool Contacting Wall", "Spindle Speed Variation", "Corner Cutting Speed", "Finishing Pass Depth", "Wall Thickness"]}`


### Q3 primary vector query runs on Aura (team): FAIL

```cypher
VECTOR SEARCH INDEX $index_name FOR$embedding
YIELD node, score
WHERE score >= $threshold
MATCH (node)-[r]-(connected)
RETURN labels(connected) AS connected_labels, 
       connected.name AS connected_name, 
       connected.id AS connected_id,
       connected.entity_type AS connected_entity_type,
       score
LIMIT 5
```
params: `{"index_name": "entity_vector_index", "embedding": "<1536 numbers for 'chatter'>", "threshold": 0.85}`
error: `CypherSyntaxError: Invalid input 'VECTOR': expected 'ALTER', 'ORDER BY', 'CALL', 'CREATE', 'LOAD CSV', 'START DATABASE', 'STOP DATABASE', 'DEALLOCATE', 'DELETE', 'DENY', 'DETACH', 'DROP', 'DRYRUN', 'FILTER', 'FINISH', 'FOR', 'FOREACH', 'GRANT', 'INSERT', 'LET', 'LIMIT', 'MATCH', 'MERGE', 'NODETACH', 'OFFSET', 'OPTIONAL', 'REALLOCATE', 'REMOVE', 'RENAME', 'RETURN', 'REVOKE', 'ENABLE SERVER', 'SET', 'SHOW', 'SKIP', 'TERMINATE', 'UNWIND', 'USE', 'WHEN', 'WITH' or '{' (line 2, column 1 (offset: 1))
"VECTOR SEARCH INDEX $index_name FOR$embedding"
 ^`

### Q4 vector search for 'chatter' passes the 0.85 cutoff (team): FAIL

```cypher
CALL db.index.vector.queryNodes($index_name, 50,$embedding) 
YIELD node, score
WHERE score >= $threshold
MATCH (node)-[r]-(connected)
RETURN labels(connected) AS connected_labels, 
       connected.name AS connected_name, 
       connected.id AS connected_id,
       connected.entity_type AS connected_entity_type,
       score
LIMIT 5
```
params: `{"index_name": "entity_vector_index", "embedding": "<1536 numbers for 'chatter'>", "threshold": 0.85}`


### Q5 embedding 'chatter' the team's way lands nearest a chatter node (team): FAIL
_seen via Parley; may not happen on OpenAI directly (less certain)_




### Q6 query_kg('How do I fix chatter?') returns fixes from the graph (no LLM fallback) (team): FAIL
_with the team code, the real system then asks Claude to write Cypher; results vary and can fail_




### Q1 keyword search for 'chatter' finds the Chatter node (fixed): PASS

```cypher
UNWIND $keywords AS kw
MATCH (e)
WHERE e.name IS NOT NULL
WITH e, kw, toLower(kw) AS clean_kw, toLower(toString(e.name)) AS clean_name
WHERE clean_name = clean_kw 
   OR (clean_name CONTAINS clean_kw AND size(clean_kw) > 3)
RETURN labels(e) AS labels, toString(e.name) AS name, e.entity_type AS entity_type, kw AS matched_keyword
ORDER BY CASE WHEN clean_name = clean_kw THEN 0 ELSE 1 END
LIMIT 200
```
params: `{"keywords": ["chatter"]}`


### Q2 fix template returns corrective actions for Chatter (fixed): PASS
_params = graph nodes that CAN_CAUSE Chatter; rows for other failure modes are also returned (mixed results)_
```cypher
MATCH (fm:DomainEntity {entity_type: 'FailureMode'})
WHERE fm.name IN $fm_list
MATCH (p:DomainEntity)
WHERE p.name IN $param_list
MATCH path1 = (p)-[:CAN_CAUSE*1..2]->(fm) 
MATCH path2 = (ca:DomainEntity {entity_type: 'CorrectiveAction'})-[:ADDRESSES|CHANGES|INCREASES|DECREASES*1..2]->(p) 

OPTIONAL MATCH (ca)-[r:RESOLVES]->(fm) 

WITH ca, p, fm, 
     (length(path1) + length(path2)) AS totalPathLength,
     CASE WHEN r IS NOT NULL THEN 1 ELSE 0 END AS hasResolves

RETURN DISTINCT 
  ca.name AS CorrectiveAction, 
  p.entity_type AS ParameterType, 
  p.name AS Parameter, 
  fm.name AS FailureMode,
  totalPathLength,
  hasResolves
ORDER BY hasResolves DESC, totalPathLength ASC
LIMIT 20
```
params: `{"fm_list": ["Chatter"], "param_list": ["Flute Length", "Axial Depth Of Cut", "Struggling Sound", "Spindle Speed", "Feeds And Speeds", "Depth Of Cut", "Tool Contacting Wall", "Spindle Speed Variation", "Corner Cutting Speed", "Finishing Pass Depth", "Wall Thickness"]}`


### Q3 primary vector query runs on Aura (fixed): PASS

```cypher
CALL db.index.vector.queryNodes($index_name, 50,$embedding) 
YIELD node, score
WHERE score >= $threshold
MATCH (node)-[r]-(connected)
RETURN labels(connected) AS connected_labels, 
       connected.name AS connected_name, 
       connected.id AS connected_id,
       connected.entity_type AS connected_entity_type,
       score
LIMIT 5
```
params: `{"index_name": "entity_vector_index", "embedding": "<1536 numbers for 'chatter'>", "threshold": 0.72}`


### Q4 vector search for 'chatter' passes the 0.72 cutoff (fixed): PASS

```cypher
CALL db.index.vector.queryNodes($index_name, 50,$embedding) 
YIELD node, score
WHERE score >= $threshold
MATCH (node)-[r]-(connected)
RETURN labels(connected) AS connected_labels, 
       connected.name AS connected_name, 
       connected.id AS connected_id,
       connected.entity_type AS connected_entity_type,
       score
LIMIT 5
```
params: `{"index_name": "entity_vector_index", "embedding": "<1536 numbers for 'chatter'>", "threshold": 0.72}`


### Q5 embedding 'chatter' the team's way lands nearest a chatter node (fixed): PASS
_seen via Parley; may not happen on OpenAI directly (less certain)_




### Q6 query_kg('How do I fix chatter?') returns fixes from the graph (no LLM fallback) (fixed): PASS
_with the team code, the real system then asks Claude to write Cypher; results vary and can fail_




### C1 safety steps are not stored as chatter fixes (graph): FAIL
_'Shut Off Coolant' comes from an interview: 'feed hold the machine, maybe shut the coolant off... and check'_
```cypher
MATCH (a:DomainEntity)-[:RESOLVES]->(:DomainEntity {name:'Chatter'}) WHERE a.name IN $names RETURN a.name AS fix
```
params: `{"names": ["Shut Off Coolant", "Feed Hold", "Feed Hold Machine"]}`


### C2 'chatter' is one concept in the graph (graph): FAIL
_fix and cause links are split across these nodes, so a search that finds one misses the others_
```cypher
MATCH (n:DomainEntity) WHERE toLower(n.name) CONTAINS 'chatter' RETURN n.name AS name, n.entity_type AS type
```



### C3 every entity has an embedding (needed by vector search) (graph): FAIL

```cypher
MATCH (n:DomainEntity) WHERE n.embedding IS NULL RETURN n.name AS name, n.entity_type AS type
```



### C4 corrective-action links all point action -> target (graph): PASS

```cypher
MATCH (a)-[r:ADDRESSES|CHANGES|INCREASES|DECREASES|RESOLVES]->(b) WHERE b.entity_type = 'CorrectiveAction' RETURN a.name AS source, type(r) AS rel, b.name AS action
```


