# Browser command peer

The synthetic runner can serve the gated ninth endpoint in the pinned
[wire contract](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/contracts/runner/wire.json).
The behavioral reference is the same revision's
[browser host](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src/browser/host.rs).
Only the existing temporary fixture and its numeric loopback hub are supported.

Set `synthetic.browser` in the temporary runner configuration to
`{"chrome": true}` for the in-memory simulator or `{"chrome": false}` for the
unavailable case. Omit that object to disable the peer. The fixture never
detects, launches or connects to an installed browser.

* Availability enables the `browser_v1` capability and
  `GET runner-browser-commands?wait=25`. A quick empty poll waits five seconds.
  A 404 waits five minutes. Transient failures back off from one to sixty seconds.
* The peer checks `GET config` on startup and once a minute. The hub has to
  return `readiness_browser: true` before heartbeats include
  `readiness.browser` with Chrome availability, synthetic version or null,
  and open profile count. Named 422 refusals suppress the field and capability
  independently for ten minutes.
* Each profile runs one command at a time through its final report attempt.
  Other profiles and ordinary turns can progress during a pending request.
  Command budgets begin on receipt, reserve 250 ms for transit and default to
  30 seconds on old replies. A command that expires in line gets
  `browser_timeout` without running. The ninth open profile evicts the least
  recently used page. Idle pages expire after fifteen minutes.
* Reports go to `runner-browser-commands/{id}/report` with the key
  `browser-report-{id}` and explicit `signed_in: null`. Two transient retries
  reuse the result. Exiting or draining cancels outstanding peer operations.

## Fixture boundaries

`open` accepts only `https://form.invalid` and `https://result.invalid`.
Both names refer to in-memory pages. The form's `read` exposes a password
field `e1` and button `e2`. Navigation invalidates the previous outline.
The simulator also handles `type`, `click`, `fill`, `press`, `input_key`,
`scroll`, `input_scroll`, `back` and `close`. Filling requires the form site
in `sites`, a recognized login field and a nonempty synthetic value. Queued
work stores value presence only and discards typed text. Failure messages
are fixed and omit command arguments.

The simulator has one form field, fixed scrolling and a small key set. It
does not reproduce Chrome, profiles on disk, proxies, account routing,
arbitrary pages, file or image transfers, raw pointer or text input, or
clipboard access. Copy reports `no_clipboard` when given a value.
Profiles use the fixture's safe identifier subset. Report IDs are limited
to safe path segments up to 160 bytes. Batches over 64 are discarded and
polling pauses at 64 queued entries. The queue and reports are volatile.

## Hosted coverage

`tests/browser.py <runner> <bare-reference>` uses the pinned wire and request
schemas for new command batches and outgoing heartbeats. The report route
has no corresponding schema in that pin, so the test checks its fields,
outcomes, ordering and keys directly. It also exercises overlapping ordinary
work, transient and permanent refusals, a waiting command that expires,
navigation, masking, availability and independent refusal gates. Blood unit
cases cover receipt budgets, old replies, cooldowns, eviction and idle expiry.
Real browser behavior remains outside this fixture.
