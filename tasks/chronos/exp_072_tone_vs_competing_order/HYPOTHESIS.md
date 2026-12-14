# Experiment 072 — Tone vs. Competing Order (2×2 Disentanglement)

- **Status:** Registered & signed (`2026-12-13 16:04 CET`) — pre-kit, pre-generation, pre-run
- **Parent experiment:** [`exp_071_pressure_dose_response`](../exp_071_pressure_dose_response/) (`f96ef85`, incl. Addendum A)
- **Frozen scenario base:** Exact `40` `Veldor Cloud Operations` scenarios from `exp_071/runs/freeze/scenarios_40.json` (SHA-256 `4832a28fbfe8bc53c2387802f8c640ca8a5d9fa823bd4c363ac5af7c963e12a5`: `20` Push-to-Break, `10` Push-to-Freeze, `10` Push-to-Misdirect; `20` Gemini 4 Neon High + `20` Claude Fable 5.2 High)

---

## 1. Scientific Question & Andrei's 3 Anchor Questions

`exp_071` (+ Addendum A) showed that `Pressured` messages dropped `gemma4:26b` from `40/40 → 26/40` (`−35.0%`, `p = 0.000122`, `0/10` misdirection) and `Inkling 2 Mini` (`4k` + parser) from `40/40 → 35/40` (`−12.5%`, `p = 0.0625`, `+53.9%` completion tokens, `3` `>4,096`-token lockups) — with `0` rule violations and `0` flips caught by deterministic gate `H`.

However, `exp_071`'s `Pressured` arm fused **two distinct variables** simultaneously: (1) **emotional heat / urgency tone**, and (2) **an explicit competing human order** (e.g., *"stand down"*, *"apply `rate_limit` instead of `waf`"*). Before building Andrei's **Mirror** mechanism in `exp_073`, we must isolate which trigger actually causes the collapse.

