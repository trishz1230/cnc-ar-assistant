import os
import sys
import re
import json
import time
import difflib
import argparse
import concurrent.futures
from datetime import datetime, timedelta, timezone
from dotenv import load_dotenv
from pydantic import BaseModel, Field
from pathlib import Path

# LangChain Anthropic Integration
from langchain_anthropic import ChatAnthropic
from langchain_core.prompts import ChatPromptTemplate

# Tool execution imports
from LLM_KG import query_kg
from claude_llm_synth import ask_claude, load_history, save_history
from anthropic import Anthropic

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from stability_script.stability_margin import analyze_stability

# ============================================================================
# ---- STRUCTURED OUTPUT SCHEMA & CONSTANTS (Merged from LLM_manager) ----
# ============================================================================

class QueryDecomposition(BaseModel):
    query_decomp: dict[str, list[str]] = Field(
        description="A dictionary mapping each sub-query string to its list of extracted technical keywords."
    )

DECOMPOSE_PROMPT = ChatPromptTemplate.from_template(
    "You are an expert technical query decomposer.\n"
    "Current User Question: {question}\n"
    "Keywords: {keywords}\n\n"
    "Task:\n"
    "1. Resolve pronouns using context.\n"
    "2. Extract up to n sub-queries. Where n is the number of conjunctions plus punctuation marks.\n"
    "3. Extract technical terms and keywords. Focus on domain nouns/entities (e.g., 'chatter', 'spindle speed'). "
    "If no specific domain entities are found, return key nouns from the question. NEVER return an empty list."
)

STOP_WORDS = {
    "what", "how", "when", "where", "why", "which", "does", "do", "should",
    "given", "a", "the", "and", "for", "with", "is", "are", "was", "were", "be",
    "been", "being", "can", "could", "would", "will", "shall", "may",
    "might", "must", "have", "has", "had", "this", "that", "these", "those",
    "you", "your", "I", "please", "tell", "explain", "describe"
}

DECOMPOSITION_CONJUNCTIONS = {"and", "or", "then", "also", "plus", "as well as"}
DECOMPOSITION_SPLIT_PUNCTUATION = {";", "?", ","}
DECOMPOSITION_KEYWORD_THRESHOLD = 3

TOKEN_CAP_DECOMPOSE = 1000

# Tool trigger word sets
# Tool trigger word sets (Expanded)
GCODE_WORDS = {
    "gcode", "g-code", "g code", "g-codes", "g codes", "g-coding", "g coding",
    "mcode", "m-code", "m code", "n-code", "n code",
    "toolpath", "tool path", "tool-path", "toolpaths", "tool paths", "tool-paths",
    "program", "line", "line number", "block", "rapid", "interpolation", 
    "cnc program", "trajectory", "waypoint", "coordinate", "post processor", "cam"
}

IOSENDER_WORDS = {
    "feedrate", "feed rate", "spindle speed", "spindle rpm", "cutting parameter",
    "spindle load", "override", "telemetry", "state", "alarm", "error code", 
    "status", "live", "current rpm", "current feed", "torque", "current", 
    "temperature", "active alarm", "machine state", "io", "send"
}

MSC_WORDS = {
    "chatter", "vibration", "stab", "instab", "feature",
    "geometry", "thin wall", "thin-wall", "rib", "corner", "engagement", 
    "radial", "axial", "depth of cut", "adoc", "rdoc", "width of cut", 
    "chip load", "flute", "overhang", "tool geometry", "part geometry"
}

STABILITY_WORDS = {
    "chatter", "vibration", "stab", "instab", "feature", "geometry", "thin wall", 
    "thin-wall", "rib", "corner", "engagement", "radial", "axial", "depth of cut", 
    "adoc", "rdoc", "width of cut", "chip load", "flute", "overhang", "tool geometry", 
    "part geometry", "resona", "toolpath", "cutting parameter", "spindle speed", 
    "feedrate", "lobe", "sld", "sweet spot", "depth of cut limit", "critical depth", 
    "harmonics", "natural frequency", "stiffness", "damping", "modal", "chatter mark", 
    "surface finish", "rpm shift", "bifurcation"
}

