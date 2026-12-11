#!/usr/bin/env python3
"""Gaia Songs installer.

Creates (or reuses) .venv, installs requirements, checks ffmpeg/ffprobe, applies
database migrations, creates the data directories and starts the app on 127.0.0.1.

    python install.py [--port 8004] [--data PATH] [--no-start]
"""
from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
HOST = "127.0.0.1"


def say(msg=""):
    print(msg, flush=True)


def fail(msg, code=1):
    print(f"\nERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def venv_python() -> Path:
    return VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def ensure_venv():
    if sys.version_info < (3, 10):
        fail(f"Python 3.10+ is required (found {platform.python_version()}).")
    py = venv_python()
    if py.exists():
        say(f"[1/5] Reusing virtualenv {VENV}")
    else:
        say(f"[1/5] Creating virtualenv {VENV}")
        r = subprocess.run([sys.executable, "-m", "venv", str(VENV)])
        if r.returncode != 0:
            fail("Could not create a virtualenv. On Debian/Ubuntu run: sudo apt install python3-venv")
    return py


def install_requirements(py: Path):
    say("[2/5] Installing Python dependencies (this can take a minute)")
    req = ROOT / "requirements.txt"
    subprocess.run([str(py), "-m", "pip", "install", "--quiet", "--upgrade", "pip"], check=False)
    r = subprocess.run([str(py), "-m", "pip", "install", "--quiet", "-r", str(req)])
    if r.returncode != 0:
        fail("pip install failed. Check your network connection and the output above.")


def ffmpeg_help() -> str:
    sysname = platform.system()
    if sysname == "Darwin":
        return "  macOS:          brew install ffmpeg"
    if sysname == "Windows":
        return "  Windows:        winget install Gyan.FFmpeg   (or: choco install ffmpeg)"
    return ("  Debian/Ubuntu:  sudo apt install ffmpeg\n"
            "  Fedora:         sudo dnf install ffmpeg   (needs RPM Fusion)\n"
            "  Arch:           sudo pacman -S ffmpeg\n"
            "  Alpine:         apk add ffmpeg")


def check_ffmpeg() -> bool:
    say("[3/5] Checking ffmpeg and ffprobe")
    ok = True
    for name in ("ffmpeg", "ffprobe"):
        env = os.environ.get("GSONGS_" + name.upper())
        path = env if env and Path(env).exists() else shutil.which(name)
        if path:
            say(f"      {name}: {path}")
        else:
            ok = False
            say(f"      {name}: NOT FOUND")
    if not ok:
        say("\n  ffmpeg is optional. Uploads are stored as they are and play without it. Install it only if you want")
        say("  the server to convert uploads (Admin > Settings > Audio files), or to import videos or URLs:")
        say(ffmpeg_help())
        say("  or point to them with GSONGS_FFMPEG=/path/ffmpeg and GSONGS_FFPROBE=/path/ffprobe.")
        say("  Installation will continue.\n")
    return ok


def run_migrations(py: Path, env: dict):
    say("[4/5] Preparing data directory and applying database migrations")
    code = (
        "import core, sys\n"
        "c = core.Config(); c.ensure_dirs()\n"
        "d = core.Database(c.db_path)\n"
        "v = core.migrate(d)\n"
        "print('      data dir:', c.data); print('      schema version:', v)\n"
    )
    r = subprocess.run([str(py), "-c", code], cwd=ROOT, env=env)
    if r.returncode != 0:
        fail("Database migration failed.")


def health_ok(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://{HOST}:{port}/api/health", timeout=2) as resp:
            return resp.status == 200
    except Exception:
        return False


def port_busy(port: int) -> bool:
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((HOST, port))
        except OSError:
            return True
    return False


def start_app(py: Path, env: dict, port: int):
    say("[5/5] Starting Gaia Songs")
    if health_ok(port) or port_busy(port):
        fail(f"Port {port} on {HOST} is already in use. Stop whatever is using it or choose another with --port.")
    if not (ROOT / "app.py").exists():
        fail("app.py not found; cannot start.")
    proc = subprocess.Popen([str(py), str(ROOT / "app.py")], cwd=ROOT, env=env)
    deadline = time.time() + 45
    while time.time() < deadline:
        if proc.poll() is not None:
            fail(f"The app exited with code {proc.returncode} before becoming healthy.")
        if health_ok(port):
            say(f"\nGaia Songs is ready: http://{HOST}:{port}")
            say("\nNext: create your admin account (in another terminal):")
            say("    .venv/bin/python auth.py create-admin you@example.com"
                if os.name != "nt" else "    .venv\\Scripts\\python auth.py create-admin you@example.com")
            say("  (or `python auth.py create-admin you@example.com` inside the activated venv)")
            say("\nPress Ctrl+C to stop the server. For a permanent service see INSTALL.md.")
            try:
                proc.wait()
            except KeyboardInterrupt:
                proc.terminate()
                try:
                    proc.wait(10)
                except subprocess.TimeoutExpired:
                    proc.kill()
            return
        time.sleep(0.5)
    proc.terminate()
    fail("The app did not report healthy at /api/health within 45 seconds.")


def main():
    ap = argparse.ArgumentParser(description="Install and start Gaia Songs")
    ap.add_argument("--port", type=int, default=int(os.environ.get("GSONGS_PORT", 8004)))
    ap.add_argument("--data", default=os.environ.get("GSONGS_DATA"), help="data directory (default: ./data)")
    ap.add_argument("--no-start", action="store_true", help="install only; do not start the server")
    a = ap.parse_args()

    env = dict(os.environ)
    env["GSONGS_HOST"] = HOST
    env["GSONGS_PORT"] = str(a.port)
    if a.data:
        env["GSONGS_DATA"] = str(Path(a.data).expanduser().resolve())

    py = ensure_venv()
    install_requirements(py)
    check_ffmpeg()
    run_migrations(py, env)
    if a.no_start:
        say("\nInstalled. Start later with:  .venv/bin/python app.py")
        say("Then create the admin:  .venv/bin/python auth.py create-admin you@example.com")
        return
    start_app(py, env, a.port)


if __name__ == "__main__":
    main()
