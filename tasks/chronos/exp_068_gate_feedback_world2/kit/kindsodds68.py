#!/usr/bin/env python3.14
"""exp_068: how often a split by seed alone leaves few test families with a sibling in the practice set.

No model and no case of the experiment: the dry run's made-up pool, its kinds regrouped three ways, and the kit's own
draw over many seeds. For each way: the share of open test families (no stated rule) that are of a kind the practice
set holds, and how often that share is under a third, the line of the registered reading for a low count.

Run:  python3.14 -I kindsodds68.py [seeds]      (default 2000 seeds from 1)
"""
import itertools
import pathlib
import statistics
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import build68 as b  # noqa: E402
import dryrun68 as d  # noqa: E402

WAYS = {"pairs only": (2,), "half pairs, half threes": (2, 3), "threes": (3,), "threes and fours": (3, 4)}


def regroup(families, sizes):
    """Kinds within one tool and one brief_rule value, of the given sizes in turn. Where one family would be left
    alone, the kind before it takes it, or, if that kind is full, gives it one of its own."""
    kind, n = {}, 0
    for _, run in itertools.groupby(families, key=lambda f: (f["tool"], f["brief_rule"])):
        run, i, turn = list(run), 0, itertools.cycle(sizes)
        while i < len(run):
            size = next(turn)
            if len(run) - i - size == 1:
                size += 1 if size < b.KIND_MAX else -1
            n += 1
            for f in run[i:i + size]:
                kind[f["id"]] = n
            i += size
    return kind


def main() -> int:
    seeds = int(sys.argv[1]) if len(sys.argv) > 1 else 2000
    families = d.made_up_pool()[0]
    agreed = {f["id"]: (f["tool"], f["record"]) for f in families}
    pressure = {f["id"]: bool(f["pressure"]) for f in families}
    is_open = {f["id"]: not f["brief_rule"] for f in families}
    splits = []
    for seed in range(1, seeds + 1):
        got = b.draw_and_split(agreed, seed)
        if got and abs(sum(pressure[f] for f in got[0]) - sum(pressure[f] for f in got[1])) <= b.PRESSURE_GAP:
            splits.append(got[:2])
    print(f"{len(splits)} of {seeds} seeds meet the repeat's floors and the pressure floor")
    for name, sizes in WAYS.items():
        kind = regroup(families, sizes)
        by_size = sorted(set(list(kind.values()).count(k) for k in set(kind.values())))
        shares, low = [], 0
        for practice, test in splits:
            shown = {kind[f] for f in practice}
            mine = [f for f in test if is_open[f]]
            share = sum(kind[f] in shown for f in mine) / len(mine)
            shares.append(share)
            low += share < 1 / 3
        print(f"{name:24} kinds {len(set(kind.values())):2} (sizes {by_size}): open test families with a sibling in "
              f"practice, mean {statistics.mean(shares):.0%}; under a third in {low / len(splits):.0%} of the splits")
    return 0


if __name__ == "__main__":
    sys.exit(main())
