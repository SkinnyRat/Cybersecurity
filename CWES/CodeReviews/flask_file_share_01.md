# Code review #01: Flask file-sharing service (answer key)

Snippet: [flask_file_share_01.py](flask_file_share_01.py)

## Findings, ordered by priority

| # | Endpoint | Vulnerability | CWE | Auth needed | Severity |
|---|---|---|---|---|---|
| 1 | `/admin/export` | Client-controlled `admin=1` param bypasses authz, plus `shell=True` command injection via `fmt` | 285 / 602, 78 | None | Critical |
| 2 | `/prefs` | `pickle.loads` on an unsigned cookie | 502 | None | Critical |
| 3 | `/login` | SQL injection (string-formatted query) | 89 | None | Critical |
| 4 | global | Hardcoded `secret_key`, so session cookies can be forged | 798 | None | Critical |
| 5 | `/upload` | Path traversal via `dir` and `filename`, write before auth check | 22, 306 | None | High |
| 6 | `/files/<id>` | IDOR: login checked, ownership not | 639 / 862 | Any user | High |
| 7 | `/reset` | Host header injection, predictable token, no expiry | 644, 338, 640 | None | High |
| 8 | `hash_pw` | Unsalted MD5 password hashes | 916 / 328 | n/a | Medium |
| 9 | `/login` | Open redirect via `next` | 601 | None | Medium |
| 10 | global | Missing cookie flags, no CSRF, no rate limiting | 614, 1004, 352, 307 | n/a | Medium |
| 11 | misc | Crashes, DoS, and thread-safety issues (see below) | 248, 400, 362 | Varies | Low |

## Details

### 1. `/admin/export`: unauthenticated RCE chain
```python
if request.args.get("admin") == "1" or session.get("admin"):
    subprocess.run(f"python export.py --format {fmt}", shell=True)
```
- **Bug 1:** authorization trusts a query parameter the attacker controls.
- **Bug 2:** `fmt` goes into a shell string.
- **Exploit:** `GET /admin/export?admin=1&fmt=csv;id` (or a reverse shell instead of `id`).
- **Impact:** unauthenticated remote code execution as the app user, in one request. Neither bug alone is as bad as the two together, so say this in an interview.
- **Fix:** delete the param check and use only server-side session or role checks. Call `subprocess.run(["python", "export.py", "--format", fmt], shell=False)` and allowlist `fmt` (`{"csv", "json"}`).
- **Related:** `/tmp/export.out` is a fixed shared path (race conditions, symlink attacks, concurrent exports clobber each other). Use a per-request `tempfile`, and check the return code before sending.

### 2. `/prefs`: pickle deserialization
```python
pickle.loads(base64.b64decode(request.cookies.get("prefs", "")))
```
- Pickle is code execution by design, and the cookie is unsigned and attacker-controlled.
- Pickle is not Python source. A payload needs a `__reduce__` that returns a callable plus its args:
  ```python
  class P:
      def __reduce__(self):
          return (os.system, ("id",))
  base64.b64encode(pickle.dumps(P()))
  ```
- `jsonify` returns the result, so use `subprocess.check_output` in `__reduce__` to get the output straight back in the response.
- **Fix:** use JSON, and sign it with `itsdangerous` if integrity matters. Never unpickle untrusted data.

### 3. `/login`: SQL injection
```python
f"... WHERE username='{user}' AND pw='{hash_pw(pw)}'"
```
- **Exploit:** username `admin' -- -` bypasses the password check.
- **Exploit:** username `' UNION SELECT 1,1 -- -` returns a row with `is_admin=1`, so you get an admin session as uid 1.
- You don't need to supply an MD5 yourself, because the server hashes the password.
- **Fix:** use `db.execute("... WHERE username=? AND pw=?", (user, hashed))`.
- **Not injectable:** `/files/<int:file_id>` and the other `?` queries. The route casts to `int` and the queries are parameterized.

