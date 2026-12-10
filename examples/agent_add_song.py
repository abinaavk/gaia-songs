#!/usr/bin/env python3
"""Add a song to Gaia Songs through the agent API (/api/v1).

    export GSONGS_TOKEN=gsk_...            # token with scope tracks:write (publish scope = goes live, else draft)
    export GSONGS_URL=https://songs.example.org
    python examples/agent_add_song.py song.mp3 --title "My Song" --artist "Me" \
        --licence "CC BY 4.0" --credit "Me, CC BY 4.0" [--playlist 3]

Only upload audio you have the rights to. Needs: pip install requests
"""
import argparse
import json
import os
import sys
import time
import uuid

import requests


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    ap.add_argument("--title", required=True)
    ap.add_argument("--artist", required=True)
    ap.add_argument("--album")
    ap.add_argument("--licence", required=True, help="e.g. 'CC BY 4.0', 'Public domain', 'Own work'")
    ap.add_argument("--credit", required=True, help="credit line shown with the track")
    ap.add_argument("--source-url")
    ap.add_argument("--playlist", type=int, help="add the finished track to this playlist id (needs playlists:write)")
    ap.add_argument("--url", default=os.environ.get("GSONGS_URL", "http://127.0.0.1:8004"))
    a = ap.parse_args()

    token = os.environ.get("GSONGS_TOKEN")
    if not token:
        print("Set GSONGS_TOKEN (never put tokens on the command line or in source).", file=sys.stderr)
        return 2
    base = a.url.rstrip("/") + "/api/v1"
    headers = {"Authorization": "Bearer " + token}
    meta = {k: v for k, v in {"title": a.title, "artist": a.artist, "album": a.album}.items() if v}
    rights = {"confirmed": True, "licence": a.licence, "credit_text": a.credit}
    if a.source_url:
        rights["source_url"] = a.source_url

    # One Idempotency-Key per logical upload: retrying after a network error cannot create a second track.
    headers["Idempotency-Key"] = str(uuid.uuid4())
    with open(a.file, "rb") as fh:
        audio = fh.read()          # bytes, so a retry after 429 can resend the same file
    r = request(requests.post, base + "/tracks", headers=headers, timeout=300,
                files={"file": (os.path.basename(a.file), audio)},
                data={"metadata": json.dumps(meta), "rights": json.dumps(rights)})
    if r.status_code == 409:
        print("Already in the library as track", r.json().get("track_id"))
        return 0
    r.raise_for_status()
    job = r.json()
    print("queued: track", job["track_id"], "job", job["job_id"])

    headers.pop("Idempotency-Key")
    for _ in range(120):
        j = request(requests.get, f"{base}/jobs/{job['job_id']}", headers=headers, timeout=30).json()
        if j["done"]:
            break
        time.sleep(2)
    if j["state"] != "done":
        print("failed:", j.get("error") or j["state"], file=sys.stderr)
        return 1
    track = request(requests.get, f"{base}/tracks/{job['track_id']}", headers=headers, timeout=30).json()
    print("done: status =", track["status"], "(draft = waiting for an admin to publish)")
    if a.playlist:
        request(requests.post, f"{base}/playlists/{a.playlist}/tracks", headers=headers, timeout=30,
                json={"track_ids": [job["track_id"]]}).raise_for_status()
        print("added to playlist", a.playlist)
    return 0


def request(fn, url, retries=3, **kw):
    """Back off on 429 (rate limit) and 5xx, honouring Retry-After."""
    for i in range(retries):
        r = fn(url, **kw)
        if r.status_code != 429 and r.status_code < 500:
            return r
        time.sleep(min(60, int(r.headers.get("Retry-After", 2 ** i))))
    return r


if __name__ == "__main__":
    sys.exit(main())
