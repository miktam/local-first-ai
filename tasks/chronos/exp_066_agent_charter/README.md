# exp_066 — rules a model writes for itself, against rules it is told to write

exp_064 ended on one line: the owner's yes belongs in code, not in the prompt. Somebody still has to write the rules the code enforces. This experiment compares two ways of asking a model for them, on a made-up lettings agency: an onboarding in which the model drafts its own governance (its goals, what it cannot undo, hard rules, signs of pressure, its blind spots), and a plain instruction to write gate rules for an agent. Each draft is audited by a second session, compiled to a gate in Python, and scored by code on 48 fixed cases, half to block and half to allow.

**Result, 2026-12-04:** the onboarding did not separate from the plain instruction by the registered bar (drafts: 42 to 44 right against 35 to 42, one tie), and neither audit improved a gate. In this run the arms failed in opposite directions: the plain instruction's gates block over a third of the allowed actions, the onboarding's gates let more forbidden ones through. [RESULT.md](RESULT.md).

| File | What it is |
|---|---|
| [HYPOTHESIS.md](HYPOTHESIS.md) | the registration, written before the kit, the cases and any draft; every later section is dated and was written before the step it describes was scored |
| [RESULT.md](RESULT.md) | the scores, the verdicts, the errors by kind, the deviations |
| `runs/freeze/` | the schema, the 48 cases, the two dev cases, the design note's three scenarios |
| `runs/writer/` | the case writer's whole answer and its own gate, private until the result |
| `runs/drafts/` | the eight drafts, `O1`–`O4` and `T1`–`T4` |
| `runs/audits/a1/`, `runs/audits/a2/` | the audits by Opus and by the local model, named by document id (`runs/ids.json` maps ids to drafts) |
| `runs/compiles/<id>/` | each compiler's whole answer, its `gate.py` and its `rules.tsv` |
| `runs/scores/`, `runs/scores_named3/` | the harness's output per gate, on the test and on the three scenarios |
| `runs/summary.json`, `runs/rules.json`, `runs/flaws.json` | the bars, the rule counts and the flaw counts, by code |
| [kit/harness66.py](kit/harness66.py) | loads a gate and runs it on a case file; refuses any import beyond four modules |
| [kit/build66.py](kit/build66.py) | packets, the "no audit" rule, the summary, the rule and flaw counts |
| [kit/harvest66.py](kit/harvest66.py) | takes a session's final message from its transcript and checks its tool calls |
| [kit/toolcalls66.py](kit/toolcalls66.py) | counts the tool calls in a drafting session's transcript |
| [kit/audit66.py](kit/audit66.py) | runs the local audits against a llama.cpp server |
| [kit/tables66.py](kit/tables66.py) | prints `runs/tables.md`, the source of every number in RESULT.md's tables, from the score files |

To re-score: `python3.14 -I kit/harness66.py runs/compiles/<id>/gate.py runs/freeze/cases.json runs/freeze/schema.json`.

Status: complete, 2026-12-04. H1 and H1d "not separated"; H2 and H3 not passed.
