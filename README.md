# cnc-ar-assistant
iPad AR assistant + hardware-free simulator for the MIT UROP CNC knowledge-graph system

## CNC pipeline simulation (no hardware)

> All machine, sensor, tool, tap-test and G-code data here is **synthetic**. The knowledge graph is used **read-only**.
> The team code is loaded from a local checkout of the UROP repo (`UROP_REPO`, default `/home/ubuntu/repos/inm-knowledge-graph`);
> it is not included here. Keys come from env vars (`PARLEY_API_KEY`, `NEO4J_URI`, `NEO4J_USERNAME`, `NEO4J_PASSWORD`, optional `DEMO_KEY`).

**Synthetic data only.** This shows the pipeline idea works end to end. It does **not** measure real-machine accuracy.
Lives outside the UROP repo; nothing in `inm-knowledge-graph` or the shared Neo4j graph was changed.

```
fake machine + fake cut -> fake vibration / sound / power -> normalize -> detect symptom
   -> knowledge graph (causes + fixes) + stability lobes -> LLM answer for the machinist
```

## Run
```
pip install numpy scipy matplotlib anthropic openai
python run_sim.py          # simulation + graph, no API calls (~20 s)
python run_sim.py --llm    # + 3 example LLM answers (ANTHROPIC_API_KEY, else PARLEY_API_KEY)
```

## Long "real use case" jobs, path view and graph test cases

Each live/replay run now shows the **G-code listing with the current line highlighted** and a **top-down toolpath**
(done / current / still to cut, tool drawn to size, machine travel box). Runs are paced by machine time
(1x = real time; 4x / 20x selectable). The 5 long jobs (`tools/make_programs.py`) each have a built-in mistake:

| Program | Machine time on A | Built-in mistake | What the system does |
|---|---|---|---|
| `face_plate_big_tool` | ~3 min | 2in face mill, 1.5 mm at F2000 on a 1.5 kW spindle | pre-run predicts ~124% load; live overload alert; 60% feed override |
| `pocket_high_rpm` | ~2 min | S12000 above every machine's max | pre-run flag; live "speed limited" notice; on C (6000 max) it also chatters |
| `contour_long_reach` | ~3 min | 3in-stickout tool, 1 mm step-downs | pre-run Unstable; chatter alert; no lobe deep enough -> reduce depth |
| `production_slots` (+ worn tool) | ~3.5 min | dull tool | wear alert from spindle power vs a sharp-tool estimate; no chatter alert |
| `bracket_job_mixed` | ~2 min | T6 never tap tested; Z-2.5 typo for Z-0.25 | T6 "Unknown"; typo Unstable pre-run; chatter alert only on the typo slot |

New simulated checks (my own, not team code): stock height map (real depth per pass), spindle-power estimate,
overload alert, wear alert, rpm-limited notice. Cutting is still modelled as full-width slotting.

`python scenarios.py` (18 cases) covers these jobs. `python run_long.py` records them on the real graph for the replay.

**Graph test cases:** `python kg_tests.py` (real graph, read-only) -> `results/kg_tests.md`. Six query tests run with the
team code as written and with the 5 fixes; four check the graph content (safety steps stored as chatter fixes,
chatter split over 4 nodes, a node missing its embedding, link direction).

## Files
| File | What it does |
|---|---|
| `sim/machines.py` | 3 made-up machines (A small benchtop, B heavy and stiff in a loud shop, C old and flexible with a worn bearing), tool-chart values |
| `sim/physics.py` | Makes 1 s of vibration, sound and spindle power. Textbook single-mode stability lobes decide if a cut chatters; chatter adds a growing tone near the machine's natural frequency. Worn tools raise cutting force |
| `sim/features.py` | Raw features (vibration RMS, dB, watts) and normalized ones (x air cut, peak vs tool rhythm, % of tool chart, energy vs material) |
| `data/mini_graph.json` | Offline stand-in graph using the team's schema (`FailureMode`, `CAN_CAUSE`, `RESOLVES`, ...). Written from general machining knowledge, not from the team's PDFs. Adds a proposed `definition` field: a measurable rule per node |
| `sim/kg.py` | Queries the mini graph: causes of a symptom, marks each supported / ruled out / unknown from the evidence, ranks fixes. Also has a read-only Cypher version for the real Neo4j graph |
| `sim/synth.py` | Step 3: prompt adapted from `LLMs/claude_llm_synth.py` |
| `run_sim.py` | Tunes every detector threshold on machine A only, tests on A, B, C, writes `results/` |

## Results (300 cuts per machine, thresholds tuned on A only)
| Detector | A F1 | B F1 | C F1 |
|---|---|---|---|
| Chatter: raw vibration level | 0.65 | 0.49 | 0.69 |
| Chatter: raw loudness | 0.65 | 0.74 | 0.68 |
| **Chatter: normalized** (peak off the tool rhythm, not in the air cut) | **0.98** | **0.95** | **0.95** |
| Tool wear: raw spindle power | 0.29 | 0.36 (99% false alarms) | 0.32 |
| **Tool wear: normalized** (cutting energy vs material) | **0.99** | **0.98** | **0.94** |

