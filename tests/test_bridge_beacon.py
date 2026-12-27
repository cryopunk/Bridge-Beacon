"""Synthetic unit and loopback integration tests: never use a real Bridge."""
import contextlib
import io
import json
import os
import socket
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import bridge_beacon as beacon


class ClassificationTests(unittest.TestCase):
    def test_every_status_combination(self):
        for process in (True, False, None):
            for imap in ("open", "closed", "unknown"):
                for smtp in ("open", "closed", "unknown"):
                    with self.subTest(process=process, imap=imap, smtp=smtp):
                        if process is True and imap == smtp == "open":
                            expected = "healthy"
                        elif process is True and "closed" in (imap, smtp):
                            expected = "degraded"
                        elif process is False and imap == smtp == "closed":
                            expected = "stopped"
                        else:
                            expected = "unknown"
                        self.assertEqual(beacon.classify(process, imap, smtp), expected)

    def test_json_cli_shape_and_exit_status(self):
        for process, port, state in (
            (True, "open", "healthy"),
            (True, "closed", "degraded"),
            (False, "closed", "stopped"),
            (None, "open", "unknown"),
        ):
            with self.subTest(state=state), patch.object(beacon, "windows_process_present", return_value=process), \
                    patch.object(beacon, "port_status", return_value=port), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(beacon.main(["--once", "--json"]), beacon.STATES[state])
                data = json.loads(out.getvalue())
                self.assertEqual(data["state"], state)
                self.assertEqual(data["process_present"], process)
                self.assertTrue(data["checked_at"].endswith("+00:00"))
                self.assertEqual(set(data), {
                    "state", "process_present", "imap_port", "imap_status",
                    "smtp_port", "smtp_status", "checked_at",
                })

    def test_invalid_inputs_are_rejected_before_checks(self):
        for arguments in (
            ["--imap-port", "0"], ["--smtp-port", "65536"], ["--timeout", "-1"],
            ["--interval", "0"], ["--json"], ["--imap-port", "1025"],
            ["--process-name", r"C:\Users\example\bridge.exe"],
            ["--host", "8.8.8.8"], ["--process-name", "bridge.exe --arg"],
        ):
            with self.subTest(arguments=arguments), self.assertRaises(SystemExit) as ex, \
                    patch.object(beacon, "check") as check, contextlib.redirect_stderr(io.StringIO()):
                beacon.main(arguments)
            self.assertEqual(ex.exception.code, 2)
            check.assert_not_called()

    def test_probe_calls_only_loopback_connect_and_no_io(self):
        client = MagicMock()
        client.__enter__.return_value = client
        with patch.object(socket, "socket", return_value=client) as ctor:
            self.assertEqual(beacon.port_status(1143, 1), "open")
        ctor.assert_called_once_with(socket.AF_INET, socket.SOCK_STREAM)
        client.settimeout.assert_called_once_with(1)
        client.connect.assert_called_once_with(("127.0.0.1", 1143))
        for name in ("send", "sendall", "recv", "makefile"):
            getattr(client, name).assert_not_called()
        client.__exit__.assert_called_once()

    def test_probe_classifies_errors(self):
        for exception, result in (
            (ConnectionRefusedError(), "closed"), (TimeoutError(), "unknown"),
            (PermissionError(), "unknown"),
        ):
            with self.subTest(result=result):
                client = MagicMock()
                client.__enter__.return_value = client
                client.connect.side_effect = exception
                with patch.object(socket, "socket", return_value=client):
                    self.assertEqual(beacon.port_status(1143, 1), result)

    def test_no_process_detection_on_non_windows(self):
        with patch.object(sys, "platform", "linux"):
            self.assertIsNone(beacon.windows_process_present(("proton-bridge.exe",)))

    @unittest.skipUnless(sys.platform == "win32", "Windows native process snapshot")
    def test_native_snapshot_matches_current_executable(self):
        # This process is alive throughout the snapshot; no Bridge needed.
        # Match its executable name alone, not the command line or path.
        current_name = os.path.basename(sys.executable)
        self.assertIs(beacon.windows_process_present((current_name,)), True)
        # An impossible Windows executable base name checks the full snapshot's
        # negative path deterministically rather than relying on Bridge's absence.
        self.assertIs(beacon.windows_process_present(("invalid|fixture.exe",)), False)


class SocketIntegrationTests(unittest.TestCase):
    def listener(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(sock.close)
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        sock.settimeout(3)
        return sock

    def test_real_loopback_connect_sends_no_payload(self):
        with self.listener() as server:
            self.assertEqual(beacon.port_status(server.getsockname()[1], 1), "open")
            with server.accept()[0] as peer:
                peer.settimeout(2)
                self.assertEqual(peer.recv(1), b"")

    def test_real_nonlistening_local_port(self):
        # Keep the port bound but not listening, so unrelated rebinds cannot race.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            result = beacon.port_status(sock.getsockname()[1], 1)
            # Windows can time out rather than refuse a bound-but-nonlistening
            # loopback port. A timeout stays inconclusive; it is never open.
            if sys.platform == "win32":
                self.assertIn(result, ("closed", "unknown"))
            else:
                self.assertEqual(result, "closed")

    def test_actual_entry_point_and_connect_only(self):
        with self.listener() as imap, self.listener() as smtp:
            script = Path(__file__).resolve().parents[1] / "bridge_beacon.py"
            result = subprocess.run(
                [sys.executable, "-B", str(script), "--once", "--json",
                 "--imap-port", str(imap.getsockname()[1]),
                 "--smtp-port", str(smtp.getsockname()[1]),
                 "--process-name", os.path.basename(sys.executable) if sys.platform == "win32" else "fixture.exe"],
                capture_output=True, text=True, timeout=10, check=False,
            )
            data = json.loads(result.stdout)
            self.assertEqual(data["imap_status"], "open")
            self.assertEqual(data["smtp_status"], "open")
            self.assertEqual(result.returncode, 0 if sys.platform == "win32" else 3)
            self.assertEqual(data["state"], "healthy" if sys.platform == "win32" else "unknown")
            for server in (imap, smtp):
                with server.accept()[0] as peer:
                    peer.settimeout(2)
                    self.assertEqual(peer.recv(1), b"")


if __name__ == "__main__":
    unittest.main()
