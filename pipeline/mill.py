"""Fake mill + sensors: stand-ins for the mill, 2 accelerometers, the DJI mic, 2 Phidgets and
ioSender status. Runs G-code in simulated time; one 'window' = 1 s of sensor data.
The cutting physics (and therefore whether it chatters) comes from sim/physics.py, using the
machine's TRUE dynamics, while the stability prediction uses the tap-test estimate."""
import re

import numpy as np

from sim.machines import MACHINES, MATERIALS
from sim.physics import Cut, simulate
from .setup import MATERIAL, sim_tool, tool_dynamics

WORD = re.compile(r"([A-Z])(-?\d+\.?\d*)")
STOCK_TOP = 0.0


def parse_blocks(text):
    blocks = []
    for n, raw in enumerate(text.splitlines(), 1):
        ln = re.sub(r"\(.*?\)", "", raw).split(";")[0].strip().upper()
        if not ln:
            continue
        b = dict(line=n, text=raw.strip(), G=[], M=[])
        for k, v in WORD.findall(ln):
            if k in "GM":
                b[k].append(int(float(v)))
            else:
                b[k] = float(v)
        blocks.append(b)
    return blocks


class FakeMill:
    def __init__(self, key, gcode, wear_factor=1.0, seed=0):
        self.key, self.m, self.mat = key, MACHINES[key], MATERIALS[MATERIAL]
        self.blocks = parse_blocks(gcode)
        self.rng = np.random.default_rng(seed)
        self.wear = wear_factor
        self.spindle_override = 1.0
        self.feed_override = 1.0
        self.z_lift = 0.0  # mm the machinist raised Z (less depth), e.g. a work-offset tweak
        self.hold = False
        self.t = 0.0
        self.pos = np.zeros(3)
        self.tool, self.s_prog, self.feed, self.motion, self.spindle_on = None, 0.0, 0.0, 0, False

    # ioSender-style commands from the scheduler
    def command(self, cmd, value=None):
        if cmd == "spindle_override":
            self.spindle_override = float(value)
        elif cmd == "feed_override":
            self.feed_override = float(value)
        elif cmd == "feed_hold":
            self.hold = True
        elif cmd == "resume":
            self.hold = False
        elif cmd == "z_lift":
            self.z_lift = max(0.0, float(value))
        elif cmd == "fresh_tool":
            self.wear = 1.0

    @property
    def rpm(self):
        return min(self.s_prog * self.spindle_override, self.m.max_rpm) if self.spindle_on else 0.0

    def status(self, block, state="Run"):
        return dict(type="status", channel="udp:iosender", t=round(self.t, 2), line=block["line"],
                    block=block["text"], pos=[round(float(v), 3) for v in self.pos], tool=self.tool,
                    rpm=round(self.rpm), feed=round(self.feed * self.feed_override), state=state,
                    spindle_override_pct=round(100 * self.spindle_override),
                    feed_override_pct=round(100 * self.feed_override))

    def _signals(self, depth_mm, air=False):
        tool = sim_tool(self.tool)
        mdyn = tool_dynamics(self.m, self.tool)
        fz = self.feed / max(self.rpm * tool.flutes, 1e-9)
        cut = Cut(self.key, MATERIAL, self.rpm, fz, depth_mm, self.wear)
        vib, audio, power, truth = simulate(cut, mdyn, tool, self.mat, self.rng, air_cut=air)
        accel_2 = 0.35 * vib + 0.3 * self.rng.standard_normal(vib.size)
        return dict(accel_1=vib, accel_2=accel_2, mic=audio,
                    phidget_1_spindle_load_pct=100 * power / self.m.rated_power_w,
                    phidget_2_door_closed=1, power_w=power), truth, cut

    def air_cut(self):
        sig, _, cut = self._signals(0.0, air=True)
        return dict(type="air_cut", channel="serial:sensors", t=round(self.t, 2), tool=self.tool,
                    rpm=round(self.rpm), signals=sig)

    # ---------- stock height map (1 mm grid, stock top at Z=0) ----------
    def _init_stock(self):
        xy = np.array([[b.get("X", np.nan), b.get("Y", np.nan)] for b in self.blocks], float)
        r = max(sim_tool(t).diameter_mm for t in {f"T{int(b['T'])}" for b in self.blocks if "T" in b} or {"T1"}) / 2
        lo, hi = np.nanmin(xy, 0) - r - 2, np.nanmax(xy, 0) + r + 2
        self.h0 = np.floor(np.nan_to_num(lo, nan=0.0))
        n = np.ceil(np.nan_to_num(hi, nan=1.0) - self.h0).astype(int) + 1
        self.h = np.full((n[0], n[1]), STOCK_TOP)
        self._disc = {}

    def _remove(self, a, b):
        """Sweep the tool from a to b: returns the deepest axial engagement (mm) and lowers the stock."""
        if self.tool is None:
            return 0.0
        r = sim_tool(self.tool).diameter_mm / 2
        if r not in self._disc:
            k = int(np.ceil(r))
            g = np.arange(-k, k + 1)
            self._disc[r] = (k, (g[:, None] ** 2 + g[None, :] ** 2) <= r * r)
        k, disc = self._disc[r]
        n = max(1, int(np.ceil(np.linalg.norm(b[:2] - a[:2]))))
        deepest = 0.0
        for f in np.linspace(0, 1, n + 1)[1:]:
            p = a + (b - a) * f
            i, j = int(round(p[0] - self.h0[0])), int(round(p[1] - self.h0[1]))
            i0, j0 = max(i - k, 0), max(j - k, 0)
            sub = self.h[i0:i + k + 1, j0:j + k + 1]
            if sub.size == 0:
                continue
            m = disc[i0 - (i - k):i0 - (i - k) + sub.shape[0], j0 - (j - k):j0 - (j - k) + sub.shape[1]]
            z = p[2] + self.z_lift
            hit = sub[m] - z
            if hit.size:
                deepest = max(deepest, float(hit.max()))
            sub[m] = np.minimum(sub[m], z)
        return deepest

    @property
    def eff_feed(self):
        return max(self.feed * self.feed_override, 1e-6)

    def run(self):
        """Generator of events. The caller may call command() between events."""
        self._init_stock()
        for b in self.blocks:
            if "T" in b:
                self.tool = f"T{int(b['T'])}"
            if "F" in b:
                self.feed = b["F"]
            if "S" in b:
                self.s_prog = b["S"]
            for g in b["G"]:
                if g in (0, 1, 2, 3):
                    self.motion = g
            if 3 in b["M"] or 4 in b["M"]:
                self.spindle_on = True
                yield self.status(b)
                yield self.air_cut()
                continue
            if 5 in b["M"]:
                self.spindle_on = False
            if 30 in b["M"] or 2 in b["M"]:
                yield self.status(b, state="Idle")
                yield dict(type="program_end", channel="udp:iosender", t=round(self.t, 2))
                return
            nxt = self.pos.copy()
            for i, ax in enumerate("XYZ"):
                if ax in b:
                    nxt[i] = b[ax]
            dist = float(np.linalg.norm(nxt - self.pos))
            if dist == 0:
                yield self.status(b)
                continue
            if self.motion == 0:
                self.t += dist / 5000 * 60
                self.pos = nxt
                yield self.status(b)
                continue
            xy = float(np.linalg.norm(nxt[:2] - self.pos[:2]))
            if xy == 0 or self.rpm == 0:  # plunges
                self._remove(self.pos, nxt)
                self.t += dist / self.eff_feed * 60
                self.pos = nxt
                yield self.status(b)
                continue
            # one sensor window = 1 s of travel at the current (possibly overridden) feed
            done, last_rpm = 0.0, self.rpm
            while xy - done > 1e-6:
                while self.hold:
                    yield dict(type="hold", channel="udp:iosender", t=round(self.t, 2), line=b["line"])
                if self.rpm != last_rpm:  # new spindle speed -> new air-cut reference
                    last_rpm = self.rpm
                    yield self.air_cut()
                step = min(xy - done, self.eff_feed / 60)
                if xy - done - step < 0.25 * self.eff_feed / 60:  # don't leave a tiny last window
                    step = xy - done
                new = self.pos + (nxt - self.pos) * step / (xy - done)
                depth = self._remove(self.pos, new)
                self.t += step / self.eff_feed * 60
                done += step
                self.pos = new
                yield self.status(b)
                if depth <= 0.02:  # air move above already-cut stock
                    continue
                feed = self.feed
                self.feed = self.eff_feed
                sig, truth, cut = self._signals(depth)
                self.feed = feed
                yield dict(type="window", channel="serial:sensors", t=round(self.t, 2), line=b["line"],
                           tool=self.tool, rpm=round(self.rpm), feed=round(self.eff_feed), depth_mm=round(depth, 3),
                           fz_mm=round(cut.fz_mm, 4), pos=[round(float(v), 2) for v in self.pos],
                           signals=sig, truth=truth)
            self.pos = nxt
        yield dict(type="program_end", channel="udp:iosender", t=round(self.t, 2))


def toolpath_segments(blocks):
    """[x0, y0, x1, y1, z1, line, rapid] for every XY move, for the path view."""
    pos, motion, out = np.zeros(3), 0, []
    for b in blocks:
        for g in b["G"]:
            if g in (0, 1, 2, 3):
                motion = g
        nxt = pos.copy()
        for i, ax in enumerate("XYZ"):
            if ax in b:
                nxt[i] = b[ax]
        if (nxt != pos).any():
            out.append([round(float(v), 2) for v in (pos[0], pos[1], nxt[0], nxt[1], nxt[2])] + [b["line"], int(motion == 0)])
        pos = nxt
    return out
