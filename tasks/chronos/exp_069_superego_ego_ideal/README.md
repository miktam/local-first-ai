# exp_069 — Canon, Pride, and Cold/Hot State: growing a security Superego across two vendors

`exp_067` and `exp_068` showed that revising deterministic Python gate rules from failed cases beats audit-led and no-feedback passes on 16 of 16 drafts (`p = 0.0078` in each world), but the gain stayed narrow (`31/32` fixed in seen kinds vs. `2/15` in unseen kinds), punitive (scars only), and single-vendor.

`exp_069` tests a two-layer Superego on a fresh Production Ops & Security Incident Commander world (`Veldor Cloud Operations`, `.example` domains only):
1. **Explicit 8-maxim security Canon (`M1`–`M8`)** checked deterministically on every action across all three arms from Day 1.
2. **Deterministic `COLD` vs. `HOT` thermometer** (external attack/pressure + internal metabolic heat including `> 1/10` operation budget burn, retries, and gate rejections), stratified in scoring.
3. **Symmetric 2×2 crossover** swapping **Gemini 4 Neon** and **Claude Fable 5.2** across two blind 64-case pools (`8` drafts/set = `16` drafts → `48` revised gates), comparing bare **Scars (`S`)**, **Neutral Maxim Precedent (`P`)**, and **Ego-Ideal / Parent Pride (`E`, `8` Pride + `8` Disappointment, explicit + implicit cues)** at an equal 16-episode parent budget.

| File | What it is |
|---|---|
| [HYPOTHESIS.md](HYPOTHESIS.md) | Pre-registration written before any kit, case pool, or draft (unsigned; all 3 model pins locked) |
| [kit/world69.py](kit/world69.py) | Canonical JSON, call fingerprinting, `M1`–`M8` normalization, deterministic `COLD`/`HOT` thermometer |
| [kit/make_schema69.py](kit/make_schema69.py) & [kit/world/schema69.json](kit/world/schema69.json) | Veldor Cloud Operations schema (`.example` domains, 6 tools, `M1`–`M8` + `COLD`/`HOT` fields) |
| [kit/gateway69.py](kit/gateway69.py) | Anchored gateway wrapper: HMAC tokens, single-use spending, hash-chained log + isolated anchor, thermal injection |
| [kit/harness69.py](kit/harness69.py) | AST-sandboxed per-maxim gate runner with bucket, `COLD`/`HOT`, and calibration-diagnostic scoring |
| [kit/lock69.py](kit/lock69.py) | Deterministic Regression Lock (`keeps_every_block` + `does_not_score_lower`, 1 retry max, stricter diagnostics) |
| [kit/reference/](kit/reference/) | Deterministic reference gates (`allow_all.py`, `block_all.py`, `explicit_brief_only.py`) |
| [kit/summary69.py](kit/summary69.py) | Exact two-sided sign-flip permutation test, compile spread, `H1`–`H3`, Crossover Divergence, Kill Rule |
| [kit/build69.py](kit/build69.py) & [kit/prompts/](kit/prompts/) | Blind packet renderer (`writer`, `draft`, `S`, `P` 2-step, `E` 2-step, `compiler`), blind ID shuffler, freeze verifier |
| [kit/test_kit69.py](kit/test_kit69.py) | Unit test suite and synthetic end-to-end freeze + crossover dry run |

Status: **Registered 2026-12-10, unsigned; `kit69` built and tested (9/9 unit + dry-run tests passed).** No case pool generated and no model session run yet.
