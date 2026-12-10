# Agent tokens: using the API safely

Tokens let scripts and AI agents call `/api/v1` without a password or browser session. They look like `gsk_...`, are shown once at creation, and only a SHA-256 hash is stored.

## Create
Admin, Tokens (or `POST /api/admin/tokens`): give it a name, scopes, an expiry and (optionally) a rate limit. Copy the token immediately.

## Scopes
| Scope | Allows |
|---|---|
| `library:read` | Browse albums, artists, playlists, genres |
| `tracks:read` | Read track metadata and stream |
| `tracks:write` | Upload tracks and edit metadata |
| `playlists:write` | Create and edit playlists |
| `publish` | Publish or unpublish tracks |

Grant only what the agent needs. An agent that recommends music needs `library:read` and `tracks:read`; it does not need `publish`.

## Rules
1. One token per agent or script, named after it, so the audit log tells you who did what.
2. Always set an expiry; rotate instead of extending.
3. Store tokens in an environment variable or a secret manager, never in source, prompts, screenshots, issue trackers or chat logs.
4. Send them only over HTTPS (or loopback), in the `Authorization: Bearer` header, never in a URL.
5. Revoke immediately if one leaks (Admin, Tokens, Revoke). Revocation applies to the next request.
6. Do not let agents upload content you have no rights to. Uploaded tracks need licence and credit fields; give `publish` only to agents you trust, otherwise an admin reviews.
7. Expect `429` when the rate limit is hit and back off.
8. Bearer requests ignore session cookies and are exempt from the `X-Request` header check; they cannot reach admin endpoints.

## Example
```bash
curl -s -H "Authorization: Bearer $GSONGS_TOKEN" https://songs.gaiasentinel.online/api/v1/tracks?limit=3
```
```python
import os, requests
r = requests.get("https://songs.gaiasentinel.online/api/v1/tracks",
                 headers={"Authorization": "Bearer " + os.environ["GSONGS_TOKEN"]}, params={"limit": 3}, timeout=15)
print(r.status_code, r.json())
```
Endpoint details: the generated `openapi.json`.

## Review
Admin, Audit lists every token action with the token id and IP. Check it regularly and delete tokens you no longer use.
