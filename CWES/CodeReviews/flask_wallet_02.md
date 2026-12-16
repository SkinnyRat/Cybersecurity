# Code review #02: Flask wallet API (answer key)

Snippet: [flask_wallet_02.py](flask_wallet_02.py)

## Findings, ordered by priority

| # | Endpoint | Vulnerability | CWE | Auth needed | Severity |
|---|---|---|---|---|---|
| 1 | `/profile/<username>` | SSTI via `render_template_string(f"...")` (unauthenticated RCE) | 1336 | None | Critical |
| 2 | `/import` | `yaml.load(..., Loader=yaml.Loader)` (RCE) | 502 | Any user (`/register` is open) | Critical |
| 3 | `/search` | SQL injection (f-string in `LIKE`) | 89 | Any user | Critical |
| 4 | `/settings` | Mass assignment plus column-name SQL injection | 915, 89 | Any user | Critical |
| 5 | `/webhook` | Empty default HMAC key, non-constant-time compare, no replay protection | 798, 208, 294 | None | Critical (if env unset) |
| 6 | global / `/register` | Weak default JWT secret, no `exp`, `role` self-assignable at registration | 1391, 613, 915 | None | High |
| 7 | `/transfer` | Race condition (TOCTOU) and negative amount | 362, 20 | Any user | High |
| 8 | `/avatar` | SSRF with response returned, reflected `Content-Type` | 918, 79 | Any user | High |
| 9 | `/reset-token` | Predictable token (`md5(email + time + randint)`), no expiry | 338 / 330 | None | High |
| 10 | `/accounts/<id>` | IDOR | 639 | Any user | Medium |
| 11 | `/register`, `/login` | Plaintext passwords in logs, fast SHA-256 hash, user enumeration (404 vs 401) | 532, 916, 204 | None | Medium |
| 12 | `/register` | ReDoS in email regex | 1333 | None | Medium |
| 13 | global | CORS misconfiguration, no rate limiting, leaked DB connections, unhandled 500s | 942, 307, 404 | n/a | Low |

## Details

### 1. `/profile/<username>`: SSTI
```python
return render_template_string(f"<h1>Profile of {username}</h1>")
```
- The user input is part of the *template*, not a variable passed to it.
- **Probe:** `/profile/{{7*7}}` returns `49`.
- **RCE:** `{{cycler.__init__.__globals__.os.popen('id').read()}}`.
- It's also stored: register a username containing `{{ ... }}` and anyone who views the profile triggers it.
- **Impact:** unauthenticated RCE, and `{{config}}` leaks app secrets.
- **Fix:** `render_template_string("<h1>Profile of {{ u }}</h1>", u=username)`, which also fixes the reflected XSS.

### 2. `/import`: unsafe YAML
- `yaml.Loader` constructs arbitrary Python objects.
- **Payload:** `!!python/object/apply:os.system ["id"]`.
- `/register` is open, so "requires auth" is no barrier. Env vars then leak `JWT_SECRET` and `WEBHOOK_KEY`.
- **Fix:** `yaml.safe_load`, and validate that the result is a list.

### 3. `/search`: SQL injection
```python
f"SELECT id, username FROM users WHERE username LIKE '%{q}%'"
```
- **Dump hashes:** `q=' UNION SELECT id, pw||salt FROM users-- -`.
- **Dump reset tokens:** `q=' UNION SELECT id, reset_token FROM users-- -`, which gives account takeover.
- **Schema:** `q=' UNION SELECT 1, sql FROM sqlite_master-- -`.
- **Fix:** `LIKE ?` with `("%" + q + "%",)`.

### 4. `/settings`: mass assignment and column injection
```python
db.execute(f"UPDATE users SET {key} = ? WHERE id = ?", (value, g.user["id"]))
```
- Any column is writable: `{"balance": 1000000}`, `{"role": "admin"}`, `{"pw": ...}`.
- The column name is also SQL injection: `{"balance=9999, role": "admin"}` becomes `SET balance=9999, role = ?`.
- You don't need to enumerate keys, because the schema is known from `/register`.
- **Fix:** allowlist `{"theme", "notifications"}`, which are the only fields users should control.

### 5. `/webhook`
- `os.environ.get("WEBHOOK_KEY", "")` defaults to an **empty key**. If the env var is unset, anyone can compute a valid HMAC and credit any account.
- `sig == expected` isn't constant-time. Use `hmac.compare_digest`.
- No replay protection. The same signed body can be sent again and again, so add a timestamp, nonce, or idempotency key.
- The `amount` and `user` fields aren't validated either (negative amounts, nonexistent users).
- **Fix:** fail closed at startup if the key is missing.

