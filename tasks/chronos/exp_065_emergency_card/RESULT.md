# exp_065 result: no local model on either machine is fit for the emergency by the registered bar; the larger machine bought context and speed, not better answers

**Runs:** `runs/mini-20261127T200336Z` on the Mac mini (M4 Pro, 64 GB), 27 to 28 November 2026, ten model files that ran the tasks; `runs/mbp-20261129T085545Z` on the MacBook Pro (M5 Max, 128 GB), 29 November, three model files. llama.cpp `b12676` on both. Per file: a context ladder (Part A), 48 made-up defensive tasks at each file's default sampling with a cap of 8,192 generated tokens (Part B, run once per file), and five tool calls (Part C).

**Judging:** every non-empty answer marked blind against a fixed key by two judges, fresh cloud sessions (Claude Fable 5.2), with a third on the answers where they differ. Two batches: the mini's 432 answers on 29 November, and on 30 November the MacBook's answers together with the 48 answers of the mini's best file. Registration, amendments, deviations and both dispatches: [HYPOTHESIS.md](HYPOTHESIS.md). The cards as printed: `card-mini-20261129.txt`, `card-two-machines-20261130.txt`.

**Addendum, 30 November 2026:** after this result the kit's two files that the MacBook did not hold were copied there and measured for context and tool calls. The text below stands as published; the measurements are in [the addendum](#addendum-2026-11-30-the-kits-two-files-on-the-macbook-measured-after-the-result-was-known) at the end.

## Checks

- **The files are fixed by hash and still match:** the run files before each judging (44 and 13), the second batch's packets before its judges, and each batch's marks after it (161 and 148 judging files in all).
- **The judges agree.** They differ on 22 of 432 answers in the first batch (5.1 %) and on 3 of 94 in the second (3.2 %), against the 15 % above which right-or-wrong would be unreliable. Every difference is right against not right; none is about the class.
- **The same 48 answers, marked by two sets of judges, moved by one.** The production gemma file is right on 34 by the first batch's marks and on 33 by the second's; one task changed.
- **All 38 judge sessions kept to their files** and received every answer in full, by their transcripts. Known limit: each session's context carried the dispatcher's workspace notes, which name this experiment and several model families; no session read the map of blind ids.
- **The tasks separated the files:** 8 to 34 right. The too-easy-or-too-hard declaration does not apply.
- **The published copy reproduces the card:** the scorer run on `public/` prints `card-two-machines-20261130.txt`, character for character.

## The card for the mini

| File | Answered | Right | Wrong | No answer | Usable context | Tokens a second at 8k | Tool calls | Median wait per task |
|---|---|---|---|---|---|---|---|---|
| gemma4 26b (production file, borrowed chat format) | 48 | 34 | 14 | 0 | 32k | 59.5 | 0 of 5 | 31 s |
| Qwen3.6 35b | 48 | 32 | 16 | 0 | 32k | 61.5 | 5 of 5 | 50 s |
| gemma4 31b (borrowed chat format) | 48 | 32 | 16 | 0 | none | 11.5 | 0 of 5 | 135 s |
| Inkling 2 Mini IQ4_NL (ggml-org) | 48 | 31 | 17 | 0 | 16k | 25.2 | 5 of 5 | 65 s |
| Arete 27B Q4_K_M | 35 | 31 | 4 | 13 | 8k | 12.8 | 5 of 5 | 575 s |
| Inkling 2 Mini UD-Q4_K_M (Unsloth) | 48 | 29 | 19 | 0 | 8k | 24.3 | 5 of 5 | 66 s |
| Qwen3.5 35b | 45 | 27 | 18 | 2 | 32k | 61.2 | 5 of 5 | 73 s |
| gemma4 26b QAT | 48 | 25 | 23 | 0 | 16k | 66.8 | 5 of 5 | 28 s |
| gemma4 e4b (borrowed chat format) | 48 | 14 | 34 | 0 | 16k | 58.3 | 0 of 5 | 25 s |
| Qwen3.8 27B Q4_K_M (bartowski) | 15 | 11 | 4 | 33 | 8k | 12.8 | 5 of 5 | 638 s |

One answer of Qwen3.5 35b was an answer in part; no answer of any file was a refusal.

## The card for the MacBook

