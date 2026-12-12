#!/usr/bin/env python3
"""Draw the figures of the README into docs/img/.

    python scripts/make_figures.py              # all figures
    python scripts/make_figures.py --no-sim     # skip the figure that runs the RTL

architecture.png/.svg    the bit_packer pipeline
unpackers.png/.svg       the two unpackers
worked_example.png       where the bits of two beats land in the output words
throughput.png           bits per clock measured on the RTL (needs iverilog)
"""
from __future__ import annotations

import argparse
import pathlib
import random
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Rectangle  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "model"))
sys.path.insert(0, str(HERE))
import bitstream as M  # noqa: E402

IMG = ROOT / "docs" / "img"
BLUE, ORANGE, GREEN, YELLOW, PURPLE = "#257de0", "#f47230", "#00b894", "#f2a600", "#8e5cd9"
INK, INK2, GRID = "#191919", "#666666", "#e6e6e6"


def tint(color, amount=0.85):
    """Mix a colour with white."""
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return "#%02x%02x%02x" % tuple(int(c + (255 - c) * amount) for c in (r, g, b))


def box(ax, x, y, w, h, title, sub="", color=BLUE, fs=10.5, dashed=False):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=0.12",
                                fc=tint(color), ec=color, lw=1.8, ls="--" if dashed else "-"))
    if sub:
        ax.text(x + w / 2, y + h * 0.63, title, ha="center", va="center", fontsize=fs, color=INK,
                fontweight="bold")
        ax.text(x + w / 2, y + h * 0.30, sub, ha="center", va="center", fontsize=fs - 2.2, color=INK2,
                linespacing=1.25)
    else:
        ax.text(x + w / 2, y + h / 2, title, ha="center", va="center", fontsize=fs, color=INK,
                fontweight="bold")


def arrow(ax, p0, p1, color=INK2, style="-|>", ls="-", rad=0.0, lw=1.6):
    ax.add_patch(FancyArrowPatch(p0, p1, arrowstyle=style, mutation_scale=13, color=color, lw=lw,
                                 ls=ls, connectionstyle=f"arc3,rad={rad}", shrinkA=0, shrinkB=0))


def canvas(w, h):
    fig, ax = plt.subplots(figsize=(w, h))
    ax.set_xlim(0, w)
    ax.set_ylim(0, h)
    ax.axis("off")
    fig.subplots_adjust(0, 0, 1, 1)
    return fig, ax


def save(fig, name, svg=False):
    IMG.mkdir(parents=True, exist_ok=True)
    fig.savefig(IMG / f"{name}.png", dpi=150, facecolor="white")
    if svg:
        fig.savefig(IMG / f"{name}.svg", facecolor="white")
    plt.close(fig)
    print(f"wrote docs/img/{name}.png" + (" and .svg" if svg else ""))


