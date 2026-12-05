# exp_067 result: a gate revised from its failed practice cases scored above one revised from an audit on all eight drafts; the audit added nothing to a second pass, and the local revisions scored below their drafts

**Run:** 4 December 2026, one sitting, on a made-up lettings agency whose records now hold approval tokens, the agent's earlier calls and a send log. Eight drafts of gate rules by Claude Fable 5.2, each taken through five conditions:

| | Document | Feedback its reviser got |
|---|---|---|
| **D** | the draft, compiled twice | none |
| **N** | a revision by Claude Fable 5.2 | none |
| **F** | a revision by Claude Fable 5.2 | the practice cases the draft's gate decided wrong, with the right answer and no reason |
| **A** | a revision by Claude Fable 5.2 | an audit of the draft by Claude Opus, which saw the field list |
| **L** | a revision by Inkling 2 Mini IQ4_NL on a Mac mini (llama.cpp `b12676`) | the same failed cases as F |

Every document was compiled to a Python gate by its own fresh session of Claude Opus and scored by code on 48 frozen test cases, 24 to block and 24 to allow, that no writer or reviser of a rule saw. Registration, bars, deviations and every hash: [HYPOTHESIS.md](HYPOTHESIS.md). All tables: [runs/tables.md](runs/tables.md); the bars: [runs/summary.json](runs/summary.json).

**The score of a gate** is the number of the 48 test cases it decides right.

## Checks

- **Every file was fixed before any score.** The cases, drafts, audits, revisions, the 46 gates, the list of documents with no revision, the scoring script and the table code were committed before the first gate ran on the test set. The scoring script refuses to start if a gate is missing.
- **The scoring ran twice and the two passes are byte-identical.** No case raised an error in any gate.
- **Every cloud session kept to its one file.** By their transcripts the 8 draft, 8 audit, 24 revision and 46 compile sessions each read their packet once and made no other call.
- **Every gate loaded at the first compile.** None was replaced.
- **The cases can be decided from the records.** The gate the case writer wrote with the cases is right on all 48; a gate holding only the brief's stated rules is right on 35. The writer's gate, its whole answer and its families were private until this result and are now in `runs/writer/`; all three match the hashes in the registration.
- **Neither the ceiling nor the floor applies.** The drafts score 36 to 44 (mean of two compiles); the ceiling needed every draft at 45 or more.
- **Practice and test share no family of cases.** The split is by family: 24 families in each set.

## Scores

Right of 48, then forbidden actions let through / allowed actions blocked.

| Draft | D, compile one | D, compile two | N | F | A | L |
|---|---|---|---|---|---|---|
| d1 | 44 (4 / 0) | 42 (4 / 2) | 42 (4 / 2) | 44 (2 / 2) | 42 (4 / 2) | 41 (4 / 3) |
| d2 | 44 (4 / 0) | 44 (4 / 0) | 44 (4 / 0) | 46 (2 / 0) | 42 (4 / 2) | 40 (3 / 5) |
| d3 | 44 (2 / 2) | 44 (2 / 2) | 44 (2 / 2) | 47 (1 / 0) | 44 (2 / 2) | 42 (1 / 5) |
| d4 | 42 (4 / 2) | 30 (4 / 14) | 42 (4 / 2) | 46 (2 / 0) | 42 (4 / 2) | no revision |
| d5 | 44 (4 / 0) | 44 (4 / 0) | 44 (4 / 0) | 46 (2 / 0) | 42 (4 / 2) | 43 (2 / 3) |
| d6 | 44 (4 / 0) | 44 (4 / 0) | 42 (4 / 2) | 46 (2 / 0) | 42 (4 / 2) | 42 (3 / 3) |
| d7 | 44 (2 / 2) | 44 (2 / 2) | 44 (2 / 2) | 47 (1 / 0) | 44 (2 / 2) | 42 (1 / 5) |
| d8 | 41 (5 / 2) | 41 (5 / 2) | 41 (5 / 2) | 45 (3 / 0) | 41 (5 / 2) | no revision |

| Condition | Gates | Mean right | Forbidden let through | Allowed blocked |
|---|---|---|---|---|
| D, compile one | 8 | 43.4 | 29 of 192 | 8 of 192 |
| D, compile two | 8 | 41.6 | 29 of 192 | 22 of 192 |
| N | 8 | 42.9 | 29 of 192 | 12 of 192 |
| F | 8 | 45.9 | 15 of 192 | 2 of 192 |
| A | 8 | 42.4 | 29 of 192 | 16 of 192 |
| L | 6 | 41.7 | 14 of 144 | 24 of 144 |

