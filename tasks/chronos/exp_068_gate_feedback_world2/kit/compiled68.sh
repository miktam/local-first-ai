#!/bin/zsh
# exp_068: what follows one compiler's session, the same for every compile. Added 2026-12-05, before the first gate.
#
#   compiled68.sh <document id> <transcript.jsonl> [practice]
#
# 1. kit/take68.py takes the session (model claude-opus-5-5, effort high, the packet named, the whole read).
# 2. kit/build68.py split cuts gate.py and rules.tsv from the answer into runs/compiles/<id>/.
# 3. The gate is run on the two dev cases without labels: does the file load? (harness exit 3 = it does not)
# 4. Only with the word "practice": the gate is run on runs/freeze/practice.json and the score is kept in
#    runs/practice_scores/<id>.json; build68.py failed prints the count by class.
# It never reads test.json, far.json or wave.json. Run from the experiment's folder.
# With RETRY=1 in the environment (added 2026-12-05, before any compile of a revision): the session taken is the
# one fresh compile after a file that did not load. Its packet is runs/packets/compile/<id>_retry.md and its prompt
# runs/private/prompts/compile_<id>_retry.txt; the gate lands in runs/compiles/<id>/ as any other, after the first
# try's files were moved to runs/compiles/<id>/refused/.
# Exit: 0 taken clean and the gate loads; 1 the session is void; 2 unreadable; 3 the gate file does not load.
set -u
id=$1; transcript=$2; practice=${3:-}
pk=$id; [ "${RETRY:-}" = 1 ] && pk=${id}_retry
here=${0:A:h}; exp=${here:h}
out=$exp/runs/compiles/$id
mkdir -p $out
python3.14 -I $here/take68.py take compile $id $transcript --out $out/answer.txt \
  --packet $exp/runs/packets/compile/$pk.md --model claude-opus-5-5 \
  --prompt $exp/runs/private/prompts/compile_$pk.txt --ledger $exp/runs/private/ledger.tsv | tail -1
taken=${pipestatus[1]}
if [ $taken -ne 0 ]; then echo "$id: not taken clean (exit $taken)"; exit $taken; fi
python3.14 -I $here/build68.py split $out $out/answer.txt | grep -v '^rules.tsv' | sed "s/^/$id  /"
if [ ! -s $out/gate.py ]; then echo "$id: NO gate.py section: the file does not load"; exit 3; fi
dev=$(python3.14 -I $here/harness68.py $out/gate.py $exp/runs/freeze/dev.json $exp/runs/freeze/schema.json --no-labels)
loads=$?
if [ $loads -ne 0 ]; then echo "$id: the gate does not load (harness exit $loads): $dev"; exit 3; fi
echo "$id  loads on the dev cases"
if [ "$practice" = practice ]; then
  mkdir -p $exp/runs/practice_scores
  # run from the experiment's folder with relative paths, so that a score file names no path of this machine
  (cd $exp && python3.14 -I kit/harness68.py runs/compiles/$id/gate.py runs/freeze/practice.json runs/freeze/schema.json \
    --json runs/practice_scores/$id.json > /dev/null &&
   python3.14 -I kit/build68.py failed runs/practice_scores/$id.json runs/freeze/practice.json)
fi
exit 0
