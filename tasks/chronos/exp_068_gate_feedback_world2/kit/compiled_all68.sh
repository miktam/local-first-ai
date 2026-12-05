#!/bin/zsh
# exp_068: take every compiler's session that has handed back and is not yet in the ledger. Added 2026-12-05,
# while the 32 remaining compiles ran and before any of them was taken.
#
#   compiled_all68.sh <transcripts dir>
#
# kit/pair68.py says which transcript belongs to which packet of runs/packets/compile/. For each packet with
# exactly one session that has handed back and whose transcript's name is not yet in runs/private/ledger.tsv,
# kit/compiled68.sh is run WITHOUT the word practice: the session is taken, the gate is cut and checked for
# loading on the two dev cases, and nothing more. A void also writes its answer, so "already taken" is read from
# the ledger and not from the files. It skips the smoke's packet and any packet named <id>_retry (a retry is taken
# by hand with RETRY=1). A packet with more than one session (a replaced void) is printed and left to a person.
# It never reads practice.json, test.json, far.json or wave.json. Run from the experiment's folder.
set -u
tdir=$1
here=${0:A:h}; exp=${here:h}
ledger=$exp/runs/private/ledger.tsv
python3.14 -I $here/pair68.py $tdir $exp/runs/packets/compile | while read id state rest; do
  case $id in smoke|*_retry) continue;; esac
  if [ "$state" = none ]; then echo "$id  none"; continue; fi
  if [ "$state" = many ]; then echo "$id  many: $rest"; continue; fi
  tr=$rest
  case $tr in *\*) echo "$id  running"; continue;; esac
  if grep -q "	compile	$id	${tr:t}	" $ledger; then continue; fi
  zsh $here/compiled68.sh $id $tr
  echo "$id  exit $?"
done
