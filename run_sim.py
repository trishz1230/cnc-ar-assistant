"""Simulate the 3-step pipeline on 3 made-up machines and compare raw vs normalized detection.

python run_sim.py            # simulation + knowledge graph, no API calls
python run_sim.py --llm      # also asks Claude (Anthropic key, or Parley fallback) for 3 example answers
"""
import argparse
import csv
import json
import math
from pathlib import Path

import numpy as np

from sim.features import normalized_features, raw_features
from sim.kg import MiniGraph
from sim.machines import CHART, MACHINES, MATERIALS, sfm_to_rpm
from sim.physics import Cut, closest_stable_rpm, depth_limit, simulate

OUT = Path(__file__).resolve().parent / "results"

# (feature, family, target). Every threshold is tuned on Machine A only, then reused unchanged.
DETECTORS = {
    "Chatter: raw vibration level": ("vib_rms", "raw", "chatter"),
    "Chatter: raw loudness (dB)": ("audio_db", "raw", "chatter"),
    "Chatter: normalized (peak off tool rhythm, not in air cut)": ("nonharmonic_peak_ratio", "normalized", "chatter"),
    "Tool wear: raw spindle power (W)": ("spindle_power_w", "raw", "tool_wear"),
    "Tool wear: normalized (cutting energy vs material)": ("specific_energy_x_material_ref", "normalized", "tool_wear"),
}


def make_cut(mkey, rng):
    m = MACHINES[mkey]
    mat_key = "aluminum" if rng.random() < 0.7 else "steel"
    c = CHART[mat_key]
    tool = c["tool"]
    sfm = rng.uniform(c["sfm"][0] * 0.7, c["sfm"][1] * 1.2)
    rpm = float(np.clip(sfm_to_rpm(sfm, tool.diameter_mm), 600, m.max_rpm))
    fz = rng.uniform(c["fz_mm"][0] * 0.4, c["fz_mm"][1] * 1.3)
    blim, _ = depth_limit(m, tool, MATERIALS[mat_key], rpm)
    depth = float(np.clip(blim * math.exp(rng.uniform(math.log(0.25), math.log(2.5))), 0.1, tool.diameter_mm))
    wear = rng.uniform(1.5, 2.2) if rng.random() < 0.2 else rng.uniform(0.95, 1.15)
    return Cut(mkey, mat_key, rpm, fz, depth, wear)


def run_cut(cut, rng):
    m, mat = MACHINES[cut.machine_key], MATERIALS[cut.material_key]
    tool = CHART[cut.material_key]["tool"]
    air_vib, air_audio, air_p, _ = simulate(cut, m, tool, mat, rng, air_cut=True)
    vib, audio, p, truth = simulate(cut, m, tool, mat, rng)
    row = dict(machine=cut.machine_key, material=cut.material_key, rpm=cut.rpm, fz_mm=cut.fz_mm,
               depth_mm=cut.depth_mm, wear_factor=cut.wear_factor,
               chatter=truth["chatter"], tool_wear=truth["tool_wear"], chatter_hz=truth["chatter_hz"])
    row.update(raw_features(vib, audio, p))
    row.update(normalized_features(cut, m, tool, mat, vib, audio, p, air_vib, air_audio, air_p))
    return row, cut


def dataset(mkey, n, seed):
    rng = np.random.default_rng(seed)
    return [run_cut(make_cut(mkey, rng), rng) for _ in range(n)]


def scores(pred, truth):
    pred, truth = np.asarray(pred), np.asarray(truth)
    tp = int((pred & truth).sum()); fp = int((pred & ~truth).sum()); fn = int((~pred & truth).sum())
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    far = fp / max(int((~truth).sum()), 1)
    return dict(precision=prec, recall=rec, f1=f1, false_alarm_rate=far)


def tune(values, truth):
    best = (-1, None)
    for th in np.unique(values):
        f1 = scores(values > th, truth)["f1"]
        if f1 > best[0]:
            best = (f1, th)
    return float(best[1])


def handoff_for(row, cut, thresholds, rng):
    m = MACHINES[cut.machine_key]
    tool = CHART[cut.material_key]["tool"]
    th_ch = thresholds["Chatter: normalized (peak off tool rhythm, not in air cut)"]
    th_tw = thresholds["Tool wear: normalized (cutting energy vs material)"]

    def conf(x, th):
        return round(1 / (1 + math.exp(-4 * math.log(max(x, 1e-9) / th))), 2)

    symptoms = []
    if row["nonharmonic_peak_ratio"] > th_ch:
        symptoms.append(dict(name="Chatter", confidence=conf(row["nonharmonic_peak_ratio"], th_ch), evidence=[
            f"vibration peak at {row['nonharmonic_peak_hz']:.0f} Hz is NOT a multiple of spindle speed "
            f"(tooth passing = {row['tooth_passing_hz']:.0f} Hz) and was not in the air cut",
            f"that peak is {row['nonharmonic_peak_ratio']:.2f}x the tooth-passing peak",
            f"sound is {row['audio_db_above_air_cut']:.1f} dB above this machine's air cut"]))
    if row["specific_energy_x_material_ref"] > th_tw:
        symptoms.append(dict(name="Excessive Tool Wear", confidence=conf(row["specific_energy_x_material_ref"], th_tw),
                             evidence=[f"cutting energy is {row['specific_energy_x_material_ref']:.2f}x the "
                                       f"material reference (sharp tool is about 1.0x)"]))
    photo = "surface looks normal"
    if row["chatter"] and rng.random() < 0.8:
        photo = "evenly spaced wavy marks on the slot floor"
    elif row["tool_wear"] and rng.random() < 0.6:
        photo = "flank wear visible on the cutting edges"
    keys = ["surface_speed_pct_of_chart_max", "chip_load_pct_of_chart_min", "rpm_pct_of_machine_max",
            "vibration_x_air_cut", "audio_db_above_air_cut", "nonharmonic_peak_ratio",
            "specific_energy_x_material_ref", "axial_depth_x_stability_limit"]
    return dict(
        machine=m.name,
        machine_profile=dict(max_rpm=m.max_rpm, rated_power_w=m.rated_power_w, notes=m.notes),
        tool=tool.name, material=MATERIALS[cut.material_key].name, operation="Slotting",
        settings=dict(rpm=round(cut.rpm), feed_per_tooth_mm=round(cut.fz_mm, 3), axial_depth_mm=round(cut.depth_mm, 2)),
        normalized={k: round(row[k], 2) for k in keys},
        photo_observation_simulated=photo,
        symptoms=symptoms or [dict(name="No problem detected", confidence=None, evidence=[])],
    )


