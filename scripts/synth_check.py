#!/usr/bin/env python3
"""Sanity-check every line of ppa/configs.txt with Yosys.

    python scripts/synth_check.py [--only NAME]

For each configuration this checks that
  * the line has four columns (NAME TOP CLK_NS PARAMS),
  * TOP is a module in one of the files of ppa/files.txt and has a port `clk`,
  * every parameter name exists on TOP,
  * `synth_xilinx -family xcup -flatten` elaborates the top with those parameters,
and prints the cell counts: LUTs, flip-flops, LUT-RAM cells, block RAMs and
DSP blocks. The numbers are a quick open-source estimate, not the published
PPA results (those come from Vivado and Quartus, see ppa/README.md).

Needs yosys on PATH. Exits non-zero on any error.
"""
import argparse
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
BUILD = ROOT / "build" / "synth"


def lines(path):
    return [ln.split() for ln in path.read_text().splitlines() if ln.strip() and not ln.lstrip().startswith("#")]


def module_info(files):
    """{module: (set of parameters, set of ports)} from the RTL headers."""
    info = {}
    for f in files:
        text = re.sub(r"//.*", "", (ROOT / f).read_text())
        for m in re.finditer(r"\bmodule\s+(\w+)\s*(#\s*\((.*?)\))?\s*\((.*?)\)\s*;", text, re.S):
            params = set(re.findall(r"parameter\s+(?:integer\s+)?(\w+)\s*=", m.group(3) or ""))
            ports = set(re.findall(r"(\w+)\s*(?:,|$)", re.sub(r"\[[^\]]*\]", "", m.group(4))))
            info[m.group(1)] = (params, ports)
    return info


def count(stat, pattern):
    return sum(int(n) for n, cell in re.findall(r"^\s+(\d+)\s+(\S+)\s*$", stat, re.M) if re.fullmatch(pattern, cell))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--only", default="", help="run one configuration")
    a = ap.parse_args()
    files = [ln[0] for ln in lines(ROOT / "ppa" / "files.txt")]
    info = module_info(files)
    BUILD.mkdir(parents=True, exist_ok=True)
    errors = 0
    print(f"{'config':<18} {'top':<19} {'LUT':>6} {'FF':>6} {'LUTRAM':>7} {'BRAM':>5} {'DSP':>4}")
    for cols in lines(ROOT / "ppa" / "configs.txt"):
        if len(cols) != 4:
            print(f"ERROR: expected 4 columns: {' '.join(cols)}")
            errors += 1
            continue
        name, top, clk_ns, params = cols
        if a.only and a.only != name:
            continue
        if top not in info:
            print(f"ERROR: {name}: top {top} is not in ppa/files.txt")
            errors += 1
            continue
        if "clk" not in info[top][1]:
            print(f"ERROR: {name}: {top} has no port named clk")
            errors += 1
        if not 2.0 <= float(clk_ns) <= 2.5:
            print(f"ERROR: {name}: CLK_NS {clk_ns} is outside 2.0 to 2.5")
            errors += 1
        chparam = ""
        if params != "-":
            for kv in params.split(","):
                k, v = kv.split("=")
                if k not in info[top][0]:
                    print(f"ERROR: {name}: {top} has no parameter {k}")
                    errors += 1
                chparam += f" -set {k} {v}"
        script = f"read_verilog {' '.join(files)}; "
        if chparam:
            script += f"chparam{chparam} {top}; "
        script += f"synth_xilinx -family xcup -top {top} -flatten -noiopad; tee -o {(BUILD / (name + '.stat')).as_posix()} stat"
        r = subprocess.run(["yosys", "-q", "-p", script], capture_output=True, text=True, cwd=ROOT)
        (BUILD / f"{name}.log").write_text(r.stdout + r.stderr)
        if r.returncode != 0:
            print(f"ERROR: {name}: yosys failed, see build/synth/{name}.log")
            errors += 1
            continue
        stat = (BUILD / f"{name}.stat").read_text()
        lut = count(stat, r"LUT\d")
        ff = count(stat, r"FD[RSCP]E")
        lutram = count(stat, r"RAM\d+[MX]\d*|RAM\d+X1[DS]")
        bram = count(stat, r"RAMB\d+E\d")
        dsp = count(stat, r"DSP48E\d")
        print(f"{name:<18} {top:<19} {lut:>6} {ff:>6} {lutram:>7} {bram:>5} {dsp:>4}")
    if errors:
        print(f"{errors} error(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