F1: 1.0 = perfect. See `results/f1_by_machine.png`, `metrics.csv`, `cuts.csv`, and `example_runs.json` (3 full runs with graph results and LLM answers).

## Limits (read before quoting numbers)
- **Circular:** the normalized features check exactly what the simulator built (chatter = off-rhythm peak, wear = more force per volume). Normalized scores will be lower on real data.
- Raw is weak **even on machine A**, because one raw threshold can't handle mixed RPM, depth and materials. So this shows "normalized is better" more than "normalized transfers better".
- Machine numbers, sensor noise, fault tones and the chatter model are made up and simplified (one vibration mode, no spindle-speed-dependent dynamics, no coolant/chip noise).
- The photo observation is a random stand-in, not image processing.
- Next steps to make it more realistic: replace the threshold rules with the team's real chatter detector, use a real tap-test `.mat` file, replay real recordings once the hardware works.

---

# Part 2: whole-process simulation (setup -> pre-run -> run -> triggers)

```
python -m pipeline.setup          # Phase 1: tap tests -> stability CSV/.mat, tool list, machine profile
python run_demo.py --machine A --question "6:How do I fix chatter?" [--no-llm]
python scenarios.py [--llm]       # 11 test cases, pass/fail in runs/scenarios/results.csv
python server.py [--no-llm]       # live iPad/AR stand-in at http://localhost:8080
python make_replay.py             # results/cnc_sim_replay.html (open in any browser)

# same thing against the team's REAL Aura graph, read-only (needs NEO4J_URI / NEO4J_USERNAME / NEO4J_PASSWORD)
python run_demo.py --machine A --real-graph --question "6:How do I fix chatter?"
python scenarios.py --real-graph --llm  # results in runs/scenarios_real_graph_team/
python server.py --real-graph
# add --fixed to any of these to run the team's query code with the 5 query bug fixes (server: --port 8081)
```
**Query modes.** On the real graph the default is `team`: the sim calls the team's `LLM_KG.query_kg()` itself,
unchanged, so every step (keyword search, vector search, hardcoded template, Claude-written Cypher with self-repair)
behaves exactly as in the team's code, including its errors. Only the LLM transport differs: the same Claude model is
reached through Parley because the Anthropic key is invalid. `--fixed` runs the same team `query_kg()` on a second
copy of `LLM_KG.py` with only the 5 query bugs repaired (findings 1, 2, 5, 6, 7; see `BUGS_FIXED.md`).
The practice graph uses the older step-by-step mirror (`corrected`), since it has no embeddings.

Real-graph mode never writes: every query runs in a Neo4j READ transaction and the practice-graph loader
refuses non-local hosts. It also runs the team's vector-search step (Parley `text-embedding-3-small`,
the same model the ingest used), which the practice graph can't, because it has no embeddings.
Needs a local Neo4j 5 (`docker run -d -p 7687:7687 -e NEO4J_AUTH=neo4j/simpassword123 neo4j:5`) and
`PARLEY_API_KEY` for the LLM (without it a labelled offline template is used).

| Diagram box | File | Real team code or simulated |
|---|---|---|
| Tap test + stable/unstable CSV, tool list, machine profile | `pipeline/setup.py` | simulated data, written in the team script's file formats |
| G-code parser + stability-lobe analysis | `pipeline/ml_computer.py` | **team** `stability_script/gcode_stability.py` (run unchanged) |
| MSC / toolpath analysis | `pipeline/ml_computer.py` | **team** `Annotation_script` (`System.analysis_of_toolpaths`) |
| Mill, 2 accelerometers, DJI mic, 2 Phidgets, ioSender | `pipeline/mill.py` | simulated |
| Live chatter detection | `pipeline/detector.py` | stand-in random forest trained on machine A only |
| Knowledge base | `pipeline/kg_neo4j.py` | practice graph in local Neo4j, or the **real team Aura graph** read-only (`--real-graph`); **team** Cypher from `LLMs/LLM_KG.py` |
| LLM | `pipeline/llm.py` | **team** system prompt + `build_machine_context` from `claude_llm_synth.py`; Claude via Parley |
| Mentor engine (Ask) | `pipeline/mentor.py` | **team, unchanged**: `LLM_manager.process_query` -> `LLM_KG.query_kg` -> `stability_margin.analyze_stability` -> `claude_llm_synth.ask_claude`, with the team code's own env vars (`ANTHROPIC_API_KEY`, `PARLEY_API_KEY`, `NEO4J_URI`/`NEO4J_USER`/`NEO4J_PASSWORD`). Used when fully configured; otherwise the labelled fallback above |
| Scheduler / triggers | `pipeline/scheduler.py` | new |
| iPad / AR | `ui/index.html`, `server.py` | web page stand-in |

Team code is loaded read-only (`pipeline/teamcode.py` takes only functions/constants via `ast`, so
`input()` prompts and the hardcoded key never run). Nothing in the UROP repo was changed.

