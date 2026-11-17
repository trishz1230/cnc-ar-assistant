"""Phase 1 - setup.

For each machine: machine profile (bed travel, spindle rating, sensors), the tool list, and a
fake tap test per tool -> stability-lobe curve. Files are written in the formats the team's
stability_script/gcode_stability.py reads (tool_library.csv, tap_test_details.xlsx,
stability_boundary<ds_id>.mat), plus a plain stable/unstable regions CSV.
All numbers are synthetic.
"""
import contextlib
import dataclasses
import io
import json
from pathlib import Path

import numpy as np
import pandas as pd
import scipy.io as sio

from sim.machines import MACHINES, MATERIALS, Tool
from sim.physics import stability_lobes
from . import teamcode

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "setup_out"
MATERIAL = "aluminum"

TOOLS = pd.DataFrame([
    {"Tool": "T1", "Description": "1/2in 3FL carbide flat end mill", "Type": "Flat End Mill",
     "Diameter": 0.5, "Flute Count": 3, "Stickout (in)": 1.5, "Tap Tested": True},
    {"Tool": "T2", "Description": "1/4in 2FL carbide flat end mill", "Type": "Flat End Mill",
     "Diameter": 0.25, "Flute Count": 2, "Stickout (in)": 1.0, "Tap Tested": True},
    {"Tool": "T3", "Description": "1/4in 2FL carbide ball end mill", "Type": "Ball End Mill",
     "Diameter": 0.25, "Flute Count": 2, "Stickout (in)": 1.0, "Tap Tested": False},
    {"Tool": "T4", "Description": "2in 4-insert face mill", "Type": "Flat End Mill",
     "Diameter": 2.0, "Flute Count": 4, "Stickout (in)": 2.0, "Tap Tested": True},
    {"Tool": "T5", "Description": "1/2in 3FL carbide end mill, LONG REACH", "Type": "Flat End Mill",
     "Diameter": 0.5, "Flute Count": 3, "Stickout (in)": 3.0, "Tap Tested": True},
    {"Tool": "T6", "Description": "3/8in 3FL carbide flat end mill", "Type": "Flat End Mill",
     "Diameter": 0.375, "Flute Count": 3, "Stickout (in)": 1.25, "Tap Tested": False},
])
DS_ID = {"T1": 1, "T2": 2, "T4": 4, "T5": 5}
# Tool-tip dynamics relative to the machine's base mode (synthetic assumption).
TOOL_DYN = {"T1": (1.0, 1.0), "T2": (1.15, 0.45), "T3": (1.15, 0.45), "T4": (0.85, 1.6), "T5": (0.55, 0.22),
            "T6": (1.05, 0.7)}

PROFILE = {
    "A": dict(travel_mm=[300, 180, 250], max_feed_mm_min=3000),
    "B": dict(travel_mm=[1000, 500, 500], max_feed_mm_min=20000),
    "C": dict(travel_mm=[600, 350, 400], max_feed_mm_min=5000),
}
# "Signal rating" is unconfirmed; interpreted here as each sensor's range and sample rate.
SENSORS = [
    dict(id="accel_1", kind="accelerometer", mount="spindle housing", range_g=50, rate_hz=25600, link="serial"),
    dict(id="accel_2", kind="accelerometer", mount="vise / table", range_g=50, rate_hz=25600, link="serial"),
    dict(id="mic", kind="DJI microphone", mount="enclosure, 0.5 m from tool", rate_hz=48000, link="serial"),
    dict(id="phidget_1", kind="Phidget current sensor", signal="spindle current 0-30 A", rate_hz=100, link="serial"),
    dict(id="phidget_2", kind="Phidget digital input", signal="door / coolant on", rate_hz=10, link="serial"),
]
SIM_RATE_HZ = 10000  # the simulator streams vibration/audio at this rate


def sim_tool(tool_id):
    r = TOOLS.set_index("Tool").loc[tool_id]
    return Tool(r["Description"], float(r["Diameter"]) * 25.4, int(r["Flute Count"]))


def tool_dynamics(m, tool_id):
    fn, k = TOOL_DYN[tool_id]
    return dataclasses.replace(m, fn_hz=m.fn_hz * fn, k_n_per_m=m.k_n_per_m * k)


