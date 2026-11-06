#!/bin/sh
# P11 debugging: show how Superme's memory recall ranks entries for a question, using the backend the window started.
# Usage: scripts/memory-explain.sh "question" [--scope SCOPE] [--tag TAG ...] [--include-superseded]
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
QUESTION=${1:?usage: scripts/memory-explain.sh "question" [--scope SCOPE] [--tag TAG] [--include-superseded]}
shift
exec python3 "$ROOT/scripts/backend.py" --scope desktop run python -m superme --explain "$QUESTION" "$@"
