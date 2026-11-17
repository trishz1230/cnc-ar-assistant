import argparse
import os
import re
import sys
import numpy as np
import pandas as pd
import scipy.io as sio
from scipy.signal import find_peaks

# ---------------------------------------------------------------------------
# COMPILED REGEX PARSERS
# ---------------------------------------------------------------------------
_RE_STRIP_CMT = re.compile(r'\(.*?\)')      # Remove inline comments
_RE_X = re.compile(r'X(-?\d+\.?\d*)')
_RE_Y = re.compile(r'Y(-?\d+\.?\d*)')
_RE_Z = re.compile(r'Z(-?\d+\.?\d*)')
_RE_I = re.compile(r'I(-?\d+\.?\d*)')
_RE_J = re.compile(r'J(-?\d+\.?\d*)')
_RE_F = re.compile(r'F(\d+\.?\d*)')
_RE_S = re.compile(r'S(\d+\.?\d*)')
_RE_T = re.compile(r'T(\d+)')
_RE_G = re.compile(r'G(\d+)')

_G_MOTION = {0: 'G0', 1: 'G1', 2: 'G1', 3: 'G1'}


def _clean_line(raw: str) -> str:
    """Strip comments and semicolon tails, convert to uppercase."""
    return _RE_STRIP_CMT.sub('', raw).split(';')[0].strip().upper()


def _tool_type(type_str: str) -> int:
    """Map tool type string to numerical code."""
    s = str(type_str).strip().lower()
    if 'ball' in s:
        return 2
    if 'bull' in s or 'corner' in s or 'radius' in s:
        return 3
    return 1


# ---------------------------------------------------------------------------
# DATA LOADERS & MATCHING
# ---------------------------------------------------------------------------

def load_tool_library(file_path: str) -> pd.DataFrame:
    """Load and normalize the tool library CSV."""
    df = pd.read_csv(file_path)
    df.columns = df.columns.str.strip()
    df['Tool'] = df['Tool'].apply(
        lambda x: f"T{int(x)}" if str(x).strip().isdigit() else str(x).strip()
    )
    return df


def load_stability_details(file_path: str) -> pd.DataFrame:
    """Load tap testing details from Excel file."""
    df = pd.read_excel(file_path)
    df.columns = df.columns.str.strip()
    ds_col = 'ds_id' if 'ds_id' in df.columns else ('Dataset' if 'Dataset' in df.columns else None)
    if ds_col:
        df = df.dropna(subset=[ds_col])
        df = df[df[ds_col].astype(str).str.strip().ne('')]
    return df


def load_mat_stability_boundary(file_path: str):
    """Load a MAT file containing stability boundary data."""
    try:
        mat = sio.loadmat(file_path)
    except Exception as e:
        print(f"Error reading MAT file {file_path}: {e}", file=sys.stderr)
        return None, None

    if 'omega_vector' not in mat or 'blim_vector' not in mat:
        print(f"Missing 'omega_vector' or 'blim_vector' in {file_path}", file=sys.stderr)
        return None, None

    speed = mat['omega_vector'].flatten()
    adoc_mm = mat['blim_vector'].flatten() * 1000.0  # Convert meters to mm
    order = np.argsort(speed)
    return speed[order], adoc_mm[order]


def match_tools_to_datasets(tool_df: pd.DataFrame, stability_df: pd.DataFrame) -> dict:
    """Match each tool to its closest tap-test dataset ID."""
    ds_col = 'ds_id' if 'ds_id' in stability_df.columns else 'Dataset'

    ds_ids = stability_df[ds_col].to_numpy(dtype=float)
    ds_diams = stability_df['d (m)'].to_numpy(dtype=float)
    ds_flutes = stability_df['m'].to_numpy(dtype=float)
    ds_types = stability_df['et'].to_numpy(dtype=float)

    mapping: dict = {}
    for _, tool in tool_df.iterrows():
        tool_id = str(tool['Tool']).strip()
        d_m = float(tool['Diameter']) * 0.0254  # Convert inches to meters
        flutes = float(tool['Flute Count'])
        et_type = float(_tool_type(tool['Type']))

        d_err = np.abs(ds_diams - d_m) / d_m if d_m != 0 else np.abs(ds_diams - d_m)
        scores = d_err + 10.0 * np.abs(ds_flutes - flutes) + 20.0 * np.abs(ds_types - et_type)
        mapping[tool_id] = int(ds_ids[np.argmin(scores)])

    return mapping


