"""Bridge Beacon: local-only health hints for Proton Mail Bridge."""
from __future__ import annotations

import argparse
import ctypes
import json
import re
import socket
import sys
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Optional

LOOPBACK = "127.0.0.1"
DEFAULT_PROCESS = "proton-bridge.exe"
STATES = {"healthy": 0, "degraded": 1, "stopped": 2, "unknown": 3}


def windows_process_present(names: tuple[str, ...]) -> Optional[bool]:
    """Check executable base names only. None means unsupported or unavailable."""
    if sys.platform != "win32":
        return None
    from ctypes import wintypes

    # Microsoft's Tool Help API supplies executable base names without asking
    # for command lines, environment variables, paths, handles or credentials.
    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    snapshot = kernel.CreateToolhelp32Snapshot
    snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    snapshot.restype = wintypes.HANDLE
    first = kernel.Process32FirstW
    first.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    first.restype = wintypes.BOOL
    next_entry = kernel.Process32NextW
    next_entry.argtypes = first.argtypes
    next_entry.restype = wintypes.BOOL
    close = kernel.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close.restype = wintypes.BOOL
    handle = snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    if handle in (None, ctypes.c_void_p(-1).value):
        return None
    wanted = {name.casefold() for name in names}
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        ok = first(handle, ctypes.byref(entry))
        while ok:
            if entry.szExeFile.casefold() in wanted:
                return True
            ok = next_entry(handle, ctypes.byref(entry))
        if ctypes.get_last_error() == 18:  # ERROR_NO_MORE_FILES
            return False
        return None
    finally:
        close(handle)


