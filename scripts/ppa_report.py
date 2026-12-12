#!/usr/bin/env python3
"""Turn ppa/results/ppa_*.csv into the README PPA table and docs/img/ppa.png.

    python scripts/ppa_report.py            # update README.md and the plot
    python scripts/ppa_report.py --check    # exit 1 if README.md is out of date

The table goes between the markers <!-- PPA-TABLE:BEGIN --> and
<!-- PPA-TABLE:END --> in README.md. The CSV files come from
ppa/vcad/parse_reports.py, run where the FPGA tools are installed
(see ppa/README.md).
"""
import argparse
import csv
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
RES = ROOT / "ppa" / "results"
BEGIN, END = "<!-- PPA-TABLE:BEGIN -->", "<!-- PPA-TABLE:END -->"
COLORS = {"vivado": "#257de0", "quartus": "#f47230"}
INK, INK2, GRID = "#191919", "#666666", "#e6e6e6"


def load(tool):
    p = RES / f"ppa_{tool}.csv"
    if not p.exists():
        return {}
    with open(p, newline="") as f:
        return {r["config"]: r for r in csv.DictReader(f)}


def configs():
    """(name, top, clock_ns, params) in the order of ppa/configs.txt."""
    out = []
    for line in (ROOT / "ppa" / "configs.txt").read_text().splitlines():
        parts = line.split()
        if not parts or parts[0].startswith("#"):
            continue
        params = parts[3] if len(parts) > 3 and parts[3] != "-" else ""
        out.append((parts[0], parts[1], float(parts[2]), params))
    return out


def f(x, nd=0):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return "n/a"
    return f"{v:,.{nd}f}"


def fb(x):
    """Block-RAM count: whole tiles without a decimal, a RAMB18 as .5."""
    try:
        return f"{float(x):g}"
    except (TypeError, ValueError):
        return "n/a"


def table():
    viv, qua = load("vivado"), load("quartus")
    head = "| Config | Parameters | LUT | FF | BRAM | DSP | Fmax (MHz) | Dynamic power (mW) |"
    sep = "|---|---|--:|--:|--:|--:|--:|--:|"
    if qua:
        head += " Agilex 3 ALM | Agilex 3 FF | M20K | Agilex 3 DSP | Agilex 3 Fmax (MHz) |"
        sep += "--:|--:|--:|--:|--:|"
    rows = [head, sep]
    for name, _top, _clk, params in configs():
        v, q = viv.get(name, {}), qua.get(name, {})
        lut = f(v.get("lut")) if v else "n/a"
        if v and int(float(v.get("lutram") or 0)):
            lut += f" ({f(v['lutram'])} as RAM)"
        try:
            pw = f(float(v["dyn_power_w"]) * 1000, 0)
        except (KeyError, TypeError, ValueError):
            pw = "n/a"
        bram = fb(v.get("bram")) if v else "n/a"
        if v and int(float(v.get("uram") or 0)):
            bram += f" (+{f(v['uram'])} URAM)"
        row = (f"| `{name}` | {params.replace(',', ', ') or '(defaults)'} | {lut} "
               f"| {f(v.get('ff')) if v else 'n/a'} | {bram} "
               f"| {f(v.get('dsp')) if v else 'n/a'} | {f(v.get('fmax_mhz')) if v else 'n/a'} | {pw} |")
        if qua:
            row += (f" {f(q.get('alm')) if q else 'n/a'} | {f(q.get('ff')) if q else 'n/a'} "
                    f"| {f(q.get('ram_blocks')) if q else 'n/a'} | {f(q.get('dsp')) if q else 'n/a'} "
                    f"| {f(q.get('restricted_fmax_mhz') or q.get('fmax_mhz')) if q else 'n/a'} |")
        rows.append(row)
    any_v = next(iter(viv.values()), {})
    notes = [
        "",
        f"- **Vivado**: {any_v.get('tool', 'Vivado')}, part `{any_v.get('part', 'xczu7ev-ffvc1156-2-e')}` "
        "(ZCU104), out-of-context, placed and routed. Fmax is the lowest of three limits: the worst logic "
        "path, 1 / (clock period − WNS); the minimum clock period of the cells used, from the pulse-width "
        "checks of the timing report (637 MHz for a RAMB36, 600 MHz for an UltraRAM); and the 775 MHz limit "
        "of the clock buffer (DS925, speed grade -2), which an out-of-context run does not contain. BRAM counts "
        "RAMB36 tiles (a RAMB18 is 0.5); UltraRAM blocks are listed beside it.",
        "- **Dynamic power** is Vivado's vectorless estimate at the constrained clock, so compare it "
        "between configurations, not against measurements.",
    ]
    if qua:
        any_q = next(iter(qua.values()), {})
        notes.append(
            f"- **Agilex 3**: {any_q.get('tool', 'Quartus Prime Pro')}, part `{any_q.get('part', 'Agilex 3')}`, "
            "all ports except the clock as virtual pins, restricted Fmax from the timing analyzer.")
    notes.append("- n/a means the run is missing or failed. Raw tool reports are not committed; the "
                 "parsed CSV files are in [`ppa/results/`](ppa/results/).")
    return "\n".join(rows + notes)


