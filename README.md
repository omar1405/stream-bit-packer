# Stream bit packer

[![ci](https://github.com/omar1405/stream-bit-packer/actions/workflows/ci.yml/badge.svg)](https://github.com/omar1405/stream-bit-packer/actions/workflows/ci.yml) ![Verilog-2005](https://img.shields.io/badge/Verilog-2005-blue) ![License: MIT](https://img.shields.io/badge/license-MIT-green)

Streaming variable-length bit packing and unpacking in Verilog: up to `N` fields of 0 to `L` bits go in on every clock and fixed `W`-bit words come out, and two unpackers do the reverse. It is the bit-level back end that a Huffman, Rice or LZ coder needs, and it contains no coding scheme itself.

![Two beats of three fields packed into two 16-bit words](docs/img/worked_example.png)

*Worked example with `N = 3`, `L = 8`, `W = 16`, MSB first. The 21 bits of five fields fill word 0 and the top 5 bits of word 1. The last word is padded with zeros and its valid-bit count is 5.*

## Features

- **`bit_packer`**: `N` fields per clock, each `{len, data}` with `len` from 0 to `L`. W-bit AXI4-Stream out. `tlast` flushes the residue in a zero-padded word with a side-band count of valid bits.
- **`bit_unpacker`**: shows the next `PEEK` bits and takes back the number of bits used in the same clock. For decoders whose code length depends on the data.
- **`bit_unpacker_fixed`**: for lengths that are known in advance. Lengths arrive on their own stream, `N` per beat, and `N` fields leave per beat. Fully pipelined.
- MSB-first or LSB-first bit order by parameter. The internal data path is the same for both; the parameter only reverses wires.
- Full backpressure on every stream, and every output comes from a register.
- The only feedback loops are a log2(`W`)-bit adder and one word multiplexer per block. The barrel shifters are feed-forward and pipelined.
- Plain Verilog-2005 with no vendor primitives. Lint-clean under Verilator `-Wall`.
- A bit-exact Python model, and a self-checking regression of 240 simulations that compares every RTL transfer with it.

## How it works

### bit_packer

![bit_packer pipeline](docs/img/architecture.png)

A beat is `N` fields. Field 0 goes into the stream first. The pipeline never stalls inside; it has five stages.

1. **S1, prefix sum.** Each field is masked to its length, so data bits above `len` do not matter. A Sklansky prefix network adds the lengths: the running sums are the bit offsets of the fields and the last sum is the bit count of the beat.
2. **S2, barrel merge.** Every field is shifted to its offset and all fields are ORed into one chunk of `N*L` bits. The shift is split in two clocks. The first is a fine shift by the low `ceil(log2(L))` bits of the offset. The second places the result at a block position with a decoded AND-OR plane, so there is no second multiplexer tree.
3. **S3, place.** The chunk is shifted by `pos`, the number of bits already waiting in the current word (0 to `W-1`).
4. **S4, emit.** The residue of the previous beats is ORed in. All complete words leave as one group, and the incomplete top word becomes the new residue. On `tlast` the residue leaves too.
5. **S5, serializer.** A small FIFO stores the groups and sends one word per clock.

**More than one word per clock.** A beat with `N*L` bits on top of a residue of `W-1` bits can complete several words. S4 therefore works on `K = ceil((N*L + W - 1) / W)` words at once, and the serializer turns the groups of 1 to `K` words into a plain `W`-bit stream. The other option, limiting a beat to `W` bits, would push the problem to the user and waste clocks on short fields. With the serializer the packer takes a beat on every clock as long as the average beat is not above `W` bits, and it absorbs bursts. When the input offers more than `W` bits per clock for long, the output runs at one word per clock without gaps and `s_tready` throttles the input. Both cases are checked in the regression.

**Backpressure.** `s_tready` is a register that is high while the group FIFO is below a threshold. The threshold leaves room for the beats that are already in the pipeline, so no stage needs a stall input.

**Bit order.** Inside, the stream is LSB-first: bit 0 of the chunk is the first bit. For `MSB_FIRST = 1` each field is bit-reversed at the input and each word is bit-reversed at the output. A reversed field sits at the top of its `L`-bit slot, so it is shifted by the sum of the lengths up to and including its own, and the merged vector is read `L` bits higher. This costs no extra shifter stage.

### bit_unpacker and bit_unpacker_fixed

![The two unpackers](docs/img/unpackers.png)

**`bit_unpacker`** keeps a bit buffer `win` with the next bit at `win[0]`. A new word is ORed in at bit `cnt`, and the result is shifted right by `consume_len`:

```
win <= (win | (word << cnt)) >> consume_len
cnt <= cnt + bits_in_word - consume_len
```

The decision to take a word uses only registers (`cnt <= 2*PEEK`), so it never depends on the consumer. The window is shown only when the block knows what follows it: more than `PEEK` bits are buffered, or the last word of the packet is in. This makes `peek_avail` and `peek_last` depend on the stream alone and not on the arrival time of the words.

**`bit_unpacker_fixed`** is the mirror of the packer. Prefix sums give the field offsets (L1), a position register gives the start bit and the number of new words the beat needs (L2), a gather stage fetches those words (G), the held word of the previous beat is put in front (X1), the view is shifted right by the start bit (X2), and `barrel_split` cuts the fields out with the same fine and coarse split as `barrel_merge` (S). From G on the pipeline never stalls. G waits while the output FIFO is above its threshold.

### Where the critical loops are

| Block | Loop | Logic inside the loop | How it stays short |
|---|---|---|---|
| `bit_packer` | stream position `pos` | one log2(`W`)-bit adder | `W` is a power of two, so the modulo is free. The shift by `pos` is done one stage later, outside the loop. |
| `bit_packer` | residue register | one OR and a (`K`+1)-to-1 word multiplexer | The chunk is already in place when it meets the residue. The multiplexer select comes from a register. |
| `bit_unpacker` | window to consumer to window | the consumer's own logic, then one barrel shifter of 0 to `PEEK` positions | The refill position does not depend on `consume_len`: the word is added at `cnt` first and the sum is shifted after. |
| `bit_unpacker` | bit count `cnt` | one subtractor and a compare with `PEEK` | The term `cnt + bits_in_word` comes from registers. |
| `bit_unpacker_fixed` | stream position | one log2(`W`)-bit adder | As in the packer. |
| `bit_unpacker_fixed` | held word | one word multiplexer | The fetched words sit in fixed slots, so the held word is a slot select. |

The longest path that is not a loop is in `bit_unpacker`: from the count register through the refill shifter (`word << cnt`), the OR, and the consume shifter. It does not pass through the consumer. In the other two blocks no stage has more than one barrel shifter.

## Interface and parameters

All streams follow the AXI4-Stream rules: a transfer happens when valid and ready are both high, valid does not depend on ready, and data is stable while valid waits. Reset `rst` is synchronous and active high.

### Packets and the last word

`tlast` on the input of the packer ends a packet. The packer then starts the next packet at bit 0 of a new word. The last word of a packet has `m_tlast` set and `m_tvbits` tells how many of its bits are valid:

| Case | Last word | `m_tvbits` |
|---|---|---|
| The packet does not end on a word boundary | residue, zero-padded | 1 to `W-1` |
| The packet ends on a word boundary and the `tlast` beat adds bits | the full word | `W` |
| The `tlast` beat adds no bits and no residue is pending (this includes an empty packet) | an extra all-zero word | 0 |

The third case exists because the word before it has already left when `tlast` arrives. On words that are not last, `m_tvbits` is `W`. Both unpackers understand all three cases.

### bit_packer

| Parameter | Default | Description |
|---|---|---|
| `N` | 4 | Fields per beat, 1 or more. |
| `L` | 16 | Largest field length in bits, 1 or more. |
| `W` | 32 | Output word width. Power of two, 2 or more. |
| `MSB_FIRST` | 1 | 1: first bit of the stream is the MSB of the first word, fields go MSB first. 0: first bit is bit 0, fields go LSB first. |
| `MERGE_PIPE` | 1 | 1: two-clock barrel merge. 0: one clock, for small `N*L`. |
| `FIFO_AW` | 4 | log2 of the group FIFO depth, 4 or more. |

| Port | Direction | Width | Description |
|---|---|---|---|
| `clk`, `rst` | in | 1 | Clock, synchronous reset. |
| `s_tdata` | in | `N*L` | Field `i` at `[i*L +: L]`, right-aligned. Bits above its length are ignored. |
| `s_tlen` | in | `N*LW` | Length of field `i` at `[i*LW +: LW]`, `LW = $clog2(L+1)`. 0 means absent. Values above `L` are not allowed. |
| `s_tvalid`, `s_tready` | in, out | 1 | Input handshake. |
| `s_tlast` | in | 1 | Last beat of a packet. |
| `m_tdata` | out | `W` | Packed word. |
| `m_tvalid`, `m_tready` | out, in | 1 | Output handshake. |
| `m_tlast` | out | 1 | Last word of a packet. |
| `m_tvbits` | out | `$clog2(W)+1` | Valid bits in this word, see the table above. |

### bit_unpacker

| Parameter | Default | Description |
|---|---|---|
| `W` | 32 | Input word width. Power of two, 2 or more. |
| `PEEK` | 16 | Window width and largest `consume_len`, 1 or more. |
| `MSB_FIRST` | 1 | Bit order, as in the packer. |

| Port | Direction | Width | Description |
|---|---|---|---|
| `clk`, `rst` | in | 1 | Clock, synchronous reset. |
| `s_tdata`, `s_tvalid`, `s_tready`, `s_tlast` | | | Word stream in. |
| `s_tvbits` | in | `$clog2(W)+1` | With `s_tlast`: valid bits of the last word, 0 to `W`. Bits above that are ignored. Not used on other words. |
| `peek_valid` | out | 1 | The window is usable. |
| `peek_data` | out | `PEEK` | Next bits of the packet. `MSB_FIRST = 1`: the next bit is `peek_data[PEEK-1]`. `MSB_FIRST = 0`: the next bit is `peek_data[0]`. Bits past the end of the packet are zero. |
| `peek_avail` | out | `$clog2(PEEK+1)` | Valid bits in the window: min(bits left in the packet, `PEEK`). |
| `peek_last` | out | 1 | The window holds the end of the packet (bits left <= `PEEK`). |
| `consume_en` | in | 1 | With `peek_valid`: take `consume_len` bits. May depend on `peek_data` in the same clock. |
| `consume_len` | in | `$clog2(PEEK+1)` | Bits to take, 0 to `peek_avail`. |

A packet ends on the transfer that has `peek_last` set and takes all `peek_avail` bits. A packet without bits ends on one transfer of 0 bits. The window does not change until it is consumed.

### bit_unpacker_fixed

| Parameter | Default | Description |
|---|---|---|
| `N`, `L`, `W`, `MSB_FIRST` | 4, 16, 32, 1 | As in the packer. |
| `SPLIT_PIPE` | 1 | 1: two-clock barrel split. 0: one clock. |
| `FIFO_AW` | 4 | log2 of the output FIFO depth, 4 or more. |

| Port | Direction | Width | Description |
|---|---|---|---|
| `clk`, `rst` | in | 1 | Clock, synchronous reset. |
| `s_tdata`, `s_tvalid`, `s_tready`, `s_tlast` | | | Word stream in. The valid-bit count is not needed. |
| `l_tlen` | in | `N*LW` | Lengths of the `N` fields of a beat. |
| `l_tvalid`, `l_tready`, `l_tlast` | | 1 | Length stream handshake; `l_tlast` on the last beat of a packet. |
| `m_tdata` | out | `N*L` | Field `i` at `[i*L +: L]`, right-aligned, zero above its length. |
| `m_tlen` | out | `N*LW` | The lengths of this beat, copied through. |
| `m_tvalid`, `m_tready`, `m_tlast` | | 1 | Output handshake; `m_tlast` follows `l_tlast`. |

The block fetches whole words. On the beat with `l_tlast` it drops the words of the packet that it did not need, up to and including the `s_tlast` word, so padding and the all-zero last word are skipped. If the length stream asks for more bits than the packet holds, the missing bits read as zero. The number of fields per beat does not have to match the packer.

### Example

```verilog
bit_packer #(.N(4), .L(16), .W(64), .MSB_FIRST(1)) u_pack (
    .clk(clk), .rst(rst),
    .s_tdata(code_bits), .s_tlen(code_len), .s_tvalid(code_valid), .s_tready(code_ready),
    .s_tlast(code_last),
    .m_tdata(word), .m_tvalid(word_valid), .m_tready(word_ready),
    .m_tlast(word_last), .m_tvbits(word_vbits)
);

bit_unpacker #(.W(64), .PEEK(16), .MSB_FIRST(1)) u_unpack (
    .clk(clk), .rst(rst),
    .s_tdata(word), .s_tvalid(word_valid), .s_tready(word_ready),
    .s_tlast(word_last), .s_tvbits(word_vbits),
    .peek_data(window), .peek_valid(window_valid), .peek_avail(window_bits),
    .peek_last(window_last),
    .consume_len(symbol_len),      // from your decoder, same clock
    .consume_en(symbol_taken)
);
```

## Performance

These numbers follow from the design and are checked in simulation. They are cycle counts, not timing results.

### Latency

| Block | From | To | Clocks |
|---|---|---|---|
| `bit_packer` | beat accepted | `m_tvalid` of the first word it completes | 6 + `MERGE_PIPE` |
| `bit_unpacker` | word accepted (empty buffer, `W > PEEK`) | `peek_valid` | 2 |
| `bit_unpacker_fixed` | length beat accepted (words waiting) | `m_tvalid` of its fields | 9 + `SPLIT_PIPE` |

### Throughput

| Block | Sustained rate with the other side always ready |
|---|---|
| `bit_packer`, `N*L <= W` | `N` fields per clock, up to `N*L` bits per clock. `s_tready` never drops. |
| `bit_packer`, `N*L > W` | `N` fields per clock while the average beat is at most `W` bits. Above that the output carries `W` bits per clock with no idle cycle and the input gets `W / (bits per beat)` beats per clock. |
| `bit_unpacker`, `W >= PEEK` | up to `PEEK` bits per clock; the window stays valid on every clock inside a packet. `ceil((PEEK+1)/W)` idle clocks between packets. |
| `bit_unpacker`, `W < PEEK` | limited by the input: `W` bits per clock. |
| `bit_unpacker_fixed`, `N*L <= W` | `N` fields per clock. One extra clock for each all-zero last word. |
| `bit_unpacker_fixed`, `N*L > W` | a beat that needs `k` new words takes `k` clocks, so at most `W` bits per clock. |

For the PPA configurations of this repository:

| Configuration | Bits per clock, peak | Bits per clock, sustained |
|---|--:|--:|
| `bit_packer` `N=1, L=16, W=32` | 16 | 16 |
| `bit_packer` `N=2, L=16, W=32` | 32 | 32 |
| `bit_packer` `N=4, L=16, W=64` | 64 | 64 |
| `bit_packer` `N=8, L=16, W=64` | 128 | 64 |
| `bit_packer` `N=4, L=32, W=64` | 128 | 64 |
| `bit_unpacker` `W=64, PEEK=16` | 16 | 16 |
| `bit_unpacker` `W=64, PEEK=32` | 32 | 32 |
| `bit_unpacker_fixed` `N=4, L=16, W=64` | 64 | 64 |

![Measured packer throughput](docs/img/throughput.png)

*RTL simulation of `bit_packer` with `N = 4`, `L = 16` and the sink always ready. All four fields of a beat have the same length, from 1 to 16 bits. The packer accepts every offered bit until the offered rate reaches `W` bits per clock, then the output is the limit. The points there sit slightly above `W` because the run of 400 beats is timed up to the last accepted beat, when the packer still holds some bits.*

## PPA

FPGA place-and-route results for the configurations in [`ppa/configs.txt`](ppa/configs.txt), produced by the scripts in [`ppa/`](ppa/). The table shows n/a until the runs are done. `make synth` runs a quick Yosys `synth_xilinx` check of the same configurations: all eight elaborate, the FIFOs map to LUT RAM, and no block RAM or DSP block is used.

<!-- PPA-TABLE:BEGIN -->
| Config | Parameters | LUT | FF | BRAM | DSP | Fmax (MHz) | Dynamic power (mW) |
|---|---|--:|--:|--:|--:|--:|--:|
| `pack_n1_l16_w32` | N=1, L=16, W=32 | 254 (36 as RAM) | 377 | 0 | 0 | 655 | 15 |
| `pack_n2_l16_w32` | N=2, L=16, W=32 | 419 (44 as RAM) | 512 | 0 | 0 | 632 | 27 |
| `pack_n4_l16_w64` | N=4, L=16, W=64 | 932 (80 as RAM) | 957 | 0 | 0 | 592 | 59 |
| `pack_n8_l16_w64` | N=8, L=16, W=64 | 1,829 (116 as RAM) | 1,516 | 0 | 0 | 507 | 129 |
| `pack_n4_l32_w64` | N=4, L=32, W=64 | 1,655 (116 as RAM) | 1,476 | 0 | 0 | 546 | 118 |
| `peek16_w64` | W=64, PEEK=16 | 801 (42 as RAM) | 192 | 0 | 0 | 433 | 52 |
| `peek32_w64` | W=64, PEEK=32 | 1,091 (42 as RAM) | 226 | 0 | 0 | 407 | 41 |
| `fixed_n4_l16_w64` | N=4, L=16, W=64 | 883 (131 as RAM) | 1,156 | 0 | 0 | 522 | 55 |

- **Vivado**: Vivado 2025.2, part `xczu7ev-ffvc1156-2-e` (ZCU104), out-of-context, placed and routed. Fmax is the lowest of three limits: the worst logic path, 1 / (clock period − WNS); the minimum clock period of the cells used, from the pulse-width checks of the timing report (637 MHz for a RAMB36, 600 MHz for an UltraRAM); and the 775 MHz limit of the clock buffer (DS925, speed grade -2), which an out-of-context run does not contain. BRAM counts RAMB36 tiles (a RAMB18 is 0.5); UltraRAM blocks are listed beside it.
- **Dynamic power** is Vivado's vectorless estimate at the constrained clock, so compare it between configurations, not against measurements.
- n/a means the run is missing or failed. Raw tool reports are not committed; the parsed CSV files are in [`ppa/results/`](ppa/results/).
<!-- PPA-TABLE:END -->

![LUTs, flip-flops and Fmax per configuration](docs/img/ppa.png)

The packer's logic grows with the number of lanes and with the field width, because the prefix sum and the merge shifter both grow. Every packer configuration closes timing above 500 MHz (507 to 655 MHz). The variable-length unpacker is slower (407 to 433 MHz) because its window must move by the consumed length within one clock to deliver a symbol every clock, so a barrel shifter sits between the consume input and the window register.

## Verification

`scripts/run_tests.py` generates the vectors, runs the testbenches in [`tb/`](tb/) with Icarus Verilog, and compares every transfer of the RTL with the Python model in [`model/bitstream.py`](model/bitstream.py): data, `tlast`, valid-bit counts, peek windows, `peek_avail` and `peek_last`. The round-trip tests also check that the unpacked fields equal the fields that went in. Input gaps and output stalls are random and seeded.

| Group | Simulations | What it covers |
|---|--:|---|
| Round trip, parameter grid | 96 | packer into both unpackers for every `N` in {1, 2, 4, 8}, `L` in {8, 16, 32}, `W` in {8, 16, 32, 64}, MSB-first and LSB-first. Random lengths, many absent fields, all-maximum lengths, single-bit fields, empty beats and empty packets. |
| Round trip, corners | 28 | `N = 1, L = 1, W = 2`; odd sizes such as `N = 3, L = 12` and `N = 5, L = 7`; `L = 64, W = 128`; `W = 256`; `PEEK` larger than `L`; `MERGE_PIPE = 0` and `SPLIT_PIPE = 0`. |
| Round trip, stall extremes | 8 | no stalls, 85 % input gaps, 85 % output stalls, both at 70 %. |
| `tlast` on every position | 8 | packets that end on each of the `W` bit positions, once with the last bits in the `tlast` beat and once with an empty `tlast` beat. |
| Exhaustive small case | 4 | `N = 2, L = 3, W = 4`: all 4 start positions x 16 length pairs x 64 data pairs, through all three blocks. |
| Packer throughput | 43 | `s_tready` never drops for `N*L <= W` and for two-word bursts; one word per clock with no idle cycle when saturated; exact latency. |
| `bit_unpacker_fixed` alone | 22 | lengths regrouped to another `N`, packets shorter and longer than the length stream asks for, one beat per clock, exact latency. |
| `bit_unpacker` alone | 31 | a consumer that decodes its length from the window in the same clock, random padding in the last word, `W < PEEK`, odd `PEEK`, `PEEK` bits per clock with no idle cycle, exact latency. |

That is **240 simulations, all passing**, with about 96,000 beats, 293,000 fields, 104,000 words and 144,000 peek transfers compared. `pytest` adds 59 tests of the model alone. `scripts/mutation_check.py` puts 21 deliberate bugs into copies of the RTL, one at a time, and the quick regression fails on every one. CI runs the lint, the model tests and the full regression on every push.

What is not tested:

- The design has only been simulated. It has not been run on an FPGA board, and there is no gate-level or post-route simulation.
- Illegal inputs are not handled: a length above `L`, `consume_len` above `peek_avail`, or a `W` that is not a power of two. The testbenches and a simulation-only check in the RTL report the last two.
- Reset in the middle of a packet, and `FIFO_AW` values other than the default, are not covered by the regression.

## Running it

You need Python 3.10 or later with `matplotlib` and `pytest`, [Icarus Verilog](https://github.com/steveicarus/iverilog) 12 or later, and [Verilator](https://www.veripool.org/verilator/) 5 for the lint. The [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build) has the simulator, the linter and Yosys.

```bash
git clone https://github.com/omar1405/stream-bit-packer.git
cd stream-bit-packer
pip install matplotlib pytest
make lint test            # lint, model tests, full regression
make quick                # short subset, under a minute
```

Other targets:

```bash
python scripts/run_tests.py -k pk_thru     # only the tests whose name contains "pk_thru"
python scripts/run_tests.py --list         # print the test names
python scripts/mutation_check.py           # the regression must fail on 21 broken copies of the RTL
make synth                                 # Yosys synth_xilinx check of the PPA configurations
make figures                               # redraw docs/img (the throughput figure runs the RTL)
```

On Windows, run the scripts directly or use `make PY=python`.

The model can also be used alone:

```python
import sys; sys.path.insert(0, "model")
import bitstream as M

beats = [[(3, 0b101), (0, 0), (7, 0b1011010)],        # beat 0: (length, data) per field
         [(6, 0b110011), (5, 0b00001), (0, 0)]]       # beat 1, tlast
M.pack_packet(beats, word_bits=16, msb_first=True)
# [(0xB6B3, 0, 16), (0x0800, 1, 5)]   (data, last, valid bits)
```

## Repository layout

```
rtl/        bit_packer, bit_unpacker, bit_unpacker_fixed and their helpers
            (prefix_sum, barrel_merge, barrel_split, sync_fifo, word_serializer)
model/      bit-exact Python model: BitWriter, BitReader and the three blocks
tb/         self-checking testbenches (read and write hex files)
scripts/    regression, mutation check, synthesis check, figures, PPA report
tests/      pytest tests of the model
ppa/        Vivado and Quartus scripts, configurations, parsed results
docs/img/   figures used in this README
```

## References

- ARM, *AMBA 4 AXI4-Stream Protocol Specification*, ARM IHI 0051A, 2010. The handshake used on every stream.
- J. Sklansky, "Conditional-sum addition logic," *IRE Transactions on Electronic Computers*, vol. EC-9, no. 2, pp. 226-231, 1960. The parallel-prefix structure used in `prefix_sum`.
- D. A. Huffman, "A method for the construction of minimum-redundancy codes," *Proceedings of the IRE*, vol. 40, no. 9, pp. 1098-1101, 1952. A typical source of variable-length fields.
- P. Deutsch, *DEFLATE Compressed Data Format Specification version 1.3*, RFC 1951, 1996. An example of a format that packs LSB first.
- ITU-T Recommendation T.81, *Digital compression and coding of continuous-tone still images*, 1992. An example of a format that packs MSB first.

## License

MIT. See [LICENSE](LICENSE).

---

Omar Elsayed · [omarelsayed1.com](https://omarelsayed1.com)
