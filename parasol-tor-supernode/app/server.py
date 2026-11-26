#!/usr/bin/env python3
"""Mutually exclusive Tor anti-censorship mode controller and web UI server."""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

DATA_DIR = Path(os.environ.get("APP_DATA_DIR", "/data"))
CONFIG_FILE = DATA_DIR / "config.json"
TORRC_FILE = DATA_DIR / "torrc"
LOG_FILE = DATA_DIR / "service.log"
TOR_DATA_DIR = DATA_DIR / "tor"
INDEX_HTML = Path("/app/index.html")

VALID_MODES = ("exit", "middle_guard", "obfs4", "snowflake")
VALID_BANDWIDTHS = {
    "unlimited": None,
    "10MB": "10 MBytes",
    "5MB": "5 MBytes",
    "1MB": "1 MBytes",
}
VALID_EXIT_POLICIES = ("reduced", "standard")

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class ModeManager:
    """Enforces that at most one anti-censorship mode runs at any time."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._log_fh: Any = None
        self._config: dict[str, str] = {
            "mode": "snowflake",
            "email": "",
            "bandwidth": "unlimited",
            "exit_policy": "reduced",
        }
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        TOR_DATA_DIR.mkdir(parents=True, exist_ok=True)
        self._load_config()

    def _load_config(self) -> None:
        if CONFIG_FILE.exists():
            try:
                raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
                if raw.get("mode") in VALID_MODES:
                    self._config["mode"] = raw["mode"]
                if isinstance(raw.get("email"), str):
                    self._config["email"] = raw["email"].strip()
                if raw.get("bandwidth") in VALID_BANDWIDTHS:
                    self._config["bandwidth"] = raw["bandwidth"]
                if raw.get("exit_policy") in VALID_EXIT_POLICIES:
                    self._config["exit_policy"] = raw["exit_policy"]
            except (OSError, json.JSONDecodeError):
                pass

    def _save_config(self) -> None:
        CONFIG_FILE.write_text(
            json.dumps(self._config, indent=2) + "\n", encoding="utf-8"
        )

    def _stop_all_locked(self) -> None:
        """Deactivate any running mode and ensure no lingering child processes remain."""
        if self._proc is not None:
            if self._proc.poll() is None:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
                    self._proc.wait(timeout=3)
            self._proc = None

        if self._log_fh is not None:
            try:
                self._log_fh.close()
            except OSError:
                pass
            self._log_fh = None

        # Belt-and-suspenders: terminate any stray processes from the other modes
        for proc_name in ("tor", "obfs4proxy", "snowflake-proxy"):
            subprocess.run(
                ["pkill", "-TERM", "-x", proc_name],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        time.sleep(0.3)
        for proc_name in ("tor", "obfs4proxy", "snowflake-proxy"):
            subprocess.run(
                ["pkill", "-KILL", "-x", proc_name],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )

    def _write_torrc(self, mode: str, email: str, bandwidth: str, exit_policy: str) -> None:
        lines = [
            f"DataDirectory {TOR_DATA_DIR}",
            f"Log notice file {LOG_FILE}",
            "ORPort 9001",
            "ControlPort 0",
            "SocksPort 0",
        ]

        if email:
            lines.append(f"ContactInfo {email}")

        bw_val = VALID_BANDWIDTHS.get(bandwidth)
        if bw_val:
            lines.append(f"RelayBandwidthRate {bw_val}")

        if mode == "obfs4":
            lines.extend([
                "BridgeRelay 1",
                "ExitRelay 0",
                "ServerTransportPlugin obfs4 exec /usr/bin/obfs4proxy",
                "ServerTransportListenAddr obfs4 0.0.0.0:9002",
                "ExtORPort auto",
            ])
        elif mode == "middle_guard":
            lines.extend([
                "BridgeRelay 0",
                "ExitRelay 0",
                "ExitPolicy reject *:*",
            ])
        elif mode == "exit":
            lines.extend([
                "BridgeRelay 0",
                "ExitRelay 1",
            ])
            if exit_policy == "standard":
                lines.extend([
                    "ExitPolicy accept *:22",
                    "ExitPolicy accept *:53",
                    "ExitPolicy accept *:80",
                    "ExitPolicy accept *:443",
                    "ExitPolicy accept *:8080",
                    "ExitPolicy accept *:8443",
                    "ExitPolicy reject *:*",
                ])
            else:
                lines.extend([
                    "ExitPolicy accept *:53",
                    "ExitPolicy accept *:80",
                    "ExitPolicy accept *:443",
                    "ExitPolicy reject *:*",
                ])

        TORRC_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def _start_selected_locked(self) -> None:
        mode = self._config["mode"]
        email = self._config["email"]
        bandwidth = self._config["bandwidth"]
        exit_policy = self._config["exit_policy"]

        LOG_FILE.write_text(
            f"=== Starting mode: {mode} ===\n", encoding="utf-8"
        )

        if mode == "snowflake":
            self._log_fh = open(LOG_FILE, "a", encoding="utf-8")
            self._proc = subprocess.Popen(
                [
                    "/usr/local/bin/snowflake-proxy",
                    "-log",
                    str(LOG_FILE),
                    "-verbose",
                ],
                stdout=self._log_fh,
                stderr=subprocess.STDOUT,
                text=True,
            )
        else:
            self._write_torrc(mode, email, bandwidth, exit_policy)
            self._log_fh = open(LOG_FILE, "a", encoding="utf-8")
            self._proc = subprocess.Popen(
                ["tor", "-f", str(TORRC_FILE)],
                stdout=self._log_fh,
                stderr=subprocess.STDOUT,
                text=True,
            )

    def start_initial(self) -> None:
        with self._lock:
            self._stop_all_locked()
            self._start_selected_locked()

    def apply(
        self,
        mode: str,
        email: str,
        bandwidth: str = "unlimited",
        exit_policy: str = "reduced",
    ) -> dict[str, Any]:
        if mode not in VALID_MODES:
            raise ValueError(f"Unsupported mode: {mode}")
        if bandwidth not in VALID_BANDWIDTHS:
            raise ValueError(f"Unsupported bandwidth: {bandwidth}")
        if exit_policy not in VALID_EXIT_POLICIES:
            raise ValueError(f"Unsupported exit policy: {exit_policy}")

        email = email.strip()
        if email and not EMAIL_RE.match(email):
            raise ValueError("Please enter a valid email address.")
        if mode in ("exit", "middle_guard", "obfs4") and not email:
            raise ValueError(
                "An operator email address is required for Exit, Middle/Guard, and Obfs4 modes."
            )

        with self._lock:
            self._stop_all_locked()
            self._config = {
                "mode": mode,
                "email": email,
                "bandwidth": bandwidth,
                "exit_policy": exit_policy,
            }
            self._save_config()
            self._start_selected_locked()
            return self._status_locked()

    def _status_locked(self) -> dict[str, Any]:
        running = self._proc is not None and self._proc.poll() is None
        pid = self._proc.pid if running and self._proc is not None else None
        return {
            "mode": self._config["mode"],
            "email": self._config["email"],
            "bandwidth": self._config["bandwidth"],
            "exit_policy": self._config["exit_policy"],
            "running": running,
            "pid": pid,
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            return self._status_locked()

    def read_logs(self, max_lines: int = 200) -> str:
        if not LOG_FILE.exists():
            return ""
        try:
            lines = LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
            return "\n".join(lines[-max_lines:])
        except OSError:
            return ""

    def shutdown(self) -> None:
        with self._lock:
            self._stop_all_locked()


MANAGER = ModeManager()


class AppHandler(BaseHTTPRequestHandler):
    def _send_json(self, code: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path in ("/", "/index.html"):
            body = INDEX_HTML.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/api/status":
            self._send_json(HTTPStatus.OK, MANAGER.status())
        elif self.path == "/api/logs":
            self._send_json(HTTPStatus.OK, {"logs": MANAGER.read_logs()})
        else:
            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")

    def do_POST(self) -> None:
        if self.path != "/api/apply":
            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
            return

        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
            result = MANAGER.apply(
                mode=str(data.get("mode", "")),
                email=str(data.get("email", "")),
                bandwidth=str(data.get("bandwidth", "unlimited")),
                exit_policy=str(data.get("exit_policy", "reduced")),
            )
            self._send_json(HTTPStatus.OK, result)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})

    def log_message(self, format: str, *args: Any) -> None:
        # Keep container stdout concise
        pass


def main() -> None:
    MANAGER.start_initial()
    server = ThreadingHTTPServer(("0.0.0.0", 3800), AppHandler)

    def handle_sig(signum: int, _frame: Any) -> None:
        MANAGER.shutdown()
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, handle_sig)
    signal.signal(signal.SIGINT, handle_sig)

    try:
        server.serve_forever()
    finally:
        MANAGER.shutdown()


if __name__ == "__main__":
    main()