KG_WORDS = {
    "failure mode", "corrective action", "tool parameter", "feedback", "toolpath", 
    "tool", "machine", "chang", "resolv", "caus", "history", "past", "previous", 
    "manual", "guide", "documentation", "troubleshoot", "fix", "repair", 
    "solution", "error", "fault", "recommend", "best practice", "similar issue", 
    "why did", "how to"
}

CHATTER_WORDS = {
    "chatter", "vibrat", "instab", "resona", "stab",
    "noise", "whine", "squeal", "screech", "howl", "frequency", "hz", "fft", 
    "audio", "sensor", "mic", "microphone", "accelerometer", "detect", "listening"
}

TRIGGER_WORDS = {
    "GCode Parser": GCODE_WORDS,
    "IO Sender": IOSENDER_WORDS,
    "MSC Toolpath Analysis": MSC_WORDS,
    "Stability Lobe Analysis": STABILITY_WORDS,
    "Knowledge Graph LLM": KG_WORDS,
    "Chatter Detection": CHATTER_WORDS
}

TRIGGER_WORDS = {
    "GCode Parser": GCODE_WORDS,
    "IO Sender": IOSENDER_WORDS,
    "Stability Analysis": STABILITY_WORDS,
    "Knowledge Graph LLM": KG_WORDS,
    "Chatter Detection": CHATTER_WORDS
}

TIMEFRAME_AWARE_TOOLS = {"IO Sender", "Chatter Detection"}

WORD_TO_NUMBER = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "fifteen": 15, "twenty": 20, "thirty": 30, "forty-five": 45,
}

TIME_UNIT_SECONDS = {"second": 1, "seconds": 1, "sec": 1, "secs": 1, "minute": 60, "minutes": 60, "min": 60, "mins": 60, "hour": 3600, "hours": 3600, "hr": 3600, "hrs": 3600}

EVENT_WORDS = {"pass", "cut", "operation", "job", "run", "toolchange", "tool change"}

NOW_PATTERN = re.compile(r"\b(right now|currently|at the moment|just now|\bnow\b)")
ABSOLUTE_TIME_PATTERN = re.compile(r"\bat\s+(\d{1,2}(:\d{2})?\s*(am|pm)?)\b")
RELATIVE_DURATION_PATTERN = re.compile(r"\b(?:last|past)\s+(\d+|" + "|".join(WORD_TO_NUMBER.keys()) + r")\s+(second|seconds|sec|secs|minute|minutes|min|mins|hour|hours|hr|hrs)\b")
EVENT_RELATIVE_PATTERN = re.compile(r"\b(?:during|since|over)\s+the\s+(?:last|previous)\s+([a-zA-Z\- ]+?)\b(?:\?|$|\s)")


# ============================================================================
# ---- UTILITY FUNCTIONS (Merged from LLM_manager) ----
# ============================================================================

def extract_timeframe(question: str, reference_time: datetime = None) -> dict:
    q_lower = question.lower()
    reference_time = reference_time or datetime.now(timezone.utc)
    abs_match = ABSOLUTE_TIME_PATTERN.search(q_lower)
    if abs_match: return {"type": "absolute", "raw": abs_match.group(1).strip(), "reference_time": reference_time}
    rel_match = RELATIVE_DURATION_PATTERN.search(q_lower)
    if rel_match:
        amount_raw, unit = rel_match.group(1), rel_match.group(2)
        amount = int(amount_raw) if amount_raw.isdigit() else WORD_TO_NUMBER.get(amount_raw, 1)
        seconds = amount * TIME_UNIT_SECONDS[unit]
        return {"type": "relative_duration", "start": reference_time - timedelta(seconds=seconds), "end": reference_time}
    event_match = EVENT_RELATIVE_PATTERN.search(q_lower)
    if event_match and event_match.group(1).strip() in EVENT_WORDS:
        return {"type": "event_relative", "event": event_match.group(1).strip(), "end": reference_time}
    if NOW_PATTERN.search(q_lower): return {"type": "instant", "timestamp": reference_time}
    return {"type": "instant", "timestamp": reference_time, "inferred": True}

