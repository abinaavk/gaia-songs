"""Tiny generated-audio helper (ffmpeg lavfi sine tones) shared by API tests, plus a self-check.

Resolution order for the binaries: GSONGS_FFMPEG/GSONGS_FFPROBE, PATH, a static build (the `static-ffmpeg`
pip package or imageio-ffmpeg inside .venv, /tmp/ffx). Tests that need them skip when none are found.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_CODECS = {"mp3": ["-c:a", "libmp3lame", "-b:a", "64k"], "m4a": ["-c:a", "aac", "-b:a", "64k"], "flac": ["-c:a", "flac"],
           "wav": [], "ogg": ["-c:a", "libvorbis"]}


def _find(name: str) -> str | None:
    p = os.environ.get("GSONGS_" + name.upper())
    if p and Path(p).is_file():
        return p
    p = shutil.which(name)
    if p:
        return p
    cands = []
    for base in (ROOT / ".venv", Path("/tmp/ffx")):
        if base.exists():
            cands += sorted(base.rglob(name))
    for c in cands:
        if c.is_file() and os.access(c, os.X_OK):
            return str(c)
    return None


def ffmpeg_paths() -> tuple[str | None, str | None]:
    return _find("ffmpeg"), _find("ffprobe")


def have_ffmpeg() -> bool:
    ff, fp = ffmpeg_paths()
    return bool(ff and fp)


needs_ffmpeg = pytest.mark.skipif(not have_ffmpeg(), reason="ffmpeg/ffprobe not available")


def make_tone(path, seconds: float = 1.5, freq: int = 440, fmt: str | None = None) -> Path:
    """Write a tiny sine-wave file. Different (freq, seconds) give different audio hashes."""
    path = Path(path)
    fmt = fmt or path.suffix.lstrip(".") or "mp3"
    ff, _ = ffmpeg_paths()
    if not ff:
        raise RuntimeError("ffmpeg not available")
    r = subprocess.run([ff, "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={seconds}",
                        "-ar", "44100", "-ac", "1", *_CODECS.get(fmt, []), str(path)], capture_output=True)
    if r.returncode != 0 or not path.exists():
        raise RuntimeError("ffmpeg failed: " + r.stderr.decode(errors="replace"))
    return path


@needs_ffmpeg
def test_make_tone_is_valid_audio(tmp_path):
    _, fp = ffmpeg_paths()
    for fmt in ("mp3", "wav", "m4a"):
        f = make_tone(tmp_path / f"t.{fmt}", 1.0, 523, fmt)
        out = subprocess.run([fp, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(f)], capture_output=True, text=True)
        assert 0.5 < float(out.stdout.strip()) < 2.0
        assert f.stat().st_size < 200_000
