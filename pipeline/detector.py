"""Stand-in for the team's live chatter detector (its method is unknown here).
A small random forest trained ONLY on machine A synthetic cuts, using normalized features,
so the scenarios can check whether it transfers to machines B and C."""
import pickle
from pathlib import Path

import numpy as np
from sklearn.ensemble import RandomForestClassifier

from sim.features import normalized_features
from sim.machines import MACHINES, MATERIALS
from sim.physics import Cut, simulate
from .setup import MATERIAL, sim_tool, tool_dynamics

FEATS = ["nonharmonic_peak_ratio", "vibration_x_air_cut", "audio_db_above_air_cut"]
CACHE = Path(__file__).resolve().parents[1] / "data" / "chatter_rf_machineA.pkl"


def features(key, tool_id, rpm, fz, depth, wear, sig, air):
    m = tool_dynamics(MACHINES[key], tool_id)
    cut = Cut(key, MATERIAL, rpm, fz, depth, wear)
    return normalized_features(cut, m, sim_tool(tool_id), MATERIALS[MATERIAL], sig["accel_1"], sig["mic"],
                               sig["power_w"], air["accel_1"], air["mic"], air["power_w"])


def synth_dataset(key, n, seed):
    rng = np.random.default_rng(seed)
    X, y = [], []
    mat = MATERIALS[MATERIAL]
    for _ in range(n):
        tool_id = rng.choice(["T1", "T2"])
        tool, m = sim_tool(tool_id), tool_dynamics(MACHINES[key], tool_id)
        rpm = rng.uniform(2000, m.max_rpm)
        fz, depth, wear = rng.uniform(0.04, 0.1), rng.uniform(0.1, 2.5), rng.uniform(1.0, 1.8)
        cut = Cut(key, MATERIAL, rpm, fz, depth, wear)
        v, a, p, truth = simulate(cut, m, tool, mat, rng)
        av, aa, ap, _ = simulate(cut, m, tool, mat, rng, air_cut=True)
        f = normalized_features(cut, m, tool, mat, v, a, p, av, aa, ap)
        X.append([f[k] for k in FEATS])
        y.append(int(truth["chatter"]))
    return np.array(X), np.array(y)


class ChatterDetector:
    def __init__(self, threshold=0.5):
        self.threshold = threshold
        if CACHE.exists():
            self.model = pickle.loads(CACHE.read_bytes())
        else:
            X, y = synth_dataset("A", 600, seed=7)
            self.model = RandomForestClassifier(n_estimators=200, max_depth=6, random_state=0).fit(X, y)
            CACHE.write_bytes(pickle.dumps(self.model))

    def predict(self, feats):
        x = np.array([[feats[k] for k in FEATS]])
        p = float(self.model.predict_proba(x)[0, 1])
        return dict(chatter=p >= self.threshold, probability=round(p, 3),
                    evidence={k: round(float(feats[k]), 3) for k in FEATS},
                    chatter_hz=round(feats["nonharmonic_peak_hz"], 1),
                    tooth_passing_hz=round(feats["tooth_passing_hz"], 1))
