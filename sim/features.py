"""Step 1 (raw-data analysis): raw features vs. normalized features."""
import numpy as np

from .machines import CHART, rpm_to_sfm
from .physics import FS, depth_limit


def _spectrum(x):
    w = np.hanning(x.size)
    mag = np.abs(np.fft.rfft(x * w)) * 2 / w.sum()
    freqs = np.fft.rfftfreq(x.size, 1 / FS)
    return freqs, mag


def raw_features(vib, audio, power_w):
    """What a 'loud noise / high vibration / high load' rule would look at."""
    return dict(
        vib_rms=float(np.sqrt(np.mean(vib ** 2))),
        audio_db=float(20 * np.log10(np.sqrt(np.mean(audio ** 2)) / 2e-5)),
        spindle_power_w=power_w,
    )


def normalized_features(cut, m, tool, mat, vib, audio, power_w, air_vib, air_audio, air_power_w):
    """Every number here is a ratio to a reference, so it means the same on any machine."""
    f, spec = _spectrum(vib)
    _, air_spec = _spectrum(air_vib)
    f_sp = cut.rpm / 60.0
    f_tp = f_sp * tool.flutes
    df = f[1] - f[0]

    # Physics reference: anything at a multiple of spindle frequency is forced vibration, not chatter.
    harmonic = np.zeros_like(spec, dtype=bool)
    for k in range(1, int(f[-1] / f_sp) + 1):
        harmonic |= np.abs(f - k * f_sp) <= 3 * df
    # Air-cut reference: peaks already there with no cutting (e.g. a bad bearing) are not chatter.
    air_floor = np.median(air_spec)
    in_air = air_spec > 6 * air_floor
    in_air = np.convolve(in_air, np.ones(7), mode="same") > 0

    resid = spec.copy()
    resid[harmonic | in_air | (f < 50)] = 0
    i_nh = int(np.argmax(resid))
    tooth = np.zeros_like(spec, dtype=bool)
    for k in range(1, 5):
        tooth |= np.abs(f - k * f_tp) <= 3 * df
    tooth_peak = float(spec[tooth].max()) if tooth.any() else float(spec.max())

    chart = CHART[cut.material_key]
    sfm = rpm_to_sfm(cut.rpm, tool.diameter_mm)
    width = tool.diameter_mm * 1e-3
    vf = cut.fz_mm * 1e-3 * tool.flutes * cut.rpm / 60.0
    mrr = cut.depth_mm * 1e-3 * width * vf
    blim, _ = depth_limit(m, tool, mat, cut.rpm)

    def rms(x):
        return float(np.sqrt(np.mean(x ** 2)))

    return dict(
        nonharmonic_peak_ratio=float(resid[i_nh] / max(tooth_peak, 1e-12)),
        nonharmonic_peak_hz=float(f[i_nh]),
        tooth_passing_hz=float(f_tp),
        vibration_x_air_cut=rms(vib) / max(rms(air_vib), 1e-12),
        audio_db_above_air_cut=float(20 * np.log10(rms(audio) / max(rms(air_audio), 1e-12))),
        specific_energy_x_material_ref=float((power_w - air_power_w) / max(mrr * mat.ks_n_per_m2, 1e-9)),
        surface_speed_pct_of_chart_max=100 * sfm / chart["sfm"][1],
        surface_speed_pct_of_chart_min=100 * sfm / chart["sfm"][0],
        chip_load_pct_of_chart_min=100 * cut.fz_mm / chart["fz_mm"][0],
        rpm_pct_of_machine_max=100 * cut.rpm / m.max_rpm,
        axial_depth_x_stability_limit=cut.depth_mm / blim,
    )
