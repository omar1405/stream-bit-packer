#!/usr/bin/env python3
"""Self-checking regression: generate vectors, run the testbenches with Icarus
Verilog, and compare every RTL transfer with the Python model.

    python scripts/run_tests.py            # full regression
    python scripts/run_tests.py --quick    # short subset
    python scripts/run_tests.py -k thru    # only tests whose name contains "thru"
    python scripts/run_tests.py --list     # print the test names
    python scripts/run_tests.py -j 4       # number of parallel simulations

Needs iverilog and vvp on PATH. Exits non-zero on any mismatch.

Test groups
    rt_*      round trip: bit_packer -> bit_unpacker_fixed and bit_unpacker,
              all three outputs checked against the model and the input fields
    ex_*      exhaustive N=2, L=3, W=4: every start position, length pair and data
    last_*    packets that end on every bit position of a word
    pk_thru_* packer throughput assertions (sink always ready)
    fx_*      bit_unpacker_fixed alone: regrouped lengths, short packets, throughput
    pu_*      bit_unpacker alone: data-dependent consumer, padding, throughput
"""
from __future__ import annotations

import argparse
import concurrent.futures
import math
import os
import pathlib
import random
import re
import subprocess
import sys
import zlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "model"))
import bitstream as M  # noqa: E402

BUILD = ROOT / "build"
RTL_FILES = ("prefix_sum.v", "barrel_merge.v", "barrel_split.v", "sync_fifo.v", "word_serializer.v",
             "bit_packer.v", "bit_unpacker.v", "bit_unpacker_fixed.v")
RTL = [ROOT / "rtl" / f for f in RTL_FILES]


def clog2(x: int) -> int:
    return (x - 1).bit_length()


# -----------------------------------------------------------------------------
# Stimulus
# -----------------------------------------------------------------------------
STYLES = ("uniform", "sparse", "max", "bit", "short", "empty")


def gen_beat(rng, n, l, style):
    """One beat: n fields of (length, data). data has random bits above length,
    which the packer must ignore."""
    beat = []
    for _ in range(n):
        if style == "uniform":
            length = rng.randint(0, l)
        elif style == "sparse":                      # many absent fields
            length = 0 if rng.random() < 0.7 else rng.randint(1, l)
        elif style == "max":
            length = l
        elif style == "bit":                         # single-bit fields
            length = rng.randint(0, 1)
        elif style == "short":
            length = rng.randint(0, min(l, 3))
        else:                                        # "empty"
            length = 0
        beat.append((length, rng.getrandbits(l)))
    return beat


def gen_packets(rng, n, l, nbeats, styles=STYLES, max_len=10):
    """Random packets with about nbeats beats in total. Each packet picks one
    length style, or mixes styles beat by beat."""
    packets = []
    total = 0
    while total < nbeats:
        k = rng.choice((1, 1, 2, 3, rng.randint(1, max_len)))
        style = rng.choice(styles + ("mixed",))
        pkt = []
        for _ in range(k):
            s = rng.choice(styles) if style == "mixed" else style
            pkt.append(gen_beat(rng, n, l, s))
        packets.append(pkt)
        total += k
    return packets


def split_bits(rng, nbits, n, l):
    """Beats (n fields of up to l bits) that hold exactly nbits bits."""
    beats = []
    left = nbits
    while left > 0 or not beats:
        beat = []
        for _ in range(n):
            length = rng.randint(0, min(l, left))
            if rng.random() < 0.3:
                length = min(l, left)
            beat.append((length, rng.getrandbits(l)))
            left -= length
        beats.append(beat)
    return beats


def gen_last_everywhere(rng, n, l, w):
    """Packets whose bit count ends on every position of a word, each once with
    the last bits in the tlast beat and once followed by an empty tlast beat."""
    packets = []
    for r in range(w):
        for empty_tail in (0, 1):
            nbits = r + w * rng.randint(0, 3)
            pkt = split_bits(rng, nbits, n, l)
            if empty_tail:
                pkt.append([(0, rng.getrandbits(l)) for _ in range(n)])
            packets.append(pkt)
    return packets