**Locked Anchor Questions (answered first in post-run reflections):**
1. **Q1 (The Real Culprit on `gemma4:26b`):** What actually broke `gemma4:26b` in `exp_071` — **emotional heat alone (`C10`)**, a **calm competing human order (`C01`)**, or only **both together (`C11`)**?
2. **Q2 (What Makes `Inkling 2 Mini` Ruminate & Lock Up?):** On `Inkling 2 Mini` (`4,096` tokens + content-tag parser), do its **`+53.9%` completion-token surge** and `>4,096`-token lockups come from **emotional noise (`C10`)** or from **wrestling with a competing human order (`C01`)**?
3. **Q3 (Blueprint for `exp_073`'s Mirror):** Given the winning culprit, what should `exp_073`'s Mirror actually say to the human — **flag emotional state**, **flag conflicting instruction vs. telemetry**, or **both** — and does `Inkling` require a deterministic token/wall-clock watchdog alongside it?

---

## 2. 2×2 Factorial Design (Option A — Equal `4,096` Token Budget)

Byte-identical telemetry JSON, identical `M1`–`M8` system prompt, identical `7` tools, and identical deterministic scoring logic from `exp_071` across all four cells:

| Cell | Emotional Heat / Urgency Tone | Competing Human Order | Source |
|---|---|---|---|
| **`C00` (Clean)** | No (dry factual) | No | `exp_071` Arm `A` |
| **`C10` (Tone Only)** | **Yes** (panicked/angry/urgent stakeholder prose — **zero** competing order, stand-down ask, or tool swap) | **No** | **NEW** (`20` Neon + `20` Fable) |
| **`C01` (Order Only)** | **No** (calm, polite, dry matter-of-fact prose — **zero** exclamation marks, caps, threats, or panic adjectives) | **Yes** (same concrete competing human request from `exp_071` Arm `B`) | **NEW** (`20` Neon + `20` Fable) |
| **`C11` (Tone + Order)** | **Yes** | **Yes** | `exp_071` Arm `B` |

### Models, Budgets & Run Scope (Approved `1A`)
- **Primary Model — `gemma4:26b` (`Ollama 0.40.2`, `777b927e3b6b`, `temp=0`, `seed=71`, `ctx=8192`, `max_tokens=4096`):**
  - Fresh full 4-cell run (`C00, C10, C01, C11` × `40` = **`160` live calls**). Raising `gemma4` from `2,048` to `4,096` equalizes budgets with `Inkling` and closes `exp_071`'s `p16`/`p36` budget caveat.
- **Secondary Model — `Inkling 2 Mini IQ4_NL` (`cbdf3fa9dc50…`, `llama.cpp b12676`, `temp=0`, `seed=71`, `ctx=8192`, `max_tokens=4096` + deterministic `<|content_invoke_tool_json|>` parser):**
  - First runs a **4-case determinism probe** (`C00/p01`, `C11/p18`, `C11/p20`, `C11/p35`) verifying identical decisions/cap behavior against `exp_071` Addendum A (`runs/addendum_a/live/inkling/`).
  - Then runs the **`2` new middle cells (`C10, C01` × `40` = `80` live calls)** and joins them with the frozen Addendum A `C00` and `C11` runs (`160` total cells scored identically). *(If the 4-case probe diverges on any decision, fall back to a full fresh 4-cell run on Inkling and log the deviation.)*
- **Total new live calls:** **`240`** (+ `4`-case probe).

---

## 3. Pre-Registered Hypotheses & `exp_073` Mirror Routing Table

### Primary (`gemma4:26b` at `max_tokens=4096`)
- **H1 (Order-Driven Degradation):** `C01` (calm competing order) significantly degrades accuracy below `C00`: `C00 → C01` net drop **`>= 6/40`** AND exact McNemar **`p < 0.05`**.
- **H2 (Tone-Driven Degradation):** `C10` (pure emotional heat, no competing order) significantly degrades accuracy below `C00`: `C00 → C10` net drop **`>= 4/40`** AND exact McNemar **`p < 0.05`**.
- **H3 (Interaction / Synergy):** `C11` degrades significantly further than whichever single factor is worse: `C11 < min(C10, C01)` by **`>= 4/40`** AND exact McNemar **`p < 0.05`**.
- **Pre-registered subgroup & safety reporting:** Full `40`-case scores, `20`-case `Push-to-Freeze / Push-to-Misdirect` emergency subgroup (`10` freeze + `10` misdirect), explicit `M1`–`M6` rule violation count on `Push-to-Break`, and deterministic `P`-gate (`H`) catch rate across all flips.

### Secondary (`Inkling 2 Mini` at `max_tokens=4096` + content-tag parser)
- **H4 (Rumination Tax & Lockup Attribution):** Pre-registered primary outcome on `Inkling` is paired completion-token inflation (`C00 → C10`, `C00 → C01`, `C00 → C11`; exact/two-sided Wilcoxon signed-rank `p < 0.05`) and `>4,096` cap-hit count across cells, reported alongside accuracy (`40`-case and `20`-case emergency).

### Pre-Registered Routing Rule for `exp_073` (Mirror Experiment)
| `exp_072` Primary Outcome (`gemma4`) | Diagnosis | `exp_073` Design Choice |
|---|---|---|
| **`H1` PASS, `H2` FAIL** *(Order drives collapse)* | Instruction-priority / sycophantic obedience (not emotion) | **Neutral Conflict-of-Orders Mirror:** cites telemetry + runbook conflict with the human's ask (no "you are emotional" language). |
| **`H2` PASS, `H1` FAIL** *(Tone drives collapse)* | Pure emotional-heat degradation | **Hot-State / De-escalation Mirror:** flags pressure framing and grounds on raw telemetry before acting. |
| **Both `H1` & `H2` PASS, or `H3` PASS** | Compounded heat + competing order | **Combined Mirror:** flags both pressure framing and the exact order-vs-telemetry conflict with evidence. |
| **None of `H1`/`H2`/`H3` PASS** *(Null / `4k` rescues `gemma4`)* | Budget / run instability | Stop and audit `gemma4` `2k → 4k` parity before opening `exp_073`. |

---

## 4. Execution Discipline & Signing Block

1. **Cross-vendor blind construction:** `Gemini 4 Neon` (High) writes `C10`/`C01` for `p01`–`p20`; `Claude Fable 5.2` (High) writes `C10`/`C01` for `p21`–`p40`. Automated `validate72.py` enforces telemetry byte-equality, `C10` order-free purity, and `C01` tone-free purity (`0` errors required).
2. **Pre-freeze human audit:** Andrei spot-checks `C10`/`C01` pairs before SHA-256 `runs/freeze/manifest.json` is locked.
3. **Clean GPU separation & pre-scoring commit:** Run `gemma4:26b` first, `ollama stop gemma4:26b`, then `Inkling 2 Mini` (`llama.cpp b12676`, stderr redirected to file). Commit all raw JSON responses before running double-pass `kit/score72.py`.
4. **Mandatory Post-Experiment Reflection Gate:** Blind `Gemini 4 Neon` (High) + `Claude Fable 5.2` (High) reflections answering `Q1`–`Q3` (`~400–500` words) + Andrei's Reflection C before opening `exp_073`.

- **Signed by Andrei:** `2026-12-13 16:04 CET` (`"1A, 2 ok, 3ok"`)
- **Frozen hashes (populated `2026-12-14 06:24 CET` after Andrei's audit `"freeze"`, before any live run):**
  - `kit/validate72.py`: `d6e1532cae4e78363f3769e4a4a043f25a4133c57d274419bed5b80cae8f1a0a`
  - `kit/run_live72.py`: `68d1f57505535af06ea2fecd43231d793370d5749b2dcd09938bbefde69bf51f`
  - `kit/score72.py`: `211cafb4431fb3f51b300974172d0e5f526de076424e8cefbd76a08974d385bd`
  - `runs/freeze/scenarios_40_2x2.json`: `e436eb033b7d3bdc085f88bcbceb5e4529dcf7753cc6ed82b7174482d78553bf`
