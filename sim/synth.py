"""Step 3 (synthesis LLM). Prompt adapted from LLMs/claude_llm_synth.py."""
import json
import os

SYSTEM_PROMPT = """
You are an AI assistant supporting a machinist.

Your job is to help the machinist reason about the current machining
operation using the information provided by the system.

You have access to:

1. Normalized sensor summary (vibration, sound, spindle power), already
   compared to this machine's air cut, the tool-maker chart, and physics
2. Stability-lobe analysis from this machine's tap test
3. A photo observation of the part
4. Knowledge Graph of expert evidence (causes, whether live data supports
   or rules them out, and ranked fixes)

Treat these sources as evidence.

IMPORTANT:

- Do not invent machine information.
- Do not claim that something is happening if the provided data does
  not support it.
- Do not use the internet.
- If the sources disagree, explicitly identify the disagreement.
- If asked explain why a proposed solution addresses the problem.
- If you don't have enough information to confidently recommend an
  action, say what information is missing.

SOLUTION FORMAT:
Only provide the information from the sources if there is something notable.

Provide no more than 4 solution options.

If there are more than 4 possible actions, group related actions
together into broader solution categories. Keep it concise.

The user will be allowed to choose one of the options.

Do not choose an option for the user.
Present the alternatives and let the machinist decide.
"""


def ask_claude(handoff, kg_results, stability, question, model=None):
    from anthropic import Anthropic

    client = Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    context = (
        "STEP 1 HAND-OFF (normalized, machine-independent):\n" + json.dumps(handoff, indent=2)
        + "\n\nSTABILITY-LOBE ANALYSIS:\n" + json.dumps(stability, indent=2)
        + "\n\nKNOWLEDGE GRAPH RESULTS:\n" + json.dumps(kg_results, indent=2)
    )
    msg = f"CURRENT MACHINING INFORMATION:\n\n{context}\n\nCURRENT MACHINIST QUESTION:\n\n{question}\n"
    resp = client.messages.create(
        model=model or os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-6"),
        max_tokens=1200,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": msg}],
    )
    return resp.content[0].text


def ask_parley(handoff, kg_results, stability, question, model=None):
    """Same prompt through MIT Parley (OpenAI-compatible), which also serves Claude models."""
    from openai import OpenAI

    client = OpenAI(api_key=os.environ["PARLEY_API_KEY"],
                    base_url=os.getenv("PARLEY_BASE_URL", "https://parley.api.mit.edu/v1"))
    context = (
        "STEP 1 HAND-OFF (normalized, machine-independent):\n" + json.dumps(handoff, indent=2)
        + "\n\nSTABILITY-LOBE ANALYSIS:\n" + json.dumps(stability, indent=2)
        + "\n\nKNOWLEDGE GRAPH RESULTS:\n" + json.dumps(kg_results, indent=2)
    )
    msg = f"CURRENT MACHINING INFORMATION:\n\n{context}\n\nCURRENT MACHINIST QUESTION:\n\n{question}\n"
    resp = client.chat.completions.create(
        model=model or os.getenv("PARLEY_CHAT_MODEL", "claude-sonnet-4-6"),
        max_tokens=1200,
        messages=[{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": msg}],
    )
    return resp.choices[0].message.content


def ask(handoff, kg_results, stability, question):
    """Use the Anthropic key if it works, otherwise Parley."""
    if os.getenv("ANTHROPIC_API_KEY"):
        try:
            return "anthropic", ask_claude(handoff, kg_results, stability, question)
        except Exception as e:  # e.g. invalid key
            print(f"Anthropic call failed ({type(e).__name__}); falling back to Parley.")
    return "parley", ask_parley(handoff, kg_results, stability, question)