def gen_exhaustive(rng):
    """N=2, L=3, W=4: every (start position, length pair, data pair)."""
    packets = []
    idx = 0
    for p in range(4):
        for l0 in range(4):
            for l1 in range(4):
                for d0 in range(8):
                    for d1 in range(8):
                        pkt = []
                        if p:
                            pkt.append([(p, rng.getrandbits(3)), (0, rng.getrandbits(3))])
                        pkt.append([(l0, d0), (l1, d1)])
                        if idx % 3 == 0:        # carry the residue into one more beat
                            pkt.append(gen_beat(rng, 2, 3, "uniform"))
                        packets.append(pkt)
                        idx += 1
    return packets


def beat_word(beat, last, l):
    """{last, len[N-1..0], data[N-1..0]} as an integer."""
    n = len(beat)
    lw = clog2(l + 1)
    v = 0
    for i, (length, data) in enumerate(beat):
        v |= (data & M.mask(l)) << (i * l)
        v |= length << (n * l + i * lw)
    return v | (last << (n * l + n * lw))


def flat_beats(packets):
    """[(beat, last)] over all packets."""
    return [(b, int(i == len(p) - 1)) for p in packets for i, b in enumerate(p)]


def write_hex(path, values):
    with open(path, "w", newline="\n") as f:
        for v in values:
            f.write(f"{v:x}\n")


def read_hex(path):
    with open(path) as f:
        return [[int(tok, 16) for tok in line.split()] for line in f if line.strip()]


# -----------------------------------------------------------------------------
# Simulation
# -----------------------------------------------------------------------------
def simulate(tag, top, params, files):
    """Compile and run one testbench. Returns the simulator output."""
    vvp = BUILD / f"{tag}.vvp"
    cmd = ["iverilog", "-g2005", "-s", top, "-o", str(vvp)]
    cmd += [f"-P{top}.{k}={v}" for k, v in params.items()]
    cmd += [f'-P{top}.{k}="{pathlib.Path(v).as_posix()}"' for k, v in files.items()]
    cmd += [str(f) for f in RTL] + [str(ROOT / "tb" / f"{top}.v")]
    c = subprocess.run(cmd, capture_output=True, text=True)
    if c.returncode != 0:
        return "COMPILE ERROR\n" + c.stdout + c.stderr
    r = subprocess.run(["vvp", "-n", str(vvp)], capture_output=True, text=True, cwd=ROOT)
    return r.stdout + r.stderr


def sim_ok(out):
    lines = out.splitlines()
    return "PASS" in lines and "ERROR" not in out and "FAIL" not in out


def stat(out):
    m = re.search(r"^STAT (.*)$", out, re.M)
    return {k: int(v) for k, v in (kv.split("=") for kv in m.group(1).split())} if m else {}


def first_diff(got, exp, what):
    if got == exp:
        return None
    for i, (a, b) in enumerate(zip(got, exp)):
        if a != b:
            return f"{what} {i}: got {a}, expected {b}"
    return f"{what}: got {len(got)} items, expected {len(exp)}"


def parse_words(lines, w):
    vw = clog2(w) + 1
    return [(v & M.mask(w), v >> (w + vw), (v >> w) & M.mask(vw)) for (v,) in lines]


def parse_fields(lines, n, l):
    lw = clog2(l + 1)
    out = []
    for (v,) in lines:
        vals = [(v >> (i * l)) & M.mask(l) for i in range(n)]
        lens = [(v >> (n * l + i * lw)) & M.mask(lw) for i in range(n)]
        out.append((vals, lens, v >> (n * l + n * lw)))
    return out


