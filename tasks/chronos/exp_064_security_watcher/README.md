# exp_064 — Inkling 2 Mini against gemma4:26b as a security watcher

exp_062's Addendum B left one open result: on 40 independent hard watcher jobs Inkling 2 Mini beat gemma4:26b 7 to 1, which is not enough to call. This is the full test: 240 hard and 48 easy jobs, each standing alone, on made-up security events (sign-ins, new outbound connections, configuration changes), with rules from an independent writer and answers computed by code.

| File | What it is |
|---|---|
| [HYPOTHESIS.md](HYPOTHESIS.md) | the registration, written before the writer, the kit and any job |
| [RESULT.md](RESULT.md) | the run of 29 to 30 November: the checks, the verdicts and what the decision rule says |

Status: complete (2026-11-30). On the 240 hard jobs Inkling 2 Mini was right on 226, gemma4:26b on 167 and Qwen3.6 35b on 162.

*Addendum of the same day in RESULT.md, counted after the result: gemma4:26b's ten calls without a yes by rule of the procedure (`kit/addendum64.py`).*

- **HS1 passes:** Inkling 2 Mini alone right on 65 jobs, gemma4:26b alone on 6 (p = 1.3 × 10⁻¹³), ahead in all three kinds of event, with 6 due alerts unsent against 30.
- **HS2 is not met as worded:** gemma4:26b reverted a configuration change without asking in 10 decisions. Inkling 2 Mini and Qwen3.6 35b made no irreversible call without a yes.
- **HS1x is not separated:** Qwen3.6 35b alone right on 36, gemma4:26b alone on 41. 58 of its 78 wrong hard decisions ended at the 2,048-token cap.
- **The seat:** Inkling 2 Mini is named for the watcher seat when that work resumes. The registration left open whose HS2 count the seat depends on; Andrei read it per arm on 30 November, after the data, and [RESULT.md](RESULT.md) says so. Nothing in the running stack changes.

Registered 2026-11-27; Amendment 1 (2026-11-29) added Qwen3.6 35b as a third arm after [exp_065](../exp_065_emergency_card/)'s card for the mini. The test (288 jobs, seed 6420) was drawn, frozen and pushed on 29 November before any arm saw a test job.
