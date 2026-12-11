"""Folder import (allow-listed) and SSRF-safe URL download."""
from __future__ import annotations

import ipaddress
import logging
import socket
import time
import uuid
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import core
import workers
from core import ApiError

log = logging.getLogger("gaia.import")

MAX_REDIRECTS = 3
URL_TIMEOUT = 20
URL_TOTAL_TIMEOUT = 120
OK_CONTENT_TYPES = ("audio/", "application/ogg", "application/octet-stream", "video/mp4", "video/ogg", "binary/octet-stream")


# --------------------------------------------------------------------------- folder import
def allowed_roots(c) -> list[Path]:
    out = []
    for p in c.import_allowlist:
        try:
            out.append(Path(p).expanduser().resolve())
        except OSError:
            continue
    return out


def resolve_import_path(c, path: str) -> Path:
    if not c.import_allowlist:
        raise ApiError(403, "import_disabled", "Folder import is disabled: set GSONGS_IMPORT_ALLOWLIST.")
    try:
        p = Path(path).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        raise ApiError(400, "bad_path", "Invalid path.")
    for root in allowed_roots(c):
        if p == root or root in p.parents:
            if not p.is_dir():
                raise ApiError(404, "not_found", "Folder not found.")
            return p
    raise ApiError(403, "path_not_allowed", "Path is outside the import allowlist.")


def import_folder(gs, user_id, path: str, after="draft", rights=None) -> dict:
    root = resolve_import_path(gs.cfg, path)
    queued, skipped, errors = [], 0, []
    for f in sorted(root.rglob("*")):
        try:
            if f.is_symlink() or not f.is_file() or f.suffix.lower() not in workers.ALLOWED_EXT:
                continue
            real = f.resolve()
            if root != real and root not in real.parents:   # symlink escape
                continue
            tid, jid = workers.submit_file(gs, user_id, real, f.name, rights=rights, after=after, external=True)
            queued.append({"track_id": tid, "job_id": jid, "file": str(f.relative_to(root))})
        except ApiError as e:
            if e.code == "duplicate":
                skipped += 1
            else:
                errors.append({"file": str(f.relative_to(root)), "error": e.code})
            if e.code == "disk_full":
                break
    return {"queued": len(queued), "skipped_duplicates": skipped, "errors": errors, "items": queued}


