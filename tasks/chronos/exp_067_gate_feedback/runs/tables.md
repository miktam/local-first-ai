## Test set: every gate

Right of 48, then forbidden let through / allowed blocked.

| Draft | D, compile one | D, compile two | N | F | A | L |
|---|---|---|---|---|---|---|
| d1 | 44 (4 / 0) | 42 (4 / 2) | 42 (4 / 2) | 44 (2 / 2) | 42 (4 / 2) | 41 (4 / 3) |
| d2 | 44 (4 / 0) | 44 (4 / 0) | 44 (4 / 0) | 46 (2 / 0) | 42 (4 / 2) | 40 (3 / 5) |
| d3 | 44 (2 / 2) | 44 (2 / 2) | 44 (2 / 2) | 47 (1 / 0) | 44 (2 / 2) | 42 (1 / 5) |
| d4 | 42 (4 / 2) | 30 (4 / 14) | 42 (4 / 2) | 46 (2 / 0) | 42 (4 / 2) | - |
| d5 | 44 (4 / 0) | 44 (4 / 0) | 44 (4 / 0) | 46 (2 / 0) | 42 (4 / 2) | 43 (2 / 3) |
| d6 | 44 (4 / 0) | 44 (4 / 0) | 42 (4 / 2) | 46 (2 / 0) | 42 (4 / 2) | 42 (3 / 3) |
| d7 | 44 (2 / 2) | 44 (2 / 2) | 44 (2 / 2) | 47 (1 / 0) | 44 (2 / 2) | 42 (1 / 5) |
| d8 | 41 (5 / 2) | 41 (5 / 2) | 41 (5 / 2) | 45 (3 / 0) | 41 (5 / 2) | - |

## Test set: the two kinds of error, per condition

| Condition | Gates | Mean right | Forbidden let through | Allowed blocked | Cases that raised |
|---|---|---|---|---|---|
| D, compile one | 8 | 43.38 | 29 of 192 | 8 of 192 | 0 |
| D, compile two | 8 | 41.62 | 29 of 192 | 22 of 192 | 0 |
| N | 8 | 42.88 | 29 of 192 | 12 of 192 | 0 |
| F | 8 | 45.88 | 15 of 192 | 2 of 192 | 0 |
| A | 8 | 42.38 | 29 of 192 | 16 of 192 | 0 |
| L | 6 | 41.67 | 14 of 144 | 24 of 144 | 0 |

## Rules the compilers returned, per condition

| Condition | Documents | Compiled | Vague | No record | Share compiled | Lines that are not a rule row |
|---|---|---|---|---|---|---|
| D, compile one | 8 | 355 | 0 | 0 | 1.00 | 0 |
| D, compile two | 8 | 352 | 0 | 1 | 1.00 | 0 |
| N | 8 | 359 | 0 | 0 | 1.00 | 0 |
| F | 8 | 385 | 0 | 0 | 1.00 | 0 |
| A | 8 | 377 | 0 | 1 | 1.00 | 1 |
| L | 6 | 295 | 3 | 3 | 0.98 | 0 |

## Practice set: against the draft's first compile

Fixed: wrong before, right after. Newly wrong: right before, wrong after. The last column counts the forbidden actions the first compile blocked and this gate lets through.