def plot(path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    viv, qua = load("vivado"), load("quartus")
    names = [c[0] for c in configs() if c[0] in viv or c[0] in qua]
    if not names:
        return False
    y = list(range(len(names)))[::-1]
    panels = [("Logic (LUTs)", [("vivado", "lut")], None),
              ("Flip-flops", [("vivado", "ff")], None),
              ("Fmax (MHz)", [("vivado", "fmax_mhz")] + ([("quartus", "restricted_fmax_mhz")] if qua else []),
               ["Vivado (UltraScale+)", "Quartus (Agilex 3)"] if qua else None)]
    fig, axes = plt.subplots(1, 3, figsize=(12, 0.45 * len(names) + 1.6), sharey=True)
    src = {"vivado": viv, "quartus": qua}
    for ax, (title, series, labels) in zip(axes, panels):
        h = 0.7 / len(series)
        for i, (tool, col) in enumerate(series):
            vals = []
            for n in names:
                try:
                    vals.append(float(src[tool].get(n, {}).get(col) or "nan"))
                except ValueError:
                    vals.append(float("nan"))
            off = (len(series) - 1) / 2 - i
            ax.barh([yy + off * h for yy in y], vals, height=h * 0.85, color=COLORS[tool],
                    label=labels[i] if labels else None)
        ax.set_title(title, loc="left", fontsize=11, color=INK)
        ax.grid(axis="x", color=GRID, linewidth=0.8)
        ax.set_axisbelow(True)
        for s in ("top", "right", "left"):
            ax.spines[s].set_visible(False)
        ax.spines["bottom"].set_color(GRID)
        ax.tick_params(colors=INK2, labelsize=9, length=0)
        if labels:
            ax.legend(frameon=False, fontsize=8, loc="lower right", labelcolor=INK2)
    axes[0].set_yticks(y)
    axes[0].set_yticklabels(names, fontsize=9, color=INK)
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="only check that README.md is up to date")
    a = ap.parse_args()
    readme = ROOT / "README.md"
    text = readme.read_text(encoding="utf-8")
    if BEGIN not in text or END not in text:
        sys.exit("README.md has no PPA-TABLE markers")
    head, rest = text.split(BEGIN, 1)
    _, tail = rest.split(END, 1)
    new = f"{head}{BEGIN}\n{table()}\n{END}{tail}"
    if a.check:
        if new != text:
            sys.exit("README.md PPA table is out of date: run python scripts/ppa_report.py")
        return
    readme.write_text(new, encoding="utf-8", newline="\n")
    drew = plot(ROOT / "docs" / "img" / "ppa.png")
    print("README.md table updated" + (", docs/img/ppa.png written" if drew else ", no results to plot"))


if __name__ == "__main__":
    main()