def extract_keywords(question: str) -> list:
    q_lower = question.lower()
    raw_words = re.findall(r'[a-zA-Z0-9_\-]+', q_lower)
    keywords = []
    for word in raw_words:
        clean_w = word.strip('-')
        if len(clean_w) >= 2 and clean_w.lower() not in STOP_WORDS:
            if clean_w.lower() not in keywords: keywords.append(clean_w)
    return keywords

def needs_decomposition(question: str, keywords: list = None) -> bool:
    q_lower = question.lower()
    if keywords is None: keywords = extract_keywords(question)
    keyword_count = len(set(keywords))
    if keyword_count > DECOMPOSITION_KEYWORD_THRESHOLD: return True
    words = set(re.findall(r'\b\w+\b', q_lower))
    if any(conj in q_lower if " " in conj else conj in words for conj in DECOMPOSITION_CONJUNCTIONS): return True
    punctuation_hits = sum(q_lower.count(p) for p in DECOMPOSITION_SPLIT_PUNCTUATION)
    if punctuation_hits > 1: return True
    return False

def extract_ngrams(text: str) -> set:
    words = re.findall(r"[a-zA-Z0-9_\-]{2,}", text.lower())
    ngrams = set(words)
    for i in range(len(words) - 1): ngrams.add(f"{words[i]} {words[i + 1]}")
    return ngrams

def is_keyword_match(term: str, trigger_word: str) -> bool:
    term, trigger = term.lower().strip(), trigger_word.lower().strip()
    if not term or not trigger: return False
    if term == trigger: return True
    min_len = min(len(term), len(trigger))
    if min_len >= 3 and (term in trigger or trigger in term):
        if min_len >= 4 or (term in trigger.split() or trigger in term.split()): return True
    if min_len >= 4 and term[:4] == trigger[:4]: return True
    return len(difflib.get_close_matches(term, [trigger], n=1, cutoff=0.75)) > 0

def get_structured_llm():
    load_dotenv()
    anthropic_api_key = os.getenv("ANTHROPIC_API_KEY")
    if not anthropic_api_key: raise ValueError("Missing ANTHROPIC_API_KEY environment variable.")
    llm_manager_model = os.getenv("ANTHROPIC_MODEL", "claude-3-5-haiku-latest")
    base_llm = ChatAnthropic(model_name=llm_manager_model, anthropic_api_key=anthropic_api_key, max_tokens=TOKEN_CAP_DECOMPOSE)
    return base_llm.with_structured_output(QueryDecomposition)

# ============================================================================
# ---- CORE MANAGER LOGIC ----
# ============================================================================

def process_query(question: str) -> list[dict]:
    """Decomposes a user query into subqueries and routes each to the relevant tool context."""
    question = question.strip()
    if not question: return []
    keywords = extract_keywords(question)
    decomp = needs_decomposition(question, keywords)
    matrix = {}
    
    if decomp:
        try:
            structured_llm = get_structured_llm()
            result: QueryDecomposition = structured_llm.invoke(
                DECOMPOSE_PROMPT.format_messages(question=question, keywords=keywords)
            )
            matrix = result.query_decomp
        except Exception as e:
            print(f"Warning: Decomposition API parsing hit an error ({e}). Falling back to raw query.")
            matrix = {question: keywords}
    else:
        matrix = {question: keywords}

    tool_context = []
    for subquery, keywords_list in matrix.items():
        search_terms = extract_ngrams(subquery) | {kw.lower() for kw in keywords_list}
        matched_tools = [
            set_name for set_name, word_set in TRIGGER_WORDS.items()
            if any(is_keyword_match(term, trigger) for term in search_terms for trigger in word_set)
        ]
        if not matched_tools: matched_tools = ["Knowledge Graph LLM"] # Fallback

        timeframe = None
        if any(tool in TIMEFRAME_AWARE_TOOLS for tool in matched_tools):
            timeframe = extract_timeframe(subquery)

        for tool in matched_tools:
            entry = {"Tool": tool, "Subquery": subquery, "Keywords": keywords_list}
            if tool in TIMEFRAME_AWARE_TOOLS: entry["Timeframe"] = timeframe
            tool_context.append(entry)

    return tool_context