### 4. Hardcoded `secret_key`
- Anyone with the key (source, git history, a leaked repo) can forge a Flask session cookie with `{"uid": 1, "admin": true}`, which bypasses authentication entirely. Tool: `flask-unsign`.
- **Fix:** load the key from the environment or a secrets manager, rotate it (it's already burned if committed), and scrub it from git history.

### 5. `/upload`: path traversal and missing auth
```python
dest = os.path.join(UPLOAD_DIR, request.form.get("dir", ""), f.filename)
f.save(dest)
db.execute(..., (session["uid"], dest))   # runs AFTER the write
```
- `dir` and `filename` are used raw. `dir=../../app` plus `filename=export.py` overwrites code the admin export runs, which gives RCE.
- `session["uid"]` is read after `f.save()`. An unauthenticated user still writes the file and then gets a 500 (`KeyError`). The write and the DB insert aren't atomic either.
- An absolute `dir` also discards `UPLOAD_DIR` in `os.path.join`.
- Serving uploaded HTML inline gives stored XSS. There's no size limit, so large uploads cause DoS.
- Note that uploading a `.py` file doesn't execute it by itself. It needs the traversal, or the app serving or running it.
- **Fix:**
  - Check auth first.
  - Use `secure_filename` and generate a random server-side name.
  - Drop the user-controlled `dir`.
  - Verify `realpath(dest).startswith(UPLOAD_DIR)`.
  - Allowlist types.
  - Set `MAX_CONTENT_LENGTH`.
  - Serve with `Content-Disposition: attachment`.

### 6. `/files/<id>`: IDOR
- Checks `"uid" in session` but never `owner == session["uid"]`. Any user can walk IDs 1..N and read every file.
- Randomizing IDs only hides the problem. Add the ownership check.
- `fetchone()[0]` on a missing row raises `TypeError` (a 500 and possible stack trace). Handle `None` and return 404.
- The stored `path` is already absolute (`dest`), so the `os.path.join(UPLOAD_DIR, name)` call is inconsistent. Store only the relative or random name.

### 7. `/reset`: account takeover
- **Host header injection:** the link is built from `request.headers['Host']`. Send `Host: evil.com` with the victim's email, and the victim gets a link to the attacker's domain. When they click it, the attacker captures the token and takes over the account.
- **Weak token:** `random` is a Mersenne Twister (not a CSPRNG) and the token is only 8 characters. Use `secrets.token_urlsafe(32)`.
- No expiry, no visible single-use enforcement, and the token is stored in plaintext. Store a hash of it.
- No rate limiting.
- `send_mail` is undefined here (it would raise `NameError`).
- **Fix:** use a configured base URL, not the Host header.

### 8. MD5 passwords
- Fast, unsalted hashing. Hashcat cracks it at billions per second, and rainbow tables and cross-user hash matching work.
- **Fix:** argon2id, bcrypt, or scrypt, with a per-user salt.

### 9. Open redirect
- `redirect(request.args.get("next", "/"))` redirects to any URL after login, which helps phishing.
- **Fix:** allow only relative paths on the same host, or an allowlist.

### 10. Session and platform hardening
- No `SESSION_COOKIE_SECURE`, `HTTPONLY`, or `SAMESITE`.
- No CSRF protection on the POST endpoints.
- No rate limiting or lockout on `/login` and `/reset` (brute force).
- The login error reflects `user` into the response (low impact in JSON). It does **not** leak user existence, because the message is the same for a bad username and a bad password.

### 11. Robustness and DoS
- One shared SQLite connection with `check_same_thread=False` and no locking isn't thread-safe.
- Unhandled crashes (`KeyError`, `TypeError`) return 500s and may leak debug info.
- No upload size limit.

## Suggested attack chains (say these in an interview)
- **Unauthenticated RCE:** `/admin/export?admin=1&fmt=csv;id` (one request).
- **Unauthenticated RCE:** a forged `prefs` pickle cookie.
- **Auth bypass:** a login SQLi UNION payload, or a forged session cookie using the leaked `secret_key`.
- **Write to RCE:** `/upload` path traversal overwrites `export.py`, then hit `/admin/export`.
- **Account takeover:** reset with a poisoned Host header.

## Common misses and mistakes
- Treating "no ownership check" as "IDs are guessable". Fix the authz, not the ID format.
- Claiming user enumeration from a uniform error message.
- Assuming an uploaded `.py` file runs by itself.
- Writing a pickle payload as raw Python source instead of a `__reduce__` gadget.
- Missing Host header injection and the weak token in password reset.
- Not stating that the `/admin/export` auth bypass and command injection chain into unauthenticated RCE.
