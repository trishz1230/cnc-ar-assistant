# Team code (read-only copy)
Copied unchanged from the private UROP repo `ekanem-o/inm-knowledge-graph` so the simulator can run on Render,
except that a hardcoded API key in `LLMs/claude_llm_synth.py` was replaced with `os.environ.get("ANTHROPIC_API_KEY")`.
`pipeline/mentor.py` runs this code as-is (LLM_manager -> LLM_KG -> stability_margin -> claude_llm_synth)
with the mentor code's own env vars; `pipeline/teamcode.py` loads definitions from the older files.
Edit the originals in the UROP repo, not here.