def calculate_closest_lobe_center(s_arr: np.ndarray, a_arr: np.ndarray, curr_s: float):
    """
    Finds the peak (center/sweet spot) of the stability lobe closest to the current spindle speed.
    """
    peaks, _ = find_peaks(a_arr)
    if len(peaks) == 0:
        peak_indices = np.array([np.argmax(a_arr)])
    else:
        peak_indices = peaks

    peak_speeds = s_arr[peak_indices]
    peak_adocs = a_arr[peak_indices]

    closest_idx = np.argmin(np.abs(peak_speeds - curr_s))
    target_rpm = float(peak_speeds[closest_idx])
    rpm_shift = float(target_rpm - curr_s)
    max_adoc_at_peak = float(peak_adocs[closest_idx])

    return target_rpm, rpm_shift, max_adoc_at_peak


# ---------------------------------------------------------------------------
# G-CODE PARSER & 2.5D HEIGHT MAP SIMULATOR
# ---------------------------------------------------------------------------

def parse_gcode(gcode_text: str, stock_z_top: float, tool_df: pd.DataFrame):
    """Parse G-code and compute actual Axial Depth of Cut (ADOC) per move using height map."""
    lines = gcode_text.splitlines()
    DEFAULT_D_MM = 6.35

    tool_diameters: dict = {}
    for _, row in tool_df.iterrows():
        tid = str(row['Tool']).strip()
        if not tid.startswith('T'):
            tid = f"T{tid}"
        try:
            tool_diameters[tid] = float(row['Diameter']) * 25.4  # Convert inches to mm
        except (ValueError, KeyError):
            tool_diameters[tid] = DEFAULT_D_MM

    unit_scale = 1.0
    x_vals: list = [0.0]
    y_vals: list = [0.0]

    for raw in lines:
        ln = _clean_line(raw)
        if not ln:
            continue
        g_nums_pre = [int(g) for g in _RE_G.findall(ln)]
        if 20 in g_nums_pre:
            unit_scale = 25.4
        elif 21 in g_nums_pre:
            unit_scale = 1.0
        xm = _RE_X.search(ln)
        ym = _RE_Y.search(ln)
        if xm: x_vals.append(float(xm.group(1)) * unit_scale)
        if ym: y_vals.append(float(ym.group(1)) * unit_scale)

    GRID_RES = 1.5
    STEP = GRID_RES / 2.0
    max_tool_r = max((d / 2.0 for d in tool_diameters.values()), default=10.0) + 5.0

    x_min_g = min(x_vals) - max_tool_r; x_max_g = max(x_vals) + max_tool_r
    y_min_g = min(y_vals) - max_tool_r; y_max_g = max(y_vals) + max_tool_r

    nx = max(1, int(np.ceil((x_max_g - x_min_g) / GRID_RES)))
    ny = max(1, int(np.ceil((y_max_g - y_min_g) / GRID_RES)))
    stock_grid = np.full((ny, nx), stock_z_top, dtype=np.float64)

    footprint_cache: dict = {}

    def get_tool_mask(dia_mm: float) -> np.ndarray:
        if dia_mm in footprint_cache:
            return footprint_cache[dia_mm]
        r = dia_mm / 2.0
        r_cells = int(np.ceil(r / GRID_RES))
        offsets = np.arange(-r_cells, r_cells + 1)
        DR, DC = np.meshgrid(offsets, offsets, indexing='ij')
        inside = np.hypot(DR * GRID_RES, DC * GRID_RES) <= r
        mask = np.column_stack([DR[inside], DC[inside]])
        footprint_cache[dia_mm] = mask
        return mask

    records: list = []
    curr_tool = "T1"
    curr_speed = 0.0
    curr_feed = 0.0
    curr_pos = np.array([0.0, 0.0, stock_z_top], dtype=np.float64)
    motion_mode = 'G0'
    unit_scale = 1.0

    for line_num, raw in enumerate(lines, start=1):
        ln = _clean_line(raw)
        if not ln:
            continue

        g_nums = [int(g) for g in _RE_G.findall(ln)]
        for gn in g_nums:
            if gn == 20: unit_scale = 25.4
            elif gn == 21: unit_scale = 1.0
            elif gn in _G_MOTION: motion_mode = _G_MOTION[gn]

        tm = _RE_T.search(ln)
        if tm: curr_tool = f"T{int(tm.group(1))}"
        fm = _RE_F.search(ln)
        if fm: curr_feed = float(fm.group(1))
        sm = _RE_S.search(ln)
        if sm: curr_speed = float(sm.group(1))

        next_pos = curr_pos.copy()
        xm = _RE_X.search(ln); ym = _RE_Y.search(ln); zm = _RE_Z.search(ln)
        if xm: next_pos[0] = float(xm.group(1)) * unit_scale
        if ym: next_pos[1] = float(ym.group(1)) * unit_scale
        if zm: next_pos[2] = float(zm.group(1)) * unit_scale

        if (next_pos == curr_pos).all():
            continue

        dia = tool_diameters.get(curr_tool, DEFAULT_D_MM)
        mask = get_tool_mask(dia)

        is_arc = any(gn in (2, 3) for gn in g_nums)
        im = _RE_I.search(ln); jm = _RE_J.search(ln)

        if is_arc and (im or jm):
            i_val = float(im.group(1)) * unit_scale if im else 0.0
            j_val = float(jm.group(1)) * unit_scale if jm else 0.0
            cx = curr_pos[0] + i_val
            cy = curr_pos[1] + j_val
            r_arc = np.hypot(i_val, j_val)
            sa = np.arctan2(curr_pos[1] - cy, curr_pos[0] - cx)
            ea = np.arctan2(next_pos[1] - cy, next_pos[0] - cx)
            is_cw = any(gn == 2 for gn in g_nums)
            if is_cw and ea >= sa: ea -= 2.0 * np.pi
            if not is_cw and ea <= sa: ea += 2.0 * np.pi
            arc_len = abs(ea - sa) * r_arc
            dz = abs(next_pos[2] - curr_pos[2])
            n_steps = max(2, int(np.ceil(max(arc_len, dz) / STEP)))
            ts = np.linspace(0.0, 1.0, n_steps + 1)[1:]
            angs = sa + ts * (ea - sa)
            sxs = cx + r_arc * np.cos(angs)
            sys_ = cy + r_arc * np.sin(angs)
            szs = curr_pos[2] + ts * (next_pos[2] - curr_pos[2])
            samples = list(zip(sxs, sys_, szs))
        else:
            dxy = np.hypot(next_pos[0] - curr_pos[0], next_pos[1] - curr_pos[1])
            dz = abs(next_pos[2] - curr_pos[2])
            n_steps = max(1, int(np.ceil(max(dxy, dz) / STEP)))
            ts = np.linspace(0.0, 1.0, n_steps + 1)[1:]
            pts = curr_pos + np.outer(ts, next_pos - curr_pos)
            samples = [tuple(row) for row in pts]

        max_adoc = 0.0
        is_g1 = (motion_mode == 'G1')

        for sx, sy, sz in samples:
            c_col = int((sx - x_min_g) / GRID_RES)
            c_row = int((sy - y_min_g) / GRID_RES)
            rows = c_row + mask[:, 0]
            cols = c_col + mask[:, 1]
            valid = (rows >= 0) & (rows < ny) & (cols >= 0) & (cols < nx)
            vr, vc = rows[valid], cols[valid]
            if len(vr) == 0:
                continue
            heights = stock_grid[vr, vc]
            local_adoc = float(np.max(heights - sz))
            if local_adoc > max_adoc:
                max_adoc = local_adoc
            if is_g1:
                np.minimum(heights, sz, out=heights)
                stock_grid[vr, vc] = heights

        is_cutting = (is_g1 and next_pos[2] < stock_z_top
                      and max_adoc > 0.001 and curr_speed > 0)
        if is_cutting:
            records.append({
                'Line': line_num,
                'Tool': curr_tool,
                'Feedrate': curr_feed,
                'Axial Depth of Cut (mm)': round(max_adoc, 3),
                'Spindle Speed (RPM)': curr_speed,
                'Target Z (mm)': round(next_pos[2], 4),
            })

        curr_pos = next_pos

    return len(lines), pd.DataFrame(records)