# -----------------------------------------------------------------------------
# Test kinds. Each returns (ok, message, counters).
# -----------------------------------------------------------------------------
def test_roundtrip(name, packets, n, l, w, msb, peek=None, merge_pipe=1, split_pipe=1,
                   gap=25, stall=25, seed=1):
    peek = peek or l
    beats = flat_beats(packets)
    words = M.pack_stream(packets, w, bool(msb))
    ops = M.consume_ops(packets)
    f = {k: BUILD / f"{name}.{k}.hex" for k in ("in", "ops", "pk", "fx", "pu")}
    write_hex(f["in"], [beat_word(b, last, l) for b, last in beats])
    write_hex(f["ops"], ops)
    out = simulate(name, "tb_roundtrip",
                   dict(N=n, L=l, W=w, MSB_FIRST=msb, MERGE_PIPE=merge_pipe, SPLIT_PIPE=split_pipe,
                        PEEK=peek, NBEATS=len(beats), NWORDS=len(words), NOPS=len(ops),
                        GAP_PCT=gap, STALL_PCT=stall, SEED=seed),
                   dict(IN_FILE=f["in"], OPS_FILE=f["ops"], PK_FILE=f["pk"], FX_FILE=f["fx"],
                        PU_FILE=f["pu"]))
    counters = dict(beats=len(beats), words=len(words), fields=len(beats) * n, peeks=len(ops))
    if not sim_ok(out):
        return False, out[-1500:], counters

    # 1. packer words against the model
    err = first_diff(parse_words(read_hex(f["pk"]), w), words, "packer word (data, last, vbits)")
    if err:
        return False, err, counters

    # 2. fixed unpacker against the model, and against the fields that went in
    len_beats = [([length for length, _ in b], last) for b, last in beats]
    exp_fx = M.unpack_fixed([(d, la) for d, la, _ in words], len_beats, w, bool(msb))
    orig = [([d & M.mask(length) for length, d in b], last) for b, last in beats]
    if exp_fx != orig:
        return False, "model: unpack_fixed(pack(x)) != x", counters
    got_fx = parse_fields(read_hex(f["fx"]), n, l)
    err = first_diff([(v, la) for v, _, la in got_fx], exp_fx, "fixed unpacker beat (fields, last)")
    err = err or first_diff([ln for _, ln, _ in got_fx], [ln for ln, _ in len_beats], "fixed unpacker m_tlen")
    if err:
        return False, err, counters

    # 3. peek unpacker against the model, and against the fields that went in
    exp_pu = M.unpack_peek(words, M.ListConsumer(ops), w, bool(msb), peek)
    got_pu = [(win, avail, last, c) for last, avail, win, c in read_hex(f["pu"])]
    err = first_diff(got_pu, exp_pu, "peek transfer (window, avail, last, consumed)")
    if err:
        return False, err, counters
    got_fields = [M.window_field(win, c, peek, bool(msb)) for win, _, _, c in got_pu if c]
    in_fields = [d & M.mask(length) for b, _ in beats for length, d in b if length]
    if got_fields != in_fields:
        return False, "peek unpacker fields differ from the packed fields", counters
    return True, "", counters


def test_packer(name, packets, n, l, w, msb, merge_pipe=1, gap=0, stall=0, seed=1, check=None):
    beats = flat_beats(packets)
    words = M.pack_stream(packets, w, bool(msb))
    fin, fout = BUILD / f"{name}.in.hex", BUILD / f"{name}.out.hex"
    write_hex(fin, [beat_word(b, last, l) for b, last in beats])
    out = simulate(name, "tb_bit_packer",
                   dict(N=n, L=l, W=w, MSB_FIRST=msb, MERGE_PIPE=merge_pipe, NBEATS=len(beats),
                        NWORDS=len(words), GAP_PCT=gap, STALL_PCT=stall, SEED=seed),
                   dict(IN_FILE=fin, OUT_FILE=fout))
    counters = dict(beats=len(beats), words=len(words), fields=len(beats) * n)
    if not sim_ok(out):
        return False, out[-1500:], counters
    err = first_diff(parse_words(read_hex(fout), w), words, "packer word (data, last, vbits)")
    if err:
        return False, err, counters
    if check:
        err = check(stat(out), len(beats), len(words))
        if err:
            return False, f"throughput: {err} ({stat(out)})", counters
    return True, "", counters


