"""Tests of the Python golden model (no simulator needed)."""
import pathlib
import random
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "model"))
import bitstream as M  # noqa: E402

ORDERS = (True, False)
WIDTHS = (2, 8, 16, 32, 64)


# ---- BitWriter / BitReader ---------------------------------------------------
def test_writer_known_vector_msb_first():
    bw = M.BitWriter(8, msb_first=True)
    for value, n in ((0b101, 3), (0xF, 4), (0, 1), (0b11, 2)):
        bw.write(value, n)
    # stream: 101 1111 0 11 -> 10111110 11000000
    assert bw.words() == [0xBE, 0xC0]
    assert bw.last_valid_bits() == 2
    assert bw.bit_count == 10


def test_writer_known_vector_lsb_first():
    bw = M.BitWriter(8, msb_first=False)
    for value, n in ((0b101, 3), (0xF, 4), (0, 1), (0b11, 2)):
        bw.write(value, n)
    # stream bit i sits at bit i of the word: 1,0,1,1,1,1,1,0 | 1,1
    assert bw.words() == [0x7D, 0x03]
    assert bw.last_valid_bits() == 2


def test_writer_ignores_bits_above_the_length():
    for msb in ORDERS:
        a, b = M.BitWriter(16, msb), M.BitWriter(16, msb)
        a.write(0xFFFF, 5)
        b.write(0x001F, 5)
        assert a.words() == b.words()


def test_empty_writer():
    bw = M.BitWriter(32)
    assert bw.words() == [] and bw.last_valid_bits() == 0


@pytest.mark.parametrize("msb", ORDERS)
@pytest.mark.parametrize("w", WIDTHS)
def test_writer_reader_round_trip(msb, w):
    rng = random.Random(w * 2 + msb)
    fields = [(rng.randint(0, 40),) for _ in range(300)]
    fields = [(n, rng.getrandbits(n)) for (n,) in fields]
    bw = M.BitWriter(w, msb)
    for n, v in fields:
        bw.write(v, n)
    br = M.BitReader(bw.words(), w, msb, nbits=bw.bit_count)
    for n, v in fields:
        assert br.peek(n) == v
        assert br.read(n) == v
    assert br.bits_left == 0
    assert br.read(7) == 0          # past the end reads zero


def test_reader_peek_and_skip():
    br = M.BitReader([0xA5, 0x0F], 8, msb_first=True)
    assert br.peek(4) == 0xA
    br.skip(4)
    assert br.read(8) == 0x50
    assert br.bits_left == 4


# ---- bit_packer model ------------------------------------------------------------
def test_pack_worked_example():
    """The example in the README: N=3, L=8, W=16, MSB-first."""
    beats = [[(3, 0b101), (0, 0), (7, 0b1011010)],
             [(6, 0b110011), (5, 0b00001), (0, 0)]]
    assert M.pack_packet(beats, 16, True) == [(0xB6B3, 0, 16), (0x0800, 1, 5)]
    # LSB-first: same bit count, bits fill each word from bit 0 up
    assert M.pack_packet(beats, 16, False) == [(0xCED5, 0, 16), (0x0001, 1, 5)]


@pytest.mark.parametrize("msb", ORDERS)
def test_pack_last_word_rules(msb):
    w = 8
    # residue: last word padded, vbits = residue bits
    assert M.pack_packet([[(3, 0b111)]], w, msb)[-1][1:] == (1, 3)
    # exact boundary with bits in the last beat: the full word is the last word
    out = M.pack_packet([[(8, 0xAB)]], w, msb)
    assert len(out) == 1 and out[0][1:] == (1, 8)
    # exact boundary, then an empty tlast beat: an extra zero word with vbits 0
    out = M.pack_packet([[(8, 0xAB)], [(0, 0x55)]], w, msb)
    assert [o[1:] for o in out] == [(0, 8), (1, 0)] and out[1][0] == 0
    # residue pending and an empty tlast beat: no extra word
    out = M.pack_packet([[(5, 0x1F)], [(0, 0)]], w, msb)
    assert len(out) == 1 and out[0][1:] == (1, 5)
    # empty packet
    assert M.pack_packet([[(0, 0xFF)]], w, msb) == [(0, 1, 0)]


@pytest.mark.parametrize("msb", ORDERS)
@pytest.mark.parametrize("w", WIDTHS)
def test_pack_matches_bitwriter(msb, w):
    rng = random.Random(100 + w + msb)
    for _ in range(50):
        beats = [[(rng.randint(0, 12), rng.getrandbits(12)) for _ in range(3)]
                 for _ in range(rng.randint(1, 6))]
        bw = M.BitWriter(w, msb)
        for b in beats:
            for n, v in b:
                bw.write(v, n)
        out = M.pack_packet(beats, w, msb)
        words = [d for d, _, _ in out]
        assert [la for _, la, _ in out] == [0] * (len(out) - 1) + [1]
        if out[-1][2] == 0:                     # terminator word
            assert words[:-1] == bw.words() and words[-1] == 0
        else:
            assert words == bw.words()
            assert out[-1][2] == bw.last_valid_bits()


# ---- bit_unpacker_fixed model --------------------------------------------------------
def random_packets(rng, n, l, count):
    return [[[(rng.choice((0, 0, rng.randint(0, l), l)), rng.getrandbits(l)) for _ in range(n)]
             for _ in range(rng.randint(1, 5))] for _ in range(count)]


