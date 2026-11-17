
import os
import json
from datetime import datetime

from anthropic import Anthropic


# ============================================================
# Configuration
# ============================================================

MODEL = "claude-sonnet-4-6"
MAX_TOKENS = 2048

HISTORY_FILE = "machinist_session.json"


# ============================================================
# History
# ============================================================

def load_history(new):
    """
    Load the previous conversation/session from disk.

    If no history exists, start a new session.
    """

    if not os.path.exists(HISTORY_FILE) or new == True:
        return {
            "conversation": [],
            "selected_solutions": []
        }

    else:
        try:
            with open(HISTORY_FILE, "r") as f:
                return json.load(f)

        except (json.JSONDecodeError, OSError):
            print("Could not load previous history. Starting a new session.")

            return {
                "conversation": [],
                "selected_solutions": []
            }


def save_history(history):
    """
    Save the current session to disk.
    """

    with open(HISTORY_FILE, "w") as f:
        json.dump(history, f, indent=2)


# ============================================================
# Machine Context
# ============================================================

def build_machine_context(
    gcode=None,
    iosender_info=None,
    chatter_detection=None,
    geometry_prediction=None,
    stability_analysis=None
):
    """
    Combine all available machining information into a single
    evidence block for Claude.

    This is deliberately separate from conversation history.
    """

    context = []

    context.append("=== MACHINE INFORMATION ===")

    if gcode:
        context.append("\n--- WRITTEN G-CODE ---")
        context.append(gcode)

    if iosender_info:
        context.append("\n--- IO SENDER INFORMATION ---")
        context.append(iosender_info)

    if chatter_detection:
        context.append("\n--- CHATTER DETECTION ---")
        context.append(chatter_detection)

    if geometry_prediction:
        context.append("\n--- GEOMETRY-BASED CHATTER PREDICTION ---")
        context.append(geometry_prediction)

    if stability_analysis:
        context.append("\n--- STABILITY LOBE ANALYSIS ---")
        context.append(stability_analysis)

    return "\n".join(context)


# ============================================================
# Claude
# ============================================================

def ask_claude(
    client,
    history,
    question,
    machine_context
):
    """
    Ask Claude to reason about the machining question.

    Returns Claude's response as text.
    """

    system_prompt = """
You are an AI assistant supporting a machinist.

Your job is to help the machinist reason about the current machining
operation using the information provided by the system.

You have access to:

1. Written G-code
2. ioSender information
3. Chatter detection
4. Geometry-based chatter prediction
5. Stability-lobe analysis
6. Knowledge Graph of expert evidence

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

    # Convert our saved conversation into Claude's expected format.
    messages = []

    for entry in history["conversation"]:
        messages.append({
            "role": entry["role"],
            "content": entry["content"]
        })

    # The current question includes the current machine evidence.
    current_message = f"""
CURRENT MACHINING INFORMATION:

{machine_context}

CURRENT MACHINIST QUESTION:

{question}
"""

    messages.append({
        "role": "user",
        "content": current_message
    })

    response = client.messages.create(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        system=system_prompt,
        messages=messages
    )

    return response.content[0].text


# ============================================================
# Solution Selection
# ============================================================

def get_solution_choice():
    """
    Ask the machinist which option they want to use.
    """

    while True:

        choice = input(
            "\nWhich option would you like to choose? "
            "(1-4, or 'none'): "
        ).strip().lower()

        if choice == "none":
            return None

        if choice in ["1", "2", "3", "4"]:
            return int(choice)

        print("Please enter 1, 2, 3, 4, or 'none'.")


# ============================================================
# Main
# ============================================================

def main(gcode, iosender_info, chatter_detection, geometry_prediction, stability_analysis, question):

    print("Using the synthesis agent.")

    # --------------------------------------------------------
    # Initialize Claude
    # --------------------------------------------------------

    # api_key = os.environ.get("ANTHROPIC_API_KEY")

    # if not api_key:
    #     raise RuntimeError(
    #         "ANTHROPIC_API_KEY environment variable is not set."
    #     )

    client = Anthropic(api_key=os.environ.get("ANTHROPIC_API_KEY"))

    # --------------------------------------------------------
    # Load session history
    # --------------------------------------------------------
    
    # print("Would you like to reload previous sessions?")

    # if input()=="y":
    #     new = False
    # else:
    #     new = True

    new = True
    history = load_history(new)

    # print(
    #     f"\nLoaded {len(history['conversation'])} "
    #     "previous conversation messages."
    # )

    # --------------------------------------------------------
    # Machine information
    #
    # Replace these with your actual data sources.
    # --------------------------------------------------------

    gcode = """
    G21
    G90
    G0 X0 Y0
    G1 Z-10 F100
    G1 X25 F200
    G1 X50 F200
    G0 Z5
    """

    iosender_info = """
    Spindle RPM: 6000
    Feed rate: 200 mm/min
    Current position: X50 Y0 Z5
    Tool: T3
    """

    chatter_detection = """
    Chatter detected during cutting.
    Detection began approximately 2.1 seconds after cutting started.
    """

    geometry_prediction = """
    Geometry-based model predicts elevated chatter risk
    near toolpath segment 14.
    """

    stability_analysis = """
    Stability lobe analysis:

    RPM       Stability
    4000      Stable
    4500      Stable
    5000      Stable
    5500      Marginal
    6000      Unstable
    6500      Unstable
    """

    # --------------------------------------------------------
    # Build the evidence available to Claude
    # --------------------------------------------------------

    machine_context = build_machine_context(
        gcode=gcode,
        iosender_info=iosender_info,
        chatter_detection=chatter_detection,
        geometry_prediction=geometry_prediction,
        stability_analysis=stability_analysis
    )

    # --------------------------------------------------------
    # Conversation loop
    # --------------------------------------------------------




    while True:

        # Get user input
        question = input("\nYou: ").strip()

        # Handle empty input
        if not question:
            continue

        # Handle quit
        if question.lower() in ["quit", "exit"]:
            save_history(history)

            print("\nAssistant: Session saved. Goodbye!")
            break

        # ----------------------------------------------------
        # Ask Claude
        # ----------------------------------------------------

        try:

            answer = ask_claude(
                client=client,
                history=history,
                question=question,
                machine_context=machine_context
            )

        except Exception as e:

            print("\nAssistant: Sorry, I couldn't process that.")
            print(f"Error: {e}")

            # Don't save a failed interaction
            continue

        # ----------------------------------------------------
        # Display Claude's response
        # ----------------------------------------------------

        print(f"\nAssistant: {answer}")

        # ----------------------------------------------------
        # Save conversation
        # ----------------------------------------------------

        history["conversation"].append({
            "role": "user",
            "content": question,
            "timestamp": datetime.now().isoformat()
        })

        history["conversation"].append({
            "role": "assistant",
            "content": answer,
            "timestamp": datetime.now().isoformat()
        })

        save_history(history)




if __name__ == "__main__":
    main()