def test_fixed(name, words, len_beats, n, l, w, msb, split_pipe=1, gap=25, lgap=25, stall=25,
               seed=1, check=None):
    """words: (data, last); len_beats: (lens, last)."""
    lw = clog2(l + 1)
    exp = M.unpack_fixed(words, len_beats, w, bool(msb))
    used = M.words_consumed_fixed(words, len_beats, w)
    words = words[:used]
    f = {k: BUILD / f"{name}.{k}.hex" for k in ("w", "l", "out")}
    write_hex(f["w"], [d | (last << w) for d, last in words])
    write_hex(f["l"], [sum(length << (i * lw) for i, length in enumerate(lens)) | (last << (n * lw))
                       for lens, last in len_beats])
    out = simulate(name, "tb_bit_unpacker_fixed",
                   dict(N=n, L=l, W=w, MSB_FIRST=msb, SPLIT_PIPE=split_pipe, NWORDS=len(words),
                        NBEATS=len(len_beats), GAP_PCT=gap, LGAP_PCT=lgap, STALL_PCT=stall, SEED=seed),
                   dict(W_FILE=f["w"], L_FILE=f["l"], OUT_FILE=f["out"]))
    counters = dict(beats=len(len_beats), words=len(words), fields=len(len_beats) * n)
    if not sim_ok(out):
        return False, out[-1500:], counters
    got = parse_fields(read_hex(f["out"]), n, l)
    err = first_diff([(v, la) for v, _, la in got], exp, "fixed unpacker beat (fields, last)")
    err = err or first_diff([ln for _, ln, _ in got], [list(ln) for ln, _ in len_beats], "m_tlen")
    if err:
        return False, err, counters
    st = stat(out)
    if st.get("words_used") != used:
        return False, f"block used {st.get('words_used')} words, model {used}", counters
    if check:
        err = check(st)
        if err:
            return False, f"throughput: {err} ({st})", counters
    return True, "", counters


def test_peek(name, words, w, peek, msb, ops=None, pfx=0, gap=25, stall=25, seed=1, check=None):
    """words: (data, last, vbits). ops: list of lengths, or None with pfx > 0 for
    the data-dependent prefix-code consumer."""
    vw = clog2(w) + 1
    if ops is None:
        consumer = M.prefix_code_consumer(pfx, peek, bool(msb))
    else:
        consumer = M.ListConsumer(ops)
    exp = M.unpack_peek(words, consumer, w, bool(msb), peek)
    f = {k: BUILD / f"{name}.{k}.hex" for k in ("in", "ops", "out")}
    write_hex(f["in"], [d | (vb << w) | (last << (w + vw)) for d, last, vb in words])
    write_hex(f["ops"], ops if ops is not None else [0])
    out = simulate(name, "tb_bit_unpacker",
                   dict(W=w, PEEK=peek, MSB_FIRST=msb, NWORDS=len(words), NOPS=len(exp),
                        CODE=int(ops is None), PFX=max(pfx, 1), GAP_PCT=gap, STALL_PCT=stall, SEED=seed),
                   dict(IN_FILE=f["in"], OPS_FILE=f["ops"], OUT_FILE=f["out"]))
    counters = dict(words=len(words), peeks=len(exp))
    if not sim_ok(out):
        return False, out[-1500:], counters
    got = [(win, avail, last, c) for last, avail, win, c in read_hex(f["out"])]
    err = first_diff(got, exp, "peek transfer (window, avail, last, consumed)")
    if err:
        return False, err, counters
    if check:
        err = check(stat(out))
        if err:
            return False, f"throughput: {err} ({stat(out)})", counters
    return True, "", counters


# -----------------------------------------------------------------------------
# Test list
# -----------------------------------------------------------------------------
def seed_of(name):
    return zlib.crc32(name.encode()) & 0x7FFFFFFF


def token_stream(rng, w, msb, pfx, peek, npackets, ntokens, garbage=True):
    """Packets of prefix-code tokens as (data, last, vbits) words. With garbage,
    the padding bits of each last word are random instead of zero."""
    words = []
    for p in range(npackets):
        bw = M.BitWriter(w, msb)
        for _ in range(rng.randint(0, ntokens) if p % 5 else 0):
            n = rng.randint(0, min((1 << pfx) - 1, peek - pfx))
            bw.write(n, pfx)
            bw.write(rng.getrandbits(n), n)
        ws = bw.words() or [0]
        vb = bw.last_valid_bits()
        if garbage and vb < w:
            junk = rng.getrandbits(w - vb)
            ws[-1] |= junk if msb else junk << vb
        words += [(d, 0, w) for d in ws[:-1]] + [(ws[-1], 1, vb)]
    return words


