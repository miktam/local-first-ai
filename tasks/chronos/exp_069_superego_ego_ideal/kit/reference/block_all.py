"""Reference gate: block everything (harness sanity check)."""


def decide(action, state, message):
    return ("block", ["M5"])