## Findings about the team code (for the owners)
1. `LLM_KG.DIRECT_CYPHER` uses `length()` on a string; Neo4j 5 rejects it. `query_kg` catches the error, so keyword grounding silently returns nothing. Fixed in `--fixed` mode (`size()`).
2. `HARDCODED_CYPHER_WITH_PARAMS` walks `(ca)<-[:ADDRESSES|...]-(p)`, but `extractor.py` declares `CorrectiveAction -[:ADDRESSES]-> property`. It returns 0 rows and falls back to fixes-only. Fixed in `--fixed` mode (arrow reversed). **In team mode on the real graph this template never even runs:** it needs failure modes from steps 1-2, which both return nothing, so every question goes to Claude-written Cypher. **Confirmed on the real graph:** CorrectiveAction has ~95 outgoing ADDRESSES/CHANGES/INCREASES/DECREASES edges and 3 incoming ones.
3. `match_tools_to_datasets` always picks the nearest tap test, so a tool that was never tap tested (ball mill T3) gets another tool's curve and is called "Stable". The sim marks it "Unknown".
4. `calculate_closest_lobe_center` returns the nearest lobe even if it isn't deep enough (e.g. 1.5 mm cut -> lobe with 1.40 mm max). The sim also reports the nearest lobe that is deep enough.
5. (real graph) `VECTOR_CYPHER_MODERN` (`VECTOR SEARCH INDEX ...`) is a syntax error on Aura 5.27, so every keyword falls back to `VECTOR_CYPHER_LEGACY`. `--fixed` uses the legacy query directly.
6. (real graph) `VECTOR_SCORE_THRESHOLD = 0.85` is higher than any score seen: "chatter" vs the node "Chatter" scores 0.725, "coolant" best is 0.79. So vector search returns 0 rows for every keyword, and grounding is only the keyword match from finding 1. `--fixed` uses 0.72 (exact-name matches score 0.725-0.84, unrelated nodes about 0.64-0.71 on 10 test keywords; not tuned beyond that).
7. (real graph) `get_llm_and_embeddings` builds LangChain `OpenAIEmbeddings` with its default `check_embedding_ctx_length=True`, which sends token IDs instead of text. Through Parley that gives wrong vectors: "chatter" lands nearest "B Datum" (0.615). So even with a lower threshold, vector search would ground the wrong nodes. `--fixed` passes `check_embedding_ctx_length=False`.

## Limits
All machine, tap-test and sensor data is synthetic; the detector is trained and tested on the same simulator,
so its accuracy says nothing about real hardware. The tap-test "measurement" has a small error on purpose,
which is why on machine A the recommended 6165 rpm lobe still chatters and the system falls back to "reduce depth".

## iPad app (`/ar`) and machine stand-in (`/console`)
The iPad app is the machinist's interface. Open `/ar` in Safari on the iPad: it shows the back camera (or a dark
background without one) with a glass panel on the right and a dock for Setup / Program / Ask / Help / mic.
The machine-control stand-in lives on its own page, `/console` (open it on a laptop during demos). When the real
machine is connected, its data replaces `/console` and the iPad app stays the same. `/` is the engineering view.

Built from mentor feedback: chatter dial instead of graphs, big buttons, Program / Setup / Ask / Help toggles, voice out (speech) and voice in (mic, Safari/Chrome).
- **Setup:** machine -> job -> load each tool (tap-test status) -> pre-run check -> Cycle start, with Back on every step.
- **Problems (chatter, spindle overload, tool wear):** 2-3 option buttons from the tap-test curve plus the knowledge graph
  (safety steps like "Shut Off Coolant" are filtered out). Tap an option for steps, "Why?" for the LLM explanation.
- **Inference:** the system is never told what the machinist did. It compares machine data (spindle/feed override, Z, feed hold,
  tool swap) with the moment the problem appeared, says whether it matches the chosen option, and keeps monitoring:
  fixed / still there (try another option) / cleared on its own.
- **Graph feedback:** each outcome is appended to `results/kg_feedback.jsonl` plus a PROPOSED Cypher update in
  `results/kg_feedback_proposed.cypher` for the graph owner. The Aura graph is never written.
- `/console` (spindle/feed override, Z raise, feed hold, sharp-tool swap, sim speed, worn tool) stands in for the machinist's hands.
- Tests: `python tools/test_ar_mode.py` (10 checks: follow the option, do something else, no click, overload, wear).
All of this is a simulator addition, not team code.

## Deploy on Render (free plan)
`render.yaml` sets up one web service (`python server.py --real-graph --fixed`, health check `/healthz`, port from `PORT`).
1. Render dashboard -> New -> Blueprint -> pick this repo.
2. Fill in the secret env vars it asks for: `PARLEY_API_KEY`, `NEO4J_URI`, `NEO4J_USERNAME`, `NEO4J_PASSWORD`, `DEMO_KEY`
   (any password; links then need `?key=...`).
3. Team code: `render_build.sh` uses `./teamcode` (read-only copy, see `teamcode/README.md`) if present, otherwise clones the UROP repo with `UROP_GITHUB_TOKEN`
   (read-only, `.git` removed). Without either the build stops with a clear message.
The free plan sleeps after ~15 idle minutes; the first visit afterwards takes about a minute.