### 6. JWT and registration
- `SECRET = os.environ.get("JWT_SECRET", "changeme")`: crack it with `hashcat -m 16500` or `jwt_tool`, then forge `{"id":1,"role":"admin"}`.
- No `exp` claim, so tokens live forever with no revocation.
- `data.get("role", "user")` lets anyone **register as admin**.
- **Correct:** `algorithms=["HS256"]` is pinned, which blocks `alg:none` and algorithm-confusion attacks.
- **Fix:** require a secret from the environment, add `exp`, and never take `role` from the request.

### 7. `/transfer`: concurrency and logic
```python
me = ...SELECT balance...
if me["balance"] < data["amount"]: ...
time.sleep(0.05)
db.execute("UPDATE ... balance = balance - ?")
```
- **Race:** check, then use, with no atomicity. Send 10 parallel `amount=100` requests with a balance of 100. All pass, the balance goes to -900, and the recipient gets +1000.
- **Negative amount:** `{"to": victim, "amount": -100}` passes the check and takes money from the victim into the attacker's account.
- No validation that `to` exists or differs from the sender. Money is stored as floats.
- **Fix:** validate `amount > 0` and use one atomic statement inside a transaction:
  `UPDATE users SET balance = balance - ? WHERE id = ? AND balance >= ?`, then check `rowcount`. Use integer cents or `Decimal`.
- Note that `id` comes from the signed JWT and can't be set by the attacker.

### 8. `/avatar`: SSRF
- `requests` has no `file://` adapter, so there's **no LFI**. It's SSRF, and the response is returned (non-blind).
- Cloud credentials: `http://169.254.169.254/latest/meta-data/iam/security-credentials/`.
- Internal services: `http://localhost:...`.
- The remote `Content-Type` is reflected, so an attacker-hosted HTML page is served from the app's origin (XSS). No size limit gives DoS.
- **Fix:** allowlist hosts and schemes, resolve DNS and block private ranges (and re-check after redirects), cap size, force `image/*`, and add `nosniff`.

### 9. `/reset-token`
- `md5(email + int(time.time()) + randint(0, 999))`: about 1000 candidates per second of clock skew. The attacker can read the server's time from the `Date` header. `random` isn't a CSPRNG.
- No expiry, and the token is stored in plaintext.
- **Chain:** the `/search` SQLi reads `reset_token` directly, so no guessing is needed.
- **Fix:** `secrets.token_urlsafe(32)`, store a hash, expire it in minutes, make it single-use, and rate-limit.

### 10. `/accounts/<id>`: IDOR
- Any logged-in user reads any user's email and balance. A missing ID also crashes with `dict(None)`.
- **Fix:** only allow `uid == g.user["id"]`, or require an admin role from a trusted source.

### 11. Logging, hashing, enumeration
- `app.logger.info("registered %s", data)` writes plaintext passwords to logs. The auth failure handler also logs bearer tokens.
- SHA-256 plus salt is still fast to brute-force. Use argon2id or bcrypt.
- 404 vs 401 on login leaks which usernames exist. Return one generic message.

### 12. ReDoS
- `^([a-zA-Z0-9]+)+@example\.com$` backtracks exponentially. `"a"*30 + "!"` pins a worker with one request.
- **Fix:** `^[a-zA-Z0-9]+@example\.com$` (and anchor with `\Z`).

### 13. Hardening
- `CORS(supports_credentials=True, origins="*")` is a misconfiguration. Impact is limited because auth uses a header, not cookies.
- No rate limiting on login, reset, or transfer.
- DB connections are opened per request and never closed.
- Missing JSON keys cause 500s instead of 400s.

## Suggested attack chains (say these in an interview)
1. `/search` SQLi leaks `reset_token`, which gives account takeover. It also leaks hashes for offline cracking.
2. Open `/register` plus `yaml.Loader` gives RCE for anyone. Env vars then yield `JWT_SECRET` and `WEBHOOK_KEY`.
3. `/profile` SSTI gives unauthenticated RCE and also reads `app.config`/env vars.
4. Weak JWT secret, or `role` set at register or in `/settings`, gives admin.
5. Race condition plus negative amount, `/settings` `balance`, or an empty-key webhook all give free money.

## Common misses and mistakes
- Auditing endpoint by endpoint for "missing auth" instead of tracing sources to sinks.
- Calling the `/transfer` `id` attacker-controlled when it comes from the signed JWT.
- Claiming LFI from `requests.get` (no `file://` support). It's SSRF.
- Treating `/profile` as low severity when it's template injection.
- Missing the TOCTOU race and the negative-amount bug in money-moving code.
- Not asking what a secret's default value is when it's read from the environment.
- Noticing `/search` returns data without checking whether the query is parameterized.
