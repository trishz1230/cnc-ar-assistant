"""ML computer: G-code parser + MSC/toolpath analysis + stability-lobe analysis before the run,
and live sensor processing + chatter detection during it."""
import contextlib
import io
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.signal import find_peaks

from sim.machines import MACHINES, MATERIALS
from . import teamcode
from .detector import ChatterDetector, features
from .mill import parse_blocks
from .setup import MATERIAL, OUT, TOOLS, DS_ID, sim_tool, team_stability

STAB = teamcode.stability()


def team_toolpath_analysis(gcode_path):
    """Annotation_script flow (classes.System), without its input() prompt or file writes."""
    ns = teamcode.annotation()
    buf = io.StringIO()
    mode, units, tool, feed, rpm, pos = None, "mm", 1, 15, 2000, "absolute"
    import re
    with open(gcode_path) as f, contextlib.redirect_stdout(buf):
        moves = []
        for line in f:
            line = line.strip()
            if line.startswith("(") or not line:
                continue
            units = "inches" if "G20" in line else ("mm" if "G21" in line else units)
            mt = re.search(r"T(\d+)", line)
            if mt and ns["has_m"](line, 6):
                tool = int(mt.group(1))
            if ns["has_m"](line, 3) or ns["has_m"](line, 4):
                mode = "cw" if ns["has_m"](line, 3) else "ccw"
                ms = re.search(r"S([0-9]*\.?[0-9]+)", line)
                rpm = float(ms.group(1)) if ms else rpm
                moves = ns["parse_lines"](f, mode, feed, rpm, tool, pos)
                break
        lines = ns["System"](moves, mode, units).analysis_of_toolpaths() if moves else []
    return [l for l in (lines or []) if l.startswith("Segment")]


