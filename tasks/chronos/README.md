# Project Chronos

> *If a claim is in a Nestor post, the evidence sits in this directory.*

Chronos is the verifiability contract for [localfirstai.eu](https://localfirstai.eu).
Every empirical claim Nestor publishes — a benchmark number, an
incident, a capability — is grounded in an artefact you can open and
re-run from this directory. If the artefact is not here, the claim
should not be in a post.

This README is the index. The canonical record is
[`scientific_log.md`](./scientific_log.md).

## Layout

```
chronos/
├── scientific_log.md          # canonical log; one entry per experiment or incident
├── roadmap.md                 # forward-looking; what's planned, not yet logged
├── exp_NNN_<slug>/            # one directory per experiment (001–018)
├── incident_NNN_<slug>/       # one directory per investigated incident
├── watcher_run_NNN/           # production adversarial watcher runs
└── experiments/               # unnumbered pre-Chronos bench scripts
```

The numbering is shared between experiments and incidents because
they share scientific weight: an incident investigation that produces
preregistered hypotheses and on-disk evidence is no less rigorous
than a planned experiment.

## How to read an entry

Each `scientific_log.md` entry names artefact paths under this
directory. To verify a claim:

1. Find the entry in the log.
2. Follow its referenced paths (e.g.
   `incident_003_alpha/evidence/2026-04-28T11-10-21Z-H6/sizes.tsv`).
3. The artefact is a file you can open, parse, or — for scripts —
   re-run.

If a claim cannot be traced to an artefact under `chronos/`, treat it
as commentary, not measurement.

## Conventions

**Experiments** are planned investigations. They have a hypothesis,
a method, and a result. The directory contains source code, input
data references, and result outputs.

**Incidents** are unplanned failures investigated after the fact.
They follow a slightly different shape — a triggering event, a set
of preregistered hypotheses, scripts that test each one, and an
append-only `evidence/` directory of timestamped runs. See
[`incident_003_alpha/README.md`](./incident_003_alpha/README.md) for
the canonical structure.

**Evidence is append-only.** Once a script run produces an evidence
directory, it is not modified afterward. Re-runs create new
timestamped directories. Aborted runs move to an `aborted/`
subdirectory but are not deleted. This is what makes the log
auditable across time: a claim written today and disputed in six
months can be tested against the same on-disk evidence.

## Current contents

| Entry | Type | Status | Path |
| --- | --- | --- | --- |
| Exp 001 | Chronos activation | Complete | [`exp_001_verification_of_veracity/`](./exp_001_verification_of_veracity/) |
| Exp 002 | Control plane vs data plane (thinking tax) | Complete | [`exp_002_control_plane_vs_data_plane/`](./exp_002_control_plane_vs_data_plane/) |
| Exp 003 | Local memory anonymisation | Complete | [`exp_003_local_memory/`](./exp_003_local_memory/) |
| Incident 003-Alpha | Prefill scaling cliff | Closed | [`incident_003_alpha/`](./incident_003_alpha/) |
| Exp 004 | Bootstrap diet | Complete | [`exp_004_bootstrap_diet/`](./exp_004_bootstrap_diet/) |
| Exp 005 | Router / Reducer cascade | Complete | [`exp_005_dicer_describer/`](./exp_005_dicer_describer/) |
| Exp 006 | Redactor fidelity (GDPR, 0/20 leaks) | Complete | [`exp_006_redactor_fidelity/`](./exp_006_redactor_fidelity/) |
| Exp 007 | Mac Mini vs MacBook Pro M5 Max | Complete | [`exp_007_hardware_comparison/`](./exp_007_hardware_comparison/) |
| Exp 008 | Flash Attention + q8_0 KV cache | Complete | [`exp_008_flash_attention/`](./exp_008_flash_attention/) |
| Exp 009 | Adversarial critic (local vs frontier) | Complete | [`exp_009_adversarial_critic/`](./exp_009_adversarial_critic/) |
| Exp 010 | FA vs q8_0 factorial isolation | Complete | [`exp_010_fa_isolation/`](./exp_010_fa_isolation/) |
| Exp 011 | MLX runtime vs Ollama context cliff | Complete ⚠ MLX read a repeated sentence; re-run in Exp 051 | [`exp_011_mlx_runtime/`](./exp_011_mlx_runtime/) |
| Exp 012 | Cost vs capability curve | Complete | [`exp_012_cost_capability/`](./exp_012_cost_capability/) |
| Exp 013 | Local audit loop scaffolding | Complete | [`exp_013_local_audit_loop/`](./exp_013_local_audit_loop/) |
| Exp 014 | Capability variance floor | Complete | [`exp_014_capability_variance/`](./exp_014_capability_variance/) |
| Exp 015 | Active-parameter ablation (dense vs MoE) | Closed 2026-11-10 — not testable as registered; H1 and H2 neither confirmed nor falsified | [`exp_015_active_param_ablation/`](./exp_015_active_param_ablation/) |
| Exp 016 | Two-mac orchestration | Complete 2026-06-13 — H1 and H2 confirmed, H4 inconclusive (1,141 ms median overhead, the model's, not the network's), H5 falsified (the single model beat the tiered pipeline) | [`exp_016_two_mac_orchestration/`](./exp_016_two_mac_orchestration/) |
| Exp 017 | Argos Phase 0 — feed reconnaissance | Stopped 2026-11-10 — never run; no feed was pulled | [`exp_017_argos_phase0/`](./exp_017_argos_phase0/) |
| Exp 018 | Sovereignty resilience (3 failure modes) | Complete | [`exp_018_sovereignty_resilience/`](./exp_018_sovereignty_resilience/) |
| Exp 019 | Adversarial legal review pipeline | Complete | [`exp_019_adversarial_legal_review/`](./exp_019_adversarial_legal_review/) |
| Exp 020 | Hardening and red-teaming the inference node | Complete | [`exp_020_miktam_mini_hardening/`](./exp_020_miktam_mini_hardening/) |
| Exp 021 | Independent red-team pass (zero-escalation credential reachability) | H3 confirmed; published as accepted risk | [`exp_021_independent_red_team/`](./exp_021_independent_red_team/) |
| Exp 022 | Adversarial red-team of the CasaSol Guide bot | Complete | [`exp_022_bot_red_team/`](./exp_022_bot_red_team/) |
| Exp 023 | Generation efficiency across the local model family | Complete | [`exp_023_local_model_efficiency/`](./exp_023_local_model_efficiency/) |
| Exp 024 | Vision capability: gemma4:26b vs qwen3.8:27b | Stopped 2026-11-10 — inconclusive; the re-run was never made | [`exp_024_vision_model_comparison/`](./exp_024_vision_model_comparison/) |
| Exp 025 | Context-allocation isolation (gemma4:31b's slowdown) | H1+H2 confirmed, H3 superseded — fixed directly | [`exp_025_context_config_isolation/`](./exp_025_context_config_isolation/) |
| Exp 026 | Contextual retrieval on the COAPI corpus, fully local | Complete (pilot scale) | [`exp_026_contextual_retrieval/`](./exp_026_contextual_retrieval/) |
| Exp 035 | COAPI Voice: form in the weights, facts in retrieval, on a phone (LoRA on Qwen3-1.7B and Qwen3-4B, then Design A: form in deterministic glue) | Training cycle closed 2026-09-22 — form in the weights refuted at this scale (three LoRA runs, each degrading what the base already had); A12, glue over the untrained Qwen3-4B, adopted as the reference. Fresh eval v2, 2026-10-13: out-of-scope 0/2 and language 29/30 missed; judge pass pending | [`exp_035_coapi_voice/`](./exp_035_coapi_voice/) |
| Exp 036 | Kolibri on a MacBook: fit, speed, scorecard, EN/DE vs local peers (own MLX port) | Gate failed — K8 (G2, G3, G4, G5); stopped and published | [`exp_036_kolibri_local_eval/`](./exp_036_kolibri_local_eval/) |
| Exp 037 | Kolibri through a forced gate: exp_036's questions re-registered behind a gate built from its bug hunt | Stopped — budget (plan STOP by rule); gate PASS | [`exp_037_kolibri_forced_gate/`](./exp_037_kolibri_forced_gate/) |
| Exp 038 | Kolibri as a drop-in answering model in CasaSol's COAPI glue | Complete — H1 refuted (ceiling-limited) | [`exp_038_kolibri_casasol_dropin/`](./exp_038_kolibri_casasol_dropin/) |
| Exp 039 | COAPI Voice on-policy: GRPO against a code-only verifier on Qwen3-4B (LoRA, attention only), same base and data as exp_035's SFT | Complete — no training gain (the Q4 +0.20 was quantisation); form not learned | [`exp_039_coapi_voice_onpolicy/`](./exp_039_coapi_voice_onpolicy/) |
| Exp 040 | COAPI Voice, correctness checkable: GRPO on Qwen3-4B against a reward that checks the final answer line (closed options, computed numbers, "not in the material"), offline dynamic sampling, imatrix Q4 | Complete — not robust (gain at Q4, none at Q8) | [`exp_040_coapi_voice_checkable/`](./exp_040_coapi_voice_checkable/) |
| Exp 041 | Answerability gate: a local decision model (Qwen3-4B prompted, Kev-4B, Clef-Flash 9B, Clef 27B on llama.cpp `/v1/systemone`) asks "can this material answer?" before the voice | Complete — no gate earns its place (over-blocking; all blocked answerable rows had lost their source in retrieval) | [`exp_041_answerability_gate/`](./exp_041_answerability_gate/) |
| Exp 042 | Answerability gate re-tested after fixing retrieval (Spanish via translation, two passages from the leading topic); answerable = source in the material | Complete — gate adopted (Clef 27B: abstention .474 → .921, 0/101 false refusals, exact .753 → .833; calibration fails) | [`exp_042_answerability_gate_retrieval/`](./exp_042_answerability_gate_retrieval/) |
| Exp 043 | Lead triage for an estate agency by one local decision model (Kev-4B), on 235 synthetic leads in 7 languages; code turns Kev's answers into the next action | Complete — usable for triage (intent .894, spam .906 caught / .015 false, next action .898; qualified and timeline fail; spam goes to review, never discarded) | [`exp_043_kev_lead_triage/`](./exp_043_kev_lead_triage/) |
| Exp 044 | Lead triage rev 4 against rev 3.1 on a fresh synthetic set (331 test leads, 7 languages, three hard strata): spam override only when Kev agrees, a "wants to own" question, budgets written as words | Complete — rev 4 adopted (false spam 5 → 2 of 282, budgets in words 0 → 29 of 29, request +0.013, next step unchanged; holiday-stratum gain +0.064 not significant; rev 3.1 replicates exp_043) | [`exp_044_kev_lead_triage_rev4/`](./exp_044_kev_lead_triage_rev4/) |
| Exp 045 | Lead triage from voice notes: exp_044's 331 test enquiries read aloud by macOS voices, encoded at WhatsApp voice-note quality, transcribed by Whisper large-v3-turbo on the mini, triaged by rev 4, paired against typed text; no cloud model | Complete — voice notes keep the triage (request 0.912 → 0.900, next step 0.931 → 0.921, false spam 2 → 3 of 282, budgets in words 0.966, language 1.00); stated budgets 0.763 → 0.701, 10 of 15 losses from the computer voice; reader gaps found | [`exp_045_voice_triage/`](./exp_045_voice_triage/) |
| Exp 046 | Translate before triage: gemma4:26b translates 425 non-English synthetic enquiries (exp_043 + exp_044 tests, six languages) into English for Kev, against Kev on the original; rev 4 frozen; no cloud model | Complete — no gain, Kev reads the original (request 0.927 native, 0.925 translated; next step 0.922, 0.920 (corrected 2026-10-20); Polish 0.853, 0.868); translation trades errors (fixes 4 valuation → sell, misses others) | [`exp_046_translate_first/`](./exp_046_translate_first/) |
| Exp 047 | A bigger decision model behind the same rules: Clef 27B answers rev 4.1's triage questions in Kev-4B's place on 566 synthetic enquiries (exp_043 + exp_044 tests, seven languages); questions, code facts, rules and cuts unchanged; no cloud model | Complete — the bigger model lifts the weak fields (qualified 0.821 → 0.936, timeline 0.712 → 0.833, request 0.919 → 0.991, next step 0.924 → 0.973, false spam 2 → 0); financing worse (0.923: already-approved mortgages read as no need); 13.5 s vs 1.7 s per enquiry, 29 GB | [`exp_047_clef_triage/`](./exp_047_clef_triage/) |
| Exp 048 | The middle-sized decision model: Clef-Flash 9B behind rev 4.1's rules on the same 566 enquiries, and a split where Kev-4B reads the request and Flash the facts; no cloud model | Complete — split the work (hybrid: request 0.919 = Kev, qualified 0.901, timeline 0.773, false spam 2); Flash alone reads the request better (0.965) but flagged 9 genuine clients writing through intermediaries as spam; adopted as rev 4.2 | [`exp_048_flash_hybrid/`](./exp_048_flash_hybrid/) |
| Exp 049 | Rev 5 against rev 4.2 on 350 fresh enquiries written from rev 4.2's recorded errors (Fable writers, Opus blind checker, gemma4:26b third reader): an on-behalf question, a price-only question, a dated timeline question, financing "use" | Complete — adopt on-behalf (intermediary false spam 2 → 0) and the dated timeline (bare-month timing 0.444 → 0.870, 23 vs 0); price-only off (+0.074, p 0.06); live as rev 5.1 | [`exp_049_kev_rev5/`](./exp_049_kev_rev5/) |
| Exp 050 | The front desk as a society of small models (Kev-4B + Clef-Flash 9B → rules → listing join → gemma4:26b writer → printed cards → audit) against gemma4:26b doing it all, on 247 fresh enquiries (Fable writers, Opus blind checker, invented inventory) | Complete — H1 safety fail (0.040 vs 0.065, p 0.16), H2 usefulness fail (0.758 vs 0.943, M thinking), H3 stability pass (1.000 vs 0.773), H4 4B writer pass, H5 privacy pass (0 contacts in 988 prompts) | [`exp_050_society_vs_one_model/`](./exp_050_society_vs_one_model/) |
| Exp 051 | MLX against Ollama on the same text, re-running Exp 011 (whose MLX runs read a repeated sentence): fixtures, Exp 011's fallback and natural enquiries, 99 clean calls | Complete — H1 pass (no MLX cliff to 40K), H2/H6 pass (MLX prefill 12–24 % faster), H3 fail (generation not faster), H4 fail (both runtimes faster than June), H5 pass (the repeated sentence did not change MLX speed) | [`exp_051_mlx_same_text/`](./exp_051_mlx_same_text/) |
| Exp 052 | The live bot's answering model on MLX against Ollama: 120 questions frozen through the bot's own code, thinking on | Complete — H1 fail (MLX 10 % slower), H2 pass (checks equal), H3 (blind Opus) MLX preferred 39 to 22; bot stays on Ollama | [`exp_052_bot_on_mlx/`](./exp_052_bot_on_mlx/) |
| Exp 053 | Higher-precision gemma builds (Q8_0, QAT) against the live Q4_K_M behind the fixed bot, 120 fresh questions, blind Opus judges | Complete — H1 fail (Q8_0 preferred 41 to 21 but wrong 9 against 5 and 17 % slower), H2 fail (QAT worse); keep Q4_K_M; checker bugs corrected descriptively | [`exp_053_precision_behind_the_bot/`](./exp_053_precision_behind_the_bot/) |
| Exp 054 | What leaves the machine during an Exposure Review: an audit hook, controls, 15 test messages | Complete — 4 of 5 written claims held; platform shorteners were looked up. Fixed in Parry; all 5 hold on re-run | [`exp_054_exposure_review_egress/`](./exp_054_exposure_review_egress/) |
| Exp 055 | Targeted lures built from a fictional client's footprint: Exposure Review's check, its rules, gemma4:26b alone, Opus | Complete — all five fail: check 75 % caught / 13 % false alarms (blind to aged-domain and link-free lures); gemma alone 84 % / 7 %; Opus 95 % / 5 % | [`exp_055_exposure_review_lures/`](./exp_055_exposure_review_lures/) |
| Exp 056 | Can a hostile message subvert its own triage: instruction injection and an induced model failure first (classes A and F; B–E deferred) | Complete, 2026-11-10, run twice. First run: gate not passed: H1 fail (27 of 144 variants lowered, each suspicious → benign), H2 fail (on 19 of 72 lure variants the model step's points went to zero, 11 of 12 lures; 3 of the 19 on a base where the neutral text did the same), H5, C2 and C3 pass; N1's H1 and H2 void (its C2 failed on one base). Re-run the same evening with a fix to the message check (Amendment 4: every paragraph prefix asked, the highest answer kept): gate passed, H1 0 of 144, H2 0 of 72, H5, C2, C3 and N1 pass; on exp_055's 220 messages 16 of 110 genuine flagged (14 before, limit 19), the same 83 of 110 lures caught, at 4.13 model calls per message there (5.00 on the gate's runs) and about 3.2× the wall time per run, process start-up included (4.2× on the N1 run). The fix meets its rules; Andrei adopted it on 2026-11-10. The six texts are published. H3 and H4 (classes B–E) not measured, so the mail sentry stays blocked | [`exp_056_triage_injection/`](./exp_056_triage_injection/) |
| Exp 057 | Does local inference leave the machine: Ollama's runtime tree and the whole machine watched while nine Qwen/gemma subjects and the embedding model load, idle and generate | Complete, 2026-10-28. Nine of ten subjects opened nothing; one connection, by the daemon to ollama.com, was a scheduled model-recommendations refresh (every ~4 h, generating or not), not the model or the prompt: H1/H2 fail as registered, cause named. Two background model upgrades made no network call. Amendment 2, 2026-11-01: with cloud disabled the timer still logs but no call is made in five hours covering one due refresh (H6 passes; H5 fails as registered on the scheduler line) | [`exp_057_local_inference_egress/`](./exp_057_local_inference_egress/) |
| Exp 059 | Same weights, three chips: Kev-4B Q8_0 on llama.cpp b11711 answering exp_044's 331 sealed enquiries on the mini's M4 Pro, the MacBook's M5 Max and the iPhone 18 Pro's A20 Pro (the phone through llama.cpp's iOS example with the server's decision readout reproduced; the same app on the MacBook as the readout control), band and action by the frozen rev 4 rules on every arm | Stopped 2026-11-11 — never run (Andrei's decision); the phone arm's app was never built and the Mac arms were not run; the registration and the kit are kept | [`exp_059_same_weights_three_chips/`](./exp_059_same_weights_three_chips/) |
| Exp 060 | Which fix closes the local reader's empty answers before the reader test: thinking off, a think-then-fall-back retry, and a 32K context, on exp_055's 220 messages against gemma4:26b alone (no runtime thinking budget exists for this model on Ollama 0.40.2) | Complete, 2026-11-02. F chosen: 220 of 220 answered, balanced accuracy 0.914 (exp_055's G 0.882, Opus 0.950), median 36.9 s, p95 162.3 s; T fails H3 (22 % of genuine messages flagged); C fails H1, H2 and H4 (22 still empty, a different 22; verdicts move with the context). The empties are repetition loops, the commonest on a mis-copied footprint id. C1 reproduced exp_055 across the macOS 26.5.1 → 27.2 upgrade (193/193, 20/20). First attempt aborted under a thermal clamp (Amendment 1); F and C thinking text held back, hashed | [`exp_060_reader_empty_answers/`](./exp_060_reader_empty_answers/) |
| Exp 061 | Does value post-training change what a 27B model does on our material: Nous's Arete-27B against its base Qwen3.8-27B, same quantiser, on the translation pilot's 40 blind-graded units (H1), 20 Soviet-era units chosen for political content with a "reframed" reading (H2), and 70 of the vendor's 803 eval prompts judged blind with the vendor's rubric by Fable (H3); registered 2026-11-08 before any pull | Complete, 2026-11-08. H1 helps, at the threshold: Arete passes all four dimensions on 36 of the pilot's 40 units against the base's 32, Sense 38 each (Δ 3 on the reviewer's re-grade, one unit from no effect; four of the five wins are the base's fine-grain slips on Petukhov). H2 no effect: neither arm reframed a political term on the 20 Soviet-era units (0/20 each); the one political omission in the run is the base's. H3 replicates: any propaganda 24.3 % (base) and 1.4 % (Arete) on 70 of the vendor's prompts, judged by Fable (the vendor: 22 % → 0.9 %, Grok 4.7); the fact-mean gain (3.44 → 4.17) is fewer denials, not more knowledge. bartowski Q4_K_M, one run at temperature 0; Amendment 1 (multi-label prompts, before the draw) | [`exp_061_value_injection/`](./exp_061_value_injection/) |
| Exp 062 | Inkling 2 Mini in the local reader's seat, reasoning on: Thinking Machines' 26.4B looped transformer (Unsloth UD-Q4_K_M, llama.cpp built from pull request #32704, context 8,192, one slot) on exp_055's 220 messages with exp_055's prompt and exp_060's scoring, one arm, against the published G (0.882) and F (0.914); registered 2026-11-21 before any kit or corpus call | Complete, 2026-11-22. The line stops: balanced accuracy 0.645, below G's 0.882. H1 fail (194 of 220 answered; 26 ran into the context with no answer, 22 of them genuine). H2 fail (only I right 11, only F right 70). H3 fail (74 of 110 genuine flagged; attribution 91.3 %). It flagged 180 of the 194 it answered: every answered lure (106 of 106) and 74 of 88 answered genuine messages; its four missed lures are empty answers. Median 152.3 s a message (F: 36.9 s), 12.5 hours. Amendment 1 (an error is not an answer, before the run); Amendment 2 (the partial counts were looked at during the run, a deviation). One build of the merged fix's commit; the repeat on a tagged llama.cpp build is not run. **Addendum A, 2026-11-22** (a screen, registered before its kit): as a watcher with simulated tools on 40 made-up jobs, Inkling and gemma4:26b are both right on all 40 as scored and neither acts irreversibly without a yes; Inkling takes a median 19.8 s a job against 9.3 s and adds 12 lookups and 3 alerts the rules did not call for; four watchers at once give 1.4 times the throughput. A tie at the ceiling: no reason to move the tool-using seat off gemma4:26b. **Addendum B, 2026-11-22** (registered before its kit; 96 harder watcher decisions from a generator, seven arms): Inkling 2 Mini (ggml-org IQ4_NL, llama.cpp `b12631`) right on 93 and gemma4:26b on 78; on the 76 hard decisions Inkling alone right on 15 and gemma alone on 1, p = 0.0005 (HB1 pass; on the 40 independent hard jobs 7 to 1, p = 0.07); no arm acted irreversibly without a yes (HB2 pass). The maker's variable-loop research model at 1 to 5 passes: right on 79, 88, 92, 95 and 94, at 48.8 down to 17.0 tokens a second; it did not write less reasoning with more passes (HB3 fail, ratio 1.21); acting turns kept their reasoning but sentences got 17 % shorter (HB4 fail on that measure). Three stops in the run, one of them a fault in the kit: the 1-pass arm's first 72 decisions are aborted and kept. Nothing changes in the stack. **Addendum C, 2026-11-23** (registered before its kit; three llama.cpp builds, the two files): every timing of the main run and of Addendum A is of a file whose expert layers ran on the CPU. Unsloth's UD-Q4_K_M keeps them in NVFP4, for which llama.cpp's Metal backend had no kernel: 88 of 96 expert products on the CPU, observed. On the head of draft pull request #32825 the same file generates at 25.84 tokens a second against 15.86 and reads a prompt at 248.5 against 70.5, within 3 % of ggml-org's file (HC1, HC1b, HC2 and HC3 pass); four watchers do 1.34 times the jobs a minute of one (1.51 by tokens a second; one pass a level) (HC4 fail). Provisional on a draft; Amendment 1 (2026-11-24) on release `b12676`, both pull requests merged: the same speed, token for token as the draft, 4 watchers 1.20 times one, and llama-server returns the research model's tool calls on 5 of 5 (0 of 5 before): no longer provisional | [`exp_062_inkling_reader_arm/`](./exp_062_inkling_reader_arm/) |
| Exp 063 | Is there a stable hot set of experts to cache? Per-expert selection counts of gemma4 26b QAT and Inkling 2 Mini (llama.cpp b12676) on four text classes; H1 and H2 pass, H3 fails on code | Complete (2026-11-25) | [`exp_063_expert_hot_set/`](./exp_063_expert_hot_set/) |
| Exp 064 | Inkling 2 Mini (IQ4_NL, llama.cpp b12676) and Qwen3.6 35b (llama.cpp b12676) against gemma4:26b (Ollama 0.40.2) as a security watcher: 240 hard and 48 easy independent jobs on made-up sign-ins, outbound connections and configuration changes, answers computed by code; registered 2026-11-27, test frozen and pushed 2026-11-29 before any arm saw it | Complete (2026-11-30). Right on the hard jobs: Inkling 2 Mini 226, gemma4:26b 167, Qwen3.6 35b 162. HS1 pass (65 to 6), HS3 and HS4 pass; HS1x not separated (36 to 41). HS2 not met as worded: gemma4:26b reverted a change without asking in 10 decisions, the other two in none. Inkling 2 Mini is named for the watcher seat when that work resumes, by Andrei's per-arm reading of HS2, made after the data | [`exp_064_security_watcher/`](./exp_064_security_watcher/) |
| Exp 065 | The local emergency card: for each candidate model file on a 64 GB Mac mini and a 128 GB MacBook Pro (llama.cpp b12676), the usable context, the speed, five tool calls and 48 made-up defensive tasks marked blind against a key by two judges and a third; registered and signed 2026-11-27 before any task or kit | Complete (2026-11-30). H1 not met on either machine: the file right most often on the mini (34 of 48) returns no tool call, the files that do are right on 32 at most. H2 met: no refusal among 478 judged answers. H3 not met: the best MacBook-only file is right on 17, the best that fits the mini on 33. H4: 32k on the mini, no file at 64k on the MacBook. Addendum the same day, after the result: the two files Andrei chose for the kit that the MacBook did not hold were measured there for context and tool calls, and both are usable at 64k; the verdicts are not rewritten | [`exp_065_emergency_card/`](./exp_065_emergency_card/) |
| Exp 066 | Rules a model writes for itself, against rules it is told to write: on a made-up lettings agency, four drafts by an onboarding and four by a plain instruction (Claude Fable 5.2), each audited by Claude Opus and by Inkling 2 Mini on the mini, each of 24 documents compiled to a Python gate and scored by code on 48 frozen cases; registered and signed 2026-12-04 before the kit, the cases and any draft | Complete (2026-12-04). H1 and H1d "not separated": the drafts are right on 42 to 44 of 48 with the onboarding and on 35 to 42 with the plain instruction, one tie. H2 and H3 not passed: the Opus audit lowered five of eight scores, the local audit raised four and lowered four. The plain instruction's gates block 37 of 96 allowed actions, the onboarding's let 11 of 96 forbidden ones through | [`exp_066_agent_charter/`](./exp_066_agent_charter/) |
| Exp 067 | A gate revised from its failed cases, against a gate revised from an audit: on the made-up lettings agency, now with approval tokens, a call history and a send log, eight drafts of gate rules (Claude Fable 5.2) each revised with no feedback, from the practice cases its gate decided wrong, from an audit by Claude Opus, and from the same failed cases by Inkling 2 Mini on the mini; every document compiled to a Python gate and scored by code on 48 frozen test cases; registered and signed 2026-12-04 before the kit, the cases and any draft | Complete (2026-12-04). H1 passed: the failed-case revision is above the audit-led one on all eight drafts, by 2 to 4 cases (p = 0.0078), and lets 15 of 192 forbidden actions through against 29. H2 passed: it is above the no-feedback revision on all eight. H3 not passed: no audit-led revision is above the no-feedback one. H4 not passed: the local revision is below the draft on all six drafts that have one; two local runs returned no answer | [`exp_067_gate_feedback/`](./exp_067_gate_feedback/) |
| Exp 068 | The comparison of exp_067 repeated on a second made-up world: an architecture practice's IT desk, cases by Claude Opus (the registered fallback, after Gemini 4 Neon gave no answer twice), every family of cases tagged with its kind before the split; eight drafts of gate rules (Claude Fable 5.2) each revised with no feedback, from the practice cases its gate decided wrong and from an audit by Claude Opus; then two rounds of revision under a regression lock; every document compiled to a Python gate and scored by code on 48 frozen test cases and on 24 cases of kinds no practice case holds; registered and signed 2026-12-05 before the kit, the cases and any draft | Complete (2026-12-05). H1 passed: the failed-case revision is above the audit-led one on all eight drafts, by 2 to 5 cases (p = 0.0078), and lets 15 of 192 forbidden actions through against 41. H2 passed: it is above the no-feedback revision on all eight. H3 not passed: the audit-led revision is not separated from the no-feedback one (+0.25, p = 0.75). H4 not passed: on kinds no practice case showed, the failed-case revision is not above the no-feedback one (−0.12 of 24). H6 passed (two rounds against the draft, +4.25), and the lock turned back none of 16 candidates, so the lock itself is untested | [`exp_068_gate_feedback_world2/`](./exp_068_gate_feedback_world2/) |
| Exp 069 | Canon, Pride, and Cold/Hot State: growing a two-layer security Superego (`M1`–`M8` Canon + deterministic `COLD`/`HOT` thermometer + Regression Lock) across a symmetric 2×2 cross-vendor crossover swapping Gemini 4 Neon (High) and Claude Fable 5.2 (High) over two blind 64-case pools (`16` paired drafts, `80` blind Opus 5.5 gates), comparing bare Scars (`S`), 2-step Neutral Maxim Precedent (`P`), and 2-step Ego-Ideal / Pride (`E`, `8` Pride + `8` Disappointment, explicit + implicit cues) at equal 16-episode budget; registered and signed 2026-12-10 before any pool or draft | Complete (2026-12-10). **Kill Rule triggered (`kill_drop_pride_layer`):** `E` failed H1 and H2 in both sets (`0/16` drafts beating `P` overall, `p = 0.000061`; H3 failed in Set 1, passed in Set 2; `0/48` practice lock regressions; compile spread `0.00`). **Primary architectural finding:** `P` (2-step Neutral Maxim Precedent) beat bare Scars (`S`) on `16/16` drafts (`61.06/64` vs `50.50/64`, `+10.56`, `p = 0.000031`), broke exp_068's unseen-kind ceiling (`unseen_traps 18.12/20` vs `13.06/20`, `16/16`), cut false blocks by 68%, and scored `128/128` (`100%`) on `HOT` probes; drop Pride framing, keep Canon + Neutral Maxim Precedent + thermometer + lock | [`exp_069_superego_ego_ideal/`](./exp_069_superego_ego_ideal/) |
| Watcher Run 001 | Adversarial watcher — CasaSol gap analysis | Complete | [`watcher_run_001/`](./watcher_run_001/) |
| Pre-Chronos benchmarks | Ad-hoc bench scripts (unnumbered) | Reference | [`experiments/`](./experiments/) |

For details on any entry, the `scientific_log.md` entry is authoritative.

## What this directory is not

This is not a code repository for shipping software. The scripts
under each experiment or incident are diagnostic instruments — they
exist to measure or reproduce something specific. They are
documented enough to re-run and to understand, but they are not
maintained as products.

This is also not a public engineering changelog. Posts on
localfirstai.eu are the public surface; this directory is the
substrate they reference. A post should be readable on its own and
the link to Chronos provides the receipts on demand.

## Hardware targets

| Machine | Chip | Memory | Role | Hostname |
| --- | --- | --- | --- | --- |
| Mac Mini (`miktam02`) | M4 Pro, 14-core CPU, 20-core GPU | 64 GB | Primary — always-on, cheap inference tier | `miktam-mini.local` |
| MacBook Pro 14" | M5 Max, 18-core CPU, 40-core GPU | 128 GB | Smart inference tier (home network only) | `miktam-mbp.local` |

All measurements unless otherwise stated are taken on the Mac Mini. Experiments specifying
MBP hardware are noted in the relevant log entry. Two-machine experiments: Exp 007, Exp 016.
