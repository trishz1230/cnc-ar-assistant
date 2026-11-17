"""Made-up machines, tools, materials and 'tool-maker chart' values.

All numbers are illustrative, chosen to be physically plausible, not taken
from a real machine or catalog.
"""
from dataclasses import dataclass, field


@dataclass
class Machine:
    name: str
    max_rpm: float
    rated_power_w: float
    # Dynamics (what a tap test would measure): natural frequency, damping, stiffness
    fn_hz: float
    zeta: float
    k_n_per_m: float
    # Sensors: how strongly the vibration sensor / microphone respond, and their noise
    vib_gain: float
    vib_noise: float
    mic_gain: float
    room_noise_pa: float
    room_hum_pa: float
    # Spindle behaviour without cutting
    runout_accel: float
    idle_power_w_per_krpm: float
    # Pre-existing faults: list of (multiple of spindle frequency, accel amplitude)
    fault_tones: list = field(default_factory=list)
    notes: str = ""


MACHINES = {
    "A": Machine(
        name="Mill A (benchtop, the 'current' machine)",
        max_rpm=10000, rated_power_w=1500,
        fn_hz=900, zeta=0.03, k_n_per_m=8e6,
        vib_gain=1.0, vib_noise=0.5, mic_gain=1.0, room_noise_pa=0.02, room_hum_pa=0.02,
        runout_accel=0.5, idle_power_w_per_krpm=15,
        notes="Thresholds are tuned on this machine.",
    ),
    "B": Machine(
        name="Mill B (heavy, stiff VMC in a loud shop)",
        max_rpm=8000, rated_power_w=15000,
        fn_hz=600, zeta=0.05, k_n_per_m=3e7,
        vib_gain=0.4, vib_noise=0.3, mic_gain=2.5, room_noise_pa=0.25, room_hum_pa=0.3,
        runout_accel=1.0, idle_power_w_per_krpm=120,
        notes="Sensor mounted further from the spindle; noisy room.",
    ),
    "C": Machine(
        name="Mill C (old, flexible, worn spindle bearing)",
        max_rpm=6000, rated_power_w=3000,
        fn_hz=750, zeta=0.025, k_n_per_m=6e6,
        vib_gain=1.8, vib_noise=0.8, mic_gain=1.5, room_noise_pa=0.05, room_hum_pa=0.05,
        runout_accel=2.0, idle_power_w_per_krpm=40,
        fault_tones=[(5.37, 3.0), (10.74, 1.2)],
        notes="Already faulty: bearing tones are present even in an air cut.",
    ),
}


@dataclass
class Material:
    name: str
    ks_n_per_m2: float  # specific cutting force (the 'material reference' for cutting energy)


MATERIALS = {
    "aluminum": Material("6061 Aluminum", 700e6),
    "steel": Material("1018 Steel", 2000e6),
}


@dataclass
class Tool:
    name: str
    diameter_mm: float
    flutes: int


# 'Tool-maker chart': recommended surface speed (SFM) and chip load (mm/tooth) per tool+material
CHART = {
    "aluminum": dict(tool=Tool("1/2in 3-flute carbide end mill", 12.7, 3), sfm=(600, 1200), fz_mm=(0.04, 0.10)),
    "steel": dict(tool=Tool("1/2in 4-flute carbide end mill", 12.7, 4), sfm=(300, 500), fz_mm=(0.025, 0.06)),
}


def sfm_to_rpm(sfm: float, diameter_mm: float) -> float:
    return sfm * 3.82 / (diameter_mm / 25.4)


def rpm_to_sfm(rpm: float, diameter_mm: float) -> float:
    return rpm * (diameter_mm / 25.4) / 3.82
