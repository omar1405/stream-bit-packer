#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# run_ppa.sh: batch PPA for one repository on a CMC VCAD Linux VM.
#
#   bash ppa/vcad/run_ppa.sh [tools]        tools: any of vivado quartus (default: both)
#
# Reads
#   ppa/files.txt     RTL files, one per line, relative to the repo root
#   ppa/configs.txt   one run per line:  NAME TOP CLK_NS PARAMS
#                     PARAMS = comma-separated NAME=VALUE (decimal) or "-"
# Writes
#   ppa/runs/<NAME>/<tool>/...   tool logs and reports
#   ppa/results/ppa_<tool>.csv   parsed results (scripts/parse_reports.py)
#
# Tool launchers are the CMC /CMC/scripts/*.csh files; override with
#   VIVADO_CSH, QUARTUS_CSH.  Device choices:
#   VIVADO_PART  (default xczu7ev-ffvc1156-2-e, the ZCU104 device)
#   QUARTUS_PART (default: picked from the installed Agilex 3 list)
# -----------------------------------------------------------------------------
set -u
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
KIT=$ROOT/ppa/vcad
TOOLS=${*:-vivado quartus}

VIVADO_CSH=${VIVADO_CSH:-/CMC/scripts/xilinx.vivado.2025.2.csh}
QUARTUS_CSH=${QUARTUS_CSH:-/CMC/scripts/altera.quartuspro.26.1.csh}
export VIVADO_PART=${VIVADO_PART:-xczu7ev-ffvc1156-2-e}
export OMP_NUM_THREADS=2

mkdir -p "$ROOT/ppa/runs" "$ROOT/ppa/results"
FILES=$(grep -v '^\s*#' "$ROOT/ppa/files.txt" | sed '/^\s*$/d' | sed "s|^|$ROOT/|" | tr '\n' ' ')
export PPA_FILES="$FILES"

status() { echo "$(date '+%F %T') $*" | tee -a "$ROOT/ppa/runs/STATUS"; }

grep -v '^\s*#' "$ROOT/ppa/configs.txt" | sed '/^\s*$/d' | while read -r NAME TOP CLK PARAMS; do
    [ "$PARAMS" = "-" ] && PARAMS=""
    export PPA_NAME=$NAME PPA_TOP=$TOP PPA_CLK=$CLK PPA_PARAMS=$PARAMS
    for T in $TOOLS; do
        D=$ROOT/ppa/runs/$NAME/$T
        if [ -f "$D/DONE" ]; then status "skip $NAME $T (done)"; continue; fi
        rm -rf "$D"; mkdir -p "$D"; cd "$D" || exit 1
        status "start $NAME $T"
        case $T in
          vivado)  tcsh -c "source $VIVADO_CSH >& /dev/null; vivado -mode batch -nojournal -nolog -source $KIT/vivado.tcl" > run.log 2>&1 ;;
          quartus) tcsh -c "source $QUARTUS_CSH >& /dev/null; quartus_sh -t $KIT/quartus.tcl" > run.log 2>&1 ;;
        esac
        rc=$?
        echo "$rc" > EXIT
        [ $rc -eq 0 ] && touch DONE
        status "end   $NAME $T rc=$rc"
        cd "$ROOT" || exit 1
    done
done

python3 "$KIT/parse_reports.py" "$ROOT/ppa/runs" "$ROOT/ppa/results" && status "parsed"
status FINISHED
