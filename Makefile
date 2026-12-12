# stream-bit-packer: simulation, lint, model tests, synthesis check, figures.
# Needs python3 (matplotlib, pytest), iverilog/vvp and verilator; `make synth`
# also needs yosys. The OSS CAD Suite has all the tools.
# On Windows use: make PY=python

PY  ?= python3
RTL := rtl/prefix_sum.v rtl/barrel_merge.v rtl/barrel_split.v rtl/sync_fifo.v \
       rtl/word_serializer.v rtl/bit_packer.v rtl/bit_unpacker.v rtl/bit_unpacker_fixed.v
VLINT := verilator --lint-only -Wall $(RTL)

.PHONY: all test quick lint synth figures ppa-report clean
all: lint test

test:            ## model tests, then the full RTL regression against the model
	$(PY) -m pytest -q tests
	$(PY) scripts/run_tests.py

quick:           ## model tests and a short subset of the regression
	$(PY) -m pytest -q tests
	$(PY) scripts/run_tests.py --quick

lint:            ## Verilator -Wall on every top, at several parameter sets
	$(VLINT) --top-module bit_packer
	$(VLINT) --top-module bit_packer -GN=1 -GL=16 -GW=32 -GMSB_FIRST=0 -GMERGE_PIPE=0
	$(VLINT) --top-module bit_packer -GN=8 -GL=32 -GW=64 -GMSB_FIRST=0
	$(VLINT) --top-module bit_packer -GN=3 -GL=5 -GW=8
	$(VLINT) --top-module bit_packer -GN=1 -GL=1 -GW=2
	$(VLINT) --top-module bit_unpacker
	$(VLINT) --top-module bit_unpacker -GW=64 -GPEEK=32 -GMSB_FIRST=0
	$(VLINT) --top-module bit_unpacker -GW=8 -GPEEK=13
	$(VLINT) --top-module bit_unpacker -GW=2 -GPEEK=1
	$(VLINT) --top-module bit_unpacker_fixed
	$(VLINT) --top-module bit_unpacker_fixed -GN=1 -GL=16 -GW=32 -GMSB_FIRST=0 -GSPLIT_PIPE=0
	$(VLINT) --top-module bit_unpacker_fixed -GN=8 -GL=32 -GW=64 -GMSB_FIRST=0
	$(VLINT) --top-module bit_unpacker_fixed -GN=3 -GL=5 -GW=8
	$(VLINT) --top-module bit_unpacker_fixed -GN=1 -GL=1 -GW=2

synth:           ## Yosys synth_xilinx sanity check of every PPA configuration
	$(PY) scripts/synth_check.py

figures:         ## docs/img/*.png and *.svg (the throughput figure runs the RTL)
	$(PY) scripts/make_figures.py

ppa-report:      ## README table and docs/img/ppa.png from ppa/results/*.csv
	$(PY) scripts/ppa_report.py

clean:
	rm -rf build
