# exp_067 — a gate revised from its failed cases, against a gate revised from an audit

exp_066 had a second model audit gate rules, and no audit improved a gate. Two explanations fit: the auditor could not see what the world records, or an audit adds no fact that a list of wrongly decided cases would add. This experiment separates them on the same made-up lettings agency, now with approval tokens, a history of the agent's calls and a send log. Eight drafts each go through five conditions: unrevised, revised with no feedback, revised from the practice cases its gate decided wrong, revised from an audit, and revised from the same failed cases by a local model. Every document is compiled to a gate in Python and scored by code on a test set that nobody who writes or revises a rule sees.

| File | What it is |
|---|---|
| [RESULT.md](RESULT.md) | the result: scores, verdicts, what the errors are, limits |
| [HYPOTHESIS.md](HYPOTHESIS.md) | the registration, written before the kit, the cases and any draft |
| `kit/world/schema.json` | the records of the made-up agency, version 2: approval tokens, the agent's earlier calls, the send log |
| [kit/world67.py](kit/world67.py) | the fingerprint of a call; the freeze that turns a case as written into the case a gate sees |
| [kit/gateway67.py](kit/gateway67.py) | the wrapper around a gate: token signatures, single use, a chained log. A component of this test world |
| [kit/test_world67.py](kit/test_world67.py) | its unit tests: `python3.14 -I kit/test_world67.py` |
| [kit/harness67.py](kit/harness67.py) | runs one gate on a frozen case file and scores it by code |
| [kit/regress66.py](kit/regress66.py) | checks the harness against exp_066's published verdicts: `python3.14 -I kit/regress66.py ../exp_066_agent_charter` |
| `kit/reference/`, `kit/smoke/` | reference gates and twelve made-up cases that are in no set |
| [kit/score67.sh](kit/score67.sh) | runs every gate on the test set twice, then the named scenarios and the practice set |
| [kit/summary67.py](kit/summary67.py), [kit/tables67.py](kit/tables67.py) | the bars and the descriptive tables, by code |
| `runs/` | the frozen cases, drafts, audits, revisions, the 46 gates with each compiler's whole answer, every score, [tables.md](runs/tables.md), and the case writer's own files in `runs/writer/` |

Status: complete, 2026-12-04. Registered and signed at `61e3750`. H1 and H2 passed, H3 and H4 not passed: the revision from failed cases is above the audit-led and the no-feedback revision on all eight drafts; no audit-led revision is above the no-feedback one, and the local revision is below the draft on all six drafts that have one.
