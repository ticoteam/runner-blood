# Live browser and relays

`tico-runner live browser` and `tico-runner live relay` are part of the one runner binary. They start a real Chrome or Chromium for a bot, drive it over the DevTools protocol, fill site logins, and relay model and tool calls to a real upstream. A runner in [real mode](real-mode.md) starts them as children of its run loop and speaks to them over pipes. The synthetic run loop never does. The code keeps its own namespace and C file, and `runner.live.main` still builds it alone.

**State:** written in December 2026. The hosted steps of each revision decide whether a row below passes. The link to the run loop has not been compiled or run yet. No real browser or remote upstream has been tried.

## To build and test it

The hosted job builds the program alone and runs two drivers on it. `tests/full_e2e_real_mode.py` uses both services through the runner binary, as commands and from the run loop. `blood test` covers the native tests.

```
blood build --dev runner.live.main -o "$RUNNER_TEMP/live"
python3 tests/full_browser_cdp.py "$RUNNER_TEMP/live"
python3 tests/full_gateway_relay.py "$RUNNER_TEMP/live"
```

## Commands

`live browser` and `live relay` read one JSON command a line on stdin and write one JSON answer a line on stdout. Passwords and keys arrive on stdin only. No answer repeats one, and none is put in an argument or a variable. When stdin ends or SIGTERM arrives, every browser, port and call ends.

| Mode | Commands |
| --- | --- |
| `browser` | `probe`, `launch`, `open`, `read`, `click`, `type`, `key`, `scroll`, `back`, `screenshot`, `fill`, `state`, `tabs`, `tab_open`, `tab_close`, `tab_focus`, `close` |
| `relay` | `gateway`, `tool`, `pause`, `resume`, `revoke`, `stats` |

`probe` says whether a browser is here, without starting it. `open` with `keep` stays on the page when it already belongs to one of `keep_sites`.

`TICO_BROWSER_PATH` names the browser. Under `TICO_SYNTHETIC=1`, or beside a `.synthetic` file, only a program whose name starts with `fake-browser` can be found or started.

## What it does

| Area | Behavior | Test |
| --- | --- | --- |
| Discovery | Named path, else the usual Linux and macOS places | `live_launch` native, `full_browser_cdp.py` |
| Profile | A 0700 folder for each bot, refused when it is a link or a personal Chrome folder | both |
| Lock | A stale `SingletonLock` goes only when this host wrote it and its process is gone. Any other lock refuses the launch. No process named in a file is signalled | `full_browser_cdp.py` |
| Transport | An inherited pipe, or a random loopback port read from `DevToolsActivePort` and confirmed by `/json/version` | `full_browser_cdp.py`, both transports |
| Teardown | `Browser.close`, then SIGKILL to the browser's own process group, then reap | `full_browser_cdp.py` |
| WebSocket | Masked client frames, fragments, pings between fragments, several messages in a read, close codes, size limit | `live_frames` native, `full_browser_cdp.py` |
| Calls | Answers matched by number in any order. A dead browser or failed send releases every waiter at once | `live_cdp` native, `full_browser_cdp.py` |
| Site login | HTTPS on the named site or its subdomains, same port. Plain HTTP only when the login's site says `http://`. The field's own frame is checked too, twice. A password enters a password field only | `live_fill` native, `full_browser_cdp.py` |
| Reports | A real runner hides every login value typed in a browser from the title, address, text and errors of that browser's later answers. Values under four characters are not hidden | `browser_bridge` native, `full_e2e_real_mode.py` |
| Picture | Filled fields are drawn as dots first. If that fails there is no picture | `full_browser_cdp.py` |
| Model relay | One route, one turn token, one upstream. Key and bot header added here. Redirects refused | `live_relay` native, `full_gateway_relay.py` |
| Tool relay | A stand-in token opens its own tool's folder. It is replaced in the address, a header or Basic credentials. WebSocket upgrades pass | both |
| Addresses | HTTPS to public addresses only, judged on the address really dialled. Loopback needs `local` | `live_sys` native, `full_gateway_relay.py` |
| Limits | 64 KiB head, 32 MiB model body, 25 MiB tool body, 256 MiB of bodies at once, a cap on each answer, idle and stall times | `full_gateway_relay.py`, except the times |
| Lease | Expiry, revocation and pause cut open calls. A cut answer never looks complete | `full_gateway_relay.py` |
| Users | A port for each lease. On Linux the connecting user is checked as well | `full_gateway_relay.py` |

## Differences from the reference

* No flag or script hides that the browser is automated, and a failed start is not retried without the sandbox.
* An upstream on a private network is refused, even over HTTPS.
* A tool stand-in carries random data instead of a signature.
* There is no command to attach to a browser somebody else started, or to run a script of the caller's choice.
* An HTTP/1.0 client is refused. It could not tell a cut answer from a whole one.

## Gaps

* The run loop uses `browser` for the hub's browser commands and `relay` for the model gateway. Nothing in it uses `tool`, and `screen`, `voice` and `files_publish` stay synthetic.
* No downloads, uploads, clipboard, page dialogs or live screen stream. A page dialog can hold a command until its two-minute limit.
* `key` knows named keys and Shift. Letters go through `type`. Screenshots show the visible part of the page at its own scale.
* A login is typed only into the main page and up to three frames inside it.
* macOS cannot tell which user connects to a loopback port. A lease for another user is refused there, and the token alone protects the others.
* A browser helper that starts a session of its own could outlive the browser.
* Timeouts, the 64 and 128 call limits and slow clients have no test.
* No name that resolves to a private address is tested, only addresses written out.
