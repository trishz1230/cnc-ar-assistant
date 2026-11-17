"""Writes the long 'real use case' programs in programs/. Each has a built-in mistake (see header).
All synthetic; 6061 aluminum, stock top at Z0, mm."""
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "programs"


def write(name, header, body):
    (OUT / f"{name}.nc").write_text("\n".join([f"({h})" for h in header] + ["G21 G90 G17"] + body + ["G0 Z25", "M5", "M30", ""]))


def start(tool, rpm, desc):
    return [f"({desc})", f"T{tool} M6", f"S{rpm} M3", "G0 Z5"]


# 1. Facing a plate with a 2in face mill: too much power for the benchtop machine
b = start(4, 5800, "OP1 FACE TOP OF PLATE - T4 2in face mill")
for layer, z in enumerate([-1.5, -3.0]):
    b.append(f"(LAYER {layer + 1} Z{z})")
    for i, y in enumerate(range(0, 141, 35)):
        x0, x1 = (-25, 265) if i % 2 == 0 else (265, -25)
        b += [f"G0 X{x0} Y{y}", f"G1 Z{z} F400", f"G1 X{x1} F2000", "G0 Z5"]
write("face_plate_big_tool", ["FACE 240 x 140 mm PLATE, 2 x 1.5 mm",
      "BUILT-IN MISTAKE: 2in face mill at F2000 x 1.5 mm needs more power than machine A's 1.5 kW spindle"], b)

# 2. Pocket with a programmed spindle speed above every machine's max
b = start(2, 12000, "OP1 POCKET 60 x 40 - T2 1/4in end mill")
for layer, z in enumerate([-0.5, -1.0, -1.5]):
    b += [f"(LAYER {layer + 1} Z{z})", "G0 X0 Y0", f"G1 Z{z} F300"]
    for i, y in enumerate(range(0, 41, 3)):
        b += [f"G1 Y{y} F1500", f"G1 X{60 if i % 2 == 0 else 0}"]
    b.append("G0 Z5")
write("pocket_high_rpm", ["ZIGZAG POCKET 60 x 40 x 1.5 mm, 3 x 0.5 mm layers",
      "BUILT-IN MISTAKE: S12000 is above the max rpm of machines A (10000), B (8000) and C (6000)"], b)

# 3. Outside contour with a long-reach tool
b = start(5, 5000, "OP1 CONTOUR 160 x 100 - T5 1/2in LONG REACH end mill")
for layer, z in enumerate([-1.0, -2.0, -3.0, -4.0]):
    b += [f"(LAYER {layer + 1} Z{z})", "G0 X0 Y0", f"G1 Z{z} F300", "G1 X160 F800", "G1 Y100", "G1 X0", "G1 Y0", "G0 Z5"]
write("contour_long_reach", ["OUTSIDE CONTOUR 160 x 100, 4 x 1.0 mm step-downs",
      "BUILT-IN MISTAKE: 3in stickout tool is floppy; 1.0 mm step-down is above its stability limit"], b)

# 4. Production batch of slots (run with 'worn tool' on to see the wear alert)
b = start(1, 8000, "OP1 12 SLOTS x 120 mm - T1 1/2in end mill")
for layer, z in enumerate([-0.6, -1.0]):
    b.append(f"(PASS {layer + 1} Z{z})")
    for i, y in enumerate(range(10, 176, 15)):
        x0, x1 = (0, 120) if i % 2 == 0 else (120, 0)
        b += [f"G0 X{x0} Y{y}", f"G1 Z{z} F300", f"G1 X{x1} F1000", "G0 Z5"]
write("production_slots", ["PRODUCTION BATCH: 12 SLOTS, 2 PASSES (0.6 + 0.4 mm)",
      "STABLE AS WRITTEN. Tick 'worn tool' to simulate a dull end mill (power climbs, no chatter)"], b)

# 5. Mixed bracket job: tool changes, an untested tool, and a depth typo
b = start(1, 8000, "OP1 SKIM TOP - T1 1/2in end mill")
for i, y in enumerate(range(0, 61, 10)):
    x0, x1 = (0, 100) if i % 2 == 0 else (100, 0)
    b += [f"G0 X{x0} Y{y}", "G1 Z-0.3 F300", f"G1 X{x1} F1200", "G0 Z5"]
b += ["M5", "G0 Z25"] + start(6, 9000, "OP2 POCKET 40 x 30 - T6 3/8in end mill (NOT TAP TESTED)")
for layer, z in enumerate([-0.8, -1.6]):
    b += ["G0 X30 Y15", f"G1 Z{z} F300"]
    for i, y in enumerate(range(15, 46, 5)):
        b += [f"G1 Y{y} F1000", f"G1 X{70 if i % 2 == 0 else 30}"]
    b.append("G0 Z5")
b += ["M5", "G0 Z25"] + start(1, 8000, "OP3 SLOT FOR BOLT - T1 (programmer meant Z-0.25, typed Z-2.5)")
b += ["G0 X0 Y80", "G1 Z-2.5 F300", "G1 X100 F900", "G1 X0", "G0 Z5"]
write("bracket_job_mixed", ["BRACKET JOB: 3 OPERATIONS, 2 TOOL CHANGES",
      "BUILT-IN MISTAKES: OP2 uses T6 which has no tap test; OP3 depth typo Z-2.5 instead of Z-0.25"], b)
print(sorted(p.name for p in OUT.glob("*.nc")))