def plot(metrics):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(13, 4.8))
    for ax, target, title in [(axes[0], "chatter", "Chatter detection"), (axes[1], "tool_wear", "Tool-wear detection")]:
        names = [n for n, (_, _, t) in DETECTORS.items() if t == target]
        x = np.arange(len(MACHINES))
        w = 0.8 / len(names)
        for i, n in enumerate(names):
            vals = [next(r["f1"] for r in metrics if r["detector"] == n and r["machine"] == mk) for mk in MACHINES]
            fam = DETECTORS[n][1]
            bars = ax.bar(x + i * w - 0.4 + w / 2, vals, w, label=n.split(": ", 1)[1],
                          hatch="" if fam == "normalized" else "//", edgecolor="black")
            ax.bar_label(bars, fmt="%.2f", fontsize=8)
        ax.set_xticks(x, ["A (tuned here)", "B (heavy, loud shop)", "C (old, faulty bearing)"])
        ax.set_ylim(0, 1.1)
        ax.set_ylabel("F1 score (1.0 = perfect)")
        ax.set_title(title + " - thresholds tuned on machine A only")
        ax.legend(fontsize=8, loc="lower left")
    fig.tight_layout()
    fig.savefig(OUT / "f1_by_machine.png", dpi=130)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm", action="store_true")
    ap.add_argument("--n", type=int, default=300)
    args = ap.parse_args()
    OUT.mkdir(exist_ok=True)

    train = dataset("A", args.n, seed=1)
    tests = {mk: dataset(mk, args.n, seed=100 + i) for i, mk in enumerate(MACHINES)}

    thresholds = {}
    for name, (feat, _, target) in DETECTORS.items():
        thresholds[name] = tune(np.array([r[feat] for r, _ in train]), np.array([r[target] for r, _ in train]))

    metrics = []
    for mk, rows in tests.items():
        for name, (feat, fam, target) in DETECTORS.items():
            s = scores(np.array([r[feat] for r, _ in rows]) > thresholds[name], np.array([r[target] for r, _ in rows]))
            metrics.append(dict(machine=mk, detector=name, family=fam, target=target,
                                threshold_from_A=round(thresholds[name], 4),
                                positives=int(sum(r[target] for r, _ in rows)), n=len(rows),
                                **{k: round(v, 3) for k, v in s.items()}))
    with open(OUT / "metrics.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(metrics[0]))
        w.writeheader()
        w.writerows(metrics)
    with open(OUT / "cuts.csv", "w", newline="") as f:
        allrows = [r for rows in tests.values() for r, _ in rows]
        w = csv.DictWriter(f, fieldnames=list(allrows[0]))
        w.writeheader()
        w.writerows(allrows)
    plot(metrics)

    print(f"{'detector':62s} " + "  ".join(f"{mk}:F1  FA%" for mk in MACHINES))
    for name in DETECTORS:
        cells = []
        for mk in MACHINES:
            r = next(x for x in metrics if x["detector"] == name and x["machine"] == mk)
            cells.append(f"{r['f1']:.2f} {100 * r['false_alarm_rate']:4.0f}%")
        print(f"{name:62s} " + "    ".join(cells))

    graph = MiniGraph()
    rng = np.random.default_rng(7)
    examples = []
    picks = [("B", lambda r: r["chatter"] and not r["tool_wear"]),
             ("C", lambda r: r["chatter"]),
             ("A", lambda r: r["tool_wear"] and not r["chatter"])]
    for mk, cond in picks:
        row, cut = next((r, c) for r, c in tests[mk] if cond(r))
        h = handoff_for(row, cut, thresholds, rng)
        m, tool, mat = MACHINES[mk], CHART[cut.material_key]["tool"], MATERIALS[cut.material_key]
        tgt, lim = closest_stable_rpm(m, tool, mat, cut.rpm)
        stab = dict(current_rpm=round(cut.rpm), current_depth_mm=round(cut.depth_mm, 2),
                    depth_limit_here_mm=round(cut.depth_mm / row["axial_depth_x_stability_limit"], 2),
                    nearest_stable_lobe_rpm=round(tgt), depth_limit_at_that_rpm_mm=round(lim, 2))
        kg = [graph.query(s["name"], h["normalized"]) for s in h["symptoms"] if s["name"] in graph.nodes]
        ex = dict(machine=mk, ground_truth=dict(chatter=row["chatter"], tool_wear=row["tool_wear"]),
                  handoff=h, stability=stab, knowledge_graph=kg)
        if args.llm:
            from sim.synth import ask
            ex["llm_provider"], ex["llm_answer"] = ask(h, kg, stab, "The machine started sounding different during this cut. What should I do?")
        examples.append(ex)
    (OUT / "example_runs.json").write_text(json.dumps(examples, indent=2))
    print("\nwrote", *(p.name for p in OUT.iterdir()))


if __name__ == "__main__":
    main()
