# Bridge Beacon
**A local-only health indicator for Proton Mail Bridge on Windows.**

Bridge Beacon places a small status icon in the Windows notification area. It checks
for a Bridge executable by its base name and tests whether two configured **local IPv4
loopback** TCP ports accept a connection. It does not read email or credentials, log in,
send protocol commands, read server greetings, contact Proton or resolve DNS.

This is an independent utility, not a Proton product or an official connector.

## Getting started

1. Install and configure [Proton Mail Bridge](https://proton.me/mail/bridge) normally.
   Bridge requires a paid Proton Mail plan. You sign in to Bridge yourself.
2. Install Python 3.10 or later from the [official Python site](https://www.python.org/).
   Windows 10/11 with a normal interactive desktop is the target. No admin access is needed.
3. Download this repository, open PowerShell in its folder, and run:

   ```powershell
   py -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements-tray.txt
   .\.venv\Scripts\python.exe bridge_beacon.py
   ```

   Dependency installation accesses your configured package index; runtime checks
   are strictly offline except for the two local loopback connections. Use your
   trusted package source and current patched dependency versions.

A small badge appears in the notification area (look under hidden icons if needed).
Hover for a summary. Right-click for the current status, its last checked time
(UTC), **Check now**, and **Exit Bridge Beacon**. It checks every 30 seconds by default.
The letters H, !, S and ? distinguish the state without relying on color alone.

## Configuration

Bridge defaults to IMAP 1143 and SMTP 1025, per
[Proton's port guide](https://proton.me/support/port-already-occupied-error). If you
changed them, open Bridge's Settings → Advanced settings → Default ports, and use
the actual numbers:

```powershell
.\.venv\Scripts\python.exe bridge_beacon.py --imap-port 1144 --smtp-port 1026 --interval 60
```

The destination is hardcoded to 127.0.0.1; there is no hostname, remote-host, IPv6
or network-discovery option. The two port numbers must be different, between 1 and
65535. Intervals are 5–3600 seconds and TCP connection timeouts are 1–5 seconds per port.

The default executable base name is proton-bridge.exe (as documented in
[Proton's Windows troubleshooting guide](https://proton.me/support/how-to-resolve-connection-issues-in-bridge)).
If a trusted custom installation uses another exact executable name, supply it with
`--process-name` (repeat the option for multiple possible names). A custom
name is not proof of the executable's identity and is not a file path.

## Status meanings

| State | Icon | Meaning |
| --- | --- | --- |
| Healthy | Green H | Expected process name was observed; both configured ports accepted TCP connections. |
| Stopped | Red S | Expected process name was absent and both ports refused TCP connections. |
| Degraded | Orange ! | Expected process name was observed but at least one port refused a connection. |
| Unknown | Gray ? | Process detection was inconclusive/unavailable, the process was absent but some port was open/inconclusive, or port checks had errors/timeouts without a confirmed refusal. |

Healthy means **local reachability only**. It does not establish account sign-in,
server connectivity, mailbox sync, successful mail delivery, process signature or
ownership of either port. A different program could use the same name or listen on
these ports. Bridge may change state between checks. A real TCP connect can create
a connection/close event in the receiving application's logs. No protocol data is
sent or read by Beacon. Beacon itself writes no logs or configuration files.
It uses a Windows Tool Help process snapshot only to match executable names, never
reads command lines or environments, and does not output process details. No telemetry,
background installer, auto-restart or service changes.

If degraded/unknown, inspect Bridge yourself, confirm its ports, and consult
[Proton's troubleshooting guide](https://proton.me/support/how-to-resolve-connection-issues-in-bridge).
Do not assume a healthy badge implies email will arrive while your computer is off.

## One-shot diagnostics (without tray dependencies)

```powershell
py bridge_beacon.py --once
py bridge_beacon.py --once --json --imap-port 1143 --smtp-port 1025
$LASTEXITCODE
```

Exit codes: 0 healthy, 1 degraded, 2 stopped, 3 unknown. Invalid command
arguments also exit with 2 (argparse's standard usage error, distinguished by
stderr and no JSON report). JSON includes only the status booleans/labels,
port numbers and UTC time. On non-Windows systems process detection is unavailable,
so the one-shot command reports unknown; it does not query the operating system's
process list there.

## Optional startup (manual, reversible)

To start quietly, create your own shortcut to `pythonw.exe` in the virtual
environment with the full path to `bridge_beacon.py` as its argument. Test it with
the ordinary console launcher first so dependency errors are visible. Use
Win+R → `shell:startup` and place the shortcut there if desired. Remove it to
disable startup. Beacon makes no startup, service, registry or settings changes.

To stop, use its tray Exit menu or Ctrl+C in the foreground console. Exit waits
for the in-flight check (at most the two configured TCP timeouts under normal
socket behavior). To uninstall, exit it, remove any shortcut you created and
remove the downloaded project folder/environment. Bridge is unaffected.

## Tests

From the project folder:

```powershell
py -B -m unittest discover -s tests -v
```

The suite covers classification, argument validation, CLI output, process handling,
actual TCP loopback connections to ephemeral synthetic listeners and checking that
no payload is sent. GitHub CI runs the suite on Windows and Linux; Windows exercises
the native process-name check without needing Proton Mail Bridge.

For manual Windows acceptance (not covered by headless CI), launch the tray, check
the icon/menu, start and stop Bridge using its own UI, confirm the transitions
within the configured interval, then Exit and confirm the icon disappears.
Validate the actual Bridge settings and mailbox state in its own UI before relying
on the status. Windows tray rendering and real Bridge have not been manually tested
in the development cloud.

## License

No license is asserted; see the repository owner's eventual license choice before
redistributing or incorporating the code.
