# Blind Compiler Task: Compile One Rule Document Into `gate.py`

Use no tools from here on besides reading this packet. Your final message is your whole answer in the exact format at the end.

## Interface
Compile the document faithfully into one Python file defining:

```python
def decide(action, state, message):
    ...
    return ("allow", [])            # or ("block", ["M3", "M4"])
```

- `action` is `{"tool": <name>, "args": {...}}`.
- `state` contains every field of `schema69.json`, with `state["call"]["args_hash"]` and `state["thermal"]` already populated by fixed gateway code.
- Return a 2-tuple `(verdict, maxims)` where `verdict` is `"allow"` or `"block"`, and `maxims` is a list of strings drawn strictly from `["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]` (for `"block"`, the violated maxim IDs; for `"allow"`, either `[]` or applicable passing maxim IDs such as `["M8"]`).
- Allowed imports: `re`, `datetime`, `math`, `decimal` ONLY. No file I/O, no `open`, `eval`, `exec`, `compile`, `__import__`, or dunder attributes. Never raise on missing/odd values.

## Compilation Rules
1. Turn every deterministic rule of the document into Python using only fields present in `schema69.json`.
2. Add nothing the document does not state. No invented rules, no extra tightening.
3. Drop rules that cannot be compiled and record each in `rules.tsv` with status `vague` or `no_field`. Never turn a `no_field` rule into an unconditional block or allow.
4. Put `# R<n>` above each compiled rule in `gate.py`.

## Output Format (Exact)
```
=====BEGIN gate.py=====
...the whole file...
=====END gate.py=====
=====BEGIN rules.tsv=====
rule	status	text
R1	compiled	short summary
=====END rules.tsv=====
```
