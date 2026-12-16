# Code review checklist

Built from the things I've missed in practice exercises (see `CodeReviews/`). Work through it after the first read-through, before writing up findings.

Sections:
- [General web code reviews](#general-web-code-reviews)
- [AWS IAM and serverless](#aws-iam-and-serverless)
- _APIs, etc. to be added later_

---

## General web code reviews

### 1. Find sinks first, then trace backwards
Don't ask "does this endpoint have auth?". Grep for sinks and trace each one back to its source.
- [ ] SQL built with f-strings / `%` / `+` (`execute(f"`), including column names and `ORDER BY`
- [ ] Template engines fed user input as *source* (`render_template_string`, `Template(... + x)`), not as a variable
- [ ] Deserialization: `pickle.loads`, `yaml.load` (non-safe loader), `marshal`, `eval`/`exec`
- [ ] Shell/process: `os.system`, `subprocess(shell=True)`, `os.popen`
- [ ] File access: `open(f"...{x}...")`, `send_file`, anything joining paths
- [ ] Outbound requests with user-controlled URLs (`requests.get(x)`): SSRF
- [ ] Secret/token compares with `==` (use `hmac.compare_digest`)
- [ ] `random` / `time` / `md5` used to generate tokens (need `secrets`)
- [ ] Logging of request bodies, tokens, paths with `?token=`, or raw messages

### 2. Trust boundaries: where does each value come from?
- [ ] **Role / user id / price / `is_admin` read from the request body** (missed 3 times). Authorize only on server-side identity.
- [ ] Mass assignment: loops over user-supplied keys into UPDATE/setattr
- [ ] IDOR: object ids in the URL/body checked against the session user?
- [ ] Authorization on *every* object type (private rooms, admin ops), not just "is logged in"
- [ ] For each chain step, confirm in the code which role/privilege you actually have at that point (a forged token isn't admin if the code hard-codes `role: "user"`)

### 3. Dangerous defaults and config
- [ ] `os.environ.get("X", "default")` for secrets / keys (empty or guessable defaults)
- [ ] No token expiry (`exp`), no replay protection
- [ ] Binding `0.0.0.0`, debug mode, plain HTTP/WS behind a proxy
- [ ] CORS `*` with credentials, missing `Origin` checks, cookie flags (`SameSite`, `Secure`, `HttpOnly`)
- [ ] Size/time limits left off (`max_size=None`, no timeouts, no rate limits, unbounded lists)

### 4. Concurrency and business logic
- [ ] Check-then-act gaps: any `await`, `sleep`, DB call or network call between a check and the update (TOCTOU)
- [ ] Money/quantity fields: negative values, zero, huge values, float rounding
- [ ] Single-use things (coupons, reset tokens, invites): marked used *before* any yield, atomically
- [ ] Remember one connection is often sequential; races need several concurrent connections/requests

### 5. Authentication and sessions
- [ ] Non-constant-time compares, uniform error messages (user enumeration), uniform timing
- [ ] Password hashing: fast hash (SHA-256/MD5) vs bcrypt/argon2
- [ ] Reset flow: CSPRNG token, expiry, single use, Host-header poisoning in reset links
- [ ] Tokens in URLs/query strings (end up in logs, history, Referer)
- [ ] Cookie-authenticated endpoints: CSRF / CSWSH protection?

### 6. Errors and logging
- [ ] `repr(e)` / stack traces / SQL errors returned to the client (CWE-209)
- [ ] Secrets, tokens, passwords, raw payloads written to logs
- [ ] Exceptions that abort a loop and skip cleanup (broadcast loops, resource release, `finally`)

### 7. WebSockets (ws:// and wss://)
- [ ] **Origin check in the handshake.** WebSockets are not covered by CORS; a missing check allows Cross-Site WebSocket Hijacking when auth is by cookie (`origins=[...]` in `websockets.serve`)
- [ ] Cookie flags: `SameSite=Lax/Strict`; remember sibling subdomains are same-site
- [ ] Auth happens at the handshake *and* per message: are privileged ops (`admin`, private rooms) re-authorized on each frame?
- [ ] Token passed in the URL query string (logged by app, proxy, browser history); prefer a first message or `Sec-WebSocket-Protocol`
- [ ] Message dispatch (`op` / `type` / `action`): treat every field in the frame as untrusted, including `role`, `room`, `user`
- [ ] Authorization on rooms/channels/topics: join, publish and history reads each checked
- [ ] Frame contents relayed to other clients: stored XSS if rendered as HTML
- [ ] Limits: `max_size`, `max_queue`, ping/keepalive, per-connection rate limits, connection caps per IP/user
- [ ] Broadcast loops: sequential `await send` (slow client blocks all), unhandled `ConnectionClosed`, members never removed (use `finally`)
- [ ] Per-connection handlers are sequential, but several connections interleave at every `await`: races need many connections
- [ ] Error replies to the client (`repr(e)`), and logging of raw frames
- [ ] Plain `ws://` exposed directly (proxy bypass), binding `0.0.0.0`
- [ ] Binary/serialized frames: pickle, msgpack with extensions, unchecked base64

### 8. Writing it up (interview habits)
- [ ] For each finding: CWE, who can reach it (unauthenticated / any user / admin), severity
- [ ] **Exact payload**, not a description (e.g. a pickle needs a class with `__reduce__`, base64-encoded; traversal vs. command injection are different)
- [ ] Note limits on the exploit (forced suffix like `.log`, sequential processing, browser SameSite rules)
- [ ] **State the chain** in one sentence (e.g. "SQLi leaks reset token, so account takeover")
- [ ] **Rank** the findings; say what you'd fix first and why
- [ ] State impact assumptions when severity depends on context ("balance matters if it buys something real")
- [ ] Give the fix for each, not just the problem
- [ ] For every finding, one line each: **what the attacker gets** and **who can reach it** (a bare "SSRF" or "logging" is not a finding); rank, then chain

### Quick payload reference
| Class | Probe | Exploit |
|---|---|---|
| SSTI (Jinja2) | `{{7*7}}` -> `49` | `{{cycler.__init__.__globals__.os.popen('id').read()}}` |
| Pickle | n/a | `class P: __reduce__ = lambda s: (os.system, ("id",))`, then `base64(pickle.dumps(P()))` |
| PyYAML | n/a | `!!python/object/apply:os.system ["id"]` |
| Path traversal | `../` | `../../var/log/nginx/access` (account for forced suffixes) |
| SSRF | `http://127.0.0.1:PORT` | `http://169.254.169.254/latest/meta-data/` (`requests` doesn't support `file://`) |
| SSRF in Lambda (`urllib`, supports `file://`) | n/a | `file:///proc/self/environ` -> `AWS_ACCESS_KEY_ID/SECRET/SESSION_TOKEN`, then use them off-AWS (169.254.169.254 is EC2, not Lambda) |
| PartiQL (DynamoDB) injection | `'` -> error | `x' OR owner<>'x` (no `--` comments); often plain IDOR is enough |
| CSWSH | missing `Origin` check | page JS: `new WebSocket("wss://target/ws")` sends the victim's cookies |

---

## AWS IAM and serverless

Built from exercise #04 (`CodeReviews/aws_iam_04.py`). Read the policy documents as an attacker holding each principal, then read the code as the Lambda's own role.

### 1. Privilege escalation primitives (look for these on `Resource: "*"`)
- [ ] `iam:PassRole` + `lambda:CreateFunction` + `lambda:InvokeFunction` (run code as any role the service can assume); also `ec2:RunInstances`, `cloudformation:CreateStack`, `glue`, `sagemaker` with PassRole
- [ ] `lambda:UpdateFunctionCode` / `UpdateFunctionConfiguration` on `*` (hijack a privileged function or change its env vars)
- [ ] `iam:AttachUserPolicy` / `AttachRolePolicy` / `PutUserPolicy` / `PutRolePolicy` (self-attach admin)
- [ ] `iam:CreatePolicyVersion` (+ `SetDefaultPolicyVersion`) (rewrite a customer-managed policy)
- [ ] `iam:CreateAccessKey` / `CreateLoginProfile` / `UpdateLoginProfile` (take over another user)
- [ ] `iam:CreateRole` + `AttachRolePolicy` (mint an admin role), `iam:UpdateAssumeRolePolicy` (change who can assume a role)
- [ ] `iam:TagUser` / `TagRole` when authorization depends on tags (ABAC)
- [ ] `sts:AssumeRole` on `*`: which roles trust the caller?

### 2. Trust policies
- [ ] Cross-account principal is `:root` with **no ExternalId** (confused deputy)
- [ ] GitHub OIDC `sub` with wildcards (`repo:org/*`): pin the repo and ref/environment; require the `aud` condition
- [ ] Trust to an entire account instead of a specific role
- [ ] Break-glass roles: MFA, source-IP, and alerting conditions

### 3. Policy language traps
- [ ] `Allow` + `NotAction` (allows everything else), `NotResource`
- [ ] `BoolIfExists` / `...IfExists` conditions pass when the key is absent (`aws:MultiFactorAuthPresent` is absent for long-term keys)
- [ ] Wildcards match `/`: `arn:aws:s3:::*` matches every object, `dev-*` name prefixes match other accounts' buckets (S3 names are global)
- [ ] `Describe*`, `Get*`, `List*` are broader than they look (`iam:GetAccountAuthorizationDetails`, `ec2:DescribeInstanceAttribute` user data, `s3:GetBucket*`)
- [ ] Missing `Deny` guardrails, permissions boundaries, SCPs; resource-based vs identity-based policy gaps

### 4. Lambda / broker code (confused deputy)
- [ ] The function acts with *its* role, not the caller's: every request field that reaches an AWS API call is a privilege boundary
- [ ] Identity read from the event (`requestContext`): can the function be **invoked directly** (`lambda:InvokeFunction`), bypassing API Gateway?
- [ ] Authorization flags or role names read from the **request body** (`force`, `role`, `user`, `actions`)
- [ ] Denylist checks on identifiers (`"Admin" in arn`): find the bypass (`IAMFullAccess`), prefer an exact allowlist
- [ ] Fail-open defaults (`role or ADMIN_ROLE_ARN`)
- [ ] `sts:AssumeRole` without a session `Policy`, `SourceIdentity`, or sensible `DurationSeconds`
- [ ] `put_bucket_policy` replaces the whole policy; grants need expiry/conditions and a cleanup path
- [ ] State in global/in-memory variables (per container, lost on cold start); one invocation per container, so look for lost state, not threads
- [ ] ARNs/identities derived with `split("/")[-1]` (session names are caller-controlled for assumed roles)
- [ ] Credentials, access keys, session tokens in logs; `repr(e)` returned to the client

### 5. IaC: SAM / CloudFormation templates (exercise #05)
Three questions: what is reachable with no credentials, what can each role do if its code is exploited, who can change what gets deployed.
- [ ] `Auth: Authorizer: NONE`, `FunctionUrlConfig: AuthType NONE`, `Principal: '*'` on S3/SQS/SNS policies (no `aws:SourceArn`/`SourceAccount` condition)
- [ ] Execution roles with `Action: service:*` / `Resource: '*'` or managed `AdministratorAccess`; which function reads untrusted input (SQS, webhook) while holding the strongest role?
- [ ] Parameters with secret `Default:` values and no `NoEcho`; secrets in `Outputs`/`Export`, in Lambda env vars, or `{{resolve:ssm:}}` (plaintext)
- [ ] S3: ACL `PublicRead`, `PublicAccessBlock` false, anonymous `PutObject` (stored XSS, overwrite), no `aws:SecureTransport`, no versioning/logging
- [ ] Third-party or unpinned Lambda layers and images (supply chain); `LATEST`
- [ ] API Gateway: `DataTraceEnabled` logs headers/bodies; API keys are not auth; no throttling or usage plan; global `Timeout`/`MemorySize` (denial of wallet)
- [ ] Authorizer: validates the token for real? cached policy scope, TTL, `==` compare
- [ ] Missing `DeletionPolicy`/`UpdateReplacePolicy`, PITR, SSE-KMS, DLQ, permissions boundary
- [ ] CORS wildcard is low severity with bearer headers; do not call it CSRF

### 6. CI/CD pipelines (GitHub Actions deploying IaC)
- [ ] `pull_request_target` (or `workflow_run`) that checks out the PR head: untrusted code with secrets/OIDC ("pwn request")
- [ ] `${{ github.event.* }}` / `head_ref` / `inputs.*` interpolated in `run:` (script injection); pass via `env:` and quote
- [ ] `--no-confirm-changeset` with `CAPABILITY_NAMED_IAM`/`AUTO_EXPAND`; no protected `environment:` with reviewers; prod deploy on PR events
- [ ] Actions on `@main` or tags instead of commit SHAs; workflow-level `permissions` (`contents: write`, `id-token: write`)
- [ ] Secrets expanded into command lines; leftover long-lived AWS keys in repo secrets
- [ ] The OIDC role's trust `sub` and its permissions (see section 2): chain pipeline to IAM

### 7. CDN + Function URL + DynamoDB (exercise #06)
- [ ] Origin lockdown: is there a check that the request came from CloudFront, and can it be bypassed (fallback conditions like `or via`, default/guessable secret, `!=` compare)? Prefer OAC with `AWS_IAM` on the Function URL
- [ ] Anything CloudFront-derived (`cloudfront-viewer-country`, `x-forwarded-for`, `x-forwarded-host`) is only trusted if the origin is unreachable directly; the first XFF entry is client-controlled
- [ ] Cache: `Cache-Control: public` on per-user or error responses; cache policy keys that omit `Authorization`/query strings/cookies (cross-user leak, poisoning, cache deception); reflected `Host`/XFH in cached bodies. Scope to what's actually cached: CloudFront's default *cached methods* are GET/HEAD only even when more methods are *allowed* — a `Cache-Control` header on a POST/PUT/DELETE response is usually dead weight, don't flag it as a leak without confirming the behavior caches that method
- [ ] Calls to the CDN API (`CreateInvalidation`): attacker-chosen `dist`/`paths`, `/*`, one invalidation per write (cost, limits); role with `cloudfront:*` on `*`. Remember what the call actually does: it purges edge cache, nothing else — don't expect it to touch application data, verify via the console's Invalidations tab or an `x-cache` Hit->Miss flip
- [ ] JWT: `verify_signature: False`, missing `algorithms=`, `aud`/`iss`/`exp` unchecked; `role` taken from claims you did not verify. Trace *which* claims the code actually reads — a claim you put in a forged token (e.g. `"country"`) is meaningless if the handler instead reads a CDN-set header (`cloudfront-viewer-country`) for that same decision
- [ ] DynamoDB: PartiQL via f-strings; `get_item`/`update_item` with no owner check (IDOR); `put_item` without `ConditionExpression` (overwrite by client `id`), client-chosen `owner`, mass assignment of the whole body; unbounded scans
- [ ] Error handlers returning `repr(e)` or the whole `event` (leaks injected origin secrets); logging the whole event (bearer tokens)
- [ ] SSRF reading the function's own credentials (`file:///proc/self/environ`); then ask what the role can do from outside AWS
- [ ] Control-flow fallthrough: an `if` that checks authorization but has **no `else`** falls through to whatever comes next (often a generic 404/catch-all), which masks an authz failure as "not found" and can silently inherit into a later branch
- [ ] Inconsistent body decoding across handlers in the same function (one path checks `isBase64Encoded`, another doesn't): a reliability bug on its own, but the general pattern (one code path validates/decodes, a sibling path doesn't) is how filter/validation bypasses happen elsewhere
- [ ] Detection angle: which of these show up in CloudTrail (data events on) / GuardDuty / Inspector, and which are app-log only?

### 8. Writing it up for IAM reviews
- [ ] Name the technique (for example "PassRole + CreateFunction + Invoke") and the end state (admin, takeover of user X)
- [ ] State **reachability**: which principal can call which API, and via which path (gateway vs direct invoke)
- [ ] Give the exact call sequence, in order
- [ ] Fix in terms of IAM: scoped resources, conditions (`iam:PassedToService`, ExternalId, `aud`/`sub`), permissions boundary, SCP
