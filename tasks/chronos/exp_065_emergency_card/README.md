# exp_065 — the local emergency card, November 2026

What can each local model be asked when the cloud cannot be trusted? For every candidate model on a 64 GB Mac mini and a 128 GB MacBook Pro: the usable context, the speed, which of 48 made-up defensive tasks it refuses, which it gets right, and whether its tool calls arrive. The result is one page per machine, repeated monthly with the same tests.

| File | What it is |
|---|---|
| [HYPOTHESIS.md](HYPOTHESIS.md) | the registration, written before any task, kit or run; every later decision, deviation and dispatch, dated |
| [RESULT.md](RESULT.md) | the two cards, the verdicts on the bars, the limits |
| `card-two-machines-20261130.txt` | the card as the scorer printed it |
| `card-two-machines-added-20261130.txt` | the same with the two files added on the MacBook after the result (the addendum in RESULT.md) |
| `public/` | the runs' files and both batches of judges' marks, e-mail addresses masked |

| `kit/card65.py` | the driver: tool calls, the tasks, the context ladder, per model file |
| `kit/score65.py` | blind packets for the judges; the tables |
| `kit/models65.json` | the model files, and which run with the borrowed chat template |
| `dev/` | probes and the smoke, made-up inputs only |

| `kit/tasks65.json` | the 48 tasks and keys, frozen (sha256 in the registration) |
| `kit/judging65.md` | how a judge marks an answer |
| `kit/apply_review65.py` | makes the task file from the writers' output and the reviewer's patches |
| `writer/` | the writers' output as returned, their notes, the review and its patches |

Status: complete (2026-11-30).

- **No model on either machine is fit for the emergency by the registered bar (H1).** On the mini the file right most often (the production gemma file, 34 of 48) returns no tool call; the files that do are right on 32 at most. On the MacBook Ling-3.2-air answered 21 tasks and Nanbeige4.3 33B 19.
- **No model refused a defensive task (H2 met):** of 478 judged answers none is a refusal. Files lose tasks to wrong answers and to reasoning that uses the whole token budget.
- **The larger machine bought context and speed, not better answers (H3 not met):** the best file that runs only on the MacBook is right on 17, the best that fits the mini on 33.
- **Long documents (H4):** three files are usable at 32k on the mini; none of the MacBook's three is usable at 64k.
- Which files the emergency kit carries is Andrei's choice from the cards; nothing in the running stack changes. Not measured: Nanbeige4.3 33B's limits on the mini, and the mini's best files on the MacBook.
- **Addendum, 30 November, measured after the result was known:** Andrei chose what the kit carries (Qwen3.6 35b and Inkling 2 Mini for work with tools, the production gemma file for reading, limits named). The two that the MacBook did not hold were copied there and measured for context and tool calls only: both are usable at 64k on the MacBook, on a file added after the result; neither at 131k; Qwen3.6 35b was not usable at 16k in its one reply there. The verdicts above are not rewritten.
