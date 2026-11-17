// PROPOSED, not run. 2026-11-17 15:12:09 SIMULATED run (synthetic machine data): Mill A T1 line 14 (5000 rpm, 0.8 mm). Machinist did: spindle 5000 -> 4600 rpm. Suggested: Spindle to 4625 rpm. Outcome: resolved.
MATCH (ca:DomainEntity {entity_type: 'CorrectiveAction', name: 'Decrease Spindle Speed'})
MATCH (fm:DomainEntity {entity_type: 'FailureMode', name: 'Chatter'})
MERGE (ca)-[r:RESOLVES]->(fm)
SET r.shop_resolved = coalesce(r.shop_resolved, 0) + 1, r.needs_review = true;
// PROPOSED, not run. 2026-11-17 15:12:10 SIMULATED run (synthetic machine data): Mill A T1 line 14 (5000 rpm, 0.8 mm). Machinist did: feed override 100% -> 70%. Suggested: Spindle to 4625 rpm. Outcome: not_resolved.
MATCH (ca:DomainEntity {entity_type: 'CorrectiveAction', name: 'Lower Feed Rate'})
MATCH (fm:DomainEntity {entity_type: 'FailureMode', name: 'Chatter'})
MERGE (ca)-[r:RESOLVES]->(fm)
SET r.shop_not_resolved = coalesce(r.shop_not_resolved, 0) + 1, r.needs_review = true;
// PROPOSED, not run. 2026-11-17 15:12:11 SIMULATED run (synthetic machine data): Mill A T4 line 11 (5800 rpm, 1.5 mm). Machinist did: feed override 100% -> 60%. Suggested: Feed to 60%. Outcome: resolved.
MATCH (ca:DomainEntity {entity_type: 'CorrectiveAction', name: 'Lower Feed Rate'})
MERGE (fm:DomainEntity {entity_type: 'FailureMode', name: 'Spindle Overload'}) ON CREATE SET fm.needs_review = true  // 'Spindle Overload' is not in the graph yet
MERGE (ca)-[r:RESOLVES]->(fm)
SET r.shop_resolved = coalesce(r.shop_resolved, 0) + 1, r.needs_review = true;
// PROPOSED, not run. 2026-11-17 15:12:14 SIMULATED run (synthetic machine data): Mill A T1 line 11 (8000 rpm, 0.6 mm). Machinist did: tool swapped for a fresh one. Suggested: Swap tool now. Outcome: resolved.
MATCH (ca:DomainEntity {entity_type: 'CorrectiveAction', name: 'Change Cutter'})
MATCH (fm:DomainEntity {entity_type: 'FailureMode', name: 'Excessive Tool Wear'})
MERGE (ca)-[r:RESOLVES]->(fm)
SET r.shop_resolved = coalesce(r.shop_resolved, 0) + 1, r.needs_review = true;
// PROPOSED, not run. 2026-11-17 15:14:52 SIMULATED run (synthetic machine data): Mill A T1 line 14 (5000 rpm, 0.8 mm). Machinist did: spindle 5000 -> 4500 rpm. Suggested: Spindle to 4625 rpm. Outcome: resolved.
MATCH (ca:DomainEntity {entity_type: 'CorrectiveAction', name: 'Decrease Spindle Speed'})
MATCH (fm:DomainEntity {entity_type: 'FailureMode', name: 'Chatter'})
MERGE (ca)-[r:RESOLVES]->(fm)
SET r.shop_resolved = coalesce(r.shop_resolved, 0) + 1, r.needs_review = true;
// PROPOSED, not run. 2026-11-17 22:37:41 SIMULATED run (synthetic machine data): Mill A T1 line 14 (5000 rpm, 0.8 mm). Machinist did: spindle 5000 -> 4500 rpm. Suggested: Spindle to 4625 rpm. Outcome: resolved.
MATCH (ca:DomainEntity {entity_type: 'CorrectiveAction', name: 'Decrease Spindle Speed'})
MATCH (fm:DomainEntity {entity_type: 'FailureMode', name: 'Chatter'})
MERGE (ca)-[r:RESOLVES]->(fm)
SET r.shop_resolved = coalesce(r.shop_resolved, 0) + 1, r.needs_review = true;
// PROPOSED, not run. 2026-11-17 22:38:52 SIMULATED run (synthetic machine data): Mill A T1 line 14 (5000 rpm, 0.8 mm). Machinist did: spindle 5000 -> 4600 rpm. Suggested: Spindle to 4625 rpm. Outcome: resolved.
MATCH (ca:DomainEntity {entity_type: 'CorrectiveAction', name: 'Decrease Spindle Speed'})
MATCH (fm:DomainEntity {entity_type: 'FailureMode', name: 'Chatter'})
MERGE (ca)-[r:RESOLVES]->(fm)
SET r.shop_resolved = coalesce(r.shop_resolved, 0) + 1, r.needs_review = true;
// PROPOSED, not run. 2026-11-17 22:38:53 SIMULATED run (synthetic machine data): Mill A T1 line 14 (5000 rpm, 0.8 mm). Machinist did: feed override 100% -> 70%. Suggested: Spindle to 4625 rpm. Outcome: not_resolved.
MATCH (ca:DomainEntity {entity_type: 'CorrectiveAction', name: 'Lower Feed Rate'})
MATCH (fm:DomainEntity {entity_type: 'FailureMode', name: 'Chatter'})
MERGE (ca)-[r:RESOLVES]->(fm)
SET r.shop_not_resolved = coalesce(r.shop_not_resolved, 0) + 1, r.needs_review = true;
// PROPOSED, not run. 2026-11-17 22:38:54 SIMULATED run (synthetic machine data): Mill A T4 line 11 (5800 rpm, 1.5 mm). Machinist did: feed override 100% -> 60%. Suggested: Feed to 60%. Outcome: resolved.
MATCH (ca:DomainEntity {entity_type: 'CorrectiveAction', name: 'Lower Feed Rate'})
MERGE (fm:DomainEntity {entity_type: 'FailureMode', name: 'Spindle Overload'}) ON CREATE SET fm.needs_review = true  // 'Spindle Overload' is not in the graph yet
MERGE (ca)-[r:RESOLVES]->(fm)
SET r.shop_resolved = coalesce(r.shop_resolved, 0) + 1, r.needs_review = true;
// PROPOSED, not run. 2026-11-17 22:38:57 SIMULATED run (synthetic machine data): Mill A T1 line 11 (8000 rpm, 0.6 mm). Machinist did: tool swapped for a fresh one. Suggested: Swap tool now. Outcome: resolved.
MATCH (ca:DomainEntity {entity_type: 'CorrectiveAction', name: 'Change Cutter'})
MATCH (fm:DomainEntity {entity_type: 'FailureMode', name: 'Excessive Tool Wear'})
MERGE (ca)-[r:RESOLVES]->(fm)
SET r.shop_resolved = coalesce(r.shop_resolved, 0) + 1, r.needs_review = true;