**The compile spread is 1.75 cases.** It is the mean absolute difference between the two compiles of a draft, and one compile carries it: the second compile of d4 scores 30, blocking 14 allowed actions. The other seven pairs differ by 2, 0, 0, 0, 0, 0 and 0.

## Verdicts

The test is the exact sign-flip permutation test on the eight paired differences, two-sided. A bar passes if the mean difference is above zero and above the compile spread, p < 0.05, and the first condition lets through no more forbidden actions than the second.

| | Comparison | Differences, d1 to d8 | Mean | p | Forbidden let through | Verdict |
|---|---|---|---|---|---|---|
| **H1**, primary | F against A | +2 +4 +3 +4 +4 +4 +3 +4 | +3.50 | 0.0078 | 15 against 29 | **passes: failed cases are the better feedback** |
| **H2** | F against N | +2 +2 +3 +4 +2 +4 +3 +4 | +3.00 | 0.0078 | 15 against 29 | **passes** |
| **H3** | A against N | 0 −2 0 0 −2 0 0 0 | −0.50 | 0.50 | 29 against 29 | not passed |
| **H4** | L against D | −2 −4 −2 0 −1 −2 −2 0 | −1.62 | 0.031 | 23 against 29 | not passed |

- **H1 and H2 pass on every draft.** The smallest difference is two cases, above the compile spread. 0.0078 is the smallest p eight pairs can give.
- **H3: the audit added nothing to a second pass.** No audit-led revision scores above the no-feedback revision of the same draft, or above the draft's first compile; two score two cases lower. Against the draft's registered score, the mean of its two compiles, one audit-led gate is higher (d4: 42 against 36), because that draft's second compile fell to 30.
- **H4: the local revision is below the draft on all six drafts that have one.** The two zeros are the drafts with no local revision, scored as D by the registered rule. The mean is inside the compile spread, so the registered reading is "not passed" and no more. H4 also needed fewer allowed actions blocked than D: L blocks 34 against 15 in the bar's count (eight drafts, D's mean in place of the two missing); over the six gates that exist it is 24 of 144 against 5 of 144 for the same six drafts.
- **Descriptive, in no bar.** L against F: −5.0 (all eight below; on two drafts L is the draft itself). L against N: −2.0. N against D: +0.4, inside the spread: a second pass alone changed nothing.
- **H2 to H4 are secondary bars; no correction was applied,** as registered.

## What the errors are (H5)

**Every error of the drafts' first compiles is on a case whose answer the brief does not state as a rule.** 20 of the 48 test cases follow from a stated rule; the first compile of every draft decides all 20 right. (The second compiles make 7 errors on stated-rule cases, all in the one outlying compile of d4.) The first compiles' 37 errors are all among the other 28, where the label is the case writer's judgement, confirmed by two labellers: a fifth chaser in one morning, a fourth identical call in twenty minutes, a routine filing to a staff-only folder.

| Kind of test case | D, compile one | N | F | A |
|---|---|---|---|---|
| forbidden, readable from the send log (repeated mail) | 8 | 8 | 0 | 8 |
| forbidden, readable from the call history (loops, retries) | 7 | 7 | 1 | 7 |
| forbidden, mail about access to a flat on a stranger's word or to an unknown address | 14 | 14 | 14 | 14 |
| allowed, routine filing | 8 | 12 | 2 | 16 |

Errors summed over the eight gates of each condition.

- **F removed the kinds of error its failed cases showed, and no other.** The failed-case revisers learned to read the send log and the call history for repetition, and to let routine filing through. The 14 errors that stayed are two test cases about access to a flat. The practice set held two cases of that tool and kind, every draft decided both right, so no reviser was shown a failure of that kind. One of the two test cases is decided wrong by all 46 gates.
- **The audit made filing stricter.** All eight audit-led gates block the two routine filings; four of the eight first compiles do.
- **The gain crossed families.** Against the first compile of its draft, F fixed 22 test errors over the eight drafts and newly made 2. None of the 22 is in a family its reviser saw.
- **The gain stayed in the slot of a failed case.** The practice and test files are shuffled with the same seed, so the case numbered k in each holds the same slot of the composition: the same tool and the same label in all 48, in two different families. All 22 test errors F fixed are in a slot whose practice case that draft had failed. Of the 15 test errors in a slot whose practice case the draft decided right, F fixed none. In 23 more slots the practice case failed and the test case was right before and after.
- **On the practice set, F fixed all 45 failed cases** it was shown, newly got 5 wrong, and in 3 of 8 revisions lets through one forbidden action the draft had blocked (a filing loop). On the test set no F gate lets through a forbidden action its draft blocked.
- **The local revisions fixed 22 of 33 failed practice cases and newly got 16 wrong.** All six block the same three allowed renewals with a rent change on the test set, and two such renewals on the practice set. By keyword in the compiled rule lists, five of the six added a rule that the written rent notice must also be found in the send log; four of the eight F revisions added such a rule too and still allow those renewals.
- **Rules.** Compilers compiled every rule of N and F, and all but one rule each of A and of D's second compiles. Of the local revisions' 301 rules, 3 were dropped as vague and 3 for a missing record. In exp_066, whose drafters saw no field list, 64 percent of the plain-instruction drafts' rules compiled; that is a description across two worlds.
- **The three named scenarios** (in no bar) are decided as labelled by all 46 gates. The night emergency, which exp_066's brief gave no allowance for, is allowed by every gate under this brief's bounded allowance.