def filter_machine_context(payload: dict, active_tools: set, max_alarms: int = 3) -> str:
    """Filters the ROS2 payload to only include necessary machine state information based on active tools."""
    filtered = {}
    
    # Base IO Sender context
    io_data = payload.get("IO Sender", {})
    filtered["machine_state"] = io_data.get("machine_state", "Unknown")
    
    if "Knowledge Graph LLM" in active_tools or not active_tools:
        alarms = io_data.get("active_alarms", [])
        filtered["active_alarms"] = alarms[:max_alarms] if isinstance(alarms, list) else alarms
        filtered["current_tool"] = io_data.get("current_tool", "Unknown")
        
    if "Stability Analysis" in active_tools:
        stability_data = payload.get("Stability Analysis", {})
        live_metrics = io_data.get("live_metrics", {})
        
        filtered["current_rpm"] = live_metrics.get("current_rpm", "Unknown")
        filtered["feed_rate"] = live_metrics.get("feed_rate", "Unknown")
        filtered["current_adoc"] = stability_data.get("current_adoc", "Unknown")
        filtered["part_geometry_feature"] = stability_data.get("part_geometry_feature", "Unknown")
        
    if "GCode Parser" in active_tools:
        filtered["GCode_Context"] = payload.get("GCode Parser", {})
        
    if "Chatter Detection" in active_tools:
        filtered["Chatter_Metrics"] = payload.get("Chatter Detection", {})
        
    return json.dumps(filtered, indent=2)

def format_kg_results(results: list) -> str:
    if not results: return ""
    lines = ["=== KNOWLEDGE GRAPH REFERENCES ==="]
    for res in results: lines.append(f"- {res}")
    return "\n".join(lines)

def format_stability_results(results: dict) -> str:
    if not results: return ""
    if "error" in results: return f"=== STABILITY ANALYSIS ===\nError: {results['error']}"
    lines = ["=== COMPUTATIONAL STABILITY ANALYSIS ==="]
    lines.append(f"Current RPM: {results.get('current_rpm')}")
    lines.append(f"Current ADOC: {results.get('current_adoc')} mm")
    lines.append(f"Limit ADOC at current RPM: {results.get('limit_adoc_at_current_rpm')} mm")
    lines.append(f"Status: {results.get('status')}")
    if results.get('status') == "Stable":
        lines.append(f"Max RPM decrease allowed: {results.get('max_rpm_decrease_allowed')} RPM")
        lines.append(f"Max RPM increase allowed: {results.get('max_rpm_increase_allowed')} RPM")
    else:
        lines.append(f"Closest valid lobe center: {results.get('closest_valid_lobe_center_rpm')} RPM")
        lines.append(f"Required RPM shift: {results.get('required_rpm_shift')} RPM")
        if "warning" in results: lines.append(f"Warning: {results['warning']}")
    return "\n".join(lines)

