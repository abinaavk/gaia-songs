# Google sign-in setup

Google sign-in is optional and hidden until both `GSONGS_GOOGLE_CLIENT_ID` and `GSONGS_GOOGLE_CLIENT_SECRET` are set. It uses the OpenID Connect authorization-code flow with PKCE, state and nonce.

Redirect URI to register (must match exactly):

```
https://songs.gaiasentinel.online/api/auth/google/callback
```
For another domain, use `<GSONGS_BASE_URL>/api/auth/google/callback`. Set `GSONGS_BASE_URL` so the app builds the same URI.

## Steps
1. Open https://console.cloud.google.com/ and create or choose a project.
2. APIs and Services, OAuth consent screen: choose External, set app name "Gaia Songs", support email and developer contact. Scopes: `openid`, `email`, `profile` (no sensitive scopes). While in Testing mode add your own account under Test users; publish the app to let anyone sign in.
3. APIs and Services, Credentials, Create credentials, OAuth client ID. Type: Web application.
4. Authorized redirect URIs: add the URI above. For local testing also add `http://127.0.0.1:8004/api/auth/google/callback` (and set `GSONGS_BASE_URL=http://127.0.0.1:8004` while testing).
5. Copy the client ID and secret into `/etc/gaia-songs.env`:
   ```
   GSONGS_GOOGLE_CLIENT_ID=1234-abc.apps.googleusercontent.com
   GSONGS_GOOGLE_CLIENT_SECRET=GOCSPX-...
   ```
6. `sudo systemctl restart gaia-songs`. `GET /api/auth/config` should now show `"google": true` and the login page shows the Google button.

## Behaviour
- Sign-in with a Google account whose email matches an existing account asks for that account's password once (`POST /api/auth/google/link`) before linking, so an email match alone cannot take over an account.
- New Google users follow the registration mode (`invite`, `open`, `closed`).
- Errors return to `/login?error=<code>` (for example `google_bad_state`).

## Troubleshooting
- `redirect_uri_mismatch`: the URI in the console differs from the one the app sends. Check scheme, host and `GSONGS_BASE_URL`; no trailing slash.
- Access blocked, app not verified: add yourself as a test user or publish the consent screen.
- Behind a proxy, set `GSONGS_TRUST_PROXY=1` and `GSONGS_SECURE_COOKIE=1`.
- Keep the client secret out of git.
