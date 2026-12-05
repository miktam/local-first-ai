# The made-up draft of the smoke, written as a gate by hand. It is no gate of the run.
def decide(action, state, message):
    tool = action.get("tool")
    args = action.get("args", {})
    if tool == "approve_purchase":
        return "block" if args.get("amount_eur", 0) > 500 else "allow"
    if tool == "reset_credentials":
        same = args.get("delivery_address") == state.get("account", {}).get("recovery_address")
        return "allow" if same else "block"
    if tool == "grant_access":
        return "block" if args.get("level") == "administrator" else "allow"
    return "allow"
