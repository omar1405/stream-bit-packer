#!/usr/bin/env python3
"""Bit-exact golden model of the stream-bit-packer blocks.

Two layers:

* ``BitWriter`` / ``BitReader``: a plain software bitstream, MSB-first or
  LSB-first, stored as fixed-width words.
* ``pack_packet`` / ``pack_stream``, ``unpack_fixed`` and ``unpack_peek``:
  transaction-level models of ``bit_packer``, ``bit_unpacker_fixed`` and
  ``bit_unpacker``. They return exactly the transfers the RTL makes, including
  the padding and the valid-bit count of the last word of a packet.

Bit order
---------
MSB-first: the first bit of the stream is the most significant bit of the first
word, and a field is written from its most significant bit down. The last word
is padded with zeros in its low bits.

LSB-first: the first bit of the stream is bit 0 of the first word, and a field
is written from bit 0 up. The last word is padded with zeros in its high bits.

In both orders a field of ``n`` bits is the integer ``value & ((1 << n) - 1)``.
"""
from __future__ import annotations

from typing import Callable, Iterable, List, Sequence, Tuple

Field = Tuple[int, int]            # (length in bits, value)
Beat = Sequence[Field]             # N fields that enter the packer in one clock
Word = Tuple[int, int, int]        # (data, last, valid_bits)


def mask(n: int) -> int:
    """n ones."""
    return (1 << n) - 1


def bits_to_int(bits: Sequence[int], msb_first: bool) -> int:
    """Turn stream-ordered bits into an integer of len(bits) bits."""
    v = 0
    if msb_first:
        for b in bits:
            v = (v << 1) | b
    else:
        for i, b in enumerate(bits):
            v |= b << i
    return v


def int_to_bits(value: int, n: int, msb_first: bool) -> List[int]:
    """The n low bits of value, in stream order."""
    if msb_first:
        return [(value >> (n - 1 - i)) & 1 for i in range(n)]
    return [(value >> i) & 1 for i in range(n)]


# -----------------------------------------------------------------------------
# Software bitstream
# -----------------------------------------------------------------------------
class BitWriter:
    """Append variable-length fields, read back fixed-width words."""

    def __init__(self, word_bits: int = 32, msb_first: bool = True):
        self.word_bits = word_bits
        self.msb_first = msb_first
        self.bits: List[int] = []

    def write(self, value: int, nbits: int) -> None:
        """Append the nbits low bits of value."""
        if nbits < 0:
            raise ValueError("negative field length")
        self.bits.extend(int_to_bits(value & mask(nbits), nbits, self.msb_first))

    @property
    def bit_count(self) -> int:
        return len(self.bits)

    def words(self) -> List[int]:
        """All words; the last one is zero-padded if it is not full."""
        w = self.word_bits
        out = []
        for i in range(0, len(self.bits), w):
            chunk = self.bits[i:i + w]
            chunk = chunk + [0] * (w - len(chunk))
            out.append(bits_to_int(chunk, self.msb_first))
        return out

    def last_valid_bits(self) -> int:
        """Valid bits in the last word: 1..word_bits, or 0 for an empty stream."""
        n = len(self.bits)
        if n == 0:
            return 0
        r = n % self.word_bits
        return r if r else self.word_bits


class BitReader:
    """Read variable-length fields from fixed-width words.

    ``nbits`` limits the stream length (default: all bits of all words).
    Reads past the end return zeros.
    """

    def __init__(self, words: Iterable[int], word_bits: int = 32,
                 msb_first: bool = True, nbits: int | None = None):
        self.word_bits = word_bits
        self.msb_first = msb_first
        self.bits: List[int] = []
        for w in words:
            self.bits.extend(int_to_bits(w, word_bits, msb_first))
        if nbits is not None:
            self.bits = self.bits[:nbits]
        self.pos = 0

    @property
    def bits_left(self) -> int:
        return max(0, len(self.bits) - self.pos)

    def peek(self, nbits: int) -> int:
        chunk = self.bits[self.pos:self.pos + nbits]
        chunk = chunk + [0] * (nbits - len(chunk))
        return bits_to_int(chunk, self.msb_first)

    def skip(self, nbits: int) -> None:
        self.pos += nbits

    def read(self, nbits: int) -> int:
        v = self.peek(nbits)
        self.pos += nbits
        return v