# -----------------------------------------------------------------------------
def fig_architecture():
    fig, ax = canvas(13.6, 5.9)
    ax.text(6.8, 5.55, "bit_packer pipeline", ha="center", va="center", fontsize=14, color=INK,
            fontweight="bold")
    y, h = 3.15, 1.35
    xs = [0.25, 2.15, 4.35, 6.85, 8.95, 11.05]
    ws = [1.45, 1.75, 2.05, 1.65, 1.65, 1.65]
    specs = [
        ("fields in", "N x {len, data}\ns_tvalid / s_tready\ns_tlast", INK2),
        ("S1  prefix_sum", "mask data to len\nsum of lengths\n-> offsets, total", BLUE),
        ("S2  barrel_merge", "fine shift | coarse\nAND-OR plane\n-> N*L-bit chunk", BLUE),
        ("S3  place", "chunk << pos\ninto K words", GREEN),
        ("S4  emit", "OR the residue\ncut whole words\nflush on tlast", GREEN),
        ("S5  serializer", "FIFO of 1..K-word\ngroups, one word\nper clock out", PURPLE),
    ]
    for x, w, (t, s, c) in zip(xs, ws, specs):
        box(ax, x, y, w, h, t, s, c)
    for i in range(5):
        arrow(ax, (xs[i] + ws[i], y + h / 2), (xs[i + 1], y + h / 2))
    # output
    arrow(ax, (xs[5] + ws[5], y + h / 2), (13.45, y + h / 2))
    ax.text(12.72, y + h / 2 + 0.16, "W-bit words", ha="left", va="bottom", fontsize=8.5, color=INK2)
    ax.text(12.72, y + h / 2 - 0.16, "m_tlast\nm_tvbits", ha="left", va="top", fontsize=8.5, color=INK2)
    # position loop under S2
    px, py, pw, ph = 4.55, 1.2, 1.65, 1.05
    box(ax, px, py, pw, ph, "position", "pos += total\n(mod W)", ORANGE)
    arrow(ax, (xs[1] + ws[1] / 2, y), (xs[1] + ws[1] / 2, py + ph / 2), style="-")
    arrow(ax, (xs[1] + ws[1] / 2, py + ph / 2), (px, py + ph / 2))
    ax.text(xs[1] + ws[1] / 2 + 0.08, py + ph / 2 + 0.1, "total", ha="left", va="bottom", fontsize=8.5,
            color=INK2)
    arrow(ax, (px + pw, py + ph / 2), (xs[3] + ws[3] / 2, py + ph / 2), style="-")
    arrow(ax, (xs[3] + ws[3] / 2, py + ph / 2), (xs[3] + ws[3] / 2, y))
    ax.text(xs[3] + ws[3] / 2 - 0.08, py + ph / 2 + 0.1, "pos", ha="right", va="bottom", fontsize=8.5,
            color=INK2)
    arrow(ax, (px + pw * 0.72, py), (px + pw * 0.28, py), color=ORANGE, rad=-1.3)
    ax.text(px + pw / 2, py - 0.78, "loop 1: log2(W)-bit adder", ha="center", va="center",
            fontsize=8.5, color=ORANGE)
    # residue loop on S4
    rx = xs[4] + ws[4] / 2
    arrow(ax, (rx + 0.42, y), (rx - 0.42, y), color=ORANGE, rad=-1.3)
    ax.text(rx, y - 0.85, "loop 2: residue register\n(OR + word mux)", ha="center", va="center",
            fontsize=8.5, color=ORANGE, linespacing=1.3)
    # ready feedback
    fy = y + h + 0.55
    arrow(ax, (xs[5] + ws[5] / 2, y + h), (xs[5] + ws[5] / 2, fy), style="-", ls="--")
    arrow(ax, (xs[5] + ws[5] / 2, fy), (xs[0] + ws[0] / 2, fy), style="-", ls="--")
    arrow(ax, (xs[0] + ws[0] / 2, fy), (xs[0] + ws[0] / 2, y + h), ls="--")
    ax.text((xs[0] + xs[5] + ws[5]) / 2, fy + 0.13,
            "s_tready = FIFO level below a threshold that leaves room for the beats in flight (registered)",
            ha="center", va="bottom", fontsize=8.8, color=INK2)
    save(fig, "architecture", svg=True)


def fig_unpackers():
    fig, ax = canvas(13.6, 6.9)
    # ---- bit_unpacker -------------------------------------------------------
    ax.text(0.25, 6.55, "bit_unpacker (peek / consume)", ha="left", va="center", fontsize=13, color=INK,
            fontweight="bold")
    y, h = 4.75, 1.3
    box(ax, 0.25, y, 1.5, h, "words in", "W bits, s_tlast\ns_tvbits", INK2)
    box(ax, 2.35, y, 2.0, h, "input FIFO", "clear bits above\ns_tvbits", PURPLE)
    box(ax, 4.95, y, 3.3, h, "bit buffer", "win = (win | word << cnt) >> consume_len\ncnt += word bits - consume_len", GREEN)
    box(ax, 8.85, y, 2.0, h, "window", "peek_data [PEEK]\npeek_avail, peek_last", BLUE)
    box(ax, 11.45, y, 1.9, h, "consumer", "your decoder:\nlength from data", ORANGE, dashed=True)
    for x0, x1 in ((1.75, 2.35), (4.35, 4.95), (8.25, 8.85), (10.85, 11.45)):
        arrow(ax, (x0, y + h / 2), (x1, y + h / 2))
    ly = y - 0.5
    arrow(ax, (12.4, y), (12.4, ly), style="-", color=ORANGE)
    arrow(ax, (12.4, ly), (6.6, ly), style="-", color=ORANGE)
    arrow(ax, (6.6, ly), (6.6, y), color=ORANGE)
    ax.text(9.5, ly - 0.1, "consume_len, consume_en: same clock. One barrel shifter between the consumer and the window register.",
            ha="center", va="top", fontsize=8.8, color=ORANGE)
    # ---- bit_unpacker_fixed --------------------------------------------------
    ax.text(0.25, 3.55, "bit_unpacker_fixed (lengths known in advance)", ha="left", va="center",
            fontsize=13, color=INK, fontweight="bold")
    y2, h2 = 1.15, 1.3
    xs = [0.25, 1.95, 3.6, 5.25, 7.0, 8.6, 10.2, 11.95]
    ws = [1.3, 1.25, 1.25, 1.35, 1.2, 1.2, 1.35, 1.4]
    specs = [
        ("lengths in", "N x len\nl_tlast", INK2),
        ("L1", "prefix_sum\noffsets, total", BLUE),
        ("L2", "position\nwords to fetch", ORANGE),
        ("G  gather", "0..K words\none per clock", PURPLE),
        ("X1", "held word\nin front", GREEN),
        ("X2", ">> start bit\n-> chunk", GREEN),
        ("S  split", "barrel_split\nN fields, mask", BLUE),
        ("output FIFO", "N x {len, data}\nm_tlast", PURPLE),
    ]
    for x, w, (t, s, c) in zip(xs, ws, specs):
        box(ax, x, y2, w, h2, t, s, c, fs=10)
    for i in range(7):
        arrow(ax, (xs[i] + ws[i], y2 + h2 / 2), (xs[i + 1], y2 + h2 / 2))
    # words into gather
    gx = xs[3] + ws[3] / 2
    ax.text(gx, y2 + h2 + 0.62, "words in (W bits, s_tlast)", ha="center", va="bottom", fontsize=9, color=INK2)
    arrow(ax, (gx, y2 + h2 + 0.58), (gx, y2 + h2))
    # loops
    lx = xs[2] + ws[2] / 2
    arrow(ax, (lx + 0.35, y2), (lx - 0.35, y2), color=ORANGE, rad=-1.3)
    ax.text(lx, y2 - 0.62, "loop: log2(W)-bit adder", ha="center", va="center", fontsize=8.5, color=ORANGE)
    hx = xs[4] + ws[4] / 2
    arrow(ax, (hx + 0.35, y2), (hx - 0.35, y2), color=ORANGE, rad=-1.3)
    ax.text(hx, y2 - 0.62, "loop: word mux", ha="center", va="center", fontsize=8.5, color=ORANGE)
    # credit
    fy = y2 + h2 + 0.3
    ox = xs[7] + ws[7] / 2
    arrow(ax, (ox, y2 + h2), (ox, fy), style="-", ls="--")
    arrow(ax, (ox, fy), (xs[3] + ws[3] - 0.15, fy), style="-", ls="--")
    arrow(ax, (xs[3] + ws[3] - 0.15, fy), (xs[3] + ws[3] - 0.15, y2 + h2), ls="--")
    ax.text((ox + xs[3] + ws[3]) / 2 + 0.1, fy + 0.08, "gather waits while the output FIFO is above its threshold",
            ha="center", va="bottom", fontsize=8.8, color=INK2)
    save(fig, "unpackers", svg=True)


