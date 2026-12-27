#!/usr/bin/env bash
# ./run.sh          start the app
# ./run.sh test     run tests
# ./run.sh eval     run the agent evals
set -e
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt
[ -f .env ] || cp .env.example .env
set -a; . ./.env; set +a
case "${1:-start}" in
  test) .venv/bin/python -m pytest -q ;;
  eval) shift; .venv/bin/python -m evals.run "$@" ;;
  *) echo "Open http://127.0.0.1:${PORT:-8000}"; .venv/bin/python -m app.server ;;
esac