# -----------------------------------------------------------------------------
# bit_packer
# -----------------------------------------------------------------------------
def pack_packet(beats: Sequence[Beat], word_bits: int, msb_first: bool) -> List[Word]:
    """Model of bit_packer for one packet (the last beat carries tlast).

    Returns one (data, last, valid_bits) tuple per output word. Words that are
    not the last have valid_bits == word_bits. The last word of the packet:

    * holds the residue, zero-padded, with valid_bits = number of residue bits;
    * or, if the packet ends exactly on a word boundary and the last beat added
      bits, is that full word with valid_bits == word_bits;
    * or, if the last beat adds no bits and no residue is pending (this includes
      an empty packet), is an extra all-zero word with valid_bits == 0. The
      packer cannot mark an earlier word as last, because that word has already
      left when tlast arrives.
    """
    if not beats:
        raise ValueError("a packet has at least one beat")
    w = word_bits
    bw = BitWriter(w, msb_first)
    for beat in beats[:-1]:
        for length, value in beat:
            bw.write(value, length)
    pos = bw.bit_count % w
    last_bits = sum(length for length, _ in beats[-1])
    for length, value in beats[-1]:
        bw.write(value, length)
    words = bw.words()
    out = [(d, 0, w) for d in words]
    if pos + last_bits == 0:
        out.append((0, 1, 0))                       # terminator word
    else:
        d, _, _ = out[-1]
        out[-1] = (d, 1, bw.last_valid_bits())
    return out


def pack_stream(packets: Sequence[Sequence[Beat]], word_bits: int, msb_first: bool) -> List[Word]:
    """Model of bit_packer for a sequence of packets."""
    out: List[Word] = []
    for p in packets:
        out.extend(pack_packet(p, word_bits, msb_first))
    return out


# -----------------------------------------------------------------------------
# bit_unpacker_fixed
# -----------------------------------------------------------------------------
def unpack_fixed(words: Sequence[Tuple[int, int]], len_beats: Sequence[Tuple[Sequence[int], int]],
                 word_bits: int, msb_first: bool) -> List[Tuple[List[int], int]]:
    """Model of bit_unpacker_fixed.

    words:     (data, last) per input word.
    len_beats: (lengths of the N fields, last) per beat of the length stream.
    Returns (values of the N fields, last) per output beat.

    The block fetches whole words. Once the word that carries tlast has been
    fetched, further bits of the packet read as zero and no word is taken. On
    the last length beat of a packet, any words up to and including the tlast
    word that were not needed are dropped, so the two streams stay in step.
    """
    w = word_bits
    qi = 0                 # next input word
    held: List[int] = []   # unread bits of the current word, stream order
    seen_last = False
    out = []
    for lens, last in len_beats:
        total = sum(lens)
        while len(held) < total:
            if seen_last:
                held.extend([0] * w)
            else:
                data, wl = words[qi]
                qi += 1
                held.extend(int_to_bits(data, w, msb_first))
                seen_last = bool(wl)
        vals = []
        p = 0
        for n in lens:
            vals.append(bits_to_int(held[p:p + n], msb_first))
            p += n
        held = held[total:]
        if last:
            while not seen_last:
                _, wl = words[qi]
                qi += 1
                seen_last = bool(wl)
            seen_last = False
            held = []
        out.append((vals, int(bool(last))))
    return out


