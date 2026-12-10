#!/usr/bin/env bash
# Run the example global fit through asimov, which does the scheduling, monitoring
# and retrying, instead of gwaith's own run_workflow.sh.
#
# Needs gwaith installed with asimov:  pip install -e ".[asimov]"
#   (until asimov 0.9 is released: pip install "asimov @ git+https://github.com/etive-io/asimov")
#
# Usage: run_with_asimov.sh [PROJECT_DIR] [ROUNDS]
#
#   PROJECT_DIR  where to make the asimov project (default: ./asimov_project)
#   ROUNDS       run fewer (or more) rounds than the configuration says
#
# The fit runs on asimov's local scheduler. Each step runs in its own directory under
# PROJECT_DIR/working/, and reads what the steps it needs wrote there.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
PROJECT="${1:-$HERE/asimov_project}"
ROUNDS="${2:-}"
CONFIGS="$HERE/config_files"

if [[ ! -f "$HERE/example_data/example_data.hdf" ]]; then
    (cd "$HERE" && bash generate_example_data.sh)
fi

if [[ ! -d "$PROJECT/.asimov" ]]; then
    asimov init "gwaith example" --root "$PROJECT"
    (cd "$PROJECT" && asimov configuration update scheduler/type local)
fi

cd "$PROJECT"
cat > globalfit.yaml <<EOF
kind: analysis
name: globalfit
strategy:
  type: round-robin
  config-files:
    - $CONFIGS/workflow.yaml
    - $CONFIGS/central.yaml
    - $CONFIGS/noise.yaml
    - $CONFIGS/offset.yaml
    - $CONFIGS/sine_low.yaml
    - $CONFIGS/sine_high.yaml
    - $CONFIGS/sine_gaussian.yaml
${ROUNDS:+  rounds: $ROUNDS}
EOF

# (Applying again is safe: what exists is left as it is, and only what is new is added.)
asimov apply -f globalfit.yaml
asimov monitor --chain --until-idle --interval 2