class MLComputer:
    def __init__(self, key, gcode_path):
        self.key, self.m = key, MACHINES[key]
        self.gcode_path = Path(gcode_path)
        self.gcode = self.gcode_path.read_text()
        self.detector = ChatterDetector()
        self.curves = {}
        for tool, ds in DS_ID.items():
            s, a = STAB["load_mat_stability_boundary"](str(OUT / key / f"stability_boundary{ds}.mat"))
            self.curves[tool] = (s, a)
        self.air = None

    def sharp_power_w(self, tool, rpm, feed, depth):
        """Cutting-energy estimate for a SHARP tool, full-width engagement: idle + ks * depth * D * feed."""
        d = sim_tool(tool).diameter_mm * 1e-3
        return self.m.idle_power_w_per_krpm * rpm / 1000 + MATERIALS[MATERIAL].ks_n_per_m2 * depth * 1e-3 * d * feed / 60000

    # ---------- before the run ----------
    def recommend(self, tool, rpm, depth):
        if tool not in self.curves:
            return dict(available=False, reason=f"{tool} has no tap test, so no stability curve")
        s, a = self.curves[tool]
        limit_here = float(np.interp(rpm, s, a))
        t_rpm, _, t_depth = STAB["calculate_closest_lobe_center"](s, a, rpm)
        pk = find_peaks(a)[0]
        ok = [i for i in pk if a[i] >= 1.15 * depth and s[i] <= self.m.max_rpm]
        best = min(ok, key=lambda i: abs(s[i] - rpm)) if ok else None
        return dict(available=True, rpm=rpm, depth_mm=depth, depth_limit_here_mm=round(limit_here, 3),
                    stable_now=bool(depth <= limit_here),
                    team_closest_lobe_rpm=round(t_rpm), team_closest_lobe_max_depth_mm=round(t_depth, 3),
                    deep_enough_lobe_rpm=round(float(s[best])) if best is not None else None,
                    deep_enough_lobe_max_depth_mm=round(float(a[best]), 3) if best is not None else None,
                    reduce_depth_to_mm=round(0.85 * limit_here, 2))

    def preflight(self):
        blocks = parse_blocks(self.gcode)
        issues = []
        lib = TOOLS.set_index("Tool")
        tools = sorted({f"T{int(b['T'])}" for b in blocks if "T" in b})
        for t in tools:
            if t not in lib.index:
                issues.append(dict(kind="tool_not_in_library", tool=t))
            elif not lib.loc[t, "Tap Tested"]:
                issues.append(dict(kind="no_tap_test", tool=t,
                                   detail="team script still matched it to another tool's curve"))
        for b in blocks:
            if "S" in b and b["S"] > self.m.max_rpm:
                issues.append(dict(kind="rpm_above_machine_max", line=b["line"], rpm=b["S"], max_rpm=self.m.max_rpm))
        xyz = np.array([[b.get(a, np.nan) for a in "XYZ"] for b in blocks], float)
        span = np.nanmax(xyz, 0) - np.nanmin(xyz, 0)
        travel = __import__("json").loads((OUT / self.key / "machine_profile.json").read_text())["travel_mm"]
        for ax, sp, tr in zip("XYZ", span, travel):
            if sp > tr:
                issues.append(dict(kind="exceeds_travel", axis=ax, program_span_mm=round(float(sp), 1), travel_mm=tr))
        feed_at, f = {}, 0.0
        for b in blocks:
            f = b.get("F", f)
            feed_at[b["line"]] = f
        df, log, csv = team_stability(self.key, self.gcode_path)
        cuts = []
        if not df.empty:
            main = df.loc[df.groupby("Line")["Axial Depth of Cut (mm)"].idxmax()]
            for _, r in main.iterrows():
                c = dict(line=int(r["Line"]), tool=r["Tool"], rpm=float(r["Spindle Speed (RPM)"]),
                         depth_mm=float(r["Axial Depth of Cut (mm)"]), team_limit_mm=r["Limit ADOC (mm)"],
                         team_status=r["Stability Status"])
                if c["tool"] in lib.index and not lib.loc[c["tool"], "Tap Tested"]:
                    c["status"] = "Unknown (no tap test)"
                else:
                    c["status"] = c["team_status"]
                rpm_run = min(c["rpm"], self.m.max_rpm)
                if c["tool"] in lib.index and c["depth_mm"] > 0:
                    load = 100 * self.sharp_power_w(c["tool"], rpm_run, feed_at.get(c["line"], 0), c["depth_mm"]) / self.m.rated_power_w
                    c["est_spindle_load_pct"] = round(load)
                    if load > 100:
                        issues.append(dict(kind="spindle_overload_expected", line=c["line"], tool=c["tool"],
                                           est_load_pct=round(load), rated_w=self.m.rated_power_w))
                if c["status"] == "Unstable":
                    c["recommendation"] = self.recommend(c["tool"], c["rpm"], c["depth_mm"])
                cuts.append(c)
        return dict(tools=tools, issues=issues, cuts=cuts, team_stability_csv=csv,
                    toolpaths=team_toolpath_analysis(self.gcode_path))

    # ---------- during the run ----------
    def set_air_cut(self, ev):
        self.air = ev["signals"]

    def process(self, w):
        f = features(self.key, w["tool"], w["rpm"], w["fz_mm"], w["depth_mm"], 1.0, w["signals"], self.air)
        det = self.detector.predict(f)
        rec = self.recommend(w["tool"], w["rpm"], w["depth_mm"])
        return dict(t=w["t"], line=w["line"], tool=w["tool"], rpm=w["rpm"], depth_mm=w["depth_mm"],
                    detector=det, predicted_stable=rec.get("stable_now"),
                    spindle_load_pct=round(w["signals"]["phidget_1_spindle_load_pct"], 1),
                    load_vs_sharp=round(w["signals"]["power_w"] / self.sharp_power_w(w["tool"], w["rpm"], w["feed"], w["depth_mm"]), 2),
                    feed=w["feed"], pos=w.get("pos"),
                    vib_rms=round(float(np.sqrt(np.mean(w["signals"]["accel_1"] ** 2))), 2),
                    truth_chatter=bool(w["truth"]["chatter"]))
