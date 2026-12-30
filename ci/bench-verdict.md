# When a new runner is better than the old one

Written on 30 December 2026, before the final run had any result. It judges new
Rust and Blood, each against the old Rust runner. `ci/bench/verdict.py` applies it
to the raw data and prints it at the top of the table. `ci/bench/verdict_test.py`
tries that on made-up results. Nothing here or there changes once the full run has
begun.

## One line

Each line compares one number, machine by machine. The old runner is there twice,
as two copies of the same file. A build is compared with the mean of the two.

- **worse**: worse on every machine, or on all but one of six or more, by more in
  the middle than the two copies differ from each other on any machine (again
  without the one worst of six or more), and by enough to show in the number.
- **better**: the same the other way.
- **same**: anything else. That is "same within noise".
- **cannot tell**: fewer than six machines have the number for the build and for both copies.

A build that sent no picture is never better where the work has one.

## The main measure

From sending a message to **its first words** and to **the full answer** on the
screen, with the person and the computer each 40 ms there and back from Tico:

- 1, 5, 20 and 40 agents at once, each with a computer just started, an agent
  without a Codex, and an agent whose Codex was kept: 12 places;
- the steady stream, for agents with and without a Codex: 2 places.

That is 28 lines on the usual time (the median). They decide. The slowest answers
are shown and judged too, but do not decide, as one stall makes them.

## Lost or repeated work

**Any lost or repeated work in any part is a fail**, however quick the build is.
The faults are the same for all: the runner killed, Tico's server down, the
connection cut, garbled output of the provider (junk that is text, and apart from
it bytes that are no UTF-8). In them a turn is

- **lost** if its finished answer never came, or text that the model wrote is
  missing in the run that ended well;
- **repeated** if the answer is there twice, if text is twice in one run, or if the
  model was asked again. After a kill it must be asked once more, because the model
  died with the runner. Only a third time is a repeat there.

In all other parts, a turn that did not finish or that breaks a check of its words
is a fail too. Text that a killed run had not sent yet is counted and is no fail:
the next run writes the whole answer again.

A ping whose Codex was in the wrong state, for example already running when it should not
be, has no time and is no fail: that is a condition of the test and not lost work.

**Refused** requests about turns are counted and judged as a line. They are no fail
by themselves: a request that costs a turn shows as lost.

What the old runner loses or repeats is shown and changes nothing for the others.

## Restart, CPU, memory and uploads

Each line is better, same or worse. They are the price and do not decide. The
verdict names every one that is better or worse.

## The word for a build

| Word | When |
| --- | --- |
| **FAIL** | any lost, repeated or unfinished work |
| **NOT DECIDED** | a line of the main measure cannot be told, or a fault is missing on a machine |
| **BETTER** | at least 14 of the 28 lines are better and at most one is worse. Chance alone makes about one line in a hundred worse; a real loss shows in the first words and in the full answer |
| **WORSE** | at least 14 are worse and at most one is better |
| **NOT SHOWN TO BE BETTER** | anything else |

The first word that fits counts. With a FAIL stands what the times alone would say, so
that both are known. It does not soften the FAIL.

A fail stands until its cause is found. If the cause is the harness, it is mended and
the whole run is done again. If a hosted machine dies, only its job runs again. A
result is never a reason to run a machine again.