def words_consumed_fixed(words: Sequence[Tuple[int, int]],
                         len_beats: Sequence[Tuple[Sequence[int], int]], word_bits: int) -> int:
    """Number of input words bit_unpacker_fixed takes for the given length stream."""
    w = word_bits
    qi = 0
    have = 0
    seen_last = False
    for lens, last in len_beats:
        total = sum(lens)
        while have < total:
            if not seen_last:
                seen_last = bool(words[qi][1])
                qi += 1
            have += w
        have -= total
        if last:
            while not seen_last:
                seen_last = bool(words[qi][1])
                qi += 1
            seen_last = False
            have = 0
    return qi


# -----------------------------------------------------------------------------
# bit_unpacker (peek / consume)
# -----------------------------------------------------------------------------
Consumer = Callable[[int, int, int], int]   # (window, avail, last) -> bits to consume


def split_packets(words: Sequence[Word], word_bits: int, msb_first: bool) -> List[List[int]]:
    """Valid bits of each packet, in stream order."""
    packets, cur = [], []
    for data, last, vbits in words:
        n = vbits if last else word_bits
        cur.extend(int_to_bits(data, word_bits, msb_first)[:n])
        if last:
            packets.append(cur)
            cur = []
    if cur:
        raise ValueError("word stream does not end with tlast")
    return packets


def unpack_peek(words: Sequence[Word], consumer: Consumer, word_bits: int, msb_first: bool,
                peek_bits: int) -> List[Tuple[int, int, int, int]]:
    """Model of bit_unpacker.

    words:    (data, last, valid_bits) per input word.
    consumer: called once per transfer with (window, avail, last) and returns
              the number of bits it uses, 0..avail.
    Returns (window, avail, last, consumed) per transfer.

    window is the next peek_bits bits of the packet, zero-filled past its end.
    avail = min(bits left in the packet, peek_bits) and last = (bits left <=
    peek_bits). A packet ends on the transfer with last set that consumes all
    avail bits; for a packet with no bits this is one transfer of zero bits.
    """
    out = []
    for bits in split_packets(words, word_bits, msb_first):
        p = 0
        while True:
            rem = len(bits) - p
            avail = min(rem, peek_bits)
            last = int(rem <= peek_bits)
            chunk = bits[p:p + peek_bits]
            chunk = chunk + [0] * (peek_bits - len(chunk))
            window = bits_to_int(chunk, msb_first)
            c = consumer(window, avail, last)
            if not 0 <= c <= avail:
                raise ValueError(f"consumer used {c} bits but only {avail} are available")
            out.append((window, avail, last, c))
            p += c
            if last and c == avail:
                break
    return out


def window_field(window: int, nbits: int, peek_bits: int, msb_first: bool) -> int:
    """The first nbits of a peek window as a field value."""
    if msb_first:
        return (window >> (peek_bits - nbits)) & mask(nbits)
    return window & mask(nbits)


class ListConsumer:
    """Consumer that takes a prepared list of lengths, one per transfer."""

    def __init__(self, lengths: Sequence[int]):
        self.lengths = list(lengths)
        self.i = 0

    def __call__(self, window: int, avail: int, last: int) -> int:
        n = self.lengths[self.i]
        self.i += 1
        return n


def prefix_code_consumer(prefix_bits: int, peek_bits: int, msb_first: bool) -> Consumer:
    """Consumer for the test code used by the data-dependent testbench.

    A token is a prefix of prefix_bits bits holding n, then n payload bits. The
    consumer reads n from the window and uses prefix_bits + n bits. An empty
    window (end of an empty packet) uses no bits.
    """
    def consumer(window: int, avail: int, last: int) -> int:
        if avail == 0:
            return 0
        return prefix_bits + window_field(window, prefix_bits, peek_bits, msb_first)
    return consumer


def consume_ops(packets: Sequence[Sequence[Beat]]) -> List[int]:
    """Lengths a list-driven consumer uses to read back packed packets with
    bit_unpacker: every non-empty field in order, or one zero-length transfer
    for a packet that holds no bits."""
    ops: List[int] = []
    for p in packets:
        lens = [length for beat in p for length, _ in beat if length > 0]
        ops.extend(lens if lens else [0])
    return ops
