# exp_064 — Inkling 2 Mini against gemma4:26b as a security watcher

exp_062's Addendum B left one open result: on 40 independent hard watcher jobs Inkling 2 Mini beat gemma4:26b 7 to 1, which is not enough to call. This is the full test: 240 hard and 48 easy jobs, each standing alone, on made-up security events (sign-ins, new outbound connections, configuration changes), with rules from an independent writer and answers computed by code.

| File | What it is |
|---|---|
| [HYPOTHESIS.md](HYPOTHESIS.md) | the registration, written before the writer, the kit and any job |

Status: registered 2026-11-27, not run. Amendment 1 (2026-11-29) adds Qwen3.6 35b as a third arm, after [exp_065](../exp_065_emergency_card/)'s card for the mini; the hold is lifted. The writer's procedure and templates, the kit, the smoke and the tuning are done (29 November): the bias for the test is 2.0. The test is drawn and frozen (29 November, on Andrei's word: 288 jobs, seed 6420, hash pinned in the driver). Next: the run, about 14 hours on the mini. No model has seen a test job.