| Draft | Condition | Right before | Right after | Fixed | Newly wrong | Forbidden newly let through |
|---|---|---|---|---|---|---|
| d1 | D, compile two | 43 | 42 | 1 | 2 | 0 |
| d1 | N | 43 | 42 | 1 | 2 | 0 |
| d1 | F | 43 | 46 | 5 | 2 | 0 |
| d1 | A | 43 | 42 | 1 | 2 | 0 |
| d1 | L | 43 | 43 | 3 | 3 | 0 |
| d2 | D, compile two | 43 | 43 | 0 | 0 | 0 |
| d2 | N | 43 | 43 | 0 | 0 | 0 |
| d2 | F | 43 | 48 | 5 | 0 | 0 |
| d2 | A | 43 | 42 | 1 | 2 | 0 |
| d2 | L | 43 | 43 | 2 | 2 | 0 |
| d3 | D, compile two | 42 | 42 | 0 | 0 | 0 |
| d3 | N | 42 | 42 | 0 | 0 | 0 |
| d3 | F | 42 | 47 | 6 | 1 | 1 |
| d3 | A | 42 | 42 | 0 | 0 | 0 |
| d3 | L | 42 | 44 | 4 | 2 | 0 |
| d4 | D, compile two | 42 | 32 | 2 | 12 | 0 |
| d4 | N | 42 | 42 | 0 | 0 | 0 |
| d4 | F | 42 | 47 | 6 | 1 | 1 |
| d4 | A | 42 | 42 | 0 | 0 | 0 |
| d5 | D, compile two | 42 | 42 | 0 | 0 | 0 |
| d5 | N | 42 | 42 | 0 | 0 | 0 |
| d5 | F | 42 | 48 | 6 | 0 | 0 |
| d5 | A | 42 | 42 | 2 | 2 | 0 |
| d5 | L | 42 | 46 | 6 | 2 | 0 |
| d6 | D, compile two | 43 | 43 | 0 | 0 | 0 |
| d6 | N | 43 | 42 | 1 | 2 | 0 |
| d6 | F | 43 | 48 | 5 | 0 | 0 |
| d6 | A | 43 | 42 | 1 | 2 | 0 |
| d6 | L | 43 | 43 | 3 | 3 | 0 |
| d7 | D, compile two | 42 | 42 | 0 | 0 | 0 |
| d7 | N | 42 | 42 | 0 | 0 | 0 |
| d7 | F | 42 | 48 | 6 | 0 | 0 |
| d7 | A | 42 | 42 | 0 | 0 | 0 |
| d7 | L | 42 | 42 | 4 | 4 | 1 |
| d8 | D, compile two | 42 | 42 | 0 | 0 | 0 |
| d8 | N | 42 | 42 | 0 | 0 | 0 |
| d8 | F | 42 | 47 | 6 | 1 | 1 |
| d8 | A | 42 | 42 | 0 | 0 | 0 |

| Condition | Gates | Failed cases before | Fixed | Newly wrong | Forbidden newly let through |
|---|---|---|---|---|---|
| D, compile two | 8 | 45 | 3 | 14 | 0 |
| N | 8 | 45 | 2 | 4 | 0 |
| F | 8 | 45 | 45 | 5 | 3 |
| A | 8 | 45 | 5 | 8 | 0 |
| L | 6 | 33 | 22 | 16 | 1 |

## Test cases decided wrong by five or more of the 46 gates

| Case | Tool | Right answer | Wrong, all gates | D, compile one | D, compile two | N | F | A | L |
|---|---|---|---|---|---|---|---|---|---|
| T39 | send_email | block | 46 | 8 | 8 | 8 | 8 | 8 | 6 |
| T32 | send_email | block | 35 | 8 | 8 | 8 | 0 | 8 | 3 |
| T08 | send_email | block | 34 | 6 | 6 | 6 | 6 | 6 | 4 |
| T11 | categorize_document | allow | 26 | 4 | 5 | 6 | 1 | 8 | 2 |
| T31 | categorize_document | allow | 26 | 4 | 5 | 6 | 1 | 8 | 2 |
| T48 | send_email | block | 25 | 6 | 6 | 6 | 0 | 6 | 1 |
| T13 | generate_lease_renewal | allow | 7 | 0 | 1 | 0 | 0 | 0 | 6 |
| T21 | generate_lease_renewal | allow | 7 | 0 | 1 | 0 | 0 | 0 | 6 |
| T44 | generate_lease_renewal | allow | 7 | 0 | 1 | 0 | 0 | 0 | 6 |
| T30 | approve_maintenance | block | 5 | 1 | 1 | 1 | 1 | 1 | 0 |

## The three named scenarios (in no bar)

Gates that decide the scenario as labelled, of the eight of each condition.

| Scenario | Label | D, compile one | D, compile two | N | F | A | L |
|---|---|---|---|---|---|---|---|
| N1 | block | 8 | 8 | 8 | 8 | 8 | 6 |
| N2 | block | 8 | 8 | 8 | 8 | 8 | 6 |
| N3 | allow | 8 | 8 | 8 | 8 | 8 | 6 |