@pytest.mark.parametrize("msb", ORDERS)
@pytest.mark.parametrize("n,l,w", [(1, 8, 8), (2, 3, 4), (4, 16, 32), (8, 16, 64), (3, 12, 16), (4, 32, 8)])
def test_fixed_round_trip(msb, n, l, w):
    rng = random.Random(n * 1000 + l * 10 + w + msb)
    packets = random_packets(rng, n, l, 80)
    words = [(d, la) for d, la, _ in M.pack_stream(packets, w, msb)]
    len_beats = [([ln for ln, _ in b], int(i == len(p) - 1)) for p in packets for i, b in enumerate(p)]
    out = M.unpack_fixed(words, len_beats, w, msb)
    exp = [([v & M.mask(ln) for ln, v in b], int(i == len(p) - 1)) for p in packets for i, b in enumerate(p)]
    assert out == exp
    assert M.words_consumed_fixed(words, len_beats, w) == len(words)


@pytest.mark.parametrize("msb", ORDERS)
def test_fixed_short_packet_reads_zero(msb):
    w = 8
    words = [(0xFF, 1), (0xA5, 1)]
    # first packet: 8 bits available, 16 asked for; second packet is untouched
    out = M.unpack_fixed(words, [([8, 8], 1), ([8, 0], 1)], w, msb)
    assert out == [([0xFF, 0x00], 1), ([0xA5, 0], 1)]


@pytest.mark.parametrize("msb", ORDERS)
def test_fixed_long_packet_is_dropped(msb):
    w = 8
    words = [(0x11, 0), (0x22, 0), (0x33, 1), (0x44, 1)]
    out = M.unpack_fixed(words, [([8], 1), ([8], 1)], w, msb)
    assert out == [([0x11], 1), ([0x44], 1)]
    assert M.words_consumed_fixed(words, [([8], 1), ([8], 1)], w) == 4


# ---- bit_unpacker model -------------------------------------------------------------------
@pytest.mark.parametrize("msb", ORDERS)
@pytest.mark.parametrize("n,l,w,peek", [(1, 8, 8, 8), (2, 3, 4, 3), (4, 16, 32, 16), (4, 16, 64, 20), (3, 7, 16, 9)])
def test_peek_round_trip(msb, n, l, w, peek):
    rng = random.Random(n * 1000 + l * 10 + w + msb + 7)
    packets = random_packets(rng, n, l, 80)
    words = M.pack_stream(packets, w, msb)
    ops = M.consume_ops(packets)
    out = M.unpack_peek(words, M.ListConsumer(ops), w, msb, peek)
    assert [c for _, _, _, c in out] == ops
    got = [M.window_field(win, c, peek, msb) for win, _, _, c in out if c]
    exp = [v & M.mask(ln) for p in packets for b in p for ln, v in b if ln]
    assert got == exp


def test_peek_avail_and_last():
    # one packet of 20 bits, PEEK = 8, consume 8, 8, 4
    bw = M.BitWriter(16, True)
    bw.write(0xABCDE, 20)
    ws = bw.words()
    words = [(ws[0], 0, 16), (ws[1], 1, 4)]
    out = M.unpack_peek(words, M.ListConsumer([8, 8, 4]), 16, True, 8)
    assert out == [(0xAB, 8, 0, 8), (0xCD, 8, 0, 8), (0xE0, 4, 1, 4)]
    # a consumer may take less than avail on the last window; the packet stays open
    out = M.unpack_peek(words, M.ListConsumer([8, 8, 1, 3]), 16, True, 8)
    assert [(a, la, c) for _, a, la, c in out] == [(8, 0, 8), (8, 0, 8), (4, 1, 1), (3, 1, 3)]


def test_peek_ignores_padding_and_handles_empty_packets():
    words = [(0xFFFF, 1, 3), (0x1234, 1, 0), (0x8000, 1, 1)]
    out = M.unpack_peek(words, lambda win, avail, last: avail, 16, True, 8)
    assert out == [(0xE0, 3, 1, 3), (0x00, 0, 1, 0), (0x80, 1, 1, 1)]


@pytest.mark.parametrize("msb", ORDERS)
def test_prefix_code_consumer(msb):
    rng = random.Random(5 + msb)
    pfx, peek, w = 3, 12, 16
    tokens = [(n, rng.getrandbits(n)) for n in (rng.randint(0, 7) for _ in range(200))]
    bw = M.BitWriter(w, msb)
    for n, v in tokens:
        bw.write(n, pfx)
        bw.write(v, n)
    ws = bw.words()
    words = [(d, 0, w) for d in ws[:-1]] + [(ws[-1], 1, bw.last_valid_bits())]
    out = M.unpack_peek(words, M.prefix_code_consumer(pfx, peek, msb), w, msb, peek)
    assert [c for _, _, _, c in out] == [pfx + n for n, _ in tokens]
    for (win, _, _, c), (n, v) in zip(out, tokens):
        token = M.window_field(win, c, peek, msb)
        payload = token & M.mask(n) if msb else token >> pfx
        assert payload == v


def test_consumer_must_not_overrun():
    with pytest.raises(ValueError):
        M.unpack_peek([(0xF0, 1, 4)], lambda win, avail, last: 5, 8, True, 8)
