# Code review #06: Lambda Function URL behind CloudFront + DynamoDB (answer key)

Snippet: [lambda_cloudfront_06.py](lambda_cloudfront_06.py), lab: [lambda_cloudfront_06_aws_lab.md](lambda_cloudfront_06_aws_lab.md)

Setup: CloudFront -> Lambda Function URL (AuthType NONE). The only "lock" on the origin is an `X-Origin-Verify` header. Cache policy is CachingOptimized (query strings and `Authorization` are **not** in the cache key). The role has `dynamodb:*` and `cloudfront:*` on `*`.

## Findings, ordered by priority

| # | Where | Vulnerability | CWE / technique | Who can reach it | Severity |
|---|---|---|---|---|---|
| 1 | `whoami` | `verify_signature: False`: any self-made JWT is accepted, including `role: admin` | 347, 287 | Anyone | Critical |
| 2 | `/api/preview` | SSRF via `urlopen`, which accepts `file://`. `file:///proc/self/environ` returns the role's `AWS_ACCESS_KEY_ID/SECRET/SESSION_TOKEN`, usable from the attacker's machine with `dynamodb:*` + `cloudfront:*` on `*` | 918, 522, 269 | Anyone (chains with #1) | Critical |
| 3 | handler guard | `... and not headers.get("via")`: send `Via: x` straight to the Function URL and the origin check is skipped. Default secret `cf-origin` is also guessable, and `!=` is not constant-time | 290, 1188, 798 | Anyone who knows the Function URL | High |
| 4 | `GET /api/notes` | PartiQL injection in `owner` (`x' OR owner<>'x`), plus `owner` from the query string is a plain IDOR (no need for injection) | 943, 639 | Any user (anyone, via #1) | High |
| 5 | `GET /api/notes/{id}` and `POST /api/notes` | No owner check on `get_item`; `put_item` has no `ConditionExpression`, so a client-supplied `id` overwrites any note, and a client-supplied `owner` plants notes on a victim. Whole body is mass-assigned (arbitrary attributes, no size limit) | 639, 915, 862 | Any user | High |
| 6 | `/api/admin/invalidate` | Authorization = `country == "US"` read from `cloudfront-viewer-country` (a CloudFront-set GeoIP header, **not** the JWT — the easier bypass is `role: admin` in the forged token); `dist` query param invalidates **any** distribution (confused deputy with `cloudfront:*` on `*`); `/*` default path; and when the check fails there's no `else`, so it silently falls through to the generic 404 instead of a 403 (masks the authz failure, and a future route added below this block would inherit it) | 285, 290, 441, 770, 705 | Any user via forged `role:admin` (#1); US-geolocated users for free | High |
| 7 | `resp` + cache policy on GET endpoints | `Cache-Control: public, max-age=300` on `GET /api/notes` and `/api/notes/{id}` responses. CachingOptimized ignores query strings and `Authorization`, so `?owner=victim` or one user's `/api/notes` is served to everyone from cache (cache deception/poisoning). Does **not** apply to the POST endpoints — CloudFront's default cached-methods set is GET/HEAD only, so POST responses (including `/api/admin/invalidate`'s) are never stored regardless of this header | 524, 525, 349 | Any user | High |
| 8 | `except` block | `repr(e)` **and the full `event`** returned to the client. Via CloudFront the event includes the `X-Origin-Verify` secret and the caller's headers; any malformed body triggers it (`KeyError`, bad JSON) | 209, 200 | Anyone | High |
| 9 | `log.info("event: ...")` | Whole event logged: bearer JWTs, origin secret, request bodies. Anyone with log read gets replayable tokens | 532, 312 | Anyone with CloudWatch Logs access | Medium |
| 10 | Role policy | `dynamodb:*` and `cloudfront:*` on `*` turns every bug above into account-wide impact | 250, 269 | n/a (amplifier) | Medium |
| 11 | `ip` from `x-forwarded-for` | First XFF entry is client-controlled (CloudFront appends); stored/logged IP and country are forgeable, which poisons forensics | 348, 117 | Anyone | Medium |
| 12 | `/login-redirect` | Open redirect via `next` | 601 | Phishing target | Low |
| 13 | 404 body | `x-forwarded-host`/`host` reflected into a cached response (link/cache poisoning) | 644, 525 | Anyone | Low |
| 14 | CORS headers | `*` with `Allow-Credentials: true` is invalid (browsers ignore it) and auth is a bearer header, not cookies, so low impact, but it's sloppy | 942 | n/a | Low |
| 15 | Misc | Every write calls `CreateInvalidation` (cost/DoS amplification, limits); `CallerReference=time.time()` can collide; unbounded PartiQL scan, no pagination; no rate limiting; `jwt.decode` without `algorithms`; stores raw IPs without TTL | 400, 770, 359 | Anyone | Low |
| 16 | `/api/preview`, `/api/admin/invalidate` | Neither checks `event.get("isBase64Encoded")` before `json.loads`, unlike `/webhook` and `POST /api/notes` which do. Any client sending the body without `Content-Type: application/json` (e.g. `curl -d`, which defaults to form-urlencoded) gets base64-encoded by the Function URL, these two handlers choke on it and 500. Inconsistent decoding across handlers in the same function is the kind of gap that elsewhere enables validation/filter bypass (one path checks the decoded body, another acts on the raw one) | 20, 697 | Anyone (reliability bug here; a general validation-bypass pattern to watch for) | Low |

## Chains worth remembering

- **Full takeover:** #1 (forge admin JWT) -> #2 (`file:///proc/self/environ`) -> use the keys from your own laptop -> `dynamodb scan`, `cloudfront create-invalidation` on any distribution, and so on. GuardDuty is the one tool with a real chance of noticing the last step.
- **Secret leak to origin bypass:** malformed request through CloudFront -> 500 with `event` -> read `x-origin-verify` (#8) -> hit the Function URL directly (#3, though `Via` makes the secret unnecessary) -> spoof `cloudfront-viewer-country: US` (#6) -> skip WAF/CloudFront logging.
- **Cache leak:** victim loads `/api/notes`; an attacker requests the same cache key and receives it (#7). No injection needed.

## Notes on your answers

- **JWT** and **PartiQL injection**: correct. Be precise: it's PartiQL (a NoSQL dialect), no comments, so the payload is `x' OR owner<>'x`, not `' OR 1=1--`. And note that you don't need injection at all, `?owner=victim` already works.
- **Logging the event**: right instinct; the point is *what's in it* (bearer tokens, origin secret) and that anyone with log access can replay them.
- **`put_item` XSS**: not really. The response is `application/json`, so nothing executes here. Stored data could become XSS in a *consumer* that renders it, but the real bugs in that call are no `ConditionExpression` (overwrite by `id`), attacker-chosen `owner`, and mass assignment.
- **SSRF**: found it, but the impact line is the point: `file://` + `/proc/self/environ` gives you the Lambda role credentials (`http://169.254.169.254` doesn't work in Lambda, that's an EC2 thing). Always say *what the attacker gets*.
- **Admin invalidate**: right that the `country` check is weak; the stronger points are that the header is spoofable and that `dist` is attacker-chosen.
- **CORS + XFF**: CORS `*` doesn't let attackers "call their own URLs" (they can already do that with curl; CORS only governs browsers reading responses) and is mostly harmless here. XFF is only meaningful as an IP-spoofing issue.

## Missed this time (patterns to add to your checklist)

1. **Is the origin locked down?** Look for an "is this coming from the CDN" check and try to bypass it (here the `Via` fallback). Anything CloudFront-derived (country, XFF) is only trustworthy if the origin can't be reached directly.
2. **CDN cache rules vs. the response**: public `Cache-Control` + a cache key that ignores `Authorization`/query string = cross-user leak.
3. **IDOR on single-item reads/writes** (`get_item`, overwrite with client-chosen `id`/`owner`).
4. **Error handlers that return the event**, and what's *in* the event (injected secrets).
5. **IAM scope of the execution role** (`*` actions and resources) as an amplifier.
6. **Impact statements**: for each finding, name what the attacker gets and who can reach it.

## Verified in the lab (this run)

- **#3 origin bypass:** hitting the Function URL directly with `-H "Via: 1.1 anything"` (no `X-Origin-Verify`) skipped the 403 and reached the handler — confirmed by the next error being a `jwt` `DecodeError`, not `"direct access not allowed"`.
- **#16 base64 inconsistency:** `curl -d` (no explicit `Content-Type`) against `/api/preview` and `/api/admin/invalidate` both produced `JSONDecodeError('Expecting value: line 1 column 1 (char 0)')`; adding `-H "Content-Type: application/json"` fixed both. `POST /api/notes` did not need it (it has the `isBase64Encoded` check).
- **#6 admin invalidate:** confirmed `country` comes from the CloudFront-set `cloudfront-viewer-country` header (showed `SG` for a Singapore-based tester, not the `"country": "US"` claim put in a self-signed JWT, which is never read). Bypassed with a token carrying `"role": "admin"` instead — got a `200` with `{"invalidated": [...]}`. A gotcha hit along the way: testing with the stock jwt.io example token (`sub: "1234567890"`, no `role` claim) silently saves/queries under a different `owner`, which looks like a missing write rather than an auth bug — forge your own claims deliberately for each test rather than reusing a cached token from a different test.
- **Scope note:** `CreateInvalidation` only purges the CDN cache; it does not touch DynamoDB. Confirming impact needs either the CloudFront console's Invalidations tab, an `x-cache` header flip (Hit -> Miss) on a cached GET, or (for the confused-deputy angle) a second throwaway distribution to invalidate cross-tenant.

## Detection mapping (for the lab)

| Finding | Where it would show up |
|---|---|
| #2 then using the creds elsewhere | CloudTrail (`sourceIPAddress` not Lambda, `userAgent` aws-cli), GuardDuty credential-exfiltration-style findings (can take a while, verify in your run) |
| #6 | CloudTrail management event `CreateInvalidation` with an unexpected `distributionId` |
| #4, #5 | CloudTrail DynamoDB data events (`ExecuteStatement`, `GetItem`, `PutItem`), if enabled |
| #3 | CloudFront logs show no matching request for a Lambda invocation; Access Analyzer flags the public URL |
| #1, #7, #8 | App logs / CloudFront `x-edge-result-type` only. No AWS-native detector will see them |
| Inspector | #1 (code scan: unverified JWT), #4 (injection pattern), #2 (SSRF-ish), dependency CVEs |
