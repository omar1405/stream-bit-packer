#!/usr/bin/env python3
"""Collect PPA numbers from ppa/runs/<config>/<tool>/ into CSV files.

    python3 parse_reports.py <runs_dir> <results_dir>

Writes ppa_vivado.csv and ppa_quartus.csv. Missing or failed runs are
left out. Only the standard library is used, so it runs on the VCAD VM as is.
"""
import csv
import os
import re
import sys


# Clock-buffer limit per part: BUFGCE FMAX, DS925, speed grade -2 at 0.85 V.
BUFG_FMAX_MHZ = {"xczu7ev-ffvc1156-2-e": 775.0}


def read(path):
    try:
        with open(path, errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def kv(path):
    out = {}
    for line in read(path).splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2:
            out[parts[0]] = parts[1].strip()
    return out


def num(s):
    try:
        return float(str(s).replace(",", ""))
    except ValueError:
        return None


def util_row(text, name, whole=True):
    m = re.search(r"^\|\s*" + re.escape(name) + r"\s*\|\s*([\d.]+)\s*\|", text, re.M)
    if not m:
        return 0
    v = float(m.group(1))
    # a RAMB18 is half a block RAM tile, so that row keeps its fraction
    return int(v) if whole or v == int(v) else v


def vivado(d):
    s = kv(os.path.join(d, "summary.txt"))
    util = read(os.path.join(d, "util.rpt"))
    tim = read(os.path.join(d, "timing.rpt"))
    pwr = read(os.path.join(d, "power.rpt"))
    if not util:
        return None
    clk = num(s.get("clock_ns"))
    wns = num(s.get("wns_ns"))
    # Design Timing Summary: WNS TNS ... WHS THS ... WPWS TPWS ...
    wpws = None
    m = re.search(r"WNS\(ns\).*?\n\s*-+.*?\n\s*(.+)\n", tim)
    if m:
        vals = m.group(1).split()
        if len(vals) >= 9:
            wpws = num(vals[8])
    fmax = 1000.0 / (clk - wns) if clk and wns is not None and clk - wns > 0 else None
    # The clock cannot run faster than the cells allow, however short the logic
    # is. Vivado lists that in "Pulse Width Checks": a minimum period per cell
    # type (flip-flop, LUT RAM, block RAM, UltraRAM, DSP) and minimum high and
    # low pulse widths, which are two per period.
    min_period = 0.0
    for kind, req in re.findall(r"^(Min Period|Low Pulse Width|High Pulse Width)\s+\S+\s+\S+\s+\S+\s+([\d.]+)\s",
                                tim, re.M):
        min_period = max(min_period, float(req) * (1.0 if kind == "Min Period" else 2.0))
    # An out-of-context run has no clock buffer, so its limit is added here:
    # FMAX of BUFGCE in the device data sheet (DS925 for Zynq UltraScale+).
    buf = BUFG_FMAX_MHZ.get(s.get("part", "").lower())
    if fmax:
        if min_period:
            fmax = min(fmax, 1000.0 / min_period)
        if buf:
            fmax = min(fmax, buf)
    dyn = re.search(r"Dynamic \(W\)\s*\|\s*([\d.]+)", pwr)
    sta = re.search(r"Device Static \(W\)\s*\|\s*([\d.]+)", pwr)
    return {
        "part": s.get("part", ""), "tool": "Vivado " + s.get("version", ""),
        "clock_ns": clk, "wns_ns": wns, "wpws_ns": wpws,
        "min_period_ns": min_period or "", "clock_buffer_fmax_mhz": buf or "",
        "fmax_mhz": round(fmax, 1) if fmax else "",
        "lut": util_row(util, "CLB LUTs") or util_row(util, "Slice LUTs"),
        "lutram": util_row(util, "LUT as Memory"),
        "ff": util_row(util, "CLB Registers") or util_row(util, "Slice Registers"),
        "carry": util_row(util, "CARRY8"),
        "bram": util_row(util, "Block RAM Tile", whole=False),
        "uram": util_row(util, "URAM"),
        "dsp": util_row(util, "DSPs"),
        "dyn_power_w": num(dyn.group(1)) if dyn else "",
        "static_power_w": num(sta.group(1)) if sta else "",
    }


def quartus(d):
    s = kv(os.path.join(d, "summary.txt"))
    fit = sta = ""
    for f in os.listdir(d) if os.path.isdir(d) else []:
        if f.endswith(".fit.summary"):
            fit = read(os.path.join(d, f))
        if f.endswith(".sta.rpt"):
            sta = read(os.path.join(d, f))
    if not fit or s.get("ok") != "1":
        return None

    def field(name):
        m = re.search(re.escape(name) + r"\s*:\s*([\d,]+)", fit)
        return int(m.group(1).replace(",", "")) if m else 0

    fmax = rfmax = None
    i = sta.find("; Fmax Summary")
    m = re.search(r"; ([\d.]+) MHz\s*; ([\d.]+) MHz", sta[i:]) if i >= 0 else None
    if m:
        fmax, rfmax = float(m.group(1)), float(m.group(2))
    dev = re.search(r"Device : (\S+)", fit)
    ver = re.search(r"Version : ([\d.]+ Build \d+)", fit)
    return {
        "part": dev.group(1) if dev else s.get("part", ""),
        "tool": "Quartus Pro " + (ver.group(1) if ver else ""),
        "clock_ns": num(s.get("clock_ns")),
        "alm": field("Logic utilization (in ALMs)"),
        "ff": field("Total dedicated logic registers"),
        "ram_blocks": field("Total RAM Blocks"),
        "ram_bits": field("Total block memory bits"),
        "dsp": field("Total DSP Blocks"),
        "fmax_mhz": fmax or "", "restricted_fmax_mhz": rfmax or "",
    }


PARSERS = {"vivado": vivado, "quartus": quartus}


def main():
    runs, out = sys.argv[1], sys.argv[2]
    os.makedirs(out, exist_ok=True)
    for tool, fn in PARSERS.items():
        rows = []
        for cfg in sorted(os.listdir(runs)):
            d = os.path.join(runs, cfg, tool)
            if os.path.isdir(d):
                r = fn(d)
                if r:
                    rows.append({"config": cfg, **r})
        if rows:
            with open(os.path.join(out, f"ppa_{tool}.csv"), "w", newline="") as f:
                w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
                w.writeheader()
                w.writerows(rows)
            print(f"{tool}: {len(rows)} rows")


if __name__ == "__main__":
    main()
