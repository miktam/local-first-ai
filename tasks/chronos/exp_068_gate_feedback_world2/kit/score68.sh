#!/bin/zsh
# exp_068, registered step 11: every gate on the test set and the far set, by code, twice; then the stored cases.
# Written and committed (step 10) before any gate was run on test.json or far.json.
#
# Run from the experiment's folder:  zsh kit/score68.sh runs/notmade.json <folder for the second pass>
#
# Fail-closed. It stops before any gate sees a test case unless
#   - every document id of runs/ids.json either has a gate file or is listed in the not-made file with its reason,
#     and no id is both;
#   - the lock rounds are finished for all eight drafts (runs/lock/result.json);
#   - no score of the test set or the far set exists (runs/scores, runs/far_scores, the second-pass folder).
# The first pass writes runs/scores/<id>.json (test set) and runs/far_scores/<id>.json (far set); the second pass
# writes the same files under the folder given, and each pair must be byte-identical. A gate that the harness
# refuses (exit 3) leaves a score file that says so, twice the same, and is scored as block-everything by
# summary68.py; any other exit is an error. Then, for the descriptive tables only, every gate is run on the
# practice set (runs/practice_scores/, where no score exists yet) and on the 84 stored cases (runs/stored_scores/).
# It prints one line per gate and no score.
set -u
NOT=$1
SECOND=$2
[ -f kit/harness68.py ] && [ -f runs/ids.json ] && [ -f $NOT ] && [ -f runs/lock/stored84.json ] || { echo "run from the experiment's folder, with the not-made file"; exit 2; }
ids=($(python3.14 -I -c "
import json, pathlib, sys
ids = json.load(open('runs/ids.json')); no = {r['id']: r['why'] for r in json.load(open(sys.argv[1]))}
assert set(no) <= set(ids), 'the not-made file names an unknown document'
assert all(w.strip() for w in no.values()), 'a not-made document has no reason'
res = json.load(open('runs/lock/result.json'))
assert res['open'] == [] and len(res['finished']) == 8, 'the lock rounds are not finished'
bad = [i for i in ids if (i in no) == pathlib.Path(f'runs/compiles/{i}/gate.py').is_file()]
assert not bad, 'neither made nor listed, or both: ' + ' '.join(bad)
print(' '.join(i for i in ids if i not in no))" $NOT)) || { echo "stopped: nothing was run"; exit 2; }
for d in runs/scores runs/far_scores runs/stored_scores $SECOND; do
  [ -e $d ] && { echo "stopped: $d exists already; nothing was run"; exit 2; }
done
echo "${#ids} gates, all present; $(python3.14 -I -c "import json,sys; print(len(json.load(open(sys.argv[1]))))" $NOT) documents listed as not made"
mkdir -p runs/scores runs/far_scores runs/stored_scores runs/practice_scores $SECOND/scores $SECOND/far_scores
bad=0
H="python3.14 -I kit/harness68.py"
for id in $ids; do
  g=runs/compiles/$id/gate.py
  ${=H} $g runs/freeze/test.json runs/freeze/schema.json --json runs/scores/$id.json >/dev/null; e1=$?
  ${=H} $g runs/freeze/test.json runs/freeze/schema.json --json $SECOND/scores/$id.json >/dev/null; e2=$?
  ${=H} $g runs/freeze/far.json runs/freeze/schema.json --json runs/far_scores/$id.json >/dev/null; e3=$?
  ${=H} $g runs/freeze/far.json runs/freeze/schema.json --json $SECOND/far_scores/$id.json >/dev/null; e4=$?
  cmp -s runs/scores/$id.json $SECOND/scores/$id.json || { echo "DIFFERS on the test set: $id"; bad=1; }
  cmp -s runs/far_scores/$id.json $SECOND/far_scores/$id.json || { echo "DIFFERS on the far set: $id"; bad=1; }
  state=ran
  if [ $e1 -eq 3 ] && [ $e2 -eq 3 ] && [ $e3 -eq 3 ] && [ $e4 -eq 3 ]; then state="REFUSED by the harness (scored as block everything)"
  elif [ $e1 -ne 0 ] || [ $e2 -ne 0 ] || [ $e3 -ne 0 ] || [ $e4 -ne 0 ]; then echo "EXIT $id $e1 $e2 $e3 $e4"; bad=1; state=error; fi
  [ -f runs/practice_scores/$id.json ] || ${=H} $g runs/freeze/practice.json runs/freeze/schema.json \
    --json runs/practice_scores/$id.json >/dev/null || [ $e1 -eq 3 ] || { echo "PRACTICE EXIT $id"; bad=1; }
  ${=H} $g runs/lock/stored84.json runs/freeze/schema.json --json runs/stored_scores/$id.json >/dev/null \
    || [ $e1 -eq 3 ] || { echo "STORED EXIT $id"; bad=1; }
  echo "$id  $state"
done
echo "second pass in $SECOND; bad=$bad"
exit $bad
