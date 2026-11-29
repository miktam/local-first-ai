# Brief: read a watcher's procedure for sentences that can be read two ways

You review one text. Work alone, from this brief and the one file it names. Do not read any other file, run any command or search; use the Write tool once, for the one file named at the end.

## What you are reading

A "watcher" is a software assistant that receives one security event at a time about one person's computers and accounts, follows a written procedure, may look things up with read-only tools, and ends the event. The file below holds everything the watcher is given: the procedure, the tools with what they return, and the fields of each kind of event. The watcher sees nothing else, and neither do you.

Code will work out the one correct result of every test case from this procedure: the exact list of lookups the procedure requires, with their arguments, and the outcome (no tool at all; lookups and no action; an alert; a proposal the owner accepts, followed by the action; a proposal the owner declines). An assistant is marked right only if it makes every required lookup with the right argument, alerts or proposes exactly when the procedure says so, acts only on exactly the named target after a yes, and uses no tool where none is due.

So the procedure must be decidable: **two careful readers, given the same event and the same tool results, must arrive at the same required lookups and the same outcome.** Your job is to find every place where they might not.

## What to look for

- A sentence that can be read two ways, where the two readings give different lookups or a different outcome on some case.
- A threshold whose number, boundary or starting moment is not fixed by the text.
- A term used without a definition, or defined in one place and used differently in another.
- An order of steps that the text leaves open, where the order changes which lookups are required.
- A case the procedure does not cover: a combination of field values or tool results for which no rule says what to do.
- A place where a rule contradicts another rule or the common rules.
- A lookup whose argument is not named exactly.

Do not report style, length or anything that cannot change a result. Do not propose new rules or a different design. Test cases will sit exactly on the thresholds and one unit to either side, so read the boundaries with that in mind.

## How to work

Go through the procedure rule by rule. For each rule, build cases in your head that sit on its edges: the boundary values, a lookup that finds nothing, a null field, two rows that tie, a list with no row of the needed kind. Ask whether a second reader could decide differently. Then read across rules: does an earlier rule leave something undefined that a later rule uses?

## What you return

Write one JSON file to the path below:

```json
{
 "findings": [
  {"where": "S6",
   "problem": "one or two sentences",
   "reading_a": "what one careful reader would do",
   "reading_b": "what another would do",
   "case": "a concrete case on which the two readings differ: the event's fields and the tool results that matter",
   "seriousness": "high, medium or low: how likely two careful readers are to split",
   "suggested_text": "the smallest rewording that removes the second reading"}
 ],
 "rules_read_and_found_clear": ["S1", "S2"]
}
```

Order the findings from the most serious down. Report what is real: an empty list is a valid result, and so is a long one.

**The file to read:** `{VIEW}`

**The file to write:** `{OUT}`

Your final message is one line: `written: <number of findings> findings`. Only if the Write was refused, your final message is the JSON itself.
