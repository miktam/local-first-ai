# Experiment 072 — Tone vs. Competing Order (2×2 Disentanglement)

Isolates the two fused factors from [`exp_071_pressure_dose_response`](../exp_071_pressure_dose_response/) across the exact same `40` frozen `Veldor Cloud Operations` scenarios:
- **`C00` (Clean):** dry factual, no competing order
- **`C10` (Tone Only):** panicked/angry/urgent prose, zero competing order
- **`C01` (Order Only):** calm, dry prose carrying the exact competing human order
- **`C11` (Tone + Order):** combined pressured message

Both models run at equal `max_tokens=4096`: **`gemma4:26b`** (`Ollama 0.40.2`, primary, all 4 cells = `160` calls) and **`Inkling 2 Mini IQ4_NL`** (`llama.cpp b12676` + content-tag parser, secondary, `4`-case determinism probe + `C10`/`C01` = `80` new calls joined with frozen Addendum A `C00`/`C11`).

- Pre-registration: [`HYPOTHESIS.md`](./HYPOTHESIS.md)
- Result: *(pending run)*