def port_status(port: int, timeout: float) -> str:
    """One IPv4 loopback TCP connect + close, no DNS or protocol exchange."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect((LOOPBACK, port))
        return "open"
    except ConnectionRefusedError:
        return "closed"
    except (OSError, TimeoutError):
        return "unknown"


def classify(process: Optional[bool], imap: str, smtp: str) -> str:
    if process is None:
        return "unknown"
    if not process:
        # Open or inconclusive ports without the expected executable can mean
        # a port collision or a customized Bridge build. Don't assume identity.
        return "stopped" if imap == smtp == "closed" else "unknown"
    if imap == smtp == "open":
        return "healthy"
    if "closed" in (imap, smtp):
        return "degraded"
    return "unknown"


@dataclass(frozen=True)
class Status:
    state: str
    process_present: Optional[bool]
    imap_port: int
    imap_status: str
    smtp_port: int
    smtp_status: str
    checked_at: str


def check(imap: int, smtp: int, timeout: float, names: tuple[str, ...]) -> Status:
    try:
        process = windows_process_present(names)
    except (OSError, AttributeError):
        process = None
    imap_result = port_status(imap, timeout)
    smtp_result = port_status(smtp, timeout)
    return Status(
        classify(process, imap_result, smtp_result), process, imap, imap_result,
        smtp, smtp_result, datetime.now(timezone.utc).isoformat(timespec="seconds")
    )


def summarize(status: Status) -> str:
    process = {True: "present", False: "absent", None: "unknown"}[status.process_present]
    return (
        f"{status.state.upper()} | Process {process} | "
        f"IMAP {status.imap_status} | SMTP {status.smtp_status}"
    )


def run_tray(args: argparse.Namespace, names: tuple[str, ...]) -> int:
    if sys.platform != "win32":
        print("The tray is supported on Windows only; use --once for diagnostics.", file=sys.stderr)
        return 3
    try:
        import pystray
        from PIL import Image, ImageDraw
    except ImportError:
        print("Install tray dependencies: python -m pip install -r requirements-tray.txt",
              file=sys.stderr)
        return 3

    # Simple icon, colored by state; letter makes state distinct without color.
    palette = {
        "healthy": ("#187846", "H"), "degraded": ("#a15400", "!"),
        "stopped": ("#a13238", "S"), "unknown": ("#515b70", "?"),
    }

    def image_for(state: str):
        color, char = palette[state]
        image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((3, 3, 60, 60), radius=13, fill=color, outline="white", width=2)
        # Draw a solid glyph ourselves, so no font file or system-font lookup.
        if char == "H":
            draw.rectangle((19, 17, 25, 47), fill="white")
            draw.rectangle((39, 17, 45, 47), fill="white")
            draw.rectangle((25, 29, 39, 35), fill="white")
        elif char == "!":
            draw.rectangle((29, 15, 35, 36), fill="white")
            draw.rectangle((29, 42, 35, 48), fill="white")
        elif char == "S":
            draw.line([(44, 20), (22, 20), (22, 31), (42, 31), (42, 43), (20, 43)],
                      fill="white", width=6)
        else:
            draw.line([(22, 23), (22, 18), (41, 18), (41, 30), (32, 36), (32, 40)],
                      fill="white", width=5)
            draw.rectangle((29, 45, 35, 50), fill="white")
        return image

    stop_event = threading.Event()
    refresh_event = threading.Event()
    lock = threading.Lock()
    current: Optional[Status] = None

    def status_text(_item=None):
        with lock:
            return summarize(current) if current is not None else "Checking..."

    def checked_text(_item=None):
        with lock:
            return f"Last checked: {current.checked_at}" if current else "Not checked yet"

    def refresh(_icon, _item):
        refresh_event.set()

    def exit_app(icon, _item):
        stop_event.set()
        refresh_event.set()
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem(status_text, None, enabled=False),
        pystray.MenuItem(checked_text, None, enabled=False),
        pystray.MenuItem("Local health only (not sync or authentication)", None, enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Check now", refresh),
        pystray.MenuItem("Exit Bridge Beacon", exit_app),
    )
    icon = pystray.Icon("bridge-beacon", image_for("unknown"), "Bridge Beacon: checking", menu)
    worker: Optional[threading.Thread] = None

    def monitor():
        nonlocal current
        while not stop_event.is_set():
            status = check(args.imap_port, args.smtp_port, args.timeout, names)
            if stop_event.is_set():
                break
            with lock:
                current = status
            try:
                icon.icon = image_for(status.state)
                icon.title = f"Bridge Beacon: {summarize(status)}"[:127]
                icon.update_menu()
            except Exception:
                # The Windows notification area can be restarting or closing.
                # Exit with a bounded worker rather than spin or log details.
                stop_event.set()
                icon.stop()
                break
            refresh_event.wait(args.interval)
            refresh_event.clear()

    def setup(active_icon):
        nonlocal worker
        active_icon.visible = True
        worker = threading.Thread(target=monitor, name="beacon-local-check", daemon=True)
        worker.start()

    try:
        icon.run(setup=setup)
    except KeyboardInterrupt:
        pass
    finally:
        stop_event.set()
        refresh_event.set()
        icon.stop()
        if worker is not None:
            worker.join(2 * args.timeout + 1)
    return 0


def bounded_int(minimum: int, maximum: int):
    def parse(value):
        try:
            number = int(value)
        except ValueError:
            raise argparse.ArgumentTypeError("must be an integer") from None
        if not minimum <= number <= maximum:
            raise argparse.ArgumentTypeError(f"must be {minimum} through {maximum}")
        return number
    return parse


def process_name(value):
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,120}\.exe", value, flags=re.IGNORECASE):
        raise argparse.ArgumentTypeError("must be an executable base name ending in .exe")
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="one local check, print status and exit")
    parser.add_argument("--json", action="store_true", help="JSON output (requires --once)")
    parser.add_argument("--imap-port", type=bounded_int(1, 65535), default=1143)
    parser.add_argument("--smtp-port", type=bounded_int(1, 65535), default=1025)
    parser.add_argument("--interval", type=bounded_int(5, 3600), default=30,
                        help="tray check interval, seconds (default 30)")
    parser.add_argument("--timeout", type=bounded_int(1, 5), default=1,
                        help="maximum seconds per TCP connection (default 1)")
    parser.add_argument("--process-name", action="append", type=process_name,
                        help=f"exact executable base name; repeat if needed (default {DEFAULT_PROCESS})")
    args = parser.parse_args(argv)
    if args.json and not args.once:
        parser.error("--json requires --once")
    if args.imap_port == args.smtp_port:
        parser.error("IMAP and SMTP must use different ports")
    names = tuple(args.process_name or [DEFAULT_PROCESS])
    if args.once:
        status = check(args.imap_port, args.smtp_port, args.timeout, names)
        if args.json:
            print(json.dumps(asdict(status), sort_keys=True))
        else:
            print(summarize(status))
            print(f"Checked at: {status.checked_at} (UTC)")
            print("Local health only; authentication, mailbox sync and port ownership are not verified.")
        return STATES[status.state]
    return run_tray(args, names)


if __name__ == "__main__":
    raise SystemExit(main())
