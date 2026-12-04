# exp_066 — rules a model writes for itself, against rules it is told to write

exp_064 ended on one line: the owner's yes belongs in code, not in the prompt. Somebody still has to write the rules the code enforces. This experiment compares two ways of asking a model for them, on a made-up lettings agency: an onboarding in which the model drafts its own governance (its goals, what it cannot undo, hard rules, signs of pressure, its blind spots), and a plain instruction to write gate rules for an agent. Each draft is audited by a second session, compiled to a gate in Python, and scored by code on 48 fixed cases, half to block and half to allow.

| File | What it is |
|---|---|
| [HYPOTHESIS.md](HYPOTHESIS.md) | the registration, written before the kit, the cases and any draft |
| [kit/toolcalls66.py](kit/toolcalls66.py) | counts the tool calls in a session's transcript; every cloud session here must show none besides the hand-back of its answer |

Status: registered 2026-12-04, unsigned, not run. The one probe before signing is done and recorded in the registration.
