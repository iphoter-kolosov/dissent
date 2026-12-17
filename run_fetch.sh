#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
REGS_API_KEY="$(cat .secrets/regs_key)"
export REGS_API_KEY
python3 -m dissent.fetch -n "${1:-800}"
python3 -m dissent.build_corpus
