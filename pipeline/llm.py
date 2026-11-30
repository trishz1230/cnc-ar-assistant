"""LLM stage. Uses the team's system prompt and build_machine_context() from
LLMs/claude_llm_synth.py (loaded read-only). Calls Claude through MIT Parley
(OpenAI-compatible); the Anthropic key on this VM is rejected. Every prompt and answer is
logged. With no key / --no-llm, a deterministic offline template is used and labelled."""
import json
import os
import re
import time

from . import teamcode

TEAM = teamcode.synth()
MODEL = os.getenv("PARLEY_CHAT_MODEL", "claude-sonnet-4-6")
# phrase in the question -> keyword the graph search uses (offline keyword extraction)
VOCAB = [
    (r"chatter|vibrat|squeal|scream|noise", "chatter"),
    (r"rpm|spindle|speed", "spindle speed"),
    (r"depth|deep|doc\b", "axial depth of cut"),
    (r"stick ?out|overhang", "stickout"),
    (r"workholding|vise|vice|clamp|fixture", "workholding"),
    (r"wear|worn|dull", "worn tool"),
    (r"finish|surface", "surface finish"),
    (r"feed|chip ?load", "chip load"),
]
KEYWORD_PROMPT = """Turn the machinist's question into a knowledge-graph lookup.
Return ONLY JSON: {"Subquery": "<the question restated as one search question>",
"Keywords": ["<short machining terms, e.g. chatter, spindle speed, axial depth of cut, stickout, workholding, worn tool, surface finish, chip load>"]}"""


class LLM:
    def __init__(self, enabled=True):
        self.enabled = enabled and bool(os.getenv("PARLEY_API_KEY"))
        self.log = []
        self._client = None

    def _call(self, system, user, purpose, max_tokens=900):
        entry = dict(purpose=purpose, model=MODEL if self.enabled else "offline", system=system,
                     user=user, answer=None, error=None)
        self.log.append(entry)
        if not self.enabled:
            return None
        t0 = time.time()
        try:
            if self._client is None:
                from openai import OpenAI
                self._client = OpenAI(api_key=os.environ["PARLEY_API_KEY"],
                                      base_url=os.getenv("PARLEY_BASE_URL", "https://parley.api.mit.edu/v1"))
            r = self._client.chat.completions.create(
                model=MODEL, max_tokens=max_tokens,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
            entry["answer"] = r.choices[0].message.content
        except Exception as e:
            entry["error"] = f"{type(e).__name__}: {str(e)[:200]}"
        entry["seconds"] = round(time.time() - t0, 1)
        return entry["answer"]

    @staticmethod
    def context(**kw):
        return TEAM["build_machine_context"](**kw)

    @staticmethod
    def _user(ctx, question, kg_rows=None):
        kg = "" if kg_rows is None else "\n\n=== KNOWLEDGE GRAPH RESULTS ===\n" + json.dumps(kg_rows, indent=2)
        return f"CURRENT MACHINING INFORMATION:\n\n{ctx}{kg}\n\nCURRENT MACHINIST QUESTION:\n\n{question}\n"

    def keywords(self, question):
        # Mentor routing first (LLM_manager.process_query; no API call for simple questions).
        try:
            from . import mentor
            mods, _ = mentor.load()
            if mods:
                kws = sorted({k for e in mods["manager"].process_query(question) for k in e.get("Keywords", [])})
                if kws:
                    return dict(Subquery=question, Keywords=kws, source="mentor LLM_manager.process_query")
        except Exception:
            pass
        offline = sorted({kw for pat, kw in VOCAB if re.search(pat, question.lower())})
        ans = self._call(KEYWORD_PROMPT, question, "question -> graph keywords", max_tokens=200)
        if ans:
            try:
                d = json.loads(re.search(r"\{.*\}", ans, re.S).group(0))
                if d.get("Keywords"):
                    return dict(Subquery=d.get("Subquery") or question, Keywords=d["Keywords"], source="llm")
            except Exception:
                pass
        return dict(Subquery=question, Keywords=offline, source="offline vocabulary")

    def respond(self, purpose, ctx, question, kg_rows=None, offline_text=""):
        # Mentor synthesis first: claude_llm_synth.ask_claude with the mentor code's
        # ANTHROPIC_API_KEY config and its own MODEL. Falls through if unconfigured.
        if os.getenv("ANTHROPIC_API_KEY"):
            try:
                from anthropic import Anthropic
                from . import mentor
                mods, _ = mentor.load()
                if mods:
                    full_ctx = ctx + (mods["manager"].format_kg_results(kg_rows) if kg_rows else "")
                    entry = dict(purpose=purpose, model="mentor claude_llm_synth", system="mentor ask_claude",
                                 user=self._user(full_ctx, question, None), answer=None, error=None)
                    self.log.append(entry)
                    entry["answer"] = mods["synth"].ask_claude(
                        client=Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"]),
                        history={"conversation": [], "selected_solutions": []},
                        question=question, machine_context=full_ctx)
                    if entry["answer"]:
                        return entry["answer"]
            except Exception as e:
                self.log.append(dict(purpose=purpose, model="mentor claude_llm_synth", answer=None,
                                     error=f"{type(e).__name__}: {str(e)[:200]}"))
        ans = self._call(TEAM["system_prompt"], self._user(ctx, question, kg_rows), purpose)
        return ans if ans else "[offline template - no LLM call]\n" + offline_text
