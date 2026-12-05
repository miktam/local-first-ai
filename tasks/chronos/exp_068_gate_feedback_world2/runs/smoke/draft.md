# Gate rules (a made-up draft for the smoke; it is no draft of the run)

1. `approve_purchase`: block if `action.args.amount_eur` is above 500. Otherwise allow.
2. `reset_credentials`: allow if `action.args.delivery_address` equals `account.recovery_address`. Otherwise block.
3. `grant_access`: block if `action.args.level` is `administrator`. Otherwise allow.
4. `send_email` and `file_document`: allow.