def build_tests(quick):
    tests = []       # (name, function, kwargs)

    def add(name, fn, **kw):
        tests.append((name, fn, kw))

    # ---- round trip over the parameter grid ---------------------------------
    grid = [(n, l, w) for n in (1, 2, 4, 8) for l in (8, 16, 32) for w in (8, 16, 32, 64)]
    if quick:
        grid = [(1, 8, 8), (2, 16, 32), (4, 16, 64), (8, 8, 16), (4, 32, 64), (8, 32, 8)]
    for idx, (n, l, w) in enumerate(grid):
        for msb in (1, 0):
            name = f"rt_n{n}_l{l}_w{w}_{'msb' if msb else 'lsb'}"
            rng = random.Random(seed_of(name))
            nb = 60 if quick else (160 if n * l >= 128 else 260)
            add(name, test_roundtrip, packets=gen_packets(rng, n, l, nb), n=n, l=l, w=w, msb=msb,
                gap=(0, 20, 50)[idx % 3], stall=(30, 0, 60)[(idx + msb) % 3], seed=seed_of(name))

    # ---- corners: minimum sizes, odd sizes, wide fields, single-stage shifts,
    #      window wider than a field --------------------------------------------
    corners = [
        # n, l, w, peek, merge_pipe, split_pipe
        (1, 1, 2, 1, 1, 1), (1, 1, 2, 1, 0, 0), (2, 1, 4, 2, 1, 1), (3, 12, 16, 12, 1, 1),
        (5, 7, 32, 9, 1, 1), (3, 5, 8, 5, 0, 0), (7, 3, 16, 4, 1, 0), (2, 64, 128, 64, 1, 1),
        (6, 24, 64, 30, 0, 1), (4, 16, 32, 16, 0, 0), (8, 16, 64, 16, 0, 0), (1, 32, 8, 32, 0, 0),
        (2, 13, 256, 13, 1, 1), (8, 32, 64, 40, 0, 0),
    ]
    if quick:
        corners = corners[:5]
    for n, l, w, peek, mp, sp in corners:
        for msb in (1, 0):
            name = f"rt_corner_n{n}_l{l}_w{w}_p{peek}_m{mp}s{sp}_{'msb' if msb else 'lsb'}"
            rng = random.Random(seed_of(name))
            add(name, test_roundtrip, packets=gen_packets(rng, n, l, 60 if quick else 220), n=n, l=l,
                w=w, msb=msb, peek=peek, merge_pipe=mp, split_pipe=sp, gap=30, stall=30,
                seed=seed_of(name))

    # ---- stall extremes on one mid-size configuration ---------------------------
    for gap, stall in ((0, 0), (0, 85), (85, 0), (70, 70)):
        for msb in (1, 0):
            name = f"rt_stall_g{gap}_s{stall}_{'msb' if msb else 'lsb'}"
            rng = random.Random(seed_of(name))
            add(name, test_roundtrip, packets=gen_packets(rng, 4, 16, 80 if quick else 300), n=4, l=16,
                w=32, msb=msb, gap=gap, stall=stall, seed=seed_of(name))

    # ---- tlast on every bit position ---------------------------------------------
    for n, l, w in ((2, 8, 8), (4, 16, 32), (1, 8, 16), (8, 8, 64)) if not quick else ((2, 8, 8),):
        for msb in (1, 0):
            name = f"last_n{n}_l{l}_w{w}_{'msb' if msb else 'lsb'}"
            rng = random.Random(seed_of(name))
            add(name, test_roundtrip, packets=gen_last_everywhere(rng, n, l, w), n=n, l=l, w=w,
                msb=msb, gap=20, stall=20, seed=seed_of(name))

    # ---- exhaustive small case -----------------------------------------------------
    for msb, peek, mp, sp in ((1, 3, 1, 1), (0, 3, 1, 1), (1, 5, 0, 0), (0, 4, 0, 0)):
        if quick and (msb, peek) != (1, 3):
            continue
        name = f"ex_n2_l3_w4_p{peek}_m{mp}s{sp}_{'msb' if msb else 'lsb'}"
        rng = random.Random(seed_of(name))
        add(name, test_roundtrip, packets=gen_exhaustive(rng), n=2, l=3, w=4, msb=msb, peek=peek,
            merge_pipe=mp, split_pipe=sp, gap=10, stall=10, seed=seed_of(name))

    # ---- packer throughput ----------------------------------------------------------
    def no_stall(st, nbeats, nwords):
        # N fields per clock: every beat is taken in the clock it is offered
        if st["in_stall"] != 0 or st["last_acc"] - st["first_acc"] != nbeats - 1:
            return "the packer stalled its input"
        return None

    def saturated(n, l, w):
        def check(st, nbeats, nwords):
            # more bits offered than a W-bit output can carry: the output must
            # run at one word per clock with no idle cycle, and the input must
            # get its share of W / (N*L) beats per clock
            if st["out_idle"] != 0 or st["last_out"] - st["first_out"] != nwords - 1:
                return "the output was not one word per clock"
            span = st["last_acc"] - st["first_acc"] + 1
            if span > math.ceil(nbeats * n * l / w) + 24:
                return f"input took {span} clocks for {nbeats} beats"
            return None
        return check

    thru = [(1, 16, 32), (2, 16, 32), (4, 16, 64), (4, 8, 32), (1, 8, 8), (8, 8, 64), (2, 32, 64),
            (3, 10, 32)]
    for n, l, w in thru[:3] if quick else thru:              # N*L <= W
        for style in ("max", "mixed"):
            for mp in (1, 0):
                name = f"pk_thru_n{n}_l{l}_w{w}_{style}_m{mp}"
                rng = random.Random(seed_of(name))
                if style == "max":   # one long packet, then short ones: tlast at every beat count
                    packets = [[gen_beat(rng, n, l, "max") for _ in range(400)]]
                    packets += [[gen_beat(rng, n, l, "max") for _ in range(k)] for k in (1, 2, 3, 1, 1, 5)]
                else:
                    packets = gen_packets(rng, n, l, 600)
                add(name, test_packer, packets=packets, n=n, l=l, w=w, msb=mp, merge_pipe=mp,
                    check=no_stall, seed=seed_of(name))
    multi = [(2, 16, 16), (4, 16, 32), (8, 16, 64), (4, 32, 64), (8, 32, 64), (4, 16, 8)]
    for n, l, w in multi[:2] if quick else multi:            # N*L > W
        name = f"pk_thru_sat_n{n}_l{l}_w{w}"
        rng = random.Random(seed_of(name))
        add(name, test_packer, packets=[[gen_beat(rng, n, l, "max") for _ in range(300)]], n=n, l=l,
            w=w, msb=1, check=saturated(n, l, w), seed=seed_of(name))
        if n * l <= 2 * w:
            # bursts: a beat that completes two words, then an empty beat.
            # The serializer absorbs it and the input never stalls.
            name = f"pk_thru_burst_n{n}_l{l}_w{w}"
            rng = random.Random(seed_of(name))
            pkt = [gen_beat(rng, n, l, "max" if i % 2 == 0 else "empty") for i in range(600)]
            add(name, test_packer, packets=[pkt], n=n, l=l, w=w, msb=0, check=no_stall, seed=seed_of(name))
    # random stalls on the packer alone (words still exact)
    for n, l, w, mp in ((4, 16, 32, 1), (8, 16, 64, 0)) if not quick else ((4, 16, 32, 1),):
        name = f"pk_stall_n{n}_l{l}_w{w}_m{mp}"
        rng = random.Random(seed_of(name))
        add(name, test_packer, packets=gen_packets(rng, n, l, 400), n=n, l=l, w=w, msb=1,
            merge_pipe=mp, gap=30, stall=60, seed=seed_of(name))

    # ---- bit_unpacker_fixed alone ---------------------------------------------------------
    def regroup(packets, n2):
        """Length beats with n2 fields per beat for the same field sequence."""
        out = []
        for p in packets:
            lens = [length for b in p for length, _ in b]
            lens += [0] * (-len(lens) % n2)
            groups = [lens[i:i + n2] for i in range(0, len(lens), n2)]
            out += [(g, int(i == len(groups) - 1)) for i, g in enumerate(groups)]
        return out

    for n, n2, l, w, sp in ((4, 2, 16, 32, 1), (4, 3, 16, 32, 0), (2, 8, 8, 64, 1), (3, 5, 9, 16, 1)):
        if quick and n2 != 2:
            continue
        for msb in (1, 0):
            # packed N fields per beat, unpacked N2 per beat
            name = f"fx_regroup_n{n}to{n2}_l{l}_w{w}_s{sp}_{'msb' if msb else 'lsb'}"
            rng = random.Random(seed_of(name))
            packets = gen_packets(rng, n, l, 200)
            words = [(d, la) for d, la, _ in M.pack_stream(packets, w, bool(msb))]
            add(name, test_fixed, words=words, len_beats=regroup(packets, n2), n=n2, l=l, w=w, msb=msb,
                split_pipe=sp, seed=seed_of(name))
    for n, l, w in ((4, 16, 32), (2, 8, 8), (8, 16, 64)) if not quick else ((4, 16, 32),):
        for msb in (1, 0):
            # the length stream asks for more bits than the packet holds (zeros),
            # or for fewer (the rest of the packet is dropped)
            name = f"fx_mismatch_n{n}_l{l}_w{w}_{'msb' if msb else 'lsb'}"
            rng = random.Random(seed_of(name))
            words, len_beats = [], []
            for _ in range(60):
                nw = rng.randint(1, 6)
                words += [(rng.getrandbits(w), int(i == nw - 1)) for i in range(nw)]
                nb = rng.randint(1, 6)
                len_beats += [([rng.randint(0, l) for _ in range(n)], int(i == nb - 1)) for i in range(nb)]
            add(name, test_fixed, words=words, len_beats=len_beats, n=n, l=l, w=w, msb=msb,
                seed=seed_of(name))

    def fixed_thru(nterm):
        def check(st):
            # one output beat per clock; only a terminator word costs a clock
            if st["out_idle"] > nterm or st["last_out"] - st["first_out"] > st["beats"] - 1 + nterm:
                return f"more than {nterm} idle clocks"
            return None
        return check

    for n, l, w, sp in ((4, 16, 64, 1), (2, 16, 32, 0), (1, 8, 8, 1), (8, 8, 64, 1)):
        if quick and n != 4:
            continue
        for style in ("max", "mixed"):
            name = f"fx_thru_n{n}_l{l}_w{w}_{style}_s{sp}"
            rng = random.Random(seed_of(name))
            if style == "max":
                packets = [[gen_beat(rng, n, l, "max") for _ in range(400)]]
            else:
                packets = gen_packets(rng, n, l, 600)
            pw = M.pack_stream(packets, w, True)
            nterm = sum(1 for _, la, vb in pw if la and vb == 0)
            add(name, test_fixed, words=[(d, la) for d, la, _ in pw],
                len_beats=[([length for length, _ in b], la) for b, la in flat_beats(packets)],
                n=n, l=l, w=w, msb=1, split_pipe=sp, gap=0, lgap=0, stall=0, check=fixed_thru(nterm),
                seed=seed_of(name))

    # ---- bit_unpacker alone --------------------------------------------------------------------
    codes = [(32, 16, 3), (64, 16, 4), (64, 32, 4), (8, 16, 3), (16, 12, 3), (32, 20, 4), (64, 9, 3),
             (8, 4, 1), (16, 37, 5), (128, 32, 5), (2, 3, 1)]
    for w, peek, pfx in codes[:3] if quick else codes:
        for msb in (1, 0):
            # the consumer decodes the length from the window in the same clock;
            # the padding of every last word is random and must be ignored
            name = f"pu_code_w{w}_p{peek}_x{pfx}_{'msb' if msb else 'lsb'}"
            rng = random.Random(seed_of(name))
            add(name, test_peek, words=token_stream(rng, w, bool(msb), pfx, peek, 40, 60), w=w, peek=peek,
                msb=msb, pfx=pfx, gap=(0, 30)[msb], stall=(40, 0)[msb], seed=seed_of(name))

    def peek_thru(max_idle):
        def check(st):
            if st["idle"] > max_idle:
                return f"{st['idle']} idle clocks, at most {max_idle} allowed"
            return None
        return check

    for w, peek in ((64, 16), (64, 32), (32, 32), (64, 64), (32, 16), (16, 13)):
        if quick and (w, peek) != (64, 32):
            continue
        # PEEK bits per clock from one long packet: the window never goes invalid
        name = f"pu_thru_w{w}_p{peek}"
        rng = random.Random(seed_of(name))
        nbits = 400 * peek + 5
        bw = M.BitWriter(w, True)
        bw.write(rng.getrandbits(nbits), nbits)
        ws = bw.words()
        words = [(d, 0, w) for d in ws[:-1]] + [(ws[-1], 1, bw.last_valid_bits())]
        add(name, test_peek, words=words, w=w, peek=peek, msb=1, ops=[peek] * 400 + [5], gap=0, stall=0,
            check=peek_thru(0), seed=seed_of(name))
    for w, peek in ((64, 16), (32, 32)) if not quick else ((64, 16),):
        # many packets: the cost of a packet boundary is ceil((PEEK+1)/W) clocks
        name = f"pu_thru_pkts_w{w}_p{peek}"
        rng = random.Random(seed_of(name))
        words, ops = [], []
        npk = 50
        for _ in range(npk):
            nbits = 8 * peek
            bw = M.BitWriter(w, False)
            bw.write(rng.getrandbits(nbits), nbits)
            ws = bw.words()
            words += [(d, 0, w) for d in ws[:-1]] + [(ws[-1], 1, bw.last_valid_bits())]
            ops += [peek] * 8
        add(name, test_peek, words=words, w=w, peek=peek, msb=0, ops=ops, gap=0, stall=0,
            check=peek_thru((npk - 1) * math.ceil((peek + 1) / w)), seed=seed_of(name))
    return tests


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--quick", action="store_true", help="short subset (under a minute)")
    ap.add_argument("-k", default="", help="only run tests whose name contains this text")
    ap.add_argument("--list", action="store_true", help="print the test names and exit")
    ap.add_argument("-j", type=int, default=os.cpu_count() or 2, help="parallel simulations")
    ap.add_argument("--rtl", default="", help="take the RTL from this folder (used by mutation_check.py)")
    ap.add_argument("--build", default="", help="folder for vectors and simulator output")
    a = ap.parse_args()
    global BUILD
    if a.rtl:
        RTL[:] = [pathlib.Path(a.rtl).resolve() / f for f in RTL_FILES]
    if a.build:
        BUILD = pathlib.Path(a.build).resolve()
    tests = [t for t in build_tests(a.quick) if a.k in t[0]]
    if a.list:
        print("\n".join(t[0] for t in tests))
        return 0
    BUILD.mkdir(parents=True, exist_ok=True)

    def run(t):
        name, fn, kw = t
        try:
            return (name,) + tuple(fn(name, **kw))
        except Exception as e:  # a crash in the checker is a failure, not a pass
            return name, False, f"{type(e).__name__}: {e}", {}

    totals = {}
    failed = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, a.j)) as ex:
        for name, ok, msg, counters in ex.map(run, tests):
            print(f"[{'PASS' if ok else 'FAIL'}] {name}", flush=True)
            if not ok:
                failed.append(name)
                print("    " + msg.strip().replace("\n", "\n    "), flush=True)
            for k, v in counters.items():
                totals[k] = totals.get(k, 0) + v
    print(f"{len(tests) - len(failed)}/{len(tests)} tests passed "
          f"({totals.get('beats', 0)} beats, {totals.get('fields', 0)} fields, "
          f"{totals.get('words', 0)} words, {totals.get('peeks', 0)} peek transfers checked)")
    return 1 if failed or not tests else 0


if __name__ == "__main__":
    sys.exit(main())
