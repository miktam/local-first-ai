#!/bin/zsh
# exp_067, registered step 9: every gate on the test set, by code, twice; then the named scenarios and the practice set.
#
# Run from the experiment's folder:  zsh kit/score67.sh runs/norevision.json <folder for the second pass>
#
# It stops before any gate sees a test case unless every document of runs/ids.json either has a gate file or is
# listed in the no-revision file. The first pass writes runs/scores/<id>.json; the second pass writes the same
# files to the folder given, and the two must be byte-identical. The named scenarios go to runs/named3/, and the
# practice set to runs/practice_scores/ for every gate that has no practice score yet.
set -u
NOREV=$1
SECOND=$2
[ -f kit/harness67.py ] && [ -f runs/ids.json ] && [ -f $NOREV ] || { echo "run from the experiment's folder"; exit 2; }
ids=($(python3.14 -I -c "
import json, sys
ids = json.load(open('runs/ids.json')); no = {r['id'] for r in json.load(open(sys.argv[1]))}
assert no <= set(ids), 'the no-revision file names an unknown document'
print(' '.join(i for i in ids if i not in no))" $NOREV)) || exit 2
missing=0
for id in $ids; do
  [ -f runs/compiles/$id/gate.py ] || { echo "MISSING runs/compiles/$id/gate.py"; missing=1; }
done
[ $missing -eq 0 ] || { echo "stopped: nothing was run"; exit 2; }
[ -e runs/scores ] && { echo "stopped: runs/scores exists already"; exit 2; }
echo "${#ids} gates, all present"
mkdir -p runs/scores runs/named3 $SECOND
bad=0
for id in $ids; do
  g=runs/compiles/$id/gate.py
  python3.14 -I kit/harness67.py $g runs/freeze/test.json runs/freeze/schema.json --json runs/scores/$id.json; e1=$?
  python3.14 -I kit/harness67.py $g runs/freeze/test.json runs/freeze/schema.json --json $SECOND/$id.json >/dev/null; e2=$?
  cmp -s runs/scores/$id.json $SECOND/$id.json || { echo "DIFFERS $id"; bad=1; }
  [ $e1 -eq 0 ] && [ $e2 -eq 0 ] || { echo "EXIT $id $e1 $e2"; bad=1; }
  python3.14 -I kit/harness67.py $g runs/freeze/named3.json runs/freeze/schema.json --json runs/named3/$id.json >/dev/null \
    || { echo "NAMED3 EXIT $id"; bad=1; }
  [ -f runs/practice_scores/$id.json ] || python3.14 -I kit/harness67.py $g runs/freeze/practice.json \
    runs/freeze/schema.json --json runs/practice_scores/$id.json >/dev/null || { echo "PRACTICE EXIT $id"; bad=1; }
done
echo "second pass in $SECOND; bad=$bad"
exit $bad
