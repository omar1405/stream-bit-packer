#!/usr/bin/env python3
"""Check that the regression notices broken RTL.

Each mutant is a copy of rtl/ with one small, deliberate bug. The quick
regression must fail on every one of them. A mutant that passes means a hole
in the tests.

    python scripts/mutation_check.py

Needs iverilog and vvp on PATH. Exits non-zero if a mutant survives.
"""
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]

# (name, file, text to find, replacement)
MUTANTS = [
    ("packer_no_length_mask", "bit_packer.v",
     " & ~({L{1'b1}} << s_tlen[gi*LW +: LW])", ""),
    ("packer_ready_threshold_low", "bit_packer.v",
     "THRESH_I = DEPTH - LAT - 1", "THRESH_I = 2"),
    ("packer_ready_threshold_high", "bit_packer.v",
     "THRESH_I = DEPTH - LAT - 1", "THRESH_I = DEPTH - 1"),
    ("packer_no_terminator_word", "bit_packer.v",
     "(last3 && (rem_nz || nf_zero))", "(last3 && rem_nz)"),
    ("packer_position_not_cleared", "bit_packer.v",
     "if (v_d) pos <= last_d ? {LGW{1'b0}} : endpos_c[LGW-1:0];", "if (v_d) pos <= endpos_c[LGW-1:0];"),
    ("packer_residue_not_cleared", "bit_packer.v",
     "if (v3) res <= last3 ? {W{1'b0}} : acc_x[nfull*W +: W];", "if (v3) res <= acc_x[nfull*W +: W];"),
    ("packer_vbits_full_word", "bit_packer.v",
     "(nf_zero ? {VW{1'b0}} : FULL)", "FULL"),
    ("serializer_last_on_every_word", "word_serializer.v",
     "m_tlast   <= cur_last && (cur_n == TWO);", "m_tlast   <= cur_last;"),
    ("merge_misses_last_block", "barrel_merge.v",
     "c <= (((i + ((INCL != 0) ? 1 : 0)) * L) >> F)", "c < (((i + ((INCL != 0) ? 1 : 0)) * L) >> F)"),
    ("prefix_sum_wrong_node", "prefix_sum.v",
     "(((i >> (lv - 1)) << (lv - 1)) - 1)*SW", "(((i >> (lv - 1)) << (lv - 1)))*SW"),
    ("peek_refill_too_late", "bit_unpacker.v",
     "(cnt <= PEEK2_C)", "(cnt <= PEEK_C)"),
    ("peek_padding_not_masked", "bit_unpacker.v",
     "s_lsb & s_mask", "s_lsb"),
    ("peek_window_shown_early", "bit_unpacker.v",
     "wire          more  = (cnt_n > PEEK_C);", "wire          more  = (cnt_n >= PEEK_C);"),
    ("peek_packet_never_closes", "bit_unpacker.v",
     "wire          eos_n = (eos && !close) || (take && f_last);", "wire          eos_n = eos || (take && f_last);"),
    ("fixed_seen_last_sticks", "bit_unpacker_fixed.v",
     "seen_last <= !last2 && (seen_last || (pop && wf_last));", "seen_last <= (seen_last || (pop && wf_last));"),
    ("fixed_stale_slots_not_zeroed", "bit_unpacker_fixed.v",
     "gmo[gi] ? gw[gi*W +: W] : {W{1'b0}}", "gw[gi*W +: W]"),
    ("fixed_no_drain_to_tlast", "bit_unpacker_fixed.v",
     "wire             draining  = !need_more && last2 && !seen_last;", "wire             draining  = 1'b0;"),
    ("fixed_ready_threshold_high", "bit_unpacker_fixed.v",
     "THRESH_I = DEPTH - LATG - 1", "THRESH_I = DEPTH - 1"),
    ("fixed_held_word_wrong", "bit_unpacker_fixed.v",
     "if (gv) held <= acc_x[g_nfull*W +: W];", "if (gv) held <= acc_x[W-1:0];"),
    ("split_mask_ignored", "barrel_split.v",
     "s[L-1:0] & msk[gi*L +: L]", "s[L-1:0]"),
    ("fifo_reads_when_empty", "sync_fifo.v",
     "(level != {(AW+1){1'b0}}) && (!m_valid || m_ready)", "(!m_valid || m_ready)"),
]


def main() -> int:
    work = ROOT / "build" / "mutants"
    survivors = []
    for name, fname, old, new in MUTANTS:
        d = work / name
        if d.exists():
            shutil.rmtree(d)
        shutil.copytree(ROOT / "rtl", d / "rtl")
        f = d / "rtl" / fname
        text = f.read_text()
        if text.count(old) != 1:
            print(f"[ERROR] {name}: pattern found {text.count(old)} times in {fname}")
            survivors.append(name)
            continue
        f.write_text(text.replace(old, new), newline="\n")
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "run_tests.py"), "--quick",
                            "--rtl", str(d / "rtl"), "--build", str(d / "build")],
                           capture_output=True, text=True)
        summary = (r.stdout.strip().splitlines() or ["no output"])[-1]
        killed = r.returncode != 0
        print(f"[{'KILLED' if killed else 'SURVIVED'}] {name}: {summary}", flush=True)
        if not killed:
            survivors.append(name)
    print(f"{len(MUTANTS) - len(survivors)}/{len(MUTANTS)} mutants killed")
    return 1 if survivors else 0


if __name__ == "__main__":
    sys.exit(main())