# ---------------------------------------------------------------------------
# MAIN ANALYSIS WORKFLOW
# ---------------------------------------------------------------------------

def run_stability_analysis(gcode_path: str,
                           tool_lib_path: str,
                           stability_details_path: str,
                           mat_folder_path: str,
                           output_csv_path: str,
                           z_datum: str = "Top of Stock",
                           stock_height: float = 25.4,
                           z_offset: float = 0.0,
                           only_unstable: bool = False):
    """Analyze G-code against stability lobes and export exceedance metrics to CSV."""

    stock_z_top = z_offset if z_datum == "Top of Stock" else z_offset + stock_height

    if not os.path.exists(gcode_path):
        print(f"❌ Error: G-code file not found: {gcode_path}")
        return

    with open(gcode_path, 'r', encoding='utf-8', errors='ignore') as f:
        gcode_text = f.read()

    tool_df = load_tool_library(tool_lib_path)
    stability_df = load_stability_details(stability_details_path)

    tool_matching = match_tools_to_datasets(tool_df, stability_df)
    total_lines, cuts_df = parse_gcode(gcode_text, stock_z_top, tool_df)

    if cuts_df.empty:
        print("⚠️ Warning: No cutting moves identified below stock surface height.", file=sys.stderr)
        return

    unique_tools = cuts_df['Tool'].unique()
    stability_curves = {}

    for tool_id in unique_tools:
        ds_id = tool_matching.get(tool_id)
        if ds_id is None:
            continue
        mat_path = os.path.join(mat_folder_path, f"stability_boundary{ds_id}.mat")
        if not os.path.exists(mat_path):
            print(f"⚠️ Warning: File stability_boundary{ds_id}.mat not found in {mat_folder_path}", file=sys.stderr)
            continue
        spd, adoc = load_mat_stability_boundary(mat_path)
        if spd is not None:
            stability_curves[tool_id] = (spd, adoc, ds_id)

    cuts_df['Dataset_ID'] = cuts_df['Tool'].map(lambda t: tool_matching.get(t, "N/A"))
    cuts_df['Limit ADOC (mm)'] = np.nan

    for tool_id, (s_arr, a_arr, _) in stability_curves.items():
        tmask = cuts_df['Tool'] == tool_id
        if not tmask.any():
            continue
        speeds = cuts_df.loc[tmask, 'Spindle Speed (RPM)'].to_numpy()
        limits = np.interp(speeds, s_arr, a_arr, left=a_arr[0], right=a_arr[-1])
        cuts_df.loc[tmask, 'Limit ADOC (mm)'] = np.round(limits, 3)

    cuts_df['ADOC Exceedance (mm)'] = np.round(
        cuts_df['Axial Depth of Cut (mm)'] - cuts_df['Limit ADOC (mm)'], 3
    )
    cuts_df['Stability Margin (mm)'] = np.round(
        cuts_df['Limit ADOC (mm)'] - cuts_df['Axial Depth of Cut (mm)'], 3
    )

    cuts_df['Stability Status'] = np.where(
        cuts_df['ADOC Exceedance (mm)'] > 0, "Unstable", "Stable"
    )
    cuts_df.loc[cuts_df['Limit ADOC (mm)'].isna(), 'Stability Status'] = "Unknown (Missing Curve)"

    # Compute Lobe Distance for Unstable Cuts
    cuts_df['Closest Lobe Center (RPM)'] = np.nan
    cuts_df['RPM Distance to Lobe Center'] = np.nan
    cuts_df['Lobe Max Limit ADOC (mm)'] = np.nan

    for tool_id, (s_arr, a_arr, _) in stability_curves.items():
        unstable_mask = (cuts_df['Tool'] == tool_id) & (cuts_df['Stability Status'] == "Unstable")
        if not unstable_mask.any():
            continue

        for idx in cuts_df[unstable_mask].index:
            curr_s = cuts_df.loc[idx, 'Spindle Speed (RPM)']
            target_rpm, rpm_shift, peak_limit = calculate_closest_lobe_center(s_arr, a_arr, curr_s)

            cuts_df.loc[idx, 'Closest Lobe Center (RPM)'] = round(target_rpm, 1)
            cuts_df.loc[idx, 'RPM Distance to Lobe Center'] = round(rpm_shift, 1)
            cuts_df.loc[idx, 'Lobe Max Limit ADOC (mm)'] = round(peak_limit, 3)

    output_df = cuts_df.copy()
    if only_unstable:
        output_df = output_df[output_df['Stability Status'] == "Unstable"]

    output_df.to_csv(output_csv_path, index=False)

    print("=" * 65)
    print("CNC STABILITY ANALYSIS COMPLETE")
    print("=" * 65)
    print(f"Total Cutting Passes:         {len(cuts_df)}")
    print(f"Unstable Passes (Overshoot): {(cuts_df['Stability Status'] == 'Unstable').sum()}")
    print(f"CSV Report Generated:        {os.path.abspath(output_csv_path)}")
    print("=" * 65)


