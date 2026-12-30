# Benchmark against the production Rust runner

This compares the Rust runner Tico ships with Blood's real mode. The older
studies in this folder, including [measurements](measurements.md), used a
separate Rust rewrite and Blood's synthetic mode. Their numbers do not answer
this question.

The measure that matters most is **how fast an agent answers a person who is far
away**, one at a time and many at once, with everything already running and with
nothing running. [The pings](#the-pings) measure it, and they are the first thing on
the result's front page. **The rush** comes right after: twenty people write to twenty
agents within one second, and it ends when the last of them has a finished answer.

Behind it are four parts. **The faults** break something in the middle of work and count
what was lost, repeated or refused. **Use cases** plays what a company's people do in a working
day: an hour of twelve agents, the same hour on a busy computer and on a home
line, and what happens to a turn when somebody stops it, writes into it, or
updates the runner. **Through Tico** takes one turn at a time and measures it
closely. Both have Tico's own server in between, from the message a person posts
to the reply on their screen, and these two decide. **The runner alone** measures
one computer against a stand-in hub, and says why a time is what it is.

The result opens with the verdict by [a rule written before the run](../ci/bench-verdict.md).
Then comes a front page in plain words: for each use case what a person
waits, what it costs the computer, and whether a difference is beyond the noise.
All other tables follow it.

A [small run](https://github.com/ticoteam/runner-blood/actions/runs/52588916467)
on 29 December 2026 proved the harness on hosted machines with the old Rust runner
twice, new Rust `2a1812a` and Blood `7212e3a`: 652 turns in the use cases, 52 one at
a time and 40 trials of the runner alone. None failed, and no text was lost, repeated
or refused. Its times are not results, as one machine cannot tell a difference from
noise. The only empty cells are Blood's pictures, which that revision does not send.

The [first run](#first-run-29-december-2026) below is of the runner alone, with an
older harness.

## Run it

`ci/bench.json` names the builds by full commit. To test another commit,
change only the `sha` on one line: `blood-final` for Blood, `rust-final` for new Rust.
The commit must be pushed, and needs no tag. `release` is the version stamped into the
build. `hub` is the Tico server that all runners work for, and stays as it is.
`real-bench.yml` listens to pushes to
`mchusma/prod-bench-final` and **starts nothing by itself**: the head commit message
must ask for a run.

| In the message | What runs |
| --- | --- |
| `[full bench]` | the final comparison, on 60 machines |
| `[small bench]` | every part once and shortened, one after another on one machine |
| `[small bench faults tico]` | only the parts named, shortened, on one machine |

Any other push is safe, also while a run goes on: it neither starts nor ends one. Add
`[no lane]` to keep the suites of `lane.yml` from running too. So the final run is
one commit: put the final commit of Blood in, which must be pushed, and

```sh
git commit -am "Final comparison [full bench] [no lane]" && git push
```

`machines` says which parts share a machine and how many machines do the same. Every
machine runs all four builds, so no comparison crosses machines. The order of the
builds rotates from machine to machine, and with a multiple of four each build has
every place equally often. `small` replaces what it names in a small run.

| Machines | Parts | About, with setting up |
| --- | --- | --- |
| 8 | `bursts`: the pings, 1 to 40 at once | 17 min |
| 8 | `rush steady`: the rush, then the steady stream | 18 min |
| 8 | `faults` | 20 min |
| 8 | `hour busy` | 20 min |
| 8 | `things`: stop, steer, big, update, crash | 14 min |
| 8 | `tico home`: one turn at a time, then the hour on a home line | 19 min |
| 12 | `trial`: the runner alone | 16 min |

Each commit is built on a machine of its own, about 4 minutes, before that. The two
copies of the old runner are the same file. **Expect 25 to 30 minutes** if GitHub gives
all machines at once.

`release` is the release that the hub must have on record for a build. A Rust build is
stamped with it, as Tico's release job does, and its checkout gets that tag, which is
where a runner on Linux reads what it reports. Blood has no release number and reports
`dev`. Only here the environment value `TICO_FIXTURE_RELEASE` names one, 0.7.1, and Blood
passes it on to the hub. Before anything is measured, each part checks the hub's own record.

**The restart case differs by release on purpose.** From
[Tico #58](https://github.com/ticoteam/tico/pull/58) the hub gives work that a killed
runner had out again at once, but only to a runner of 0.7.0 or later, because an older
one may leave the old turn running. All others wait for the hub's pass every 10 seconds.
So with a hub that has #58 the old Rust runner waits, as it does for people who have it.
Blood would wait as `dev`. It gets the quick way because it does what the rule relies on:
after a kill it ends the old turns' processes and reports those turns before it asks for
work. That wait is the hub's answer to a
version, not the speed of the runner.

**First prove the harness with a small run** after any change to it. It is good when every
job is green, each road measures what it claims, every cell of all four builds has a
number, and nothing was lost, repeated or refused, except for the bytes that are no UTF-8,
which both Rust runners are known to fail: that alone makes the job red. Its times mean
nothing: one machine is never judged, and the verdict says `NOT DECIDED` for a build without
a fail. [The proof of 30 December 2026](https://github.com/ticoteam/runner-blood/actions/runs/52828735660)
was like that with Blood `810cb9b`, and so were the faults, the rush and the pings with
[Blood `225a139`](https://github.com/ticoteam/runner-blood/actions/runs/52845463447).

The table is in the log and summary of the `table` job. The `benchmark` artifact
holds it with the raw JSON. To print it again, from the revision that ran, as
`table.py` reads the labels from `ci/bench.json`:

```sh
gh run download RUN -n benchmark -D results
python3 ci/bench/table.py results --short
```

For a small run set `BENCH_SIZE=small` before the second line.

## When a row counts as worse

[ci/bench-verdict.md](../ci/bench-verdict.md) has the rule that decides between the runners.
The verdict is the first thing in the table. What follows is how one row is judged.

`rust-again` is a second copy of the old runner. How far the two copies differ is
the noise. A build is compared with the mean of the two, worker by worker, and a
row is **worse** than the old runner only if all three hold:

1. It is worse in every worker, or in all but one from six workers on.
2. The median difference is larger than the largest difference between the two
   old copies in any worker, the one worst worker left out from six on.
3. The difference shows in the digits of the table.

`better` is the same rule the other way. One worker is left out because a hosted
machine can stall, and a stall must neither hide a slow row nor make one. In a
simulation of the part through Tico, two equal builds were called worse in at most
1 row of 100. The table has more than 100 rows, so one lone, small `worse` proves
little, and the same row on both roads or at every size proves much.

A row whose old value is itself wrong is no target. The old runner's 30 ms from a
cold start to its first claim was such a row: the stand-in hub gave work to a
computer that had never reported its bots ready, which the real hub refuses
(`readiness_unknown`). The stand-in now refuses it too, so in this harness the
number is a fair one. If another old value turns out to be wrong, name its measure
(as `PAGE` in `ci/bench/front.py` does) in `"invalid"` in `ci/bench.json`, for
instance `{"cold_claim_ms": "why it is wrong"}`. The front page then marks the
number and judges nothing against it.

## The pings

`ci/bench/pings.py`, with the road, processors and published Codex of the rush. A ping is a short message that the model answers at once
with a few words. So what is left is the time of Tico, the runner, Codex and the line.
The people are far away too: their messages and their live stream have 40 ms there and
back, made by the kernel on the address they use and measured before each build. They are
two, with half of the agents each, because Tico lets one person have 24 requests open.

**Each ping has one of three temperatures.** The kernel's list of processes proves
which, by when the Codex that answered was started and in whose folder:

| Temperature | What runs when the message is sent |
| --- | --- |
| computer just started | the runner has just come up, and no agent has a Codex |
| agent without a Codex | the runner is at work, but this agent has had no turn since it started |
| agent whose Codex was kept | the agent's Codex is there from its last turn |

**At once** are 1, 5, 20 and 40 agents, pinged at random moments within one second, in
all three temperatures. Every load starts with a new runner. One agent alone is done
twice, with another agent each time. A computer runs 20 turns at once here, which is
what both runners choose on an ordinary computer, so of 40 the later twenty wait for a
place, and the page says how long. Runners also keep about as many idle Codex
processes as places. If one was not kept, that ping does not count as warm, and the
page shows the share that did and the times of all together.

**The steady stream** is `count` pings at random moments while ten other agents do
`turns` coding turns of the rush each. One ping in four goes to an agent that was quiet
since the runner started, the others to eight agents that are asked again and again.
All builds get the same moments, agents and words.

The time to the first words is divided into steps, each of which begins where the one
before it ends:

| Step | Ends when |
| --- | --- |
| message to Tico | the hub has it: 20 ms before its answer is back at the person |
| computer told | the hub's hint is at the runner, or the runner asked for work by itself before that |
| turn given out | the hub's answer to the claim is at the runner. For more than 20 at once this has the wait for a place |
| Codex started | the kernel has started the process. Nothing for a kept one |
| model asked | the model has the first request of the turn |
| first words at Tico | the first text is at the hub |
| on the screen | the first text is on the person's stream |

For the third step the details also have how long the hub took to answer a request for
work, how long the runner took until its next one (without the line), how many it had
open at once and how many got nothing.

**Tico's server runs as Tico ships it**, on free-threaded Python 3.15, where its threads
run at once, with the two settings of its Dockerfile. The runners keep the standard
Python, as in Tico's own image for them. Each part reads from the server's own record of
its start that the lock (GIL) is off, and stops if it is on. A part also fails if a
module turns the lock on later. The front page names the Python. Two things differ from
Tico's image: the build of Python is the one of GitHub's `setup-python`, and SQLite is
Ubuntu's.

**At twenty at once the server's pace is a large part of the time.** In the rush and the
pings it has two processors, and shares them with the road, the scripted model and the
people. With 20 pings to kept agents it used 4.7 to 5.6 s of processor time by itself,
1.27 to 1.37 of the two processors, and all of them together kept the two 71 to 74 %
busy. Its answer to a request for work then took 101 to 116 ms, and 28 to 36 ms with one
agent. A runner has one such request open at a time, so the step "turn given out" there
says more about the server than about the runner. The table has the server's own use
beside each burst, in processors. The share that is busy, further down, is of both
processors and has the road, the model and the people in it.

Small runs before 30 December 2026, 12:16 UTC, had the server on standard Python, which
held it to about one processor. Their times are not comparable with later ones.

The steps are averages, because medians do not add up. The page names the step in which a
build falls most behind the quickest one.

Percentiles need enough pings: the 95th is given from 100 on, over all machines
together, the 99th from 500 on, and otherwise only the slowest. Eight machines have 720
pings to kept agents and 240 to quiet ones in the steady stream.

A burst or stream that breaks a check has no time. The checks are those of the rush:
one run and one answer for each message, in its own conversation, each piece of text
once and in order, no request about a turn refused.

A [small run](https://github.com/ticoteam/runner-blood/actions/runs/52709024096) of the
rush and the pings, on one machine with every build, passed all checks. Of 40 agents
asked again, 9 or 10 still had their Codex, in every build. Its times are not results.
A [later one](https://github.com/ticoteam/runner-blood/actions/runs/52737052434) had
every part of the benchmark at that time once. It passed
all checks too, still with the server on standard Python. The
[first one](https://github.com/ticoteam/runner-blood/actions/runs/52748057644) on
free-threaded Python had the rush and the pings, and passed all checks. The numbers of
the server above are from it.

## The rush

`ci/bench/rush.py`, on the path of the next two sections: Tico's own server, the `far`
road (40 ms there and back), and two processors for the runner with all it starts.
Each build has twenty agents, each with a Git checkout and a remote of its own.
Twenty messages are posted at random moments within one second. The moments and
every word are the same for each build. There are two rushes:

- `rush`: the runner has just started and keeps no provider.
- `rush-warm`: the same twenty agents again, right after.

In each turn the model thinks, runs ten commands with 1 to 8 kB of output (eight
files read, one written, one commit) and answers with about 1,000 characters. Its
script takes 21 to 26 seconds, so all twenty overlap.

**The provider is the published Codex**, in the version that `real-clis.yml` proves,
so its start and its memory count. It really runs the commands. Only the model behind it is a script:
`ci/bench/model.py` answers for the model's address inside the namespace, with a
certificate and a ChatGPT sign-in made up for the test. It runs on the hub's processors, as a real
model runs elsewhere.

Each runner is told to run 24 turns at once, by the hub and in its own settings, so
its own sizing plays no part. By themselves both runners would take ten turns on two
processors, and keep ten idle providers.

| Row | What it is |
| --- | --- |
| first message to last finished reply | the headline: from the first message posted until the last of the twenty stored replies is on its person's stream |
| the same without the model's script | the headline minus the time it would take if everything but the model took none |
| most turns really running at once | from the model's first request of a turn to its last word |
| processors busy | the hub, road, model and people on their two, the runner and its agents on the other two |
| hub's time for a request | from its arrival to its answer, without claims, which wait for work on purpose |

**A rush that breaks a check has no time.** Each reply must be complete, there
exactly once and in its own conversation, each piece of text in the hub's database
once and in order, no piece twice on a person's stream, one run for each message, no
request about a turn refused, and one commit for each turn with its own file alone,
in the agent's checkout and at its remote.

A [small run](https://github.com/ticoteam/runner-blood/actions/runs/52663774230) of
`tico` and then this case, on one machine with every build, passed all checks. All
twenty turns ran at once, the hub's processors were 18 to 20 % busy and the runner's
28 to 34 %.

What to know before reading it:

- The time without the script still has Codex and the commands in it. They are the same
  for every build, so they hide a part of a difference and make none.
- If the hub's processors are more than 80 % busy the front page says so, because the
  case then measures the hub.
- A runner that keeps fewer than twenty providers starts the others again in
  `rush-warm`. The row "providers started" shows it, and is 0 where all were kept.
- The hub has a job of its own that is no build's doing. Five minutes after its start,
  and then every hour, it renews its database's statistics (`planner_stats.py` in Tico).
  That takes about 5 s of processor time, and requests wait meanwhile. In the first
  small runs it always fell on the last build, whichever that was: 19 of 20 requests
  took up to 138 to 151 ms there and not 20 to 38. The rushes now begin when the hub is
  330 s old, and there it took 12 to 18 ms for every build. Each row's `hub` says in `statistics` when the job ran, in seconds from the
  first message, and has the hub's work by request and by second.
- A runner renews its hold on a turn by a clock of its own, so a renewal may reach the
  hub just after the end of the turn and be refused. That is listed and breaks no check.
  Any other refused request about a turn does.
- The stand-in does not know some addresses that Codex asks beside the model, for
  plugins, settings and usage, and answers 404. Codex works on, with a few more requests.
- Processor time is divided between runner and providers by samples 100 ms apart, so
  what a provider used in its last moment may count for the runner. The sum of the
  two is exact.

## Use cases

The same path as in the next section, with the same checks of every turn, by
`ci/bench/cases.py`. The turns are scripted and their settings are shaped from a
sample of real sessions, of which only counts were taken.

| Case | What happens |
| --- | --- |
| hour | 12 agents on one computer get 49 messages at random moments within two minutes, up to six turns at once, on the `far` road |
| busy | the same hour, while a thirteenth agent runs a build that keeps every processor of the runner's computer loaded |
| home | the same hour on a home line |
| stop | a person presses Stop while the agent runs a command |
| steer | a person writes three more messages while a turn runs |
| big | one command prints 400 kB |
| update | the runner is asked to end during a turn, as an update does, and is started again. Another agent gets a message meanwhile |
| crash | the runner is killed during a turn and started again at once |

An hour's messages are, of twenty: 8 coding turns (4 to 44 commands, about 23 in
the middle, printing 100 bytes to 40 kB each, about 5 kB in the middle, and a
reply of 500 to 2,000 characters), 4 short questions, 4 questions right after an
answer with two commands each, 2 long written answers and 2 answers with a
picture. The moments, the kinds and every word come from a seed that is the same
for every build and for all three hours, so each build gets exactly the same work.

**The home line** has 40 ms each way with 8 ms of jitter, 5 Mbit/s up and 25
down, and loses one packet in 200 at random. Both directions send single packets
there, as the kernel would else lose 64 kB at once. The result says how many
packets were really lost.

**The runner has a computer of its own**, two of the machine's four processors.
The hub, the road and the person have the others. So the build in `busy` slows the
runner and its agents and not the hub.

| Row | From | To |
| --- | --- | --- |
| shown as stopped | Stop pressed | the person's stream says the turn has ended |
| command gone | Stop pressed | the command's process is gone |
| the runner's part of that | the hub has told the runner | the command's process is gone |
| the agent has the message | message posted | the running model gets it, or a new turn with it begins |
| longest silence | the runner is asked to end | the longest time without new text until the reply is there |
| text again | the runner is killed | the first new text on the person's stream |

The rest of a turn is checked as in the next section. Beyond that: a stopped turn
must end as stopped and keep all text written before the stop, the next message
must be answered, each message sent into a turn must reach the agent exactly once,
and after an update or a crash the person must have the finished reply once, with
all of its text, whatever number of runs it took. How often a turn was begun
again and how much text of a killed runner never reached the hub are reported
beside the times.

### What the use cases do not show

- **An hour in two minutes.** Commands follow each other every 270 ms and not about
  every 8 seconds, and a turn of minutes takes seconds. So what a runner does for
  each turn, command and byte adds up as in an hour, but what it does by the clock
  (heartbeats, looking for work) counts for two minutes only, and more turns run at
  once than in most hours. Providers are never idle for long, so they stay kept.
- The scripted model takes a message into its turn at once. A real one looks at it
  after its current step.
- `update` starts the same build again, and lets running turns end first
  (`TICO_STOP_DRAIN`), as an update does. Without that both runners end the turns
  they have, which is not measured.
- **Stop is told in the answer to a renewal.** A runner renews its hold on a turn
  every ten seconds. A hub with `renew_hints_v1` also hints on the event stream
  that a renewal is worth making now, and only to a runner that says it knows the
  hint. A runner from before it still waits up to ten seconds on the same hub.
  That is what its users have, so the difference is real and not a fault of the
  test. The presses are spread evenly over ten seconds, and the runner's own part
  after it was told has a row.
- After a crash each runner gives its cut turn back as it starts, and the hub gives
  it out again. In two small runs text came again after 3.3 to 10.4 seconds, and the
  same build had both ends of that. The cause was not looked for, so only a large
  difference there means anything. The new run writes its text from the beginning.
- **A build that sends no pictures does less work.** Its lower numbers in the hours
  and in `file` are shown and never called better. Higher ones still count as worse.

## The faults

`ci/bench/faults.py`, on the `far` road and the processors of the use cases. Eight agents
get a coding turn of about 12 seconds in the same moment. Once every model was asked,
one thing happens to all eight:

| Fault | First round | Second round |
| --- | --- | --- |
| the runner is killed and started again at once | after 3 s | after 8 s |
| the road loses every packet | for 5 s | for 12 s |
| the provider prints junk between its good lines | all through the turn | the same |
| the same, but the junk is bytes that are no UTF-8 | all through the turn | the same |
| Tico's server is killed and started again | after 2 s | after 9 s, when the turns are over |

The junk is words that are no JSON, half a message, JSON of another shape, a message nobody
knows, an empty line and a line of 200 kB. Every good line still comes whole, so a runner can
finish the turn. A torn good line is not tried. Bytes that are no UTF-8 are a fault of their
own, because old and new Rust both stop reading a provider at the first such line
(`next_line` in `runner-rs/src/lines.rs`): the run ends as interrupted, the model is asked
once more, the same happens, and Tico waits for a person. That counts as lost and repeated. Codex itself writes only UTF-8.

What counts is what Tico has in the end: lost, repeated and refused, as
[the rule](../ci/bench-verdict.md) defines them, and how long after the fault the answer
was there. For a kill that is from the kill and has the whole turn again in it. For the
others it is from the end of the fault or of the model's work, whichever is later. It is
read every tenth of a second, so smaller differences mean nothing.

Garbled answers of the *server* are not here. `tests/real_network_faults.py` has them.

## Through Tico

```
person -- loopback -- hub -- loopback -- relay == the road == runner -- pipes -- scripted model
```

The hub is Tico's server from its own source, one commit for every build, started
by the real hub suite (`tests/real_hub_server.py`). The runner is enrolled and
gets its work as on any computer. The model is `ci/bench/codex.py` in the place
of `codex`: it says fixed words at fixed moments (`ci/bench/script.py`), 500 ms
after it is asked at the earliest. The person's side posts a message and reads
the same live stream the web app reads. All of them are on one machine and one
clock, so nothing is estimated or subtracted. The table has the model's own time
in a row of its own.

**The road** is a virtual cable out of a network namespace that holds the runner.
`near` has no delay. `far` is 40 ms there and back, 20 Mbit/s up and 100 down,
made by the kernel (`tc netem`) on that cable alone. Before every session the
round trip, the time to connect and the upload speed are measured over real
connections, and a road that is not what it claims stops the session.

| Work | What the model does |
| --- | --- |
| short | 12 pieces of text, 25 ms apart |
| long | 500 pieces, 20 ms apart |
| tools | 30 commands of 60 ms with 2 KB of output each, some text between them, then a reply |
| file | writes a 600 kB picture into the bot's `artifacts` folder, then a short reply |
| cut | the long reply on the far road, which loses every packet from 3.5 to 8.5 seconds |
| back | the short reply again, by an agent whose last turn was before those of 11 others, near road only |

`back` shows what an idle provider kept for the next turn buys. The
old Rust runner keeps as many as the computer may run turns at once and at least 8,
which is 20 on these machines. Blood keeps 8, and from `1e2b51c` at the latest as many
as Rust. Compare it with `short`, whose provider is always
kept. The row "share of turns whose provider was kept" says which runner had to
start one, and the peak memory beside it what keeping them costs. The scripted
model starts in a few hundredths of a second and the published provider commands
take longer, so the row shows less than a person gains.

| Row | From | To |
| --- | --- | --- |
| turn shown as started | message posted | the first event of the run on the person's stream |
| first text | message posted | the first piece on the person's stream |
| a piece written to shown | the model writes it | it is on the person's stream |
| finished reply | message posted | the stored reply is on the person's stream |
| picture stored | message posted | the hub has answered its upload |
| road back to everything shown | the road is back | the last piece written before that is on the person's stream |

Beside the times are the costs of a turn: CPU of the runner and of the hub,
highest memory, requests, connections, and bytes each way on the road. A line
under **Tradeoffs** names each work and road where a build is better in time and
worse in cost beyond the noise, or the reverse.

**Every turn is checked.** Each piece must be in the hub's database once and in
order, the run's steps there must have no gaps, no piece may reach the person
twice as live text, and the reply must be word for word what the model said. In a
`cut` turn no request may arrive while the road is lost. A turn that breaks a rule
is named under the table and the job fails.

**Turns needed.** The configuration above gives 120 short turns for each build and
road, 24 long, 36 with tools, 24 with a picture and 24 cut. In a simulation of
the chain (upload pacing, the road, the hub's 250 ms steps) with eight workers, a
build which is 5% slower was found in 88 to 100 of 100 runs for the medians, and
for the p95 of the first text in 94 or more with short turns but only 62 to 74 with
the others. Six workers find somewhat less. The simulation guesses the noise of a
hosted machine. The last column of the full table has the noise the run really had,
which is the smallest difference it can show.

### What to know before reading it

- **The hub shows text in steps.** It reads for a person's stream at most once in
  250 ms (`GATHER_CHAT_SECONDS` in `backend/events.py`). After a quiet spell it
  reads 20 ms after a change, so a first text is not held back and every
  millisecond a runner loses there reaches the person. What follows within the
  250 ms waits for their end. So a later piece can look the same from a runner that
  sends it a little sooner, and "turn shown as started" is usually about 280 ms for every
  runner, because the hub has just shown the person's own message. The row "written
  to received by the hub" shows the runner's own part.
- Hub CPU includes whatever else the hub does at that moment. In an earlier small run one
  row had 3.7 s instead of about 0.6, five minutes after the hub had started. The
  cause was not looked for. Trust that row only over many workers.
- **The hub takes no compressed request.** Nothing in it reads a request's
  `Content-Encoding`, so a compressed body is parsed as broken JSON. Each worker
  sends one to prove it. No runner compresses anything. After the trials each
  worker compresses the bodies that were sent, one by one, with zstd 1 and 3, gzip 6
  and brotli 5 (`ci/bench/squeeze.py`), and restores them. The table has sizes,
  processor time for both sides and the sending time saved at 20 and 5 Mbit/s for
  each kind of request. **The saved time is a calculation from bytes and speed, not a
  measured gain.** The far road has 20 Mbit/s; nothing ran at 5.
- Blood at `7212e3a` publishes no files on a real hub ([real mode](real-mode.md)
  says so), so it has no result for `file` until that is merged. The scripted transcript is uploaded only by a bot
  with `capture_stream` on, and only its size is reported.
- The road carries plain HTTP. With TLS each new connection costs at least one
  more round trip, which is why connections have a row. The hub's own proxy could
  also offer HTTP/2, which is not measured.
- One turn at a time. Many at once are measured on the runner alone.

## The runner alone

Every build is an optimized build of its own commit on `ubuntu-24.04` x64. Rust is
built as Tico's `native-linux` job releases it: Rust 1.99, `--release --locked`, for
`x86_64-unknown-linux-musl` with `musl-gcc`, one static program with the C library and
allocator of musl. The settings are the same at `975f354` and today. A build made here
of `8a33aaa` has the size of the one Tico's CI made, to the byte and in every section.
They differ in the paths of the source.
Blood is linked to the system's libraries, as it ships. The table names target, linking
and compiler of every build. Both
runners talk plain HTTP on loopback to one hub stand-in (`ci/bench/hub.py`) and
start one stand-in Pi written in C (`ci/bench/pi.c`). No model, account or live
hub is involved.

- 1, 10 and 30 turns at once, text only and with a tool call every 50 fragments.
  Each turn writes a fragment every 10 ms, as Pi does, repeating the message so far.
- Delay from the write in the provider to the arrival at the hub, on one clock.
- Runner CPU, memory (PSS), descriptors and threads from `/proc`, without the
  provider. Memory also has a row with the providers. fsync calls are counted by
  the kernel's tracepoints.
- Cold start, a restart after a kill with ten turns streaming and a state
  database of about 120 MiB, and three idle minutes with 30 bots.
- Binary size. Build time is not compared: each commit is built on its own machine.

A trial counts only when every fragment and tool event arrived once and in
order, the answer is the last message, and the runner stopped cleanly. Otherwise
it is listed as failed and gives no numbers, and the job fails.

Four builds run in four orders, in which each build has every place equally often
and follows each other build equally often. One pass on twelve machines gives as many
trials as two on six, from more independent machines.
Differences are taken inside a worker first, because hosted machines have
different processors. `=` marks a difference with the same sign in every worker.

The table ends with rows that say whether the harness is the limit: how long an
unrelated request to the hub waits, hub CPU, how late the provider writes, and how
busy the machine is.

### Read it with care

- "All text" is mostly policy. Both runners send the first text and tool events
  at once and hold later text back, longer with more turns, to spare the hub.
  Compare it together with uploads a turn.
- Hosted disks sometimes stall for hundreds of milliseconds. Both runners sync
  before they upload, so a stall lands in a p95. The range shows it.
- With one turn at once, p95 is the worst of five turns.
- Before each provider start Rust reserves a start place and asks for a GitHub
  token; Blood does neither here. No answer of a hub can make both do the same
  work, so claim to provider start has three rows: the whole time, the time
  without waiting for those requests alone, and how many there were. The token
  request is dearer here than in life: "no GitHub" cannot be cached, a token can.
- Rust keeps more idle providers than Blood, so memory of the runner by itself
  favours Blood after many conversations. Kept providers have a row, and fewer
  counts as worse, because those conversations start cold. The stand-in Pi is
  tiny. A real one takes far more memory than the row with providers shows.
- Blood uses the system's SQLite, libcurl and C library. Rust carries its own. The row
  "binary and the shared libraries it needs" covers the same code for both.
- Bots are plain folders. Refreshing a Git checkout, isolation between bots, TLS
  and other providers than Pi are not measured.

## First run, 29 December 2026

**No number of Rust in this run, or in any run before 30 December 2026, is of the runner
Tico ships.** Those builds had glibc and Rust 1.100, not musl and Rust 1.99. Memory,
processor time, build time and size differ for sure, and times may. Differences to Blood
are as wrong. The two small runs above are concerned too. What they proved of the harness
stands.

This run is of the runner alone, before the second old copy, the paired build
times and the readiness rule. **Rust's cold start to first claim and to a provider
are invalid in it**: it was given work the real hub would have refused. Build times
came from different machines.

[Run 52539619468](https://github.com/ticoteam/runner-blood/actions/runs/52539619468): six workers, two passes, 288 trials, none failed.
Rust `975f354` (base) and `fb3fb13` (final), Blood `195823f`. A cell is the median
and range over workers.

| Measure | Turns | rust-base | rust-final | blood-final | rust-final minus rust-base | blood-final minus rust-base | blood-final minus rust-final |
|---|---|---|---|---|---|---|---|
| First text p50, ms | 1 text | 1.2 (1.0 to 1.6) | 1.2 (1.0 to 1.6) | 0.9 (0.6 to 1.3) | +0.0 (-0.2 to +0.1) +2%, 3/6 | -0.4 (-0.6 to -0.2) -26%, 6/6 = | -0.3 (-0.5 to -0.2) -28%, 6/6 = |
| First text p50, ms | 10 text | 0.6 (0.5 to 1.1) | 0.6 (0.6 to 1.0) | 1.1 (1.0 to 1.5) | +0.0 (-0.0 to +0.1) +4%, 3/6 | +0.5 (+0.4 to +0.8) +101%, 6/6 = | +0.5 (+0.4 to +0.7) +93%, 6/6 = |
| First text p50, ms | 30 text | 0.6 (0.6 to 1.0) | 0.6 (0.5 to 1.0) | 1.6 (1.3 to 1.7) | -0.0 (-0.1 to +0.0) -9%, 4/6 | +0.9 (+0.6 to +1.1) +155%, 6/6 = | +0.9 (+0.7 to +1.2) +182%, 6/6 = |
| First text p50, ms | 1 tools | 1.2 (0.9 to 1.6) | 1.2 (1.1 to 1.7) | 0.9 (0.7 to 1.3) | +0.0 (+0.0 to +0.1) +3%, 6/6 = | -0.3 (-0.4 to -0.2) -25%, 6/6 = | -0.3 (-0.5 to -0.2) -27%, 6/6 = |
| First text p50, ms | 10 tools | 0.5 (0.5 to 1.0) | 0.6 (0.5 to 1.1) | 1.0 (1.0 to 1.3) | +0.0 (-0.0 to +0.2) +6%, 5/6 | +0.4 (+0.3 to +0.6) +87%, 6/6 = | +0.4 (+0.2 to +0.5) +77%, 6/6 = |
| First text p50, ms | 30 tools | 0.6 (0.5 to 1.0) | 0.6 (0.5 to 1.0) | 1.6 (1.4 to 2.3) | +0.0 (-0.1 to +0.1) +4%, 4/6 | +1.1 (+0.7 to +1.3) +186%, 6/6 = | +1.0 (+0.8 to +1.3) +175%, 6/6 = |
| First text p95, ms | 1 text | 1.6 (1.4 to 5.6) | 1.6 (1.3 to 6.2) | 1.1 (1.0 to 1.5) | +0.0 (-0.7 to +0.6) -0%, 3/6 | -0.5 (-4.6 to -0.2) -32%, 6/6 = | -0.4 (-5.2 to -0.2) -32%, 6/6 = |
| First text p95, ms | 10 text | 1.0 (0.8 to 1.5) | 1.0 (1.0 to 1.5) | 1.8 (1.6 to 7.2) | +0.0 (-0.1 to +0.2) +3%, 4/6 | +0.7 (+0.4 to +6.4) +86%, 6/6 = | +0.7 (+0.5 to +6.2) +81%, 6/6 = |
| First text p95, ms | 30 text | 1.1 (0.8 to 1.3) | 1.0 (0.8 to 6.4) | 2.6 (2.5 to 3.0) | +0.1 (-0.3 to +5.3) -9%, 3/6 | +1.5 (+1.4 to +1.7) +137%, 6/6 = | +1.6 (-3.8 to +1.8) +161%, 5/6 |
| First text p95, ms | 1 tools | 1.5 (1.2 to 2.6) | 1.4 (1.2 to 1.8) | 1.2 (1.0 to 1.4) | -0.0 (-1.3 to +0.2) -8%, 3/6 | -0.4 (-1.3 to +0.1) -24%, 5/6 | -0.3 (-0.5 to +0.0) -17%, 4/6 |
| First text p95, ms | 10 tools | 1.1 (0.8 to 1.5) | 1.1 (0.7 to 1.8) | 1.7 (1.5 to 2.1) | +0.0 (-0.2 to +0.7) +2%, 3/6 | +0.6 (+0.4 to +0.9) +51%, 6/6 = | +0.6 (-0.1 to +1.0) +48%, 5/6 |
| First text p95, ms | 30 tools | 1.0 (0.7 to 1.3) | 0.9 (0.9 to 1.5) | 2.6 (2.4 to 3.4) | +0.0 (-0.2 to +0.2) -2%, 3/6 | +1.7 (+1.4 to +2.1) +171%, 6/6 = | +1.7 (+1.5 to +1.9) +176%, 6/6 = |
| All text p50, ms | 1 text | 25 (23 to 27) | 25 (23 to 29) | 31 | +0 (-4 to +5) -1%, 4/6 | +6 (+3 to +8) +22%, 6/6 = | +6 (+1 to +8) +24%, 6/6 = |
| All text p50, ms | 10 text | 186 (184 to 192) | 186 (184 to 188) | 274 (273 to 275) | -0 (-8 to +4) -0%, 3/6 | +87 (+83 to +90) +47%, 6/6 = | +88 (+86 to +91) +48%, 6/6 = |
| All text p50, ms | 30 text | 262 (261 to 289) | 262 (261 to 286) | 523 (522 to 524) | -0 (-22 to +0) -0%, 5/6 | +261 (+235 to +262) +100%, 6/6 = | +261 (+237 to +262) +100%, 6/6 = |
| All text p50, ms | 1 tools | 23 (23 to 26) | 25 (23 to 26) | 30 (30 to 31) | +0 (+0 to +3) +8%, 6/6 = | +7 (+4 to +7) +31%, 6/6 = | +5 (+3 to +7) +21%, 6/6 = |
| All text p50, ms | 10 tools | 211 (206 to 211) | 211 | 251 (251 to 252) | +0 (-0 to +4) +0%, 5/6 | +41 (+41 to +45) +19%, 6/6 = | +41 (+40 to +41) +19%, 6/6 = |
| All text p50, ms | 30 tools | 211 (211 to 216) | 211 | 252 (252 to 253) | -0 (-5 to +0) -0%, 5/6 | +41 (+37 to +41) +19%, 6/6 = | +41 +20%, 6/6 = |
| All text p95, ms | 1 text | 52 (52 to 53) | 52 (52 to 53) | 53 (53 to 54) | +0 (-0 to +0) -0%, 4/6 | +1 +2%, 6/6 = | +1 +2%, 6/6 = |
| All text p95, ms | 10 text | 474 (473 to 485) | 475 (474 to 476) | 502 (501 to 504) | +1 (-10 to +2) +0%, 4/6 | +28 (+20 to +29) +6%, 6/6 = | +28 (+26 to +29) +6%, 6/6 = |
| All text p95, ms | 30 text | 626 (611 to 707) | 624 (587 to 690) | 976 (976 to 977) | -5 (-113 to +15) -0%, 3/6 | +350 (+270 to +366) +56%, 6/6 = | +353 (+286 to +389) +56%, 6/6 = |
| All text p95, ms | 1 tools | 52 (52 to 53) | 52 (52 to 53) | 53 | +0 (-0 to +0) +0%, 3/6 | +1 +1%, 6/6 = | +1 +1%, 6/6 = |
| All text p95, ms | 10 tools | 463 (463 to 465) | 464 (463 to 468) | 481 | +1 (-0 to +3) +0%, 5/6 | +17 (+17 to +18) +4%, 6/6 = | +17 (+14 to +17) +4%, 6/6 = |
| All text p95, ms | 30 tools | 471 (470 to 471) | 471 (470 to 471) | 481 (481 to 482) | -0 (-0 to +0) +0%, 5/6 | +11 +2%, 6/6 = | +11 +2%, 6/6 = |
| Tool event p95, ms | 1 tools | 1.4 (1.0 to 1.6) | 1.5 (1.1 to 2.7) | 1.2 (1.0 to 1.9) | -0.0 (-0.1 to +1.7) +7%, 3/6 | -0.1 (-0.5 to +0.3) -15%, 3/6 | -0.3 (-1.4 to +0.3) -21%, 4/6 |
| Tool event p95, ms | 10 tools | 0.9 (0.7 to 1.2) | 0.9 (0.7 to 1.3) | 1.7 (1.6 to 2.0) | +0.0 (-0.0 to +0.1) +2%, 4/6 | +0.7 (+0.7 to +1.1) +84%, 6/6 = | +0.7 (+0.6 to +1.1) +80%, 6/6 = |
| Tool event p95, ms | 30 tools | 0.7 (0.6 to 1.3) | 0.7 (0.6 to 1.3) | 2.4 (2.3 to 2.7) | +0.0 (-0.0 to +0.0) +4%, 3/6 | +1.7 (+1.4 to +1.8) +270%, 6/6 = | +1.7 (+1.4 to +1.8) +256%, 6/6 = |
| Last write to completion p95, ms | 1 text | 5.0 (4.0 to 8.0) | 4.2 (3.7 to 6.8) | 2.4 (2.0 to 3.8) | -0.8 (-3.7 to +0.3) -15%, 5/6 | -2.5 (-5.4 to -1.8) -52%, 6/6 = | -1.7 (-2.9 to -1.4) -43%, 6/6 = |
| Last write to completion p95, ms | 10 text | 3.0 (2.5 to 6.6) | 2.9 (2.4 to 6.0) | 3.5 (2.6 to 5.0) | -0.1 (-0.6 to +0.2) -4%, 4/6 | +0.3 (-1.7 to +0.7) +17%, 5/6 | +0.5 (-1.1 to +0.7) +21%, 5/6 |
| Last write to completion p95, ms | 30 text | 3.9 (2.5 to 11.1) | 3.6 (3.0 to 99.8) | 5.5 (5.1 to 185.7) | +0.1 (-4.8 to +94.5) -8%, 4/6 | +2.4 (-3.8 to +180.4) +40%, 5/6 | +2.2 (+1.0 to +85.9) +51%, 6/6 = |
| Last write to completion p95, ms | 1 tools | 4.4 (3.3 to 7.5) | 3.9 (3.0 to 17.4) | 2.0 (1.6 to 3.3) | -0.3 (-0.5 to +12.7) -11%, 4/6 | -2.3 (-4.2 to -1.7) -53%, 6/6 = | -1.8 (-15.0 to -1.4) -47%, 6/6 = |
| Last write to completion p95, ms | 10 tools | 3.0 (2.5 to 6.3) | 2.9 (2.3 to 6.2) | 3.4 (2.9 to 11.8) | -0.1 (-0.2 to +0.5) -2%, 4/6 | +0.5 (-0.9 to +8.5) +15%, 4/6 | +0.5 (-0.8 to +8.6) +18%, 4/6 |
| Last write to completion p95, ms | 30 tools | 2.9 (2.4 to 7.3) | 2.9 (2.2 to 8.2) | 5.8 (4.8 to 8.5) | -0.2 (-0.8 to +4.9) +2%, 4/6 | +2.6 (+1.1 to +3.4) +100%, 6/6 = | +2.6 (-1.7 to +4.1) +97%, 5/6 |
| Work announced to first claim, ms | 1 text | 0.4 (0.3 to 0.5) | 0.5 (0.3 to 0.6) | 20.5 (11.9 to 23.3) | +0.0 (-0.0 to +0.2) +18%, 4/6 | +20.0 (+11.3 to +23.0) +4885%, 6/6 = | +20.0 (+11.3 to +23.0) +4110%, 6/6 = |
| Work announced to first claim, ms | 10 text | 0.5 (0.4 to 0.6) | 0.5 (0.4 to 0.6) | 13.3 (6.0 to 22.7) | -0.0 (-0.1 to +0.1) -2%, 3/6 | +12.8 (+5.7 to +22.2) +2451%, 6/6 = | +12.8 (+5.6 to +22.2) +2512%, 6/6 = |
| Work announced to first claim, ms | 30 text | 0.6 (0.5 to 0.7) | 0.7 (0.6 to 0.7) | 17.7 (9.9 to 24.0) | +0.1 (-0.0 to +0.2) +13%, 4/6 | +17.2 (+9.4 to +23.4) +2925%, 6/6 = | +17.1 (+9.3 to +23.4) +2568%, 6/6 = |
| Work announced to first claim, ms | 1 tools | 0.5 (0.3 to 0.6) | 0.5 (0.3 to 0.6) | 20.7 (19.4 to 22.1) | +0.0 (-0.1 to +0.1) -5%, 4/6 | +20.2 (+18.9 to +21.7) +3833%, 6/6 = | +20.3 (+18.8 to +21.6) +4042%, 6/6 = |
| Work announced to first claim, ms | 10 tools | 0.6 (0.4 to 0.7) | 0.5 (0.3 to 0.6) | 11.9 (7.1 to 16.4) | -0.1 (-0.2 to +0.0) -18%, 5/6 | +11.3 (+6.4 to +15.6) +1869%, 6/6 = | +11.4 (+6.4 to +15.9) +2307%, 6/6 = |
| Work announced to first claim, ms | 30 tools | 0.6 (0.4 to 0.7) | 0.6 (0.5 to 0.7) | 17.9 (2.0 to 23.2) | +0.0 (-0.1 to +0.1) -4%, 4/6 | +17.3 (+1.6 to +22.5) +2741%, 6/6 = | +17.3 (+1.5 to +22.5) +2869%, 6/6 = |
| Claim to provider start p50, ms | 1 text | 60.7 (59.3 to 67.3) | 61.0 (59.2 to 65.6) | 40.0 (38.9 to 42.6) | +0.0 (-5.2 to +0.6) +1%, 3/6 | -20.7 (-25.0 to -19.9) -34%, 6/6 = | -20.7 (-23.0 to -19.8) -34%, 6/6 = |
| Claim to provider start p50, ms | 10 text | 97.7 (87.9 to 109.7) | 96.5 (94.7 to 101.4) | 48.3 (44.0 to 55.8) | -2.4 (-12.2 to +6.8) -1%, 4/6 | -53.0 (-55.5 to -43.9) -51%, 6/6 = | -50.1 (-50.7 to -41.7) -50%, 6/6 = |
| Claim to provider start p50, ms | 30 text | 104.9 (101.1 to 118.0) | 105.8 (104.9 to 111.9) | 59.0 (51.7 to 65.7) | +1.0 (-7.2 to +8.5) +1%, 3/6 | -49.5 (-53.7 to -40.0) -44%, 6/6 = | -48.8 (-55.1 to -43.3) -44%, 6/6 = |
| Claim to provider start p50, ms | 1 tools | 60.6 (59.1 to 65.9) | 60.9 (58.9 to 66.2) | 40.0 (39.0 to 42.4) | +0.2 (-0.9 to +1.9) +0%, 4/6 | -20.8 (-23.6 to -20.1) -34%, 6/6 = | -20.6 (-23.8 to -19.9) -34%, 6/6 = |
| Claim to provider start p50, ms | 10 tools | 101.9 (87.6 to 110.0) | 99.8 (93.8 to 117.5) | 47.3 (43.3 to 53.4) | +2.2 (-5.8 to +9.3) -2%, 4/6 | -55.6 (-58.7 to -42.9) -54%, 6/6 = | -54.7 (-64.1 to -46.5) -53%, 6/6 = |
| Claim to provider start p50, ms | 30 tools | 102.9 (98.0 to 107.7) | 105.6 (91.2 to 116.6) | 57.6 (51.5 to 64.9) | +3.5 (-8.5 to +8.9) +3%, 3/6 | -46.6 (-50.5 to -36.1) -44%, 6/6 = | -45.2 (-57.7 to -39.7) -45%, 6/6 = |
| Claim to provider start p95, ms | 1 text | 61.7 (59.6 to 73.4) | 62.3 (60.4 to 71.9) | 66.7 (65.8 to 70.8) | +0.6 (-9.9 to +9.2) +1%, 4/6 | +5.3 (-6.1 to +6.5) +8%, 5/6 | +4.3 (-3.8 to +5.6) +7%, 5/6 |
| Claim to provider start p95, ms | 10 text | 120.7 (118.1 to 145.2) | 125.6 (118.0 to 134.0) | 78.9 (73.6 to 96.2) | -1.3 (-18.4 to +15.3) +4%, 3/6 | -46.2 (-60.9 to -22.5) -35%, 6/6 = | -43.1 (-53.0 to -37.9) -37%, 6/6 = |
| Claim to provider start p95, ms | 30 text | 138.7 (129.6 to 332.1) | 147.4 (138.7 to 307.3) | 84.1 (76.2 to 96.8) | +6.1 (-177.5 to +177.7) +6%, 4/6 | -61.2 (-235.4 to -40.5) -39%, 6/6 = | -64.4 (-218.2 to -45.8) -43%, 6/6 = |
| Claim to provider start p95, ms | 1 tools | 62.0 (59.9 to 67.0) | 61.7 (59.5 to 209.1) | 66.4 (65.3 to 70.1) | -0.1 (-1.5 to +142.1) -0%, 4/6 | +4.4 (+3.1 to +5.7) +7%, 6/6 = | +5.0 (-139.0 to +6.1) +8%, 4/6 |
| Claim to provider start p95, ms | 10 tools | 128.1 (123.3 to 140.4) | 124.1 (114.6 to 139.6) | 72.7 (72.2 to 81.6) | -5.0 (-13.6 to +2.4) -3%, 5/6 | -54.9 (-63.2 to -44.1) -43%, 6/6 = | -49.6 (-58.0 to -41.8) -41%, 6/6 = |
| Claim to provider start p95, ms | 30 tools | 135.7 (127.3 to 138.4) | 144.0 (134.9 to 152.0) | 83.5 (76.1 to 92.3) | +10.5 (+2.2 to +14.0) +6%, 6/6 = | -49.6 (-60.0 to -42.4) -38%, 6/6 = | -57.6 (-73.1 to -48.6) -42%, 6/6 = |
| Claim to prompt read p95, ms | 1 text | 61.9 (59.9 to 73.6) | 62.5 (60.7 to 72.2) | 66.7 (65.8 to 70.8) | +0.6 (-9.9 to +9.3) +1%, 4/6 | +5.0 (-6.3 to +6.2) +8%, 5/6 | +4.1 (-4.0 to +5.3) +7%, 5/6 |
| Claim to prompt read p95, ms | 10 text | 121.4 (119.8 to 147.0) | 126.1 (118.3 to 134.9) | 78.9 (73.6 to 96.2) | -1.6 (-18.5 to +15.1) +4%, 3/6 | -47.5 (-61.2 to -23.5) -35%, 6/6 = | -44.8 (-53.7 to -38.7) -37%, 6/6 = |
| Claim to prompt read p95, ms | 30 text | 141.4 (138.7 to 335.6) | 153.9 (141.8 to 307.8) | 84.1 (76.2 to 96.8) | +5.2 (-176.0 to +169.0) +9%, 4/6 | -63.9 (-238.8 to -45.3) -41%, 6/6 = | -69.6 (-218.7 to -46.5) -45%, 6/6 = |
| Claim to prompt read p95, ms | 1 tools | 62.3 (60.1 to 67.4) | 62.0 (59.8 to 209.5) | 66.5 (65.3 to 70.2) | -0.1 (-1.8 to +142.1) -0%, 4/6 | +4.1 (+2.8 to +5.5) +7%, 6/6 = | +4.7 (-139.3 to +5.8) +7%, 4/6 |
| Claim to prompt read p95, ms | 10 tools | 129.0 (123.5 to 141.9) | 124.9 (116.7 to 141.9) | 72.7 (72.2 to 81.6) | -4.4 (-14.1 to +3.0) -3%, 5/6 | -55.8 (-66.4 to -45.5) -44%, 6/6 = | -50.6 (-60.3 to -43.9) -42%, 6/6 = |
| Claim to prompt read p95, ms | 30 tools | 139.0 (128.5 to 143.3) | 148.2 (138.8 to 160.0) | 83.6 (76.1 to 92.3) | +9.9 (+1.6 to +20.0) +7%, 6/6 = | -53.1 (-61.9 to -43.5) -40%, 6/6 = | -62.8 (-81.5 to -53.8) -44%, 6/6 = |
| Uploads a turn | 1 text | 70.0 (70.0 to 70.3) | 70.0 (69.5 to 70.1) | 71.2 (69.8 to 73.0) | -0.2 (-0.5 to +0.1) +0%, 4/6 | +1.0 (-0.2 to +3.0) +2%, 4/6 | +1.2 (-0.2 to +2.9) +2%, 5/6 |
| Uploads a turn | 10 text | 27.8 (27.4 to 27.8) | 27.8 | 19.0 (18.9 to 19.0) | +0.0 (-0.1 to +0.4) +0%, 2/6 | -8.8 (-8.9 to -8.4) -32%, 6/6 = | -8.8 (-8.9 to -8.8) -32%, 6/6 = |
| Uploads a turn | 30 text | 33.5 (33.1 to 33.5) | 33.5 (33.1 to 33.5) | 17.7 (17.6 to 17.7) | -0.0 (-0.0 to +0.2) +0%, 3/6 | -15.8 (-15.8 to -15.4) -47%, 6/6 = | -15.8 (-15.8 to -15.4) -47%, 6/6 = |
| Uploads a turn | 1 tools | 82.0 (81.9 to 82.0) | 82.0 (81.8 to 82.0) | 81.6 (80.9 to 82.1) | +0.0 (-0.1 to +0.0) +0%, 1/6 | -0.4 (-1.1 to +0.1) -1%, 5/6 | -0.3 (-1.1 to +0.1) -1%, 5/6 |
| Uploads a turn | 10 tools | 40.0 (39.9 to 40.0) | 39.8 (39.8 to 40.1) | 34.0 (33.8 to 34.0) | -0.1 (-0.2 to +0.1) -0%, 5/6 | -6.0 (-6.2 to -5.9) -15%, 6/6 = | -5.8 (-6.3 to -5.8) -15%, 6/6 = |
| Uploads a turn | 30 tools | 72.5 (72.2 to 72.6) | 72.5 (72.4 to 72.7) | 61.3 | -0.0 (-0.1 to +0.4) -0%, 3/6 | -11.1 (-11.2 to -10.9) -15%, 6/6 = | -11.1 (-11.3 to -11.0) -15%, 6/6 = |
| Events a turn | 1 text | 73 | 73 (72 to 73) | 75 (74 to 77) | -0 (-0 to +0) +0%, 4/6 | +2 (+1 to +4) +3%, 6/6 = | +2 (+1 to +4) +3%, 6/6 = |
| Events a turn | 10 text | 140 (138 to 140) | 140 | 149 (148 to 149) | +0 (-0 to +2) +0%, 3/6 | +9 (+8 to +10) +6%, 6/6 = | +9 (+8 to +9) +6%, 6/6 = |
| Events a turn | 30 text | 256 (254 to 256) | 256 (251 to 256) | 274 (273 to 274) | +0 (-3 to +1) +0%, 3/6 | +18 (+16 to +20) +7%, 6/6 = | +18 (+17 to +23) +7%, 6/6 = |
| Events a turn | 1 tools | 99 | 99 | 99 (99 to 100) | +0 (-0 to +0) +0%, 2/6 | +0 (-0 to +0) +0%, 4/6 | +0 (-0 to +0) +0%, 5/6 |
| Events a turn | 10 tools | 195 | 195 | 196 (196 to 197) | +0 +0%, 2/6 | +1 (+1 to +2) +1%, 6/6 = | +1 (+1 to +2) +1%, 6/6 = |
| Events a turn | 30 tools | 363 (362 to 363) | 363 (362 to 363) | 366 (366 to 368) | +0 (-1 to +1) +0%, 2/6 | +4 (+3 to +5) +1%, 6/6 = | +4 (+3 to +5) +1%, 6/6 = |
| fsync calls a turn | 1 text | 158.6 (158.6 to 159.2) | 88.6 (88.1 to 88.7) | 92.6 (91.2 to 94.5) | -70.3 (-70.6 to -69.9) -44%, 6/6 = | -66.2 (-67.4 to -64.1) -42%, 6/6 = | +4.1 (+2.6 to +5.8) +5%, 6/6 = |
| fsync calls a turn | 10 text | 183.8 (181.8 to 183.9) | 156.1 | 168.7 (168.3 to 168.9) | -27.8 (-27.9 to -25.7) -15%, 6/6 = | -15.1 (-15.4 to -13.4) -8%, 6/6 = | +12.6 (+12.3 to +12.9) +8%, 6/6 = |
| fsync calls a turn | 30 text | 306.5 (304.1 to 306.6) | 273.0 (267.8 to 273.1) | 296.8 (295.9 to 297.6) | -33.5 (-36.4 to -32.1) -11%, 6/6 = | -9.1 (-10.7 to -7.9) -3%, 6/6 = | +24.2 (+22.9 to +28.5) +9%, 6/6 = |
| fsync calls a turn | 1 tools | 182.6 (182.4 to 182.6) | 100.6 (100.4 to 100.6) | 110.0 (109.3 to 111.1) | -82.0 -45%, 6/6 = | -72.4 (-73.3 to -71.5) -40%, 6/6 = | +9.5 (+8.7 to +10.5) +9%, 6/6 = |
| fsync calls a turn | 10 tools | 221.3 (221.1 to 221.4) | 181.3 (181.1 to 181.4) | 205.7 (204.4 to 206.4) | -40.0 (-40.1 to -39.8) -18%, 6/6 = | -15.7 (-16.7 to -14.9) -7%, 6/6 = | +24.3 (+23.3 to +25.1) +13%, 6/6 = |
| fsync calls a turn | 30 tools | 394.9 (392.8 to 395.0) | 322.4 (321.0 to 322.4) | 369.9 (366.8 to 371.5) | -72.5 (-74.0 to -70.8) -18%, 6/6 = | -25.0 (-28.1 to -23.2) -6%, 6/6 = | +47.8 (+44.4 to +49.1) +15%, 6/6 = |
| Written to disk a turn, KiB | 1 text | 1778 (1778 to 1784) | 1499 (1489 to 1502) | 1494 (1472 to 1524) | -283 (-290 to -277) -16%, 6/6 = | -287 (-307 to -254) -16%, 6/6 = | -3 (-27 to +22) -0%, 3/6 |
| Written to disk a turn, KiB | 10 text | 2369 (2344 to 2370) | 2259 (2258 to 2261) | 2311 (2306 to 2319) | -108 (-111 to -85) -5%, 6/6 = | -54 (-59 to -36) -2%, 6/6 = | +51 (+48 to +61) +2%, 6/6 = |
| Written to disk a turn, KiB | 30 text | 4142 (4103 to 4154) | 4012 (3928 to 4019) | 4108 (4098 to 4118) | -133 (-175 to -96) -3%, 6/6 = | -25 (-49 to +2) -1%, 5/6 | +100 (+82 to +177) +2%, 6/6 = |
| Written to disk a turn, KiB | 1 tools | 2000 (1998 to 2000) | 1673 (1669 to 1673) | 1713 (1702 to 1727) | -327 (-329 to -327) -16%, 6/6 = | -286 (-298 to -273) -14%, 6/6 = | +42 (+30 to +54) +2%, 6/6 = |
| Written to disk a turn, KiB | 10 tools | 2801 (2796 to 2805) | 2645 (2639 to 2646) | 2789 (2776 to 2814) | -158 (-161 to -150) -6%, 6/6 = | -15 (-23 to +14) -0%, 4/6 | +145 (+135 to +169) +5%, 6/6 = |
| Written to disk a turn, KiB | 30 tools | 5095 (5071 to 5103) | 4804 (4795 to 4806) | 5159 (5106 to 5175) | -290 (-305 to -277) -6%, 6/6 = | +64 (+12 to +78) +1%, 6/6 = | +358 (+301 to +370) +7%, 6/6 = |
| Runner CPU while streaming, % of a core | 1 text | 1.8 (1.6 to 2.3) | 1.5 (1.2 to 2.1) | 1.9 (1.8 to 2.1) | -0.3 (-0.4 to +0.0) -13%, 5/6 | +0.1 (-0.1 to +0.2) +10%, 5/6 | +0.4 (+0.0 to +0.6) +26%, 6/6 = |
| Runner CPU while streaming, % of a core | 10 text | 7.1 (5.2 to 10.0) | 6.9 (5.2 to 9.7) | 3.7 (3.5 to 4.8) | -0.2 (-0.3 to +0.0) -3%, 5/6 | -3.5 (-5.2 to -1.6) -48%, 6/6 = | -3.4 (-4.9 to -1.6) -47%, 6/6 = |
| Runner CPU while streaming, % of a core | 30 text | 18.8 (16.5 to 26.5) | 18.6 (15.5 to 26.5) | 9.3 (8.6 to 12.4) | -0.3 (-1.1 to +0.3) -2%, 5/6 | -10.1 (-14.2 to -7.0) -50%, 6/6 = | -9.8 (-14.1 to -5.9) -50%, 6/6 = |
| Runner CPU while streaming, % of a core | 1 tools | 1.9 (1.5 to 2.6) | 1.9 (1.5 to 2.4) | 2.0 (1.7 to 2.3) | -0.1 (-0.2 to +0.5) +1%, 5/6 | +0.1 (-0.3 to +0.4) +3%, 4/6 | +0.0 (-0.1 to +0.3) +1%, 3/6 |
| Runner CPU while streaming, % of a core | 10 tools | 7.6 (5.3 to 11.0) | 7.5 (4.9 to 10.7) | 3.9 (3.6 to 5.9) | -0.1 (-0.4 to -0.0) -1%, 6/6 = | -3.8 (-5.1 to -1.4) -49%, 6/6 = | -3.7 (-4.8 to -1.1) -48%, 6/6 = |
| Runner CPU while streaming, % of a core | 30 tools | 19.8 (14.9 to 29.4) | 19.3 (14.7 to 28.7) | 9.7 (9.2 to 14.3) | -0.4 (-0.7 to -0.2) -3%, 6/6 = | -10.4 (-15.1 to -5.4) -51%, 6/6 = | -9.9 (-14.4 to -5.2) -50%, 6/6 = |
| Runner CPU a turn, start to end, ms | 1 text | 91 (83 to 117) | 84 (73 to 112) | 90 (84 to 100) | -7 (-12 to +0) -8%, 5/6 | -2 (-17 to +4) -1%, 3/6 | +4 (-12 to +15) +8%, 3/6 |
| Runner CPU a turn, start to end, ms | 10 text | 73 (60 to 105) | 72 (62 to 102) | 44 (40 to 57) | -1 (-4 to +1) -1%, 4/6 | -32 (-48 to -15) -40%, 6/6 = | -31 (-44 to -14) -39%, 6/6 = |
| Runner CPU a turn, start to end, ms | 30 text | 112 (107 to 160) | 112 (100 to 159) | 62 (56 to 82) | -2 (-7 to +3) +0%, 5/6 | -55 (-77 to -40) -45%, 6/6 = | -53 (-77 to -34) -45%, 6/6 = |
| Runner CPU a turn, start to end, ms | 1 tools | 98 (80 to 133) | 98 (82 to 121) | 90 (85 to 107) | -3 (-12 to +18) +1%, 5/6 | -3 (-26 to +8) -7%, 4/6 | -5 (-14 to +7) -8%, 3/6 |
| Runner CPU a turn, start to end, ms | 10 tools | 76 (62 to 112) | 76 (58 to 110) | 45 (42 to 66) | -1 (-4 to +2) -0%, 4/6 | -33 (-46 to -15) -41%, 6/6 = | -33 (-44 to -11) -40%, 6/6 = |
| Runner CPU a turn, start to end, ms | 30 tools | 116 (94 to 173) | 113 (93 to 170) | 63 (59 to 91) | -2 (-4 to -0) -3%, 6/6 = | -56 (-81 to -30) -46%, 6/6 = | -53 (-79 to -29) -44%, 6/6 = |
| Memory (PSS) at the peak, MiB | 1 text | 27.2 (26.6 to 27.6) | 27.1 (26.9 to 27.5) | 12.6 (12.6 to 12.9) | +0.0 (-0.6 to +0.5) -0%, 3/6 | -14.5 (-14.9 to -14.0) -53%, 6/6 = | -14.5 (-14.6 to -14.2) -53%, 6/6 = |
| Memory (PSS) at the peak, MiB | 10 text | 31.1 (31.0 to 31.7) | 31.0 (30.9 to 31.4) | 15.6 (15.5 to 15.8) | -0.0 (-0.7 to +0.4) -0%, 5/6 | -15.5 (-16.1 to -15.2) -50%, 6/6 = | -15.4 (-15.6 to -15.3) -50%, 6/6 = |
| Memory (PSS) at the peak, MiB | 30 text | 38.6 (38.1 to 40.3) | 38.2 (37.8 to 39.3) | 19.3 (19.0 to 19.9) | -0.6 (-1.5 to +0.4) -1%, 5/6 | -19.1 (-21.0 to -18.6) -50%, 6/6 = | -18.8 (-20.0 to -18.3) -49%, 6/6 = |
| Memory (PSS) at the peak, MiB | 1 tools | 26.9 (26.5 to 27.0) | 26.9 (26.8 to 27.6) | 12.6 (12.5 to 12.7) | -0.0 (-0.2 to +0.6) -0%, 3/6 | -14.3 (-14.5 to -14.0) -53%, 6/6 = | -14.3 (-14.9 to -14.1) -53%, 6/6 = |
| Memory (PSS) at the peak, MiB | 10 tools | 31.2 (31.0 to 31.8) | 31.1 (30.6 to 31.8) | 14.7 (14.5 to 14.8) | -0.1 (-0.4 to +0.0) -0%, 3/6 | -16.5 (-17.1 to -16.3) -53%, 6/6 = | -16.4 (-17.1 to -16.1) -53%, 6/6 = |
| Memory (PSS) at the peak, MiB | 30 tools | 38.3 (37.5 to 39.6) | 38.6 (38.0 to 39.1) | 18.3 (18.1 to 18.5) | +0.2 (-0.4 to +0.8) +1%, 3/6 | -20.1 (-21.1 to -19.3) -52%, 6/6 = | -20.4 (-20.8 to -19.8) -53%, 6/6 = |
| Memory before the first turn, MiB | 1 text | 22.7 (22.4 to 22.8) | 22.5 (22.5 to 22.7) | 11.8 (11.7 to 12.0) | -0.1 (-0.2 to +0.2) -1%, 4/6 | -10.8 (-11.0 to -10.6) -48%, 6/6 = | -10.7 (-11.0 to -10.5) -48%, 6/6 = |
| Memory before the first turn, MiB | 10 text | 22.9 (22.6 to 23.1) | 22.8 (22.8 to 23.1) | 12.0 (11.8 to 12.2) | -0.1 (-0.2 to +0.5) -0%, 4/6 | -11.0 (-11.0 to -10.6) -48%, 6/6 = | -10.9 (-11.2 to -10.8) -48%, 6/6 = |
| Memory before the first turn, MiB | 30 text | 23.6 (23.4 to 23.8) | 23.6 (23.4 to 23.7) | 12.0 (11.9 to 12.3) | -0.1 (-0.3 to +0.2) -0%, 3/6 | -11.6 (-11.7 to -11.3) -49%, 6/6 = | -11.4 (-11.8 to -11.3) -49%, 6/6 = |
| Memory before the first turn, MiB | 1 tools | 22.7 (22.3 to 22.8) | 22.6 (22.4 to 22.8) | 11.9 (11.7 to 12.0) | -0.1 (-0.4 to +0.4) -0%, 4/6 | -10.8 (-10.9 to -10.7) -48%, 6/6 = | -10.7 (-11.1 to -10.4) -48%, 6/6 = |
| Memory before the first turn, MiB | 10 tools | 23.0 (22.7 to 23.1) | 22.9 (22.6 to 23.2) | 11.9 (11.9 to 12.1) | +0.0 (-0.5 to +0.4) -0%, 4/6 | -10.9 (-11.2 to -10.8) -48%, 6/6 = | -10.9 (-11.4 to -10.8) -48%, 6/6 = |
| Memory before the first turn, MiB | 30 tools | 23.7 (23.4 to 23.9) | 23.5 (23.4 to 23.7) | 12.1 (11.9 to 12.2) | -0.2 (-0.5 to +0.3) -1%, 5/6 | -11.7 (-11.9 to -11.2) -49%, 6/6 = | -11.5 (-11.5 to -11.3) -49%, 6/6 = |
| Memory after the last turn, MiB | 1 text | 27.2 (26.7 to 27.6) | 27.3 (27.1 to 27.5) | 12.7 (12.7 to 13.1) | +0.1 (-0.5 to +0.5) +0%, 4/6 | -14.4 (-14.8 to -13.9) -53%, 6/6 = | -14.5 (-14.7 to -14.3) -53%, 6/6 = |
| Memory after the last turn, MiB | 10 text | 32.2 (32.1 to 33.1) | 32.2 (31.9 to 32.5) | 16.0 (15.9 to 16.2) | -0.1 (-0.8 to +0.3) +0%, 3/6 | -16.2 (-17.2 to -16.0) -50%, 6/6 = | -16.3 (-16.4 to -16.0) -50%, 6/6 = |
| Memory after the last turn, MiB | 30 text | 38.7 (38.1 to 41.5) | 38.2 (37.9 to 40.8) | 20.1 (19.7 to 20.4) | -0.3 (-3.4 to +0.3) -1%, 4/6 | -18.4 (-21.7 to -18.1) -48%, 6/6 = | -18.2 (-20.8 to -17.7) -48%, 6/6 = |
| Memory after the last turn, MiB | 1 tools | 27.0 (26.7 to 27.0) | 27.0 (26.8 to 27.6) | 12.6 (12.5 to 12.8) | +0.0 (-0.2 to +0.6) -0%, 3/6 | -14.3 (-14.5 to -14.1) -53%, 6/6 = | -14.4 (-14.8 to -14.1) -53%, 6/6 = |
| Memory after the last turn, MiB | 10 tools | 32.1 (32.0 to 32.6) | 32.0 (31.5 to 32.7) | 14.9 (14.7 to 15.1) | -0.1 (-0.5 to +0.1) -0%, 5/6 | -17.2 (-17.6 to -16.9) -54%, 6/6 = | -17.1 (-17.7 to -16.7) -53%, 6/6 = |
| Memory after the last turn, MiB | 30 tools | 38.4 (37.5 to 39.6) | 38.6 (38.1 to 39.2) | 18.5 (18.4 to 18.8) | +0.1 (-0.4 to +0.8) +1%, 3/6 | -19.9 (-20.8 to -19.1) -52%, 6/6 = | -20.1 (-20.7 to -19.5) -52%, 6/6 = |
| Descriptors at the peak | 1 text | 51 | 51 | 46 | +0 +0%, 0/6 | -5 -10%, 6/6 = | -5 -10%, 6/6 = |
| Descriptors at the peak | 10 text | 117 (116 to 118) | 117 (116 to 120) | 126 (124 to 128) | +1 (-2 to +4) +0%, 4/6 | +9 (+6 to +12) +8%, 6/6 = | +8 (+7 to +10) +8%, 6/6 = |
| Descriptors at the peak | 30 text | 189 (186 to 194) | 188 (186 to 190) | 217 (212 to 218) | -2 (-6 to +1) -1%, 4/6 | +25 (+23 to +31) +15%, 6/6 = | +29 (+24 to +32) +16%, 6/6 = |
| Descriptors at the peak | 1 tools | 51 | 51 | 46 (46 to 47) | +0 +0%, 0/6 | -5 (-5 to -4) -10%, 6/6 = | -5 (-5 to -4) -10%, 6/6 = |
| Descriptors at the peak | 10 tools | 117 (116 to 118) | 116 (116 to 118) | 127 (124 to 128) | -1 (-2 to +0) -1%, 3/6 | +10 (+7 to +11) +8%, 6/6 = | +11 (+6 to +13) +9%, 6/6 = |
| Descriptors at the peak | 30 tools | 187 (185 to 188) | 188 (187 to 190) | 216 (210 to 222) | +2 (+0 to +3) +1%, 5/6 | +30 (+22 to +35) +16%, 6/6 = | +28 (+21 to +34) +15%, 6/6 = |
| Threads at the peak | 1 text | 9 (9 to 10) | 10 (9 to 10) | 2 | +0 (-0 to +0) +6%, 3/6 | -7 (-8 to -7) -78%, 6/6 = | -8 (-8 to -7) -79%, 6/6 = |
| Threads at the peak | 10 text | 13 (12 to 20) | 13 (11 to 14) | 2 | -0 (-6 to +2) +0%, 4/6 | -11 (-18 to -10) -85%, 6/6 = | -11 (-12 to -9) -85%, 6/6 = |
| Threads at the peak | 30 text | 16 (13 to 38) | 14 (13 to 30) | 2 | -0 (-24 to +2) -8%, 3/6 | -14 (-36 to -11) -87%, 6/6 = | -12 (-28 to -11) -86%, 6/6 = |
| Threads at the peak | 1 tools | 9 (9 to 10) | 9 (9 to 10) | 2 | +0 +3%, 3/6 | -7 (-8 to -7) -78%, 6/6 = | -7 (-8 to -7) -78%, 6/6 = |
| Threads at the peak | 10 tools | 13 (12 to 16) | 13 (12 to 15) | 2 | -0 (-1 to +2) +2%, 3/6 | -11 (-14 to -10) -85%, 6/6 = | -11 (-13 to -10) -85%, 6/6 = |
| Threads at the peak | 30 tools | 14 (12 to 26) | 15 (14 to 28) | 2 | +1 (-2 to +14) +7%, 4/6 | -12 (-24 to -10) -86%, 6/6 = | -13 (-25 to -12) -87%, 6/6 = |
| Provider processes kept after the last turn | 1 text | 5 | 5 | 5 | +0 +0%, 0/6 | +0 +0%, 0/6 | +0 +0%, 0/6 |
| Provider processes kept after the last turn | 10 text | 20 | 20 | 8 | +0 +0%, 0/6 | -12 -60%, 6/6 = | -12 -60%, 6/6 = |
| Provider processes kept after the last turn | 30 text | 30 | 30 | 8 | +0 +0%, 0/6 | -22 -73%, 6/6 = | -22 -73%, 6/6 = |
| Provider processes kept after the last turn | 1 tools | 5 | 5 | 5 | +0 +0%, 0/6 | +0 +0%, 0/6 | +0 +0%, 0/6 |
| Provider processes kept after the last turn | 10 tools | 20 | 20 | 8 | +0 +0%, 0/6 | -12 -60%, 6/6 = | -12 -60%, 6/6 = |
| Provider processes kept after the last turn | 30 tools | 30 | 30 | 8 | +0 +0%, 0/6 | -22 -73%, 6/6 = | -22 -73%, 6/6 = |
| Clean stop, ms | 1 text | 3 (3 to 7) | 4 (3 to 7) | 31 (31 to 32) | -0 (-0 to +0) +1%, 4/6 | +28 (+24 to +28) +803%, 6/6 = | +28 (+24 to +28) +797%, 6/6 = |
| Clean stop, ms | 10 text | 11 (7 to 16) | 11 (7 to 16) | 48 (31 to 64) | +0 (-0 to +0) +1%, 3/6 | +36 (+24 to +48) +317%, 6/6 = | +36 (+24 to +48) +314%, 6/6 = |
| Clean stop, ms | 30 text | 16 (15 to 16) | 16 (15 to 16) | 64 (48 to 64) | +0 (-0 to +0) -0%, 3/6 | +48 (+33 to +48) +311%, 6/6 = | +48 (+33 to +48) +311%, 6/6 = |
| Clean stop, ms | 1 tools | 4 (3 to 7) | 3 (3 to 7) | 31 (31 to 32) | +0 (-2 to +0) -2%, 4/6 | +28 (+24 to +28) +790%, 6/6 = | +28 (+24 to +28) +808%, 6/6 = |
| Clean stop, ms | 10 tools | 9 (7 to 16) | 11 (7 to 16) | 48 (32 to 64) | +0 (-0 to +4) +20%, 3/6 | +36 (+24 to +52) +402%, 6/6 = | +36 (+24 to +48) +317%, 6/6 = |
| Clean stop, ms | 30 tools | 16 (15 to 16) | 16 (15 to 16) | 64 (32 to 64) | -0 (-0 to +0) +0%, 3/6 | +48 (+16 to +48) +311%, 6/6 = | +48 (+16 to +48) +311%, 6/6 = |
| Cold start to first heartbeat, ms |  | 106 (103 to 119) | 106 (103 to 119) | 64 (63 to 74) | +0 (-1 to +1) -0%, 5/6 | -41 (-45 to -40) -40%, 6/6 = | -42 (-46 to -41) -39%, 6/6 = |
| Cold start to first claim, ms (Rust's numbers are invalid, see above) |  | 30 (27 to 41) | 30 (28 to 39) | 65 (63 to 74) | -0 (-2 to +1) -1%, 4/6 | +35 (+33 to +36) +114%, 6/6 = | +35 (+34 to +35) +117%, 6/6 = |
| Cold start to a provider running, ms (Rust's numbers are invalid, see above) |  | 92 (86 to 110) | 91 (89 to 106) | 131 (127 to 143) | -1 (-4 to +2) -1%, 5/6 | +39 (+33 to +41) +43%, 6/6 = | +39 (+37 to +41) +45%, 6/6 = |
| Restart after a crash to first heartbeat, ms |  | 222 (220 to 349) | 221 (217 to 240) | 102 (95 to 115) | -2 (-127 to +1) -0%, 4/6 | -125 (-243 to -114) -54%, 6/6 = | -122 (-125 to -116) -54%, 6/6 = |
| Restart after a crash to first claim, ms |  | 40 (37 to 167) | 39 (35 to 55) | 102 (96 to 115) | -1 (-126 to +0) -0%, 4/6 | +59 (-61 to +68) +157%, 5/6 | +60 (+59 to +67) +159%, 6/6 = |
| Restart after a crash to a new turn claimed, ms |  | 40 (37 to 167) | 39 (35 to 55) | 102 (96 to 115) | -1 (-126 to +0) -1%, 4/6 | +59 (-61 to +68) +157%, 5/6 | +60 (+59 to +67) +158%, 6/6 = |
| Restart after a crash to every cut turn ended, ms |  | 38 (37 to 153) | 38 (34 to 52) | 96 (91 to 107) | -1 (-113 to +0) -1%, 5/6 | +55 (-53 to +62) +151%, 5/6 | +57 (+55 to +62) +154%, 6/6 = |
| State database at the crash, MiB |  | 125.9 | 125.9 | 118.0 | +0.0 +0%, 0/6 | -7.9 -6%, 6/6 = | -7.9 -6%, 6/6 = |
| State database after recovery, MiB |  | 126.1 | 126.1 | 118.2 | +0.0 +0%, 0/6 | -7.9 (-8.0 to -7.9) -6%, 6/6 = | -7.9 (-8.0 to -7.9) -6%, 6/6 = |
| Idle CPU, 30 bots, % of a core |  | 0.467 (0.411 to 0.528) | 0.458 (0.406 to 0.550) | 0.261 (0.172 to 0.411) | -0.006 (-0.022 to +0.022) -2%, 4/6 | -0.203 (-0.311 to -0.039) -44%, 6/6 = | -0.194 (-0.317 to -0.017) -43%, 6/6 = |
| Idle memory (PSS), 30 bots, MiB |  | 26.2 (26.0 to 26.7) | 26.4 (25.6 to 26.8) | 11.9 (11.8 to 12.0) | +0.1 (-0.5 to +0.6) +1%, 4/6 | -14.3 (-14.9 to -13.9) -55%, 6/6 = | -14.5 (-15.0 to -13.6) -55%, 6/6 = |
| Idle descriptors, 30 bots |  | 19 | 19 | 30 | +0 +0%, 0/6 | +11 +58%, 6/6 = | +11 +58%, 6/6 = |
| Idle threads, 30 bots |  | 9 (8 to 9) | 9 (8 to 9) | 1 | +0 (-1 to +1) +0%, 1/6 | -8 (-8 to -7) -89%, 6/6 = | -8 (-8 to -7) -89%, 6/6 = |
| Idle hub requests a minute, 30 bots |  | 5.3 | 5.3 | 47.0 (46.7 to 47.0) | +0.0 (-0.0 to +0.0) +0%, 5/6 | +41.7 (+41.3 to +41.7) +781%, 6/6 = | +41.7 (+41.3 to +41.7) +781%, 6/6 = |
| Idle fsync calls a minute, 30 bots |  | 0.0 | 0.0 | 0.0 | +0.0, 0/6 | +0.0, 0/6 | +0.0, 0/6 |
| Clean optimized build, s |  | 175 (137 to 215) | 217 (153 to 219) | 38 (36 to 41) | +43 +25%, not paired | -136 -78%, not paired | -179 -82%, not paired |
| Binary size, MiB |  | 27.59 | 27.44 | 7.47 | -0.15 -1%, not paired | -20.12 -73%, not paired | -19.97 -73%, not paired |
| Binary size without symbols, MiB |  | 27.59 | 27.44 | 7.47 | -0.15 -1%, not paired | -20.12 -73%, not paired | -19.97 -73%, not paired |
| Harness: bystander request p95, ms | 1 text | 0.58 (0.41 to 0.70) | 0.54 (0.39 to 0.75) | 0.48 (0.40 to 0.66) | -0.01 (-0.09 to +0.06) -7%, 4/6 | -0.03 (-0.17 to -0.01) -17%, 6/6 = | -0.05 (-0.12 to +0.01) -10%, 5/6 |
| Harness: bystander request p95, ms | 10 text | 0.54 (0.42 to 0.62) | 0.54 (0.41 to 0.66) | 0.51 (0.38 to 0.62) | +0.00 (-0.03 to +0.04) +1%, 3/6 | -0.02 (-0.04 to +0.04) -6%, 4/6 | -0.03 (-0.06 to +0.07) -7%, 5/6 |
| Harness: bystander request p95, ms | 30 text | 0.50 (0.39 to 0.58) | 0.47 (0.40 to 0.59) | 0.47 (0.36 to 0.54) | +0.01 (-0.05 to +0.03) -6%, 4/6 | -0.03 (-0.04 to +0.06) -6%, 4/6 | -0.03 (-0.06 to +0.08) -0%, 4/6 |
| Harness: bystander request p95, ms | 1 tools | 0.57 (0.40 to 0.72) | 0.58 (0.41 to 0.75) | 0.49 (0.37 to 0.62) | +0.01 (-0.02 to +0.05) +2%, 3/6 | -0.06 (-0.18 to -0.01) -14%, 6/6 = | -0.08 (-0.21 to +0.01) -15%, 5/6 |
| Harness: bystander request p95, ms | 10 tools | 0.52 (0.31 to 0.62) | 0.57 (0.22 to 0.66) | 0.47 (0.26 to 0.58) | +0.01 (-0.09 to +0.11) +10%, 4/6 | -0.05 (-0.06 to +0.03) -9%, 5/6 | -0.05 (-0.13 to +0.03) -17%, 5/6 |
| Harness: bystander request p95, ms | 30 tools | 0.44 (0.29 to 0.56) | 0.45 (0.30 to 0.57) | 0.44 (0.29 to 0.53) | +0.01 (-0.00 to +0.04) +2%, 5/6 | -0.00 (-0.03 to +0.04) +1%, 3/6 | -0.02 (-0.05 to +0.04) -1%, 4/6 |
| Harness: bystander request worst, ms | 1 text | 1.9 (1.6 to 2.2) | 1.8 (1.5 to 2.3) | 1.7 (1.5 to 2.2) | -0.0 (-0.3 to +0.2) -1%, 4/6 | -0.1 (-0.4 to +0.1) -10%, 5/6 | -0.1 (-0.2 to +0.1) -10%, 5/6 |
| Harness: bystander request worst, ms | 10 text | 1.6 (1.4 to 2.6) | 1.7 (1.6 to 2.2) | 1.8 (1.4 to 2.8) | +0.1 (-0.4 to +0.3) +6%, 4/6 | +0.0 (-0.2 to +1.4) +13%, 3/6 | -0.0 (-0.1 to +1.1) +7%, 3/6 |
| Harness: bystander request worst, ms | 30 text | 1.8 (1.5 to 2.6) | 1.8 (1.5 to 2.3) | 1.9 (1.3 to 3.2) | -0.0 (-0.3 to +0.2) -1%, 4/6 | +0.1 (-0.2 to +0.6) +4%, 3/6 | +0.1 (-0.2 to +0.9) +5%, 4/6 |
| Harness: bystander request worst, ms | 1 tools | 1.7 (1.5 to 2.5) | 1.8 (1.5 to 2.4) | 1.6 (1.4 to 2.3) | +0.1 (-0.1 to +0.2) +7%, 3/6 | -0.1 (-0.4 to +0.5) -5%, 4/6 | -0.2 (-0.3 to +0.6) -11%, 5/6 |
| Harness: bystander request worst, ms | 10 tools | 2.0 (1.5 to 2.8) | 1.6 (1.5 to 2.4) | 1.7 (1.4 to 2.6) | -0.2 (-0.6 to -0.0) -19%, 6/6 = | -0.2 (-0.5 to -0.0) -14%, 6/6 = | +0.1 (-0.2 to +0.3) +6%, 4/6 |
| Harness: bystander request worst, ms | 30 tools | 1.8 (1.4 to 3.2) | 1.8 (1.4 to 2.9) | 1.8 (1.5 to 4.7) | -0.0 (-1.2 to +1.5) -0%, 3/6 | -0.1 (-1.0 to +3.2) -1%, 3/6 | +0.0 (-1.4 to +3.1) -1%, 3/6 |
| Harness: hub time in a request p95, ms | 1 text | 0.12 (0.10 to 0.16) | 0.12 (0.09 to 0.15) | 0.11 (0.08 to 0.15) | -0.00 (-0.02 to +0.01) -0%, 4/6 | -0.01 (-0.02 to +0.01) -7%, 5/6 | -0.01 (-0.01 to -0.00) -7%, 6/6 = |
| Harness: hub time in a request p95, ms | 10 text | 0.22 (0.15 to 0.32) | 0.22 (0.19 to 0.29) | 0.17 (0.16 to 0.27) | +0.01 (-0.04 to +0.04) +3%, 3/6 | -0.05 (-0.08 to +0.02) -20%, 4/6 | -0.04 (-0.07 to -0.01) -23%, 6/6 = |
| Harness: hub time in a request p95, ms | 30 text | 0.22 (0.18 to 0.32) | 0.21 (0.20 to 0.29) | 0.21 (0.21 to 0.29) | -0.01 (-0.03 to +0.03) -5%, 4/6 | -0.00 (-0.04 to +0.03) -1%, 3/6 | +0.00 (-0.05 to +0.02) +4%, 3/6 |
| Harness: hub time in a request p95, ms | 1 tools | 0.12 (0.10 to 0.15) | 0.13 (0.10 to 0.15) | 0.11 (0.10 to 0.14) | +0.01 (-0.01 to +0.02) +8%, 5/6 | -0.00 (-0.02 to +0.02) -7%, 4/6 | -0.01 (-0.03 to +0.01) -14%, 3/6 |
| Harness: hub time in a request p95, ms | 10 tools | 0.18 (0.15 to 0.25) | 0.19 (0.15 to 0.30) | 0.13 (0.10 to 0.20) | +0.02 (-0.01 to +0.05) +7%, 4/6 | -0.05 (-0.06 to -0.03) -25%, 6/6 = | -0.06 (-0.09 to -0.04) -30%, 6/6 = |
| Harness: hub time in a request p95, ms | 30 tools | 0.13 (0.10 to 0.18) | 0.12 (0.10 to 0.18) | 0.11 (0.09 to 0.15) | +0.00 (-0.01 to +0.01) -2%, 3/6 | -0.02 (-0.03 to -0.01) -13%, 6/6 = | -0.02 (-0.03 to -0.01) -11%, 6/6 = |
| Harness: hub CPU, % of a core | 1 text | 1.0 (0.8 to 1.2) | 1.0 (0.7 to 1.4) | 0.9 (0.9 to 1.3) | -0.1 (-0.1 to +0.1) -7%, 4/6 | -0.1 (-0.1 to +0.1) -10%, 4/6 | -0.0 (-0.1 to +0.1) -2%, 4/6 |
| Harness: hub CPU, % of a core | 10 text | 1.4 (1.1 to 2.0) | 1.4 (1.2 to 1.9) | 1.3 (0.9 to 1.5) | +0.0 (-0.1 to +0.1) +0%, 3/6 | -0.2 (-0.5 to -0.1) -9%, 6/6 = | -0.2 (-0.5 to -0.1) -10%, 6/6 = |
| Harness: hub CPU, % of a core | 30 text | 2.5 (2.2 to 3.2) | 2.3 (2.2 to 3.4) | 1.9 (1.7 to 2.4) | +0.0 (-0.3 to +0.1) -7%, 4/6 | -0.6 (-0.8 to -0.4) -25%, 6/6 = | -0.5 (-1.0 to -0.3) -19%, 6/6 = |
| Harness: hub CPU, % of a core | 1 tools | 1.1 (0.7 to 1.4) | 1.2 (0.9 to 1.3) | 1.0 (0.9 to 1.2) | +0.0 (-0.1 to +0.3) +4%, 4/6 | -0.0 (-0.2 to +0.1) -8%, 3/6 | -0.1 (-0.2 to +0.1) -12%, 5/6 |
| Harness: hub CPU, % of a core | 10 tools | 1.6 (1.2 to 2.2) | 1.6 (1.1 to 2.3) | 1.5 (0.9 to 1.8) | +0.0 (-0.1 to +0.1) +2%, 4/6 | -0.2 (-0.5 to -0.1) -6%, 6/6 = | -0.2 (-0.5 to -0.1) -8%, 6/6 = |
| Harness: hub CPU, % of a core | 30 tools | 3.4 (2.6 to 4.7) | 3.3 (2.6 to 4.8) | 2.9 (2.1 to 3.7) | +0.0 (-0.0 to +0.1) -1%, 3/6 | -0.5 (-1.0 to -0.3) -13%, 6/6 = | -0.5 (-1.1 to -0.2) -12%, 6/6 = |
| Harness: provider late p95, ms | 1 text | 0.12 (0.08 to 0.16) | 0.12 (0.08 to 0.17) | 0.11 (0.07 to 0.14) | -0.00 (-0.01 to +0.02) +0%, 4/6 | -0.01 (-0.02 to -0.00) -10%, 6/6 = | -0.01 (-0.03 to -0.00) -10%, 6/6 = |
| Harness: provider late p95, ms | 10 text | 0.08 (0.07 to 0.08) | 0.08 (0.07 to 0.09) | 0.08 (0.07 to 0.08) | +0.00 (-0.00 to +0.00) +1%, 4/6 | -0.00 -4%, 6/6 = | -0.00 (-0.01 to +0.00) -5%, 5/6 |
| Harness: provider late p95, ms | 30 text | 0.07 (0.07 to 0.08) | 0.07 (0.07 to 0.08) | 0.07 | -0.00 (-0.00 to +0.01) -3%, 4/6 | -0.00 (-0.00 to +0.00) -3%, 5/6 | +0.00 (-0.01 to +0.00) +0%, 3/6 |
| Harness: provider late p95, ms | 1 tools | 0.11 (0.08 to 0.16) | 0.11 (0.08 to 0.17) | 0.10 (0.07 to 0.14) | -0.00 (-0.02 to +0.01) -3%, 4/6 | -0.01 (-0.03 to -0.00) -10%, 6/6 = | -0.01 (-0.03 to +0.00) -8%, 5/6 |
| Harness: provider late p95, ms | 10 tools | 0.08 (0.06 to 0.08) | 0.08 (0.06 to 0.08) | 0.08 (0.07 to 0.08) | +0.00 (-0.00 to +0.00) +2%, 3/6 | -0.00 (-0.00 to +0.00) -1%, 4/6 | -0.00 (-0.00 to +0.00) -3%, 5/6 |
| Harness: provider late p95, ms | 30 tools | 0.07 (0.07 to 0.08) | 0.07 (0.06 to 0.08) | 0.07 (0.06 to 0.07) | -0.00 (-0.00 to +0.00) -0%, 3/6 | -0.00 (-0.01 to +0.00) -1%, 4/6 | -0.00 (-0.01 to +0.00) -0%, 4/6 |
| Harness: provider late worst, ms | 1 text | 0.3 (0.2 to 0.4) | 0.3 (0.2 to 0.4) | 0.4 (0.3 to 8.6) | -0.0 (-0.1 to +0.0) -12%, 5/6 | +0.0 (-0.1 to +8.5) +18%, 5/6 | +0.1 (-0.0 to +8.4) +34%, 5/6 |
| Harness: provider late worst, ms | 10 text | 0.5 (0.5 to 0.9) | 0.5 (0.4 to 0.6) | 0.5 (0.2 to 0.8) | -0.0 (-0.4 to +0.1) +3%, 4/6 | -0.1 (-0.8 to +0.4) -3%, 3/6 | +0.0 (-0.4 to +0.2) -6%, 3/6 |
| Harness: provider late worst, ms | 30 text | 0.9 (0.5 to 1.4) | 0.9 (0.6 to 1.4) | 1.5 (0.4 to 140.6) | +0.1 (-0.3 to +0.5) +6%, 3/6 | +0.6 (-0.5 to +139.4) +69%, 4/6 | +0.6 (-0.4 to +139.2) +60%, 4/6 |
| Harness: provider late worst, ms | 1 tools | 0.3 (0.2 to 0.3) | 0.4 (0.2 to 0.8) | 0.3 (0.2 to 1.1) | +0.1 (-0.0 to +0.5) +35%, 5/6 | +0.0 (-0.0 to +0.7) +0%, 3/6 | -0.0 (-0.6 to +0.7) -26%, 3/6 |
| Harness: provider late worst, ms | 10 tools | 0.7 (0.4 to 1.1) | 0.4 (0.2 to 0.5) | 0.5 (0.4 to 2.5) | -0.2 (-0.7 to +0.0) -44%, 5/6 | -0.2 (-0.6 to +2.0) -28%, 4/6 | +0.1 (-0.1 to +2.1) +28%, 4/6 |
| Harness: provider late worst, ms | 30 tools | 0.9 (0.6 to 1.2) | 1.5 (0.8 to 2.9) | 1.1 (0.6 to 3.3) | +0.6 (-0.1 to +2.0) +56%, 5/6 | +0.2 (-0.2 to +2.1) +14%, 4/6 | +0.1 (-2.0 to +1.5) -27%, 3/6 |
| Harness: provider held by a full pipe, worst turn, ms | 1 text | 1.8 (1.5 to 2.7) | 1.8 (1.5 to 2.7) | 1.6 (1.4 to 15.8) | -0.0 (-0.1 to +0.1) +3%, 3/6 | -0.1 (-0.4 to +13.1) -12%, 5/6 | -0.2 (-0.3 to +13.1) -15%, 5/6 |
| Harness: provider held by a full pipe, worst turn, ms | 10 text | 3.7 (3.3 to 7.6) | 4.2 (3.3 to 7.0) | 2.9 (2.4 to 4.0) | +0.3 (-2.2 to +3.3) +14%, 3/6 | -1.1 (-3.6 to -0.5) -22%, 6/6 = | -1.4 (-4.2 to -0.4) -31%, 6/6 = |
| Harness: provider held by a full pipe, worst turn, ms | 30 text | 6.9 (4.5 to 14.8) | 8.1 (4.9 to 21.2) | 5.1 (3.3 to 191.6) | +0.3 (-0.5 to +6.4) +18%, 4/6 | -1.2 (-8.6 to +182.7) -26%, 4/6 | -1.2 (-15.0 to +182.3) -38%, 4/6 |
| Harness: provider held by a full pipe, worst turn, ms | 1 tools | 2.0 (1.6 to 2.9) | 1.8 (1.5 to 3.0) | 1.7 (1.4 to 2.6) | -0.1 (-0.9 to +1.1) -9%, 4/6 | -0.3 (-0.8 to +0.0) -11%, 5/6 | -0.1 (-1.1 to +0.1) -2%, 5/6 |
| Harness: provider held by a full pipe, worst turn, ms | 10 tools | 3.0 (2.6 to 7.9) | 3.5 (2.7 to 8.6) | 2.3 (2.0 to 5.0) | +0.3 (-0.1 to +3.5) +19%, 5/6 | -0.8 (-2.9 to -0.4) -21%, 6/6 = | -1.2 (-4.4 to -0.4) -34%, 6/6 = |
| Harness: provider held by a full pipe, worst turn, ms | 30 tools | 4.7 (3.3 to 11.3) | 4.8 (3.5 to 12.5) | 1.9 (1.4 to 4.2) | +0.2 (-0.1 to +3.1) +0%, 5/6 | -3.1 (-7.1 to -1.4) -60%, 6/6 = | -3.1 (-8.7 to -1.5) -60%, 6/6 = |
| Harness: whole machine busy, % | 1 text | 1.3 (1.0 to 1.6) | 1.1 (0.9 to 1.6) | 1.4 (1.0 to 1.6) | -0.1 (-0.4 to +0.3) -13%, 4/6 | +0.0 (-0.1 to +0.4) +8%, 3/6 | +0.1 (-0.2 to +0.5) +24%, 4/6 |
| Harness: whole machine busy, % | 10 text | 3.0 (2.4 to 4.1) | 2.9 (1.8 to 3.5) | 1.9 (1.7 to 2.7) | -0.5 (-1.0 to +0.8) -3%, 5/6 | -1.0 (-2.0 to -0.7) -35%, 6/6 = | -0.6 (-1.6 to +0.0) -33%, 5/6 |
| Harness: whole machine busy, % | 30 text | 6.3 (1.8 to 12.2) | 6.6 (2.4 to 12.7) | 3.3 (2.9 to 5.1) | +0.7 (-1.3 to +1.7) +6%, 5/6 | -2.6 (-7.2 to +1.5) -47%, 5/6 | -3.0 (-7.7 to +0.9) -49%, 5/6 |
| Harness: whole machine busy, % | 1 tools | 1.3 (1.0 to 1.8) | 1.2 (1.2 to 1.7) | 1.2 (1.0 to 1.6) | -0.0 (-0.1 to +0.2) -5%, 4/6 | -0.0 (-0.3 to +0.3) -5%, 3/6 | -0.0 (-0.2 to +0.3) +0%, 3/6 |
| Harness: whole machine busy, % | 10 tools | 2.6 (1.8 to 5.0) | 2.7 (2.0 to 5.0) | 2.0 (1.5 to 3.1) | -0.2 (-0.4 to +1.7) +6%, 4/6 | -0.5 (-2.0 to -0.0) -23%, 6/6 = | -0.9 (-2.5 to +0.3) -28%, 4/6 |
| Harness: whole machine busy, % | 30 tools | 6.2 (5.1 to 12.2) | 6.9 (3.9 to 12.8) | 3.6 (3.3 to 5.6) | +0.6 (-2.4 to +2.6) +10%, 4/6 | -2.6 (-6.6 to -1.3) -43%, 6/6 = | -3.3 (-7.2 to -0.3) -48%, 6/6 = |
| Harness: provider CPU a turn, ms | 1 text | 9 (6 to 10) | 9 (6 to 11) | 7 (6 to 8) | -0 (-0 to +1) -2%, 5/6 | -2 (-2 to -0) -19%, 6/6 = | -1 (-2 to -0) -18%, 6/6 = |
| Harness: provider CPU a turn, ms | 10 text | 11 (10 to 15) | 11 (11 to 15) | 9 (7 to 10) | +0 (-0 to +1) -2%, 3/6 | -2 (-5 to -2) -19%, 6/6 = | -3 (-5 to -2) -18%, 6/6 = |
| Harness: provider CPU a turn, ms | 30 text | 22 (17 to 28) | 20 (17 to 32) | 17 (15 to 19) | +0 (-2 to +4) -8%, 3/6 | -4 (-9 to -2) -23%, 6/6 = | -3 (-12 to -1) -16%, 6/6 = |
| Harness: provider CPU a turn, ms | 1 tools | 9 (6 to 10) | 9 (6 to 10) | 7 (7 to 8) | -0 (-1 to +2) -1%, 3/6 | -2 (-3 to +1) -21%, 5/6 | -2 (-3 to +0) -21%, 5/6 |
| Harness: provider CPU a turn, ms | 10 tools | 11 (10 to 15) | 11 (10 to 15) | 8 (7 to 10) | +0 (-0 to +0) +1%, 4/6 | -3 (-5 to -2) -22%, 6/6 = | -2 (-5 to -2) -22%, 6/6 = |
| Harness: provider CPU a turn, ms | 30 tools | 17 (16 to 27) | 17 (16 to 28) | 14 (12 to 18) | +0 (-0 to +1) +0%, 3/6 | -4 (-9 to -2) -17%, 6/6 = | -4 (-9 to -2) -17%, 6/6 = |

288 trials on 6 workers, 0 failed. In the others 4536000 fragments and 86760 tool events arrived once and in order; 0 events were sent more than once.
