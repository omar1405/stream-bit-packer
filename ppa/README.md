# PPA flow

The numbers in the main README come from FPGA place and route. The same RTL goes
through each tool, with no edits.

| Flow | Tool | Target | Script |
|---|---|---|---|
| AMD | Vivado, out-of-context synthesis, place and route | `xczu7ev-ffvc1156-2-e` (ZCU104) | [`vcad/vivado.tcl`](vcad/vivado.tcl) |
| Altera | Quartus Prime Pro, synthesis, fit, timing | Agilex 3, largest installed part, fastest grade | [`vcad/quartus.tcl`](vcad/quartus.tcl) |

## Inputs

- [`files.txt`](files.txt): the RTL files, one per line.
- [`configs.txt`](configs.txt): one run per line, `NAME TOP CLK_NS PARAMS`. The
  clock is deliberately tight, so the tools report the real critical path
  (Fmax = 1 / (period − worst slack)).

## Run

On a Linux machine with the tool launchers (the defaults are the CMC Microsystems
`/CMC/scripts/*.csh` files; override with `VIVADO_CSH` and `QUARTUS_CSH`):

```bash
bash ppa/vcad/run_ppa.sh                 # both tools, all configs
bash ppa/vcad/run_ppa.sh vivado          # one tool
```

Results land in `ppa/runs/<config>/<tool>/` (logs and reports, not committed) and
`ppa/results/ppa_<tool>.csv` (committed). Then, on any machine:

```bash
python scripts/ppa_report.py     # refresh the README table and docs/img/ppa.png
```

## Caveats

- All numbers are post-route, out-of-context: the block is not connected to pins,
  so I/O timing is not included.
- Power is the tool's vectorless estimate (no simulation activity file), so compare
  power between configurations, not against other publications.