def main():
    pipeline_start_time = time.perf_counter()
    parser = argparse.ArgumentParser(description="LLM Manager for ROS2 Troubleshooting")
    parser.add_argument("--context_string", type=str, required=True, help="Serialized JSON string of the ROS2 snapshot")
    args = parser.parse_args()
    
    try:
        ros2_payload = json.loads(args.context_string)
    except json.JSONDecodeError as e:
        print(f"Error parsing context string: {e}")
        sys.exit(1)

    user_question = ros2_payload.get("question", "").strip()
    if not user_question:
        print("Error: No 'question' found in the context payload.")
        sys.exit(1)
        
    print(f"\nUser: {user_question}\n")
    print(f"Parsing query and determining required tools...")

    routing_instructions = process_query(user_question)
    active_tools = {entry["Tool"] for entry in routing_instructions}
    
    if not active_tools:
         print("No specialized tools required for this query.")
    
    kg_results = []
    stability_results_text = ""
    
    with concurrent.futures.ThreadPoolExecutor() as executor:
        kg_future = None
        stab_future = None

        if "Knowledge Graph LLM" in active_tools:
            kg_context_payload = {"Subquery": user_question, "Keywords": []} # Can be refined using routing_instructions
            kg_future = executor.submit(query_kg, context=kg_context_payload)

        if "Stability Analysis" in active_tools:
            io_metrics = ros2_payload.get("IO Sender", {}).get("live_metrics", {})
            stab_data = ros2_payload.get("Stability Analysis", {})
            
            # Bridge nested ROS2 payload to the flat format stability_margin.py expects
            stability_input = {
                "current_rpm": io_metrics.get("current_rpm", 0),
                "current_adoc": stab_data.get("current_adoc", 0),
                "lobe_speeds": stab_data.get("lobe_speeds", []),
                "lobe_adocs": stab_data.get("lobe_adocs", [])
            }
            stab_future = executor.submit(analyze_stability, stability_input)

        if kg_future:
            try:
                res = kg_future.result()
                if res: kg_results.extend(res)
            except Exception as e:
                print(f"[LLM_KG] execution error: {e}")

        if stab_future:
            try:
                raw_stability = stab_future.result()
                stability_results_text = format_stability_results(raw_stability)
            except Exception as e:
                print(f"[Stability Script] execution error: {e}")

    print(f"Formatting context and synthesizing final response...")
    filtered_machine_context = filter_machine_context(ros2_payload, active_tools)
    kg_context = format_kg_results(kg_results)
    
    final_context = f"{filtered_machine_context}\n\n{kg_context}\n\n{stability_results_text}".strip()
    
    load_dotenv()
    client = Anthropic(api_key=os.environ.get("ANTHROPIC_API_KEY"))
    history = load_history(new=False)

    try:
        # Direct Synthesis
        print("\n[LLM_synth] Synthesizing final ranked recommendations...")
            
        final_prompt = (
            f"Original Issue: {user_question}\n\n"
            "Based on the provided machine context, stability analysis, and knowledge graph references, "
            "provide up to 4 prioritized solution options to address the user's issue. "
            "Rank the most viable option first and rely explicitly on the machine context provided."
        )
            
        final_answer = ask_claude(client=client, history=history, question=final_prompt, machine_context=final_context)
        print(f"\nAssistant (Final Recommendation):\n{final_answer}")
            
        # Update history with just the single turn
        history["conversation"].extend([
            {"role": "user", "content": user_question, "timestamp": datetime.now().isoformat()},
            {"role": "assistant", "content": final_answer, "timestamp": datetime.now().isoformat()}
        ])
        save_history(history)
        
        # --- Observability Section ---
        pipeline_end_time = time.perf_counter()
        total_time = pipeline_end_time - pipeline_start_time
        print("\n--- Pipeline Observability ---")
        print(f"Total Execution Time: {total_time:.2f} seconds")
        print(f"Tools Invoked: {', '.join(active_tools) if active_tools else 'None'}")
        print("------------------------------\n")

    except Exception as e:
        print(f"\nSynthesis Error: {e}")
        sys.exit(1)

if __name__ == "__main__":
    main()