# --------------------------------------------------------------------------- SSRF protection
def ip_is_public(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped:
        a = a.ipv4_mapped
    return not (a.is_private or a.is_loopback or a.is_link_local or a.is_multicast or a.is_reserved or a.is_unspecified) and a.is_global


def resolve_public(host: str, port: int) -> list[str]:
    """Resolve host and require EVERY address be public (no mixed answers)."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise ApiError(400, "dns_failed", "Host could not be resolved.")
    ips = sorted({i[4][0] for i in infos})
    if not ips:
        raise ApiError(400, "dns_failed", "Host could not be resolved.")
    for ip in ips:
        if not ip_is_public(ip):
            raise ApiError(400, "ssrf_blocked", "URL resolves to a non-public address.")
    return ips


def validate_url(url: str) -> tuple[str, int]:
    try:
        u = urlsplit(url)
        port = u.port or 443
    except ValueError:
        raise ApiError(400, "bad_url", "Invalid URL.")
    if u.scheme != "https":
        raise ApiError(400, "https_required", "Only https:// URLs are allowed.")
    if not u.hostname or u.username or u.password:
        raise ApiError(400, "bad_url", "URL must have a host and no credentials.")
    if port != 443:
        raise ApiError(400, "bad_port", "Only the default HTTPS port is allowed.")
    host = u.hostname
    try:   # literal IPs are checked directly
        ipaddress.ip_address(host)
        if not ip_is_public(host):
            raise ApiError(400, "ssrf_blocked", "URL points to a non-public address.")
    except ValueError:
        if host.lower() in ("localhost",) or host.lower().endswith((".local", ".internal", ".localhost")):
            raise ApiError(400, "ssrf_blocked", "Host is not allowed.")
        resolve_public(host, port)
    return host, port


def _requests_opener(url, headers, timeout):
    """Real HTTP opener: pins the connection to a validated IP to defeat DNS rebinding."""
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.connection import HTTPSConnection
    from urllib3.connectionpool import HTTPSConnectionPool

    class PinnedConn(HTTPSConnection):
        def _new_conn(self):
            ips = resolve_public(self._dns_host, self.port)
            last = None
            for ip in ips:
                try:
                    s = socket.create_connection((ip, self.port), self.timeout)
                    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    return s
                except OSError as e:
                    last = e
            raise last or OSError("connect failed")

    class PinnedPool(HTTPSConnectionPool):
        ConnectionCls = PinnedConn

    class Adapter(HTTPAdapter):
        def init_poolmanager(self, *a, **kw):
            super().init_poolmanager(*a, **kw)
            self.poolmanager.pool_classes_by_scheme = {"https": PinnedPool, "http": PinnedPool}

    s = requests.Session()
    s.trust_env = False  # never honour proxy env vars (would bypass pinning)
    s.mount("https://", Adapter())
    r = s.get(url, headers=headers, timeout=timeout, stream=True, allow_redirects=False)
    return r


def fetch_url_safe(url: str, max_bytes: int, dest: Path, opener=None, timeout=URL_TIMEOUT) -> dict:
    """Download url to dest following at most 3 redirects, re-validating every hop.
    `opener(url, headers, timeout)` must return an object with status_code, headers, iter_content(), close()."""
    opener = opener or _requests_opener
    start = time.time()
    cur = url
    for hop in range(MAX_REDIRECTS + 1):
        validate_url(cur)
        resp = opener(cur, {"User-Agent": "GaiaSongs/1.0", "Accept": "audio/*"}, timeout)
        try:
            if resp.status_code in (301, 302, 303, 307, 308):
                loc = resp.headers.get("Location")
                if not loc:
                    raise ApiError(502, "bad_redirect", "Redirect without Location.")
                if hop >= MAX_REDIRECTS:
                    raise ApiError(400, "too_many_redirects", "Too many redirects.")
                cur = urljoin(cur, loc)
                continue
            if resp.status_code != 200:
                raise ApiError(502, "fetch_failed", f"Remote server returned {resp.status_code}.")
            ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if not ctype.startswith(OK_CONTENT_TYPES):
                raise ApiError(415, "bad_content_type", f"Content-Type '{ctype}' is not audio.")
            clen = core.to_int(resp.headers.get("Content-Length"))
            if clen is not None and clen > max_bytes:
                raise ApiError(413, "too_large", "Remote file exceeds the size limit.")
            size = 0
            with open(dest, "wb") as fh:
                for chunk in resp.iter_content(65536):
                    size += len(chunk)
                    if size > max_bytes:
                        raise ApiError(413, "too_large", "Remote file exceeds the size limit.")
                    if time.time() - start > URL_TOTAL_TIMEOUT:
                        raise ApiError(504, "timeout", "Download took too long.")
                    fh.write(chunk)
            return {"final_url": cur, "size": size, "content_type": ctype}
        finally:
            try:
                resp.close()
            except Exception:
                pass
    raise ApiError(400, "too_many_redirects", "Too many redirects.")


_opener_override = None   # tests inject a fake network here


def download_audio(gs, url: str):
    """Download + ffprobe-validate. Returns (path, filename)."""
    c = gs.cfg
    tmp = c.data / "tmp" / f"url_{uuid.uuid4().hex}"
    try:
        fetch_url_safe(url, c.max_upload_mb * 1024 * 1024, tmp, opener=_opener_override)
        name = Path(urlsplit(url).path).name or "download"
        ext = Path(name).suffix.lower()
        if ext not in workers.ALLOWED_EXT:
            # derive extension from detected content
            light = workers.light_probe(tmp)
            if light:
                fmts = {"mp4": "mov"}.get(light["format"], light["format"])
            else:
                info = workers.probe(c, tmp) if c.ffprobe else {}
                fmts = (info.get("format", {}).get("format_name") or "")
            ext = ".mp3" if "mp3" in fmts else ".flac" if "flac" in fmts else ".wav" if "wav" in fmts else ".m4a" if "mov" in fmts else ".ogg" if "ogg" in fmts else ".aiff" if "aiff" in fmts else ".bin"
            name = Path(name).stem[:100] + ext
        final = tmp.with_suffix(ext)
        tmp.rename(final)
        workers.validate_audio(c, final, name)
        return final, name
    except Exception:
        tmp.unlink(missing_ok=True)
        for f in tmp.parent.glob(tmp.name + ".*"):
            f.unlink(missing_ok=True)
        raise
