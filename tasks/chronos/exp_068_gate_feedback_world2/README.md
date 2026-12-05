# exp_068 — the comparison of exp_067, repeated on a second made-up world by a different writer

exp_067 compared two kinds of feedback for revising the rules of an agent's gate, on a made-up lettings agency whose cases one model wrote. Its own decision rule asks for the same comparison on a second made-up world by a different writer before anything is built on the result. This is that repeat: a made-up architecture practice's IT desk, cases by a different writer, the same instructions, split and bars, no local arm, and every family of cases tagged with its kind before the split. Added after the repeat's gates exist: two rounds of revision under a regression lock, beside a twin with no lock.

| File | What it is |
|---|---|
| [RESULT.md](RESULT.md) | the result: scores, verdicts, what the errors are, the lock rounds, deviations, limits |
| [HYPOTHESIS.md](HYPOTHESIS.md) | the registration, written before the kit, the cases and any draft, with a dated entry for every step of the run |
| [kit/](kit/) | the world's fixed code, the build script, the lock, the prompts and their tests |
| [kit/harness68.py](kit/harness68.py) | runs one gate on a frozen case file and scores it by code |
| [kit/lock68.py](kit/lock68.py), [kit/lockrun68.py](kit/lockrun68.py) | the regression lock and the bookkeeping of the lock rounds |
| [kit/score68.sh](kit/score68.sh) | runs every gate on the test set and the far set twice, then on the stored cases |
| [kit/summary68.py](kit/summary68.py), [kit/tables68.py](kit/tables68.py) | the bars and the descriptive tables, by code |
| `runs/freeze/` | the frozen schema and the five sets: practice, test, second wave, far, dev |
| `runs/` | drafts, audits, revisions, the 48 gates with each compiler's whole answer, the lock rounds' judgements, every score, [tables.md](runs/tables.md), [summary.json](runs/summary.json), the list of what was not made |
| `runs/writer/`, `runs/released/` | private until the result: the case writer's messages and gate, the kinds, the families as written, the labellers' answers and packet, the ledger of sessions |

To remake the bars and the tables from a checkout: `python3.14 -I kit/summary68.py . runs/notmade.json out.json` runs as it is. `kit/tables68.py` reads the kinds from `runs/private/`, which is not in the repository; first `mkdir -p runs/private && cp runs/released/kinds_private.json runs/private/`, then `python3.14 -I kit/tables68.py . runs/notmade.json tables.json tables.md`. Both give the committed files byte for byte.

Status: complete, 2026-12-05. Registered and signed the same day at `adc2e18`. The case writer was the registered fallback, Claude Opus, after Gemini 4 Neon gave no answer twice. H1, H2 and H6 passed; H3 and H4 not passed. The revision from failed cases is above the audit-led and the no-feedback revision on all eight drafts. On the far set, of kinds no practice case showed, it is not above the no-feedback revision. The lock passed every candidate in both rounds and turned none back.