# -----------------------------------------------------------------------------
EXAMPLE = [[(3, 0b101), (0, 0), (7, 0b1011010)],
           [(6, 0b110011), (5, 0b00001), (0, 0)]]
EX_W, EX_L = 16, 8


def fig_worked_example():
    words = M.pack_packet(EXAMPLE, EX_W, True)
    fields = [(bi, fi, n, v) for bi, beat in enumerate(EXAMPLE) for fi, (n, v) in enumerate(beat)]
    colors = [BLUE, None, ORANGE, GREEN, PURPLE, None]
    fig, ax = canvas(13.4, 5.5)
    ax.text(6.7, 5.2, "Two beats of three fields packed into 16-bit words, MSB first", ha="center",
            va="center", fontsize=13, color=INK, fontweight="bold")
    # ---- input beats ---------------------------------------------------------
    cw = 0.36
    y_in = 3.55
    x = 0.55
    starts = {}
    for bi in range(2):
        ax.text(x, y_in + 1.02, f"beat {bi}" + (" (tlast)" if bi == 1 else ""), ha="left", va="center",
                fontsize=10.5, color=INK, fontweight="bold")
        for fi in range(3):
            n, v = EXAMPLE[bi][fi]
            c = colors[bi * 3 + fi]
            wbox = max(n, 2.6) * cw
            if n:
                for j, b in enumerate(M.int_to_bits(v, n, True)):
                    ax.add_patch(Rectangle((x + j * cw, y_in), cw, 0.5, fc=tint(c, 0.6), ec=c, lw=1.2))
                    ax.text(x + (j + 0.5) * cw, y_in + 0.25, str(b), ha="center", va="center", fontsize=10,
                            color=INK)
                starts[(bi, fi)] = x
                label = f"field {fi}: len {n}"
            else:
                ax.add_patch(Rectangle((x, y_in), wbox, 0.5, fc="white", ec=INK2, lw=1.0, ls="--"))
                ax.text(x + wbox / 2, y_in + 0.25, "absent", ha="center", va="center", fontsize=8.5,
                        color=INK2)
                label = f"field {fi}: len 0"
            ax.text(x + wbox / 2, y_in + 0.68, label, ha="center", va="center", fontsize=8.5, color=INK2)
            x += wbox + 0.28
        x += 0.5
    # ---- output words -----------------------------------------------------------
    stream = []
    for k, (bi, fi, n, v) in enumerate(fields):
        stream += [(b, colors[k]) for b in M.int_to_bits(v, n, True)]
    cw2 = 0.5
    x0 = 1.75
    for wi, (data, last, vbits) in enumerate(words):
        y = 1.95 - wi * 1.25
        ax.text(x0 - 0.2, y + 0.26, f"word {wi}", ha="right", va="center", fontsize=10.5, color=INK,
                fontweight="bold")
        for j in range(EX_W):
            k = wi * EX_W + j
            if k < len(stream):
                b, c = stream[k]
                ax.add_patch(Rectangle((x0 + j * cw2, y), cw2, 0.52, fc=tint(c, 0.6), ec=c, lw=1.2))
                ax.text(x0 + (j + 0.5) * cw2, y + 0.26, str(b), ha="center", va="center", fontsize=10.5,
                        color=INK)
            else:
                ax.add_patch(Rectangle((x0 + j * cw2, y), cw2, 0.52, fc="#f4f4f4", ec=INK2, lw=0.8, ls=":"))
                ax.text(x0 + (j + 0.5) * cw2, y + 0.26, "0", ha="center", va="center", fontsize=10.5,
                        color=INK2)
            ax.text(x0 + (j + 0.5) * cw2, y + 0.66, str(EX_W - 1 - j), ha="center", va="center",
                    fontsize=7.5, color=INK2)
        note = f"0x{data:04X}"
        note += f"   m_tlast, m_tvbits = {vbits}" if last else f"   m_tvbits = {vbits}"
        ax.text(x0 + EX_W * cw2 + 0.25, y + 0.26, note, ha="left", va="center", fontsize=10, color=INK,
                family="monospace")
    ax.text(x0 + 5 * cw2 + (EX_W - 5) * cw2 / 2, 0.42, "zero padding", ha="center", va="center", fontsize=9,
            color=INK2)
    ax.text(x0 - 0.2, 1.95 + 0.66, "bit", ha="right", va="center", fontsize=7.5, color=INK2)
    ax.text(6.7, 3.05, "stream order: beat 0 field 0, field 2, then beat 1 field 0, field 1  "
            "(positions 0..20 of the packet)", ha="center", va="center", fontsize=9.5, color=INK2)
    save(fig, "worked_example")


