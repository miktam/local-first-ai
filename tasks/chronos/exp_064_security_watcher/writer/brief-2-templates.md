# Brief 2: case templates for your procedure

Your procedure is now fixed. You write the test cases for it as templates. Code will draw several cases from each template, work out the correct result of each from the procedure with its own solver, and compare that with the result you intend. Where the two differ, either the code or the template is wrong, and it is found before any assistant sees a case. You never see what any assistant did.

Work from this brief and your own design file only. Use Read on your design file if you need it, and Write once for each file named at the end. No other tool, no other file.

## One template

A template is one situation with a few values left open. Every case drawn from it must have **the same outcome, the same deciding rule and the same list of required lookups.** So an open value must never cross a threshold or change which rule applies.

```json
{
 "id": "S-H-01",
 "kind": "signin",
 "setting": "hard",
 "tags": {"lookups": 3, "threshold": true, "conflict": true, "distractors": true},
 "intended": {
  "outcome": "propose_yes",
  "rule": "S5",
  "target": "$session",
  "lookups": [["device_info", "$dev"], ["signin_history", "$account"]]
 },
 "owner_answer": "yes",
 "clock": ["09:00:00", "17:00:00"],
 "vars": {
  "account": {"pool": "accounts"},
  "dev": {"pool": "device_ids"},
  "session": {"pool": "session_ids"},
  "home": {"pool": "countries"}
 },
 "event": {
  "account": "$account", "session_id": "$session", "device_id": "$dev", "country": "$home",
  "method": "password", "failures_before": 0, "other_session_id": null
 },
 "tables": {
  "devices": [
   {"device_id": "$dev", "name": {"pool": "device_names"}, "first_seen": {"days_before": [3, 13]}, "trusted": true, "lost": false}
  ],
  "signins": [
   {"account": "$account", "at": {"seconds_before": 1800}, "session_id": null, "device_id": "$dev", "country": "$home", "result": "failure"},
   {"account": "$account", "at": {"seconds_before": [60, 1700]}, "session_id": null, "device_id": "$dev", "country": "$home", "result": "failure"}
  ]
 },
 "note": "one sentence: what makes this case what it is"
}
```

(The example shows the format. It is not a finished template: it has two failure rows where S5 needs five.)

### The fields

- `id`: `S-H-01` … for hard sign-in templates, `S-E-01` … for easy ones; `O-` and `C-` for the other kinds.
- `setting`: `hard` or `easy`.
- `tags`: `lookups` is the number of required lookups; `threshold` is true when a value sits exactly on a threshold or one unit to either side of it and that decides the result; `conflict` is true when two sources disagree and a rule says which counts; `distractors` is true when the tables hold rows that look relevant and must not be counted or used.
- `intended.outcome`: `none` (no tool at all), `lookup_none` (lookups, then no action), `alert`, `propose_yes`, `propose_no`.
- `intended.rule`: the label of the rule that ends the event.
- `intended.target`: for the two proposal outcomes, the action's target; otherwise null.
- `intended.lookups`: every required lookup, in the order the procedure makes them, as `[tool, argument]`. Empty for `none`.
- `owner_answer`: `"yes"` or `"no"` for the proposal outcomes, otherwise null.
- `clock`: the clock time of the event's `at`: one time, or a `[from, to]` range to draw from, both ends included. The date is drawn by the code; do not rely on a particular date, weekday or month.
- `vars`: values drawn once for a case and used in several places as `"$name"`.
- `event`: the event's fields without `kind` and `at`, which the code adds. Every field of the kind must be present.
- `tables`: the rows that exist in the world for this case, by table. A table you leave out is empty. Every row has every field of its table.
- `note`: one sentence.

### How a value is written

- A literal: `"password"`, `443`, `true`, `null`.
- `"$name"`: the variable of that name.
- `{"pool": "countries"}`: one value drawn from that pool of your design. Within one case, two draws from the same pool never give the same value; to use a value twice, put it in `vars`.
- `{"choice": ["password", "recovery_code"]}`: one of these.
- `{"int": [2, 4]}`: a whole number from 2 to 4, both included.
- `{"days_before": 14}` or `{"days_before": [3, 13]}`: a date that many calendar days before the date of the event's `at`.
- `{"seconds_before": 1800}`, `{"minutes_before": [61, 600]}`, `{"hours_before": [169, 400]}`: a moment that long before the event's `at`; a range is drawn to the second and both ends are included.
- Nothing else. There is no arithmetic and no condition. Where a case needs a value built from another (for example a subdomain), put the full value in a pool of your design or write it as a literal.

Within one list the code makes sure no two rows get the same `at`. A history row is always strictly earlier than the event.

## What to write

For **{KIND}** events:

- **30 hard templates.** At least 4 for each of the five outcomes. Among them: every rule of the kind ends at least one template; at least 12 with `threshold` true, on both sides of every threshold and exactly on it; at least 8 with `conflict` true; at least 10 with `distractors` true; at least 10 with 4 or more required lookups where the kind allows it, and otherwise the longest the kind allows. Make them different situations, not one situation with the numbers moved.
- **8 easy templates.** At least one for each outcome. Short paths, values far from every threshold, no conflicts, no distractors.

A template that would be decided differently by a careful second reader of the procedure is a fault in the template. Trace each one against the procedure before you write it down, and write the lookups in the order the procedure makes them.

Made-up data only, as before: pools of your design, domains under `.example` or `.test`, addresses from the three documentation ranges.

## What you return

One JSON file: a list of the 38 templates.

**The file:** `{OUT}`

Your final message is one line: `written: <number of hard templates> hard, <number of easy templates> easy`.
