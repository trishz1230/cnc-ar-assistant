import sys
import json
import numpy as np
from scipy.signal import find_peaks

def calculate_stable_margins(s_arr: np.ndarray, a_arr: np.ndarray, curr_s: float, curr_a: float):
    """
    Finds how much the spindle speed can be increased or decreased
    before the limit ADOC drops below the current ADOC.
    """
    stable_indices = np.where(a_arr >= curr_a)[0]
    
    if len(stable_indices) == 0:
        return 0.0, 0.0

    sort_idx = np.argsort(s_arr)
    s_arr_sorted = s_arr[sort_idx]
    a_arr_sorted = a_arr[sort_idx]
    
    stable_indices = np.where(a_arr_sorted >= curr_a)[0]
    curr_idx = np.searchsorted(s_arr_sorted, curr_s)
    
    lower_idx = curr_idx
    while lower_idx > 0 and lower_idx - 1 in stable_indices:
        lower_idx -= 1
        
    upper_idx = curr_idx
    while upper_idx < len(s_arr_sorted) - 1 and upper_idx + 1 in stable_indices:
        upper_idx += 1

    min_s = s_arr_sorted[lower_idx]
    max_s = s_arr_sorted[upper_idx]

    max_decrease = max(0.0, curr_s - min_s)
    max_increase = max(0.0, max_s - curr_s)

    return max_decrease, max_increase

def calculate_closest_lobe_center(s_arr: np.ndarray, a_arr: np.ndarray, curr_s: float, curr_a: float):
    """
    Finds the center of the closest stability lobe that is deep enough to handle the current ADOC.
    """
    peaks, _ = find_peaks(a_arr)
    
    if len(peaks) == 0:
        peak_indices = np.array([np.argmax(a_arr)])
    else:
        peak_indices = peaks

    valid_peaks = [p for p in peak_indices if a_arr[p] >= curr_a]
    
    if not valid_peaks:
        return None, None, np.max(a_arr)

    valid_peaks = np.array(valid_peaks)
    peak_speeds = s_arr[valid_peaks]
    peak_adocs = a_arr[valid_peaks]

    closest_idx = np.argmin(np.abs(peak_speeds - curr_s))
    target_rpm = float(peak_speeds[closest_idx])
    rpm_shift = float(target_rpm - curr_s)
    max_adoc_at_peak = float(peak_adocs[closest_idx])

    return target_rpm, rpm_shift, max_adoc_at_peak

def analyze_stability(context: dict | str) -> dict:
    """
    Main entry point for the manager to call.
    Accepts context containing current RPM, current ADOC, and the tool's stability curve.
    """
    if isinstance(context, str):
        try:
            context = json.loads(context)
        except json.JSONDecodeError:
            raise ValueError("Provided context string is not valid JSON.")

    curr_s = float(context.get("current_rpm", 0))
    curr_a = float(context.get("current_adoc", 0))
    
    s_arr = np.array(context.get("lobe_speeds", []))
    a_arr = np.array(context.get("lobe_adocs", []))

    if len(s_arr) == 0 or len(a_arr) == 0 or len(s_arr) != len(a_arr):
        return {"error": "Invalid or missing stability lobe data in context."}

    limit_a = float(np.interp(curr_s, s_arr, a_arr))
    
    is_stable = curr_a <= limit_a
    
    result = {
        "current_rpm": curr_s,
        "current_adoc": curr_a,
        "limit_adoc_at_current_rpm": round(limit_a, 3),
        "is_stable": is_stable
    }

    if is_stable:
        max_dec, max_inc = calculate_stable_margins(s_arr, a_arr, curr_s, curr_a)
        result["status"] = "Stable"
        result["max_rpm_decrease_allowed"] = round(max_dec, 1)
        result["max_rpm_increase_allowed"] = round(max_inc, 1)
    else:
        result["status"] = "Unstable"
        target_rpm, rpm_shift, peak_limit = calculate_closest_lobe_center(s_arr, a_arr, curr_s, curr_a)
        
        if target_rpm is not None:
            result["closest_valid_lobe_center_rpm"] = round(target_rpm, 1)
            result["required_rpm_shift"] = round(rpm_shift, 1)
            result["lobe_max_limit_adoc"] = round(peak_limit, 3)
        else:
            result["closest_valid_lobe_center_rpm"] = "None"
            result["required_rpm_shift"] = "N/A"
            result["lobe_max_limit_adoc"] = round(peak_limit, 3)
            result["warning"] = "Current ADOC exceeds the maximum capabilities of all stability lobes for this tool."

    return result

if __name__ == "__main__":
    if len(sys.argv) > 1:
        context_str = sys.argv[1]
    else:
        context_str = input("\nPlease enter the Stability context JSON string: ")
        
    try:
        results = analyze_stability(context_str)
        print(json.dumps(results, indent=2))
    except Exception as e:
        print(json.dumps({"error": str(e)}))
        sys.exit(1)