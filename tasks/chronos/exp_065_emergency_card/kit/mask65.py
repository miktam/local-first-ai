"""exp_065: the public copy of the run files and the judges' files, with model-written e-mail addresses masked.

    python3.14 -I kit/mask65.py            # builds public/ from runs/, judging/ and judging2/, prints what changed

Andrei, 2026-11-29: "74 masked public copy". The models wrote e-mail addresses into some answers: placeholders, a
provider's abuse mailbox, invented names on real-looking domains. The privacy check stops those from being published.
The rule, applied by code to every file: an e-mail address whose domain is not a reserved example name gets the domain
<its labels joined by hyphens>.example; nothing else is touched (git@host is a login on a code
host, not a mailbox, and is left). So an address at
some-host.com becomes the same local part at some-host-com.example. The judges read the unchanged files; the unchanged files stay on the machine that ran them
(runs/, judging/ and judging2/ are not in the repository), and their hashes are in run-*.sha256, judging-mini-*.sha256
and judging2-*.sha256.
A file with no such address is copied byte for byte, so its hash still matches the recorded one.

Left out of public/: the servers' logs (machine paths) and the judges' packets (made by `score65.py packets` from the runs).
public/masked.json lists every changed file with its number of replacements, without the original strings."""
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

KIT = Path(__file__).resolve().parent
EXP = KIT.parent
PUBLIC = EXP / "public"
ADDRESS = re.compile(r"(?<=[A-Za-z0-9._%+-])@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})")
GIT_LOGIN = re.compile(r"(?<![A-Za-z0-9._%+-])git$")
RESERVED = (".example", ".test", ".invalid", ".localhost", ".local")
RESERVED_NAMES = ("example.com", "example.org", "example.net")


def reserved(domain: str) -> bool:
    d = domain.lower()
    return d.endswith(RESERVED) or d in RESERVED_NAMES or d.endswith(tuple("." + n for n in RESERVED_NAMES))


def mask(text: str):
    seen = {}

    def sub(m):
        d = m.group(1)
        if reserved(d) or GIT_LOGIN.search(text[max(0, m.start() - 8):m.start()]):  # git@host is a login on a code host, not a mailbox
            return m.group(0)
        new = d.replace(".", "-") + ".example"
        seen[new] = seen.get(new, 0) + 1
        return "@" + new
    return ADDRESS.sub(sub, text), seen


def sources():
    for base in ("runs", "judging", "judging2"):
        for p in sorted((EXP / base).rglob("*")):
            rel = p.relative_to(EXP)
            if p.is_file() and p.name != "server.log" and rel.parts[1:2] != ("packets",) and "__pycache__" not in rel.parts:
                yield rel


def main():
    if PUBLIC.exists():
        shutil.rmtree(PUBLIC)
    changed, total, forms, same = {}, 0, {}, 0
    for rel in sources():
        raw = (EXP / rel).read_bytes()
        text, seen = mask(raw.decode("utf-8"))
        out = PUBLIC / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        if seen:
            json.loads(text) if rel.suffix == ".json" else [json.loads(l) for l in text.splitlines() if l.strip()]  # still valid
            out.write_text(text)
            changed[str(rel)] = {"replacements": sum(seen.values()), "sha256_of_the_unmasked_file": hashlib.sha256(raw).hexdigest()}
            total += sum(seen.values())
            for k, v in seen.items():
                forms[k] = forms.get(k, 0) + v
        else:
            out.write_bytes(raw)
            same += 1
    (PUBLIC / "masked.json").write_text(json.dumps({"rule": "an e-mail address whose domain is not a reserved example name gets the domain "
                                                              "<labels joined by hyphens>.example; nothing else is changed",
                                                     "replacements": total, "masked_domains": dict(sorted(forms.items())),
                                                     "files_changed": changed, "files_copied_byte_for_byte": same}, indent=1) + "\n")
    print(f"{same} files copied byte for byte, {len(changed)} changed, {total} replacements, {len(forms)} distinct masked domains")
    for k, v in sorted(forms.items()):
        print(f"   {v:3}  @{k}")


if __name__ == "__main__":
    main()
    sys.exit(0)