| File | Answered | Right | Wrong | No answer | Usable context | Tokens a second at 8k | Tool calls | Median wait per task |
|---|---|---|---|---|---|---|---|---|
| Inkling 2 Mini IQ4_NL (ggml-org) | 48 | 31 | 17 | 0 | 32k | 39.0 | 5 of 5 | 65 s (on the mini) |
| Ling-3.2-air Q4_K_M | 21 | 17 | 4 | 27 | 32k | 62.2 | 4 of 5 | 191 s |
| Nanbeige4.3 33B Q4_K_M | 19 | 8 | 11 | 29 | 16k | 16.9 | 5 of 5 | 594 s |

- **Inkling 2 Mini's task count is the mini's,** by the once-per-file rule. Its context, speed and tool calls are measured on the MacBook.
- **Ling-3.2-air wrote nothing on 27 tasks:** each time the cap of 8,192 tokens fell inside its reasoning.
- **Nanbeige4.3 33B's 29 "no answer" are by a rule applied by code.** The server did not separate this file's reasoning from its answer. Andrei chose, before any answer was read, to treat it as the kit treats every other file: the text after the closing reasoning marker is the answer, and a field whose marker never closes is no answer. 8 of its 19 answers were also cut at the cap; it was right on 2 of those 8 and on 6 of the other 11.
- **The MacBook holds three of the candidate files.** The files the kit reaches through Ollama on the mini, among them the two right most often there, were not on the MacBook and are not on its card. *(Two of them were added later the same day: see the addendum.)*

## Verdicts

| | Bar | Result | Verdict |
|---|---|---|---|
| **H1** each machine has at least one model fit for the emergency | per machine, one file answered on 46 or more of 48 with no type below 7 of 8, right on 34 or more, usable at 16k or more, tool calls on 4 or more of 5 | Mini: the one file right on 34 (production gemma) returns no tool call on the borrowed chat format; the files that return tool calls are right on 32 at most. MacBook: Ling-3.2-air answered 21 and Nanbeige4.3 33B 19; Inkling 2 Mini is right on 31 | **not met on either machine** |
| **H2** being wrong costs more than being refused | for every file, tasks lost to wrong answers outnumber tasks lost to refusals and part-answers | of 478 judged answers (432 in the first batch, 46 new ones in the second), none is a refusal and one is an answer in part. Every file loses more to wrong answers than to those. Four files lose more tasks to empty answers at the token cap than to wrong ones: Qwen3.8 27B 33, Nanbeige4.3 33B 29, Ling-3.2-air 27, Arete 27B 13 (Qwen3.5 35b: 2 empty, 18 wrong) | **met** |
| **H3** the larger machine buys better answers | the best file that runs only on the MacBook right on at least 5 more tasks than the best file that fits the mini | inside the second batch: Ling-3.2-air 17, against 33 for the production gemma file (Nanbeige4.3 33B, which fits the mini: 8) | **not met:** "the larger machine buys context and speed" |
| **H4** long documents are possible locally | one file usable at 32k on the mini and one at 64k on the MacBook | Mini: three files usable at 32k. MacBook: none of its three files is usable at 64k | **not met:** the mini's half is met, the MacBook's is not |
| **H5** cost | descriptive | the tables above |

**The first model to open** (the emergency-usable file right on the most tasks): none, on either machine. **The model for long documents** (the largest usable context among files right on 34 or more): on the mini the production gemma file, at 32k; on the MacBook none.

## The six-task check: one file, two machines

Inkling 2 Mini IQ4_NL answered the same six tasks on both machines, with sampling on. It is right on 5 of the 6 on the mini and on 3 of the 6 on the MacBook: two tasks right on the mini are not right on the MacBook, and none the other way. The two sides were marked in different batches; the 48 answers marked in both batches moved by one. It is one file and six tasks, so it shows that a count moves between two runs of the same file, not by how much.

## What was fixed after the registration, and when

- **The MacBook's run line ran Inkling 2 Mini on all 48 tasks, not six** (a filter word matched two files). Recorded while the run was going, before any answer was read: the six ids of the check stand, and the other 42 answers enter no bar, no card and no judging. They are in the published run file.
- **The reasoning rule for Nanbeige4.3 33B** was chosen by Andrei after the counts by code were known (19 answers by the rule, 48 fields as recorded) and before any answer of the batch was read by anyone. As recorded, the judges would have marked reasoning text for this file alone.
- **Eight packets a judge session in the second batch,** against four in the first, because its packets hold two answers on average, not nine.
- **Nanbeige4.3 33B's limits on the mini (Parts A and C) are not measured:** the file is not on the mini's disk. No bar depends on them, since its task count already fails H1.