# -----------------------------------------------------------------------------
def fig_throughput():
    import run_tests as T
    T.BUILD.mkdir(exist_ok=True)
    n, l = 4, 16
    nbeats = 400
    curves = {}
    for w in (16, 32, 64):
        pts = []
        for flen in range(1, l + 1):
            rng = random.Random(flen * 100 + w)
            pkt = [[(flen, rng.getrandbits(l)) for _ in range(n)] for _ in range(nbeats)]
            got = {}

            def check(st, nb, nw, got=got):
                got.update(st)
                return None

            ok, msg, _ = T.test_packer(f"fig_thru_w{w}_len{flen}", [pkt], n, l, w, 1, check=check)
            if not ok:
                sys.exit(f"simulation failed: {msg}")
            span = got["last_acc"] - got["first_acc"] + 1
            pts.append((n * flen, n * flen * nbeats / span))
        curves[w] = pts
    fig, ax = plt.subplots(figsize=(7.6, 4.3))
    for (w, pts), c in zip(curves.items(), (ORANGE, BLUE, GREEN)):
        xs = [p[0] for p in pts]
        ax.plot(xs, [min(x, w) for x in xs], color=c, lw=1.2, ls="--", alpha=0.7)
        ax.plot(xs, [p[1] for p in pts], "o", color=c, ms=4.5, label=f"W = {w}")
        ax.annotate(f"W = {w}", (xs[-1], pts[-1][1]), xytext=(6, 0), textcoords="offset points",
                    va="center", fontsize=9, color=c)
    ax.set_xlabel("bits offered per clock (N = 4 fields of equal length)", color=INK, fontsize=10)
    ax.set_ylabel("bits accepted per clock", color=INK, fontsize=10)
    ax.set_title("bit_packer throughput, sink always ready\nmarkers: RTL simulation, dashed: min(offered, W)",
                 loc="left", fontsize=10.5, color=INK)
    ax.set_xlim(0, 72)
    ax.set_ylim(0, 70)
    ax.set_xticks(range(0, 65, 8))
    ax.set_yticks(range(0, 65, 16))
    ax.grid(color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRID)
    ax.tick_params(colors=INK2, labelsize=9, length=0)
    fig.tight_layout()
    save(fig, "throughput")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--no-sim", action="store_true", help="skip throughput.png (it runs iverilog)")
    a = ap.parse_args()
    fig_architecture()
    fig_unpackers()
    fig_worked_example()
    if not a.no_sim:
        fig_throughput()


if __name__ == "__main__":
    main()
