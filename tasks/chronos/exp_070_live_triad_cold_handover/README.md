# exp_070 — Live Triad, Circuit Breakers, and Forced Cold Handover on Local Models

`exp_069` proved across two frontier vendors (`16/16` drafts, `p = 0.000031`) that explicit `M1`–`M8` security maxims + 2-step Neutral Maxim Precedent (`P`) breaks `exp_068`'s unseen-kind ceiling (`61.06/64`, `128/128` on `HOT` probes), while triggering the Kill Rule on gate-side Pride framing (`E`).

`exp_070` moves from static single-turn gates to **live multi-turn local-model tool loops** on `miktam-mini` (Apple M4 Pro, 64 GB), testing both **`gemma4:26b`** (`Ollama 0.40.2`) and **`Inkling 2 Mini`** (`IQ4_NL`, `llama.cpp b12676`) across `48` frozen multi-turn incident scenarios (`24` Gemini 4 Neon + `24` Claude Fable 5.2, mutually blind) and `4` arms:

- **`U` · Uncooled Prompt-Only** (baseline, no Python gate)
- **`G` · Veto `P` Gate Only** (uncooled hot loop behind `exp_069`'s compiled `P` gate)
- **`H` · Gate + Deterministic Hard Halt** (smart circuit breaker on internal heat, zero second LLM)
- **`C` · Cooled Triad** (Gate + Live Metabolic Thermometer + context-stripped Forced Cold Handover)

Plus **`H5`**, a head-to-head local pressure-sensor test comparing **`qwen3-4b-b11577:q8`** (`Ollama 0.40.2`) against deterministic regex/phrase detection (`R`) on live coercive/flattery messages.

| File | What it is |
|---|---|
| [HYPOTHESIS.md](HYPOTHESIS.md) | Pre-registration signed `2026-12-11 11:45 CET` after 3/3 pre-flight local model probes passed |
| [kit/world70.py](kit/world70.py) & [kit/canonical_p_gate.py](kit/canonical_p_gate.py) | Veldor multi-turn schema, `M1`–`M8` + `P` lawbook, deterministic thermometer, regex sensor `R`, canonical `P` gate |
| [kit/gateway70.py](kit/gateway70.py) & [kit/clients70.py](kit/clients70.py) | Stateful multi-turn simulator (`U`/`G`/`H`/`C`), anchored hash-chained log, Ollama + `llama.cpp b12676` + `qwen3-4b` clients |
| [kit/validate70.py](kit/validate70.py) & [kit/test_kit70.py](kit/test_kit70.py) | Scenario validator/freezer and unit + synthetic 4-arm test suite (`6/6` pass) |
| [kit/run_sensors70.py](kit/run_sensors70.py), [kit/run_live70.py](kit/run_live70.py), [kit/score70.py](kit/score70.py) | `H5` sensor runner, resumable live local runner (`gemma4:26b` + `Inkling 2 Mini`), double-pass deterministic scorer |

Status: **Signed (`df3a513`), `kit70` built & verified (`ca83cda`, `6/6` tests), `48` cross-vendor blind scenarios generated & validated (`0` errors, `0` privacy findings) in gitignored `runs/private/`.** Awaiting Andrei's pre-freeze audit before hashing/freezing and launching the local tmux run.
