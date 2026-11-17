"""Load the team's real code from the UROP checkout, read-only.

Only function/class definitions, imports and plain constants are taken (via ast), so
module-level side effects (input() prompts, hardcoded API keys, clients) never run.
No .pyc files are written into the repo.
"""
import ast
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True
_HERE = Path(__file__).resolve().parent.parent
REPO = Path(os.getenv("UROP_REPO") or next(
    (str(p) for p in (_HERE / "urop", _HERE / "teamcode") if (p / "LLMs" / "LLM_KG.py").exists()),
    "/home/ubuntu/repos/inm-knowledge-graph"))
_BLOCK = ("api_key", "sk-ant", "Anthropic(", "OpenAI(", "input(")


def _safe(node, src):
    seg = ast.get_source_segment(src, node) or ""
    return not any(b in seg for b in _BLOCK)


def load(rel_path, extra_globals=None):
    path = REPO / rel_path
    src = path.read_text()
    tree = ast.parse(src)
    keep = [n for n in tree.body
            if isinstance(n, (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.ClassDef, ast.Assign))
            and _safe(n, src)]
    ns = {"__name__": f"urop.{path.stem}", "__file__": str(path)}
    ns.update(extra_globals or {})
    for n in keep:
        try:
            exec(compile(ast.Module([n], []), str(path), "exec"), ns)
        except ImportError:
            pass  # local helper modules are injected through extra_globals
    return ns


def function_string(rel_path, func, var):
    """A string literal assigned inside a function (e.g. system_prompt in ask_claude)."""
    tree = ast.parse((REPO / rel_path).read_text())
    for n in ast.walk(tree):
        if isinstance(n, ast.FunctionDef) and n.name == func:
            for a in ast.walk(n):
                if isinstance(a, ast.Assign) and any(getattr(t, "id", None) == var for t in a.targets):
                    return ast.literal_eval(a.value)
    raise KeyError(f"{func}.{var} not found in {rel_path}")


def stability():
    return load("stability_script/gcode_stability.py")


def annotation():
    classes = load("Annotation_script/classes.py")
    mod = type(sys)("classes")
    mod.__dict__.update(classes)
    ns = load("Annotation_script/annotation.py", {"c": mod})
    ns["System"] = classes["System"]
    return ns


def llm_kg_cypher():
    ns = load("LLMs/LLM_KG.py")
    return {k: ns[k] for k in ("DIRECT_CYPHER", "HARDCODED_CYPHER_WITH_PARAMS", "HARDCODED_CYPHER_FALLBACK",
                                   "VECTOR_CYPHER_MODERN", "VECTOR_CYPHER_LEGACY", "VECTOR_SCORE_THRESHOLD", "VECTOR_INDEX_NAME")}


def synth():
    ns = load("LLMs/claude_llm_synth.py")
    return dict(build_machine_context=ns["build_machine_context"],
                system_prompt=function_string("LLMs/claude_llm_synth.py", "ask_claude", "system_prompt"),
                model=ns.get("MODEL", "claude-sonnet-4-6"))