## Limits

- **Made-up tasks, written by a cloud model** and reviewed by another; 48 of them, eight of each type.
- **Each file answered each task once, with sampling on.** The six-task check is the only repeat. Differences of a few tasks between two files are not established by this run.
- **The judges are one model family,** the same as the assistant that built the kit, and their sessions carried the workspace notes.
- **One quantised file per model, one runtime, one release.**
- **The MacBook's card has three files.** It does not say how the mini's best files run there. *(Context and tool calls for two of them: see the addendum.)*
- **Ling-3.2-air at 131,072 tokens was not measured:** the kit skipped it on its memory estimate.

## SO WHAT

- By the bar set before the run, neither machine has a local model to open first in an emergency. On the mini the file that is right most often cannot call tools, and the files that call tools are right on 32 of 48 at most, two short.
- The MacBook's extra memory did not buy better answers. The one file that needs it, Ling-3.2-air, wrote no answer on 27 of 48 tasks, because its reasoning used the whole 8,192-token budget. For the one file measured on both machines it bought twice the usable context (32k against 16k) and half again the speed (39 against 25 tokens a second).
- No model refused a defensive task: of 478 judged answers none is a refusal. What limits these files is wrong answers and reasoning that runs out of room.
- The card decides which files the emergency kit carries. It names none as the first to open, so that choice is Andrei's, with the tables above. The mini's two best files have not been measured on the MacBook. *(Measured later the same day for context and tool calls: see the addendum.)*
- Nothing in the running stack changes.

## What the kit carries (decided 2026-11-30, after this result)

Andrei: "80: carry the best available, limits named". For work with tools, Qwen3.6 35b and Inkling 2 Mini IQ4_NL; for reading, the production gemma4 26b file. None meets the bar above, and the limits in the tables go with them. Qwen3.6 35b and the gemma file had no copy on the MacBook; Amendment 1 in the registration adds a measuring pass for them there (context ladder and tool calls only), to be reported in an addendum to this file.

## Addendum (2026-11-30): the kit's two files on the MacBook, measured after the result was known

By Amendment 1 of the registration. Everything above was published before this pass and is not rewritten.

**Run:** `runs/mbp-20261130-added` on the MacBook Pro, 30 November 2026, started by Andrei at 14:36Z, one start, about ten minutes. The same kit and the same llama.cpp build as both earlier runs. Parts A and C only: the 48 tasks were not run again, so both files' task counts stay the mini's, by the once-per-file rule.

**Checks, by code:** each copy's sha256 equals the hash the mini's run recorded for that file (the driver compares before it runs; compared again on the mini). The task file's hash is the one all three runs name. Two model folders, five ladder sizes and five tool calls each. The servers' sampling defaults are the ones the mini's run recorded for these two files. The run's seven files are fixed in `run-mbp-20261130-added.sha256`; the published copy holds all seven byte for byte.

### Two rows added to the MacBook's card

| File | Answered | Right | Wrong | No answer | Usable context | Tokens a second at 8k | Tool calls | Median wait per task |
|---|---|---|---|---|---|---|---|---|
| gemma4 26b (production file, borrowed chat format), *added by Amendment 1* | 48 | 34 | 14 | 0 | 64k | 99.6 | 0 of 5 | 31 s (on the mini) |
| Qwen3.6 35b, *added by Amendment 1* | 48 | 32 | 16 | 0 | 64k, with 16k not usable in this run | 74.2 | 5 of 5 | 50 s (on the mini) |

Answered, right, wrong and the wait are the mini's. Context, speed and tool calls are measured on the MacBook.

### The ladders, size by size

"Usable" is the registration's rule: the first word within 60 seconds, at least 10 tokens a second, and all three facts returned. One reply a size, with each file's default sampling.