def machine_profile(key):
    m = MACHINES[key]
    return dict(key=key, name=m.name, max_rpm=m.max_rpm, spindle_rated_power_w=m.rated_power_w,
                **PROFILE[key], sensors=SENSORS, sim_sample_rate_hz=SIM_RATE_HZ,
                known_issues=m.notes)


def run_setup(key, seed=0):
    d = OUT / key
    d.mkdir(parents=True, exist_ok=True)
    m = MACHINES[key]
    rng = np.random.default_rng(100 + seed + ord(key))
    mat = MATERIALS[MATERIAL]
    grid = np.arange(1500.0, m.max_rpm + 1, 5.0)

    TOOLS.to_csv(d / "tool_library.csv", index=False)
    rows, regions, peaks = [], [], []
    for _, t in TOOLS[TOOLS["Tap Tested"]].iterrows():
        true = tool_dynamics(m, t["Tool"])
        # A tap test measures the dynamics with a little error.
        meas = dataclasses.replace(true, fn_hz=true.fn_hz * (1 + rng.normal(0, 0.005)),
                                   zeta=true.zeta * (1 + rng.normal(0, 0.05)),
                                   k_n_per_m=true.k_n_per_m * (1 + rng.normal(0, 0.05)))
        blim_mm, _ = stability_lobes(meas, sim_tool(t["Tool"]), mat, grid)
        ds = DS_ID[t["Tool"]]
        sio.savemat(d / f"stability_boundary{ds}.mat",
                    {"omega_vector": grid, "blim_vector": blim_mm / 1000.0})
        rows.append({"ds_id": ds, "Tool": t["Tool"], "d (m)": t["Diameter"] * 0.0254,
                     "m": t["Flute Count"], "et": 1, "fn (Hz)": round(meas.fn_hz, 1),
                     "zeta": round(meas.zeta, 4), "k (N/m)": round(meas.k_n_per_m),
                     "stickout (m)": t["Stickout (in)"] * 0.0254, "material": MATERIAL})
        regions += [{"Tool": t["Tool"], "rpm": r, "depth_limit_mm": round(b, 3)} for r, b in zip(grid, blim_mm)]
        from scipy.signal import find_peaks
        for i in find_peaks(blim_mm)[0]:
            peaks.append({"Tool": t["Tool"], "lobe_peak_rpm": grid[i], "max_stable_depth_mm": round(blim_mm[i], 3)})
    pd.DataFrame(rows).to_excel(d / "tap_test_details.xlsx", index=False)
    pd.DataFrame(regions).to_csv(d / "stability_regions.csv", index=False)
    pd.DataFrame(peaks).to_csv(d / "stability_lobe_peaks.csv", index=False)
    prof = machine_profile(key)
    (d / "machine_profile.json").write_text(json.dumps(prof, indent=2))
    return dict(dir=str(d), profile=prof, tap_tests=rows, n_lobe_peaks=len(peaks))


def team_stability(key, gcode_path):
    """Run the team's real run_stability_analysis on this machine's setup files."""
    d = OUT / key
    out_csv = d / f"stability_report_{Path(gcode_path).stem}.csv"
    ns = teamcode.stability()
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        ns["run_stability_analysis"](str(gcode_path), str(d / "tool_library.csv"),
                                     str(d / "tap_test_details.xlsx"), str(d), str(out_csv))
    df = pd.read_csv(out_csv) if out_csv.exists() else pd.DataFrame()
    return df, buf.getvalue(), str(out_csv)


if __name__ == "__main__":
    for k in MACHINES:
        s = run_setup(k)
        print(k, s["profile"]["travel_mm"], [(r["Tool"], r["fn (Hz)"]) for r in s["tap_tests"]], s["n_lobe_peaks"], "peaks")
        df, log, _ = team_stability(k, ROOT / "programs" / "demo_slots.nc")
        print(df[["Line", "Tool", "Axial Depth of Cut (mm)", "Spindle Speed (RPM)", "Limit ADOC (mm)",
                  "Stability Status", "Closest Lobe Center (RPM)", "Lobe Max Limit ADOC (mm)"]].to_string(index=False))
    df, log, _ = team_stability("A", ROOT / "programs" / "ball_no_taptest.nc")
    print("BALL T3 on A:\n", df[["Tool", "Dataset_ID", "Limit ADOC (mm)", "Stability Status"]].to_string(index=False))
