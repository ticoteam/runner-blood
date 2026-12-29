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
Both names refer to in-memory pages. By default the form has a password
field `e1` and button `e2`. Back on the result page is `e1`. Optional
`synthetic.browser.pages.form` and `.result` supply titles and ordered nodes.
A read numbers actionable nodes, labels selections and trims complete lines
at 30,000 bytes. Password, card and one-time code fields omit values. Typed
fields only record filled or cleared state. The focused
field can receive a fill without a reference. Navigation invalidates old refs.
The simulator also handles `type`, `click`, `fill`, `press`, `input_key`,
`scroll`, `input_scroll`, `back` and `close`. Filling requires the form site
in `sites`, a recognized login field and a nonempty synthetic value. Queued
work stores value presence only and discards typed text. Failure messages
are fixed and omit command arguments.

The [key and pointer scenarios](../tests/browser_keys.py) cover aliases,
chords, focus traversal, submit, select-all then erase, pointer coordinates
using supplied `box` rectangles, and history. [Hosted page controls](https://github.com/ticoteam/runner-blood/actions/runs/52362335978/job/161957207026)
also cover checkboxes, switches and named radio groups. A click by reference
targets the center of the first visible rectangle in `boxes`. A covering
element can take that click. Boxes use page coordinates and raw clicks
use a 1440 by 900 viewport. Vertical scrolling defaults to 600 pixels,
clamps each movement to 20,000 and respects page `height`.
No typed strings are retained. Backspace without a selection has no effect.
Arrow keys and Escape do not move a cursor. Inner scrolling, rotated shapes
and restoring scroll position on Back are untested. The simulator uses
supplied labels and visibility. It does not reproduce Chrome, profiles on disk, proxies, account routing,
arbitrary pages, native pointer or text injection, or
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

## Inherited browser connection

At [5d2f10f](https://github.com/ticoteam/runner-blood/actions/runs/52345858224/job/161900655308) the [managed child test](../tests/browser_endpoint.py) passed seven cases on GitHub-hosted Ubuntu x64. A synthetic turn with a named browser exit and `fixture_browser_child` receives one side of an anonymous socket pair. It cannot choose the network peer. The runner validates the request, asks its configured numeric loopback hub for a one-use grant, verifies the WebSocket upgrade and pumps binary data. The fake child sends 10,496 bytes including data coalesced with the CONNECT request. The relay returns 9,984 bytes across multiple frames. Both sides compare every byte, including non-UTF-8 data. Ping, pong, close, a pending grant beside another completed turn and rewritten plain HTTP are exercised. Refusal by the hub or relay produces a named 502. Invalid host, port and headers never reach the grant endpoint.

Only CONNECT to fixture.invalid on port 443 and a bodyless GET for that host on port 80 are accepted. The runner does not resolve names, listen on a browser port or dial a destination. The connection belongs to the launched child and cannot be parked. The fixture supports one connection per child, final frames up to 65,535 bytes and a limited header set. Multi-connection browser lifetime, real browser launch, the remote exit service, routing and general HTTP remain gaps. The browser exit capability stays withheld.

## Files in the synthetic page model

[The browser file step](https://github.com/ticoteam/runner-blood/actions/runs/52357486113/job/161940619560) passed at ef99cd1. The [managed driver](../tests/browser_files.py) supplies a file input, links with completed and pending downloads and a list of possible page pictures. These are in-memory values. The peer does not read from disk or take a screenshot of a real page.

* An upload accepts canonical base64 and strips folders and unsafe characters from the name. A link can return the bytes of that upload. The test scans the temporary fixture to check that the marker did not reach a file.
* A download sends binary data, including a zero-length file, to the command's file endpoint before reporting success. A transient failure repeats the key and bytes. A report retry cannot resend the file. A 408 or 413 fails the transfer. Delayed downloads do not block other profiles.
* A screenshot picks the first supplied picture within the encoded size limit. It does not test masking of actual pixels.

The peer tests size decisions at 50 MB for downloads, 25 MB for uploads and 5 MB for encoded pictures. [6430588](https://github.com/ticoteam/runner-blood/actions/runs/52359742550/job/161948312025) increased only the browser poll limit to 36,000,000 bytes to fit base64 and command metadata. The reader allocates a copy using the actual response length. A managed upload of 25,000,000 bytes returned every byte through a download. At 25,000,001 bytes the runner refused the upload and there was no download. The whole file step took 39.08 s and 1.19 CPU seconds with a peak of 250,652 KiB for the largest process. Several large commands can still exceed the aggregate poll limit. The full twenty-second download wait has unit coverage only. Retry delays are deterministic. Real Chrome behavior, popup adoption, typed-value scrubbing of filenames and complete URL and title reporting on errors remain open.