# ---------------------------------------------------------------------------
# CLI ENTRY POINT
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="CNC Stability Analysis & Lobe Distance Tool")
    parser.add_argument("--gcode", default="program.nc", help="Path to input G-code file")
    parser.add_argument("--tools", default="tool_library.csv", help="Path to Tool Library CSV")
    parser.add_argument("--details", default="tap_test_details.xlsx", help="Path to Tap Test Details Excel")
    parser.add_argument("--mat-folder", default=".", help="Folder containing stability_boundary*.mat files")
    parser.add_argument("--output", default="stability_report.csv", help="Path to output CSV")
    parser.add_argument("--z-datum", default="Top of Stock", choices=["Top of Stock", "Bottom of Stock"])
    parser.add_argument("--stock-height", type=float, default=25.4, help="Stock height in mm")
    parser.add_argument("--z-offset", type=float, default=0.0, help="Z offset in mm")
    parser.add_argument("--only-unstable", action="store_true", help="Only output unstable rows to CSV")

    args = parser.parse_args()

    run_stability_analysis(
        gcode_path=args.gcode,
        tool_lib_path=args.tools,
        stability_details_path=args.details,
        mat_folder_path=args.mat_folder,
        output_csv_path=args.output,
        z_datum=args.z_datum,
        stock_height=args.stock_height,
        z_offset=args.z_offset,
        only_unstable=args.only_unstable
    )