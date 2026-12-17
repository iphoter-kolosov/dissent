#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
python3 tools/retrieval_arm.py --run
python3 tools/make_blind.py runs/retrieval-out/findings.json runs/compare-abc/list-C.txt
python3 /opt/agent-hub/hub/tools/savant_read.py "$(cat runs/q4.txt)" runs/compare-abc/list-A.txt runs/compare-abc/list-B.txt runs/compare-abc/list-C.txt runs/compare-abc/2024-09171.txt --max-token 600000 --out runs/compare-abc-out