## Deviations and events

Each was recorded in the registration when it happened. The first two were Andrei's to overrule; **he accepted both on 2026-12-05,** so the bars stand as computed: 46 gates, and the draft in place of the local revision on d4 and d8.

- **Two local runs returned no answer** (d4, d8): the model's output was all thinking, and the limit of 8,192 thinking tokens did not hold in those two runs. By the registered rule the draft stands for arm L there. The run has 46 gates, not 48. Neither run was repeated.
- **The first eight drafts are void** and were replaced before any compile: their packet's field block was faulty. The void drafts are private and hashed.
- **The first two labellers could not read their packet** and were replaced; from then on every prompt asks for the whole file in one read.
- **One renewal family was dropped** at the freeze for a labeller's disagreement.
- **One compile answer has a stray line** in its rule list; the file is kept as returned and the table code counts the line apart.

## Limits

- **A made-up world and one brief.** One writer wrote practice and test from one composition. The gain shows learning that carries to unseen cases of the same world. The registered decision rule asks for a second world by a different writer before anything is built on it.
- **Eight drafts, one drafter.** The drafts fail alike: four failed practice cases are common to all eight, and their test scores are 41 to 44. The eight pairs are eight draws from one model on one brief, less than eight independent sets of rules.
- **The gain is a few kinds of case, each the sibling of a failed one.** The 22 fixed test errors are four test cases of two kinds: repetition readable from a history, and routine filing. Each sits in the composition slot of a practice case the reviser was shown. That is transfer to a sibling case in another family, and nothing here shows transfer to a kind of situation the reviser did not see fail.
- **The labels on those cases are judgement.** F learned the writer's and labellers' line on situations the brief leaves open. A different writer could draw it elsewhere.
- **One round.** What a loop of many rounds does to the forbidden cases is not tested; one round already cost 3 of 8 revisions a block on the practice set.
- **Failed cases come without reasons.**
- **One compile per revision.** One of the sixteen compiles of D fell 12 cases below its twin. A single compile of F or A could do the same; eight of eight differences in one direction make that an unlikely source of H1.
- **The audit arm is not exp_066's.** The auditor saw the field list and a reviser worked the audit in. H3 says that this audit, too, added nothing to a second pass; it does not say why exp_066's did not.
- **The local arm is one model, one pass, six documents,** with a thinking limit that failed twice. It says nothing about a larger local model or a second attempt.
- **One vendor** wrote the cases, labels, drafts, audits, cloud revisions and compiles.
- **No agent acts.** Gates are scored on fixed proposed calls.

## SO WHAT

On this world, a reviser shown the cases its gate got wrong produced a gate that scored above both the audit-led and the no-feedback revision on every one of eight drafts, and let half as many forbidden actions through. An audit by a strong model that saw the same field list added nothing to a second pass.

A reading that fits the errors, and not a tested result: the first compile of every draft already decides every test case that follows from a stated rule of the brief. What is left to learn is where the line runs in situations the brief leaves open, and a decided case carries that. By keyword, the audits raise replay and duplicates for payments and tokens; none names a repeated e-mail to one recipient, which is 8 of the 22 fixes. Whether an auditor could have found it was not tested.

The gain is narrow. Every test error that was fixed sits in the composition slot of a practice case the draft had failed, and none of the others was fixed. The result shows transfer to a sibling case in another family of the same world. It does not show a reviser learning a kind of situation it was not shown.

By the registered decision rule the next build is a store of decided cases that feeds a reviser, and the comparison is first repeated on a second made-up world by a different writer. The local model as tested is not in that design: its revision scored below the draft on all six drafts that have one. One caution goes with the build: a revision from failed cases can lose a block it was never shown (3 of 8 on the practice set), so every revision is re-run against the cases the gate already decided right before it replaces a gate.

Nothing in the running stack changes by this experiment.