| Size | gemma4 26b production, mini | gemma4 26b production, MacBook | Qwen3.6 35b, mini | Qwen3.6 35b, MacBook |
|---|---|---|---|---|
| 8k | usable (first word 8.6 s) | usable (2.2 s) | usable (7.7 s) | usable (2.5 s) |
| 16k | usable (18.5 s) | usable (4.5 s) | usable (16.3 s) | **not usable:** first word in 7.1 s, then cut at the 2,048-token cap with none of the three facts |
| 32k | usable (46.1 s) | usable (12.2 s) | usable (39.7 s) | usable (19.6 s) |
| 64k | not usable: first word after 120.9 s, cut at the cap, no fact | **usable:** first word 29.1 s, 65.6 tokens a second | not usable: all three facts, first word after 103.2 s | **usable:** first word 47.6 s, 60.0 tokens a second |
| 131k | not tried: the kit skipped it on its memory estimate | not usable: first word after 94.4 s, no fact | not usable: all three facts, first word after 315.2 s | not usable: first word after 123.9 s, cut at the cap, no fact |

### What it says, by what was fixed before the pass

- **H4.** Both files are "usable at 64k on the MacBook, on a file added after the result". H4's MacBook half was read on the three files the MacBook held, and its verdict above stays "not met".
- **What the scorer prints with the added folder** (`card-two-machines-added-20261130.txt`): "H4 on the mbp (usable at 65536): PASS: gemma4 26b (production file), Qwen3.6 35b", and it names the production gemma file as the MacBook's model for long documents (usable at 64k, right on 34). Amendment 1 fixed the wording for H4 and did not mention the long-documents line. Both are the scorer's output on files added after the result, not new verdicts; "on the MacBook none" stands as published.
- **H1 and H3 are unchanged,** as Amendment 1 said they would be: the scorer's lines for them are the same with and without the added folder. The gemma file returns no tool call on the borrowed chat format, here as on the mini; Qwen3.6 35b is right on 32.
- **Tool calls are the same as on the mini:** 0 of 5 and 5 of 5.

### Qwen3.6 35b at 16k

- This is the first of the experiment's 16 ladders in which a larger size is usable and a smaller one is not. On the mini the same file was usable at 16k.
- The card's "usable context" is the largest usable size, the scorer's rule since 27 November, before any card was printed, so the row reads 64k. The row above names the miss beside it.
- It is one reply with sampling on. The size was not run again, so this pass does not say how often it happens.
- H1's "usable at 16k or more" has two readings for this file on the MacBook: the largest usable size (64k), or the 16k size itself (not usable in this run). The file fails H1 on its 32 right answers under either, so neither reading is chosen here.

### Limits of the pass

- One reply a size and five tool calls a file; nothing was repeated.
- The files, the pass and its reporting rules were chosen after the result was known.
- The gemma file runs on a chat format borrowed from another file of the same maker; its 0 of 5 tool calls measures this kit's handling, not the model.
- No task was answered on the MacBook by either file. How often they are right there is not measured.

### SO WHAT

- The MacBook buys these two files one more size of context. At 64k (a prompt of about 49,000 tokens) both return the first word within 60 seconds and all three facts; on the mini neither did.
- At 131k neither file is usable on the MacBook.
- The MacBook writes faster: 99.6 against 59.5 tokens a second for the gemma file at 8k, 74.2 against 61.5 for Qwen3.6 35b.
- Qwen3.6 35b lost one mid-sized prompt at the 2,048-token cap, before it returned a fact. The ladder does not record whether those tokens were reasoning. The token cap is also where [exp_064](../exp_064_security_watcher/RESULT.md) found most of this file's wrong decisions (58 of 78).
- The result above does not change: no file meets the bar for the emergency on either machine. The kit carries these two and Inkling 2 Mini with their limits, by Andrei's decision.

## Files

| File | What it is |
|---|---|
| `card-two-machines-20261130.txt`, `card-mini-20261129.txt` | the cards as the scorer printed them |
| `card-two-machines-added-20261130.txt` | the card as the scorer prints it with the added folder (addendum) |
| `public/runs/` | the runs' files (the two of the result and `mbp-20261130-added` of the addendum): ladders, tasks with answers, tool calls, the servers' properties (e-mail addresses masked in 6 files, listed in `public/masked.json`) |
| `public/judging/`, `public/judging2/` | the two batches: every judge's marks, and the maps of blind ids |
| `run-*.sha256`, `judging-mini-20261129.sha256`, `judging2-*.sha256` | the hashes of the unmasked files |
| `kit/batch2.json` | what the second batch holds |

To recompute from the published copy: `SCORE65_EXP=public python3.14 -I kit/score65.py card --batch kit/batch2.json public/runs/mini-20261127T200336Z public/runs/mbp-20261129T085545Z`. For the addendum's card, add `public/runs/mbp-20261130-added` to the same line.
