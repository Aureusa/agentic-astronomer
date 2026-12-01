#!/usr/bin/env bash
# Submit an eval run to Slurm: one preparation job, then one job per case (after it).
#   evals/submit.sh <run_dir> [model] [cases...]
#   EVAL_SKILLS=1: install the skills; EVAL_PLAIN=1: baseline without MCP server and skills
set -eo pipefail
REPO=$(cd "$(dirname "$0")/.." && pwd)
RUN=$(realpath -m "$1"); MODEL=${2:-claude-sonnet-5-5}; shift 2 || shift $#
CASES=${*:-"A1 A2 A3 A4 A5 B1 B2 C1 C2 C3 C4 C5 D1 D2 D3 X1 Z1 P1 P2"}
PARTITION=${EVAL_PARTITION:-cpu-short}
mkdir -p "$RUN/logs"
ENV="module load Python/3.12.3-GCCcore-13.3.0 >/dev/null 2>&1; source $REPO/.venv/bin/activate; cd $REPO"
DEP=()
if [ ! -f "$RUN/ground_truth.json" ]; then
  PREP=$(sbatch --parsable -p "$PARTITION" -t 00:30:00 -c 2 --mem 4G --job-name ev-prep \
         --output "$RUN/logs/prepare.log" --wrap "$ENV; python evals/prepare.py $RUN")
  echo "prepare: $PREP"; DEP=(--dependency=afterok:"$PREP")
fi
for c in $CASES; do
  id=$(sbatch --parsable -p "$PARTITION" -t 02:00:00 -c 4 --mem 8G --job-name "ev-$c" \
       "${DEP[@]}" --output "$RUN/logs/$c.log" \
       --wrap "$ENV; python evals/run_case.py $RUN $c --model $MODEL ${EVAL_SKILLS:+--skills} ${EVAL_PLAIN:+--plain}")
  echo "$c: $id"
done
