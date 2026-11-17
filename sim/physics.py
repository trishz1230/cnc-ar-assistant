"""Physics stand-ins: tap-test FRF, stability lobes, and simulated sensor signals."""
from dataclasses import dataclass

import numpy as np
from scipy.signal import find_peaks

FS = 10000      # sensor sample rate (Hz)
DUR = 1.0       # seconds recorded per cut


@dataclass
class Cut:
    machine_key: str
    material_key: str
    rpm: float
    fz_mm: float
    depth_mm: float
    wear_factor: float  # 1.0 = sharp tool; >1.4 = worn


def frf(f, m):
    """Single-mode receptance (m/N), the thing a tap test measures."""
    r = np.asarray(f) / m.fn_hz
    return (1.0 / m.k_n_per_m) / (1 - r ** 2 + 2j * m.zeta * r)


def stability_lobes(m, tool, mat, rpm_grid, n_lobes=40):
    """Classic single-DOF slotting stability lobes (Tlusty / Altintas-style, average tooth angle).

    Returns the depth limit (mm) at each rpm and the chatter frequency there.
    """
    fc = np.linspace(m.fn_hz * 1.0001, m.fn_hz * 1.6, 6000)
    G = frf(fc, m)
    re, im = G.real, G.imag
    keep = re < 0
    fc, re, im = fc[keep], re[keep], im[keep]
    nt_star = tool.flutes * 0.5
    blim = -1.0 / (2 * mat.ks_n_per_m2 * re * nt_star)
    eps = 2 * np.pi - 2 * np.arctan(re / im)
    env = np.full(rpm_grid.shape, np.inf)
    fc_env = np.zeros(rpm_grid.shape)
    for j in range(n_lobes):
        rpm_j = 60 * fc / (tool.flutes * (j + eps / (2 * np.pi)))
        order = np.argsort(rpm_j)
        b = np.interp(rpm_grid, rpm_j[order], blim[order], left=np.inf, right=np.inf)
        f_here = np.interp(rpm_grid, rpm_j[order], fc[order])
        better = b < env
        env[better] = b[better]
        fc_env[better] = f_here[better]
    return env * 1000.0, fc_env


def depth_limit(m, tool, mat, rpm):
    grid = np.array([rpm])
    b, fc = stability_lobes(m, tool, mat, grid)
    return float(b[0]), float(fc[0])


def closest_stable_rpm(m, tool, mat, rpm):
    """Same idea as stability_script/gcode_stability.py::calculate_closest_lobe_center."""
    grid = np.linspace(500, m.max_rpm, 4000)
    b, _ = stability_lobes(m, tool, mat, grid)
    peaks, _ = find_peaks(b)
    if len(peaks) == 0:
        peaks = np.array([int(np.argmax(b))])
    i = peaks[np.argmin(np.abs(grid[peaks] - rpm))]
    return float(grid[i]), float(b[i])


def _machine_tones(m, f_sp, t, rng):
    a = m.runout_accel * np.sin(2 * np.pi * f_sp * t + rng.uniform(0, 6.28))
    a += 0.5 * m.runout_accel * np.sin(2 * np.pi * 2 * f_sp * t + rng.uniform(0, 6.28))
    for mult, amp in m.fault_tones:
        a += amp * np.sin(2 * np.pi * mult * f_sp * t + rng.uniform(0, 6.28))
    return a


def simulate(cut, m, tool, mat, rng, air_cut=False):
    """Return (vibration, audio, spindle_power_w) for one cut, plus ground truth.

    Chatter is modelled at its onset: a growing tone near the machine's natural
    frequency, 0.5-4x the strongest forced-vibration peak (assumption).
    """
    t = np.arange(int(FS * DUR)) / FS
    f_sp = cut.rpm / 60.0
    f_tp = f_sp * tool.flutes
    accel = _machine_tones(m, f_sp, t, rng)
    power = m.idle_power_w_per_krpm * cut.rpm / 1000.0
    truth = dict(chatter=False, tool_wear=cut.wear_factor > 1.4, depth_ratio=0.0, chatter_hz=None)

    if not air_cut:
        h = cut.fz_mm * 1e-3
        b = cut.depth_mm * 1e-3
        force = mat.ks_n_per_m2 * b * h * cut.wear_factor
        forced = np.zeros_like(t)
        peak = 0.0
        for k in range(1, 5):
            f = k * f_tp
            if f > FS / 2.5:
                break
            amp = force / k * abs(frf(f, m)) * (2 * np.pi * f) ** 2
            peak = max(peak, amp)
            forced += amp * np.sin(2 * np.pi * f * t + rng.uniform(0, 6.28))
        accel += forced

        blim, fc = depth_limit(m, tool, mat, cut.rpm)
        ratio = cut.depth_mm / blim
        truth["depth_ratio"] = ratio
        if ratio >= 1.0:
            rel = 0.5 + 3.5 * min(1.0, (ratio - 1.0) / 0.5)
        elif ratio >= 0.8:
            rel = rng.uniform(0.05, 0.25)  # marginal: small, stable 'ringing'
        else:
            rel = 0.0
        if rel > 0:
            f_ch = fc * rng.uniform(0.995, 1.01)
            grow = np.clip(t / DUR * 1.6, 0, 1)
            amp = rel * peak
            accel += amp * grow * np.sin(2 * np.pi * f_ch * t)
            accel += 0.3 * amp * grow * np.sin(2 * np.pi * abs(f_ch - f_tp) * t)
            truth["chatter"] = ratio >= 1.0
            truth["chatter_hz"] = float(f_ch)

        width = tool.diameter_mm * 1e-3
        vf = cut.fz_mm * 1e-3 * tool.flutes * cut.rpm / 60.0
        p_cut = mat.ks_n_per_m2 * cut.wear_factor * b * width * vf
        power += p_cut * (1 + rng.normal(0, 0.04))

    vib = m.vib_gain * accel + m.vib_noise * rng.standard_normal(t.size)
    audio = (m.mic_gain * 0.01 * accel
             + m.room_noise_pa * rng.standard_normal(t.size)
             + m.room_hum_pa * np.sin(2 * np.pi * 120 * t))
    power *= 1 + rng.normal(0, 0.02)
    return vib, audio, float(power), truth
