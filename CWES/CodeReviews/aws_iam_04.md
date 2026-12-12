# Code review #04: AWS IAM self-service access broker (answer key)

Snippet: [aws_iam_04.py](aws_iam_04.py)

Setup: a Lambda behind API Gateway (IAM auth) lets developers request temporary S3 access and lets team leads approve. A vendor account (`999999999999`) scans nightly via `VendorScanner`; CI/CD uses `DeployRole`. The Lambda's own execution role is powerful (IAM writes, `sts:AssumeRole`, `s3:PutBucketPolicy`), and every handler acts with *its* privileges, not the caller's (confused deputy, CWE-441).

**Reachability note:** `DEVELOPER_POLICY` only allows `execute-api:Invoke` on `POST /access`, so through API Gateway developers reach only `/access`. But it also grants `lambda:InvokeFunction` on `*`, so a developer can invoke the broker **directly** with any `path` and a forged `requestContext`, which makes every handler reachable and the identity attacker-chosen.

## Findings, ordered by priority

| # | Where | Vulnerability | CWE / technique | Who can reach it | Severity |
|---|---|---|---|---|---|
| 1 | `DEVELOPER_POLICY` | `iam:PassRole *` + `lambda:CreateFunction` + `lambda:InvokeFunction`, and `lambda:UpdateFunctionCode *` | PassRole + Lambda privesc, 269 | Any developer | Critical |
| 2 | `rotate_key` | Attacker-supplied `user`; creates keys for any IAM user | 639, 441, 269 | Anyone who can invoke | Critical |
| 3 | `approve` + `request_access` + `grant` | `force` flag, attacker-chosen `role`, default role is BreakGlassAdmin | 285, 1188, 269 | Anyone who can invoke | Critical |
| 4 | `DEPLOY_ROLE_TRUST` + `DEPLOY_ROLE_POLICY` | Any `acme-corp` repo can assume a role that can write IAM | 269, 285 | Any org repo / workflow | Critical |
| 5 | `attach_managed` | Substring denylist (`"Admin" in arn`) bypassed by `IAMFullAccess` | 183, 269 | Anyone who can invoke | High |
| 6 | `TEAM_LEAD_POLICY` | Four IAM privesc primitives on `*` | 269 | Team leads | High |
| 7 | `caller` / `is_approver` | Identity read from the event; direct invoke spoofs it | 290, 346 | Any developer | High |
| 8 | `grant`, `rotate_key`, handler | Creds and long-term keys in logs; `repr(e)` to client | 532, 209 | Anyone with log read / any caller | High |
| 9 | `VENDOR_SCANNER_*` | No ExternalId, `GetObject` on every object, broad IAM read | 441, 732 | Vendor and its other tenants | High |
| 10 | `TEAM_LEAD_POLICY` | `BoolIfExists` MFA condition passes when the key is absent | 287 | Team lead with access keys | Medium |
| 11 | `bucket_policy_for` / `grant` | Unrestricted `actions`, whole-policy overwrite, no expiry, mismatched principal | 732, 269 | Requester | Medium |
| 12 | `grant` | Not bound to requester, ms-timestamp IDs, no session policy | 639, 330 | Any caller | Medium |
| 13 | `DEVELOPER_POLICY` | `NotAction` + `dev-*` name scoping (S3 names are global) | 732 | Developers | Low |
| 14 | `PENDING`, ids, `approve` | Per-container state, ID collisions, self-approval, no team scoping | 362, 841 | Any caller | Low |

## Details

### 1. `DEVELOPER_POLICY`: developer to admin
```json
{"Action": ["lambda:CreateFunction", "lambda:InvokeFunction", "lambda:UpdateFunctionCode"], "Resource": "*"}
{"Action": "iam:PassRole", "Resource": "*"}
```
- **PassRole + CreateFunction + Invoke:** create a Lambda with any role that trusts `lambda.amazonaws.com` (for example the broker's own execution role), invoke it, and run code as that role.
- **`UpdateFunctionCode *`:** overwrite the **broker's code** (or any privileged Lambda). It then runs as the broker role, which can create keys, attach policies, and assume BreakGlassAdmin. Exfiltrate that role's creds from the environment.
- **Fix:** scope `PassRole` to named roles with `iam:PassedToService`, scope Lambda actions to a resource prefix, and use a permissions boundary and SCP.

### 2. `rotate_key`: takeover of any IAM user
```python
user = body.get("user") or caller(event).split("/")[-1]
... delete_access_key for every key ...
key = iam.create_access_key(UserName=user)["AccessKey"]
```
- **Exploit:** `{"user": "<admin-user>"}` returns the new `AccessKeyId` and `SecretAccessKey` of that user. It's one request, the keys are permanent, and no approval is needed.
- **Also:** it deletes all existing keys first, which locks out CI and service accounts, and a failure after the delete leaves the user with no keys. It logs the secret (line 180).
- **Fix:** only rotate the caller's own keys, create the new key first and delete the old one later, and never log the secret.

### 3. `approve` + `request_access` + `grant`: admin in three calls
```python
if not is_approver(caller(event)) and not body.get("force"):   # force bypasses the check
role_arn = req["role"] or ADMIN_ROLE_ARN                      # fail-open default: BreakGlassAdmin
```
- **Exploit:** `/access {"bucket":"prod-secrets","actions":["s3:*"],"hours":12}` (no `role`), then `/approve {"request_id":"...","force":true}`, then `/grant {"request_id":"..."}`. The response carries BreakGlassAdmin session creds.
- `role` and `actions` come straight from the request body, so an attacker can also pick any assumable role ARN.
- Nuance: `is_approver` runs before `force`, so for assumed-role callers whose session name isn't an IAM user it raises `NoSuchEntity` (a 500). IAM-user callers (or a forged identity, see #7) reach `force`.
- **Fix:** remove `force`, make the role an allowlist keyed to the bucket, default to deny, and check the approver in a trusted store.

### 4. `DEPLOY_ROLE_*`: any repo in the org to admin
- **Trust:** `StringLike sub: repo:acme-corp/*` matches **any repo, branch, PR, or environment** in the org. There's no `aud` condition either.
- **Policy:** `iam:PutRolePolicy *` lets the role put an inline `*:*` policy on itself, and `iam:CreateRole` + `iam:AttachRolePolicy` lets it mint a new admin role. `lambda:*` and `cloudformation:*` also allow code or CFN-based privesc and edits to the broker's config (`ADMIN_ROLE_ARN`, `APPROVER_TAG`).
- **Fix:** pin `sub` to one repo and `ref:refs/heads/main` (or an environment), add `aud = sts.amazonaws.com`, and use a permissions boundary and scoped IAM actions.

### 5. `attach_managed`: denylist bypass
- `if "Admin" in arn` blocks only that substring. `arn:aws:iam::aws:policy/IAMFullAccess` passes, and `iam:*` then lets you attach `AdministratorAccess` directly, tag yourself `team-lead`, or mint keys.
- `PowerUserAccess`, `AmazonS3FullAccess` (reads every bucket), and customer-managed policies pass too.
- There's no approval and no expiry. For assumed-role callers the target user is derived from the session name via `split("/")[-1]`.
- **Fix:** an exact-ARN allowlist, an approval flow with expiry, permissions boundaries on users, and an SCP.

### 6. `TEAM_LEAD_POLICY`: four privesc primitives
- `iam:AttachUserPolicy *`: attach `AdministratorAccess` to yourself.
- `iam:CreatePolicyVersion` (+ `SetDefaultPolicyVersion`) `*`: rewrite any customer-managed policy to `*:*`.
- `iam:CreateAccessKey *`: mint keys for any user, including admins.
- `iam:DetachUserPolicy *`: remove guardrails or deny policies from others.
- A team lead is effectively an admin. **Fix:** scope each action to specific resources and add a permissions boundary.

### 7. Identity spoofing by direct invoke
- `caller()` trusts `event["requestContext"]["identity"]["userArn"]`, which API Gateway fills in. `lambda:InvokeFunction *` lets any developer call the function directly with a forged `userArn` of a team lead, so `is_approver` passes legitimately.
- `is_approver` itself has two more issues: it checks the tag **key only** (`team-lead: false` counts), and for assumed-role ARNs `split("/")[-1]` is the *session name*, which a caller can often choose.
- **Fix:** scope `InvokeFunction` to the API Gateway service principal (resource policy), and use a trusted identity source.

### 8. Logging and error leaks
- Line 163 logs full creds (secret key and session token). Line 180 logs a new **long-term** access key that never expires. Line 131 logs the request.
- `repr(e)` returned to the client leaks ARNs, account IDs, and role names (CWE-209).
- Anyone with CloudWatch Logs read effectively has admin.
- **Fix:** never log secrets, return a generic error, and keep details in server logs only.

### 9. `VENDOR_SCANNER_*`
- **Trust:** the principal is `arn:aws:iam::999999999999:root` with no `sts:ExternalId` condition. Any principal in that account (or another tenant of the vendor) can assume the role (confused deputy).
- **Policy:** `s3:GetObject` on `arn:aws:s3:::*` matches every object in every bucket (the IAM wildcard matches `/`). `iam:Get*` includes `iam:GetAccountAuthorizationDetails` (a full IAM dump). `ec2:Describe*` includes `DescribeInstanceAttribute` (user data, often secrets).
- **Fix:** require an ExternalId, trust a specific vendor role, and scope the S3 read to named buckets.

### 10. MFA condition
- `"BoolIfExists": {"aws:MultiFactorAuthPresent": "true"}` evaluates **true when the key is absent**, which is the case for long-term access keys. The MFA gate doesn't apply to them, and keys can be minted via #2 or #6.
- `Resource: *` also lets team leads assume any role that trusts them.
- **Fix:** `Bool` (not `BoolIfExists`) with `"true"`, or a `Deny` with `BoolIfExists: false`.

### 11. `bucket_policy_for` / `grant`
- `actions` is attacker-controlled (`["s3:*"]`, `["s3:PutBucketPolicy"]`).
- The JSON is built by string formatting. The `bucket` injection is blocked only because botocore validates bucket names in `put_bucket_policy`. Use `json.dumps(dict)`.
- `put_bucket_policy` **replaces the entire policy** (wipes deny-non-TLS, other grants).
- No `Condition` or expiry, so "temporary" access is permanent in the bucket policy.
- The policy principal is the requester, but the creds are for `role`.

### 12. `grant` binding
- The caller is never compared to `req["user"]`. IDs are `int(time.time() * 1000)` (guessable, and collisions overwrite a pending request), so anyone can collect another user's approved creds.
- `assume_role` has no session `Policy`, so the requested bucket and actions don't limit the creds. Set `SourceIdentity` for attribution.

### 13. `dev-*` and `NotAction`
- `NotAction` with `Allow` is a footgun. Here the resource limits it to S3 on `arn:aws:s3:::dev-*`, which grants `s3:*` including `PutBucketPolicy`.
- S3 bucket names are global, so `dev-*` also matches a bucket in another account, which gives an exfiltration channel. Scope by account or tag.

### 14. State and logic
- `PENDING` is per-container memory. Lambda runs one invocation per container, so there's no classic race, but approvals and grants can land on different containers (lost state, 404/`KeyError`).
- `grant` checks `approved`, makes slow calls, then deletes the request. Against a shared store that is a TOCTOU, so use a conditional write.
- No self-approval block, and no check that the approver leads the requester's team or bucket.
- `hours` is unbounded or negative and `int()` can raise.

## Suggested attack chains (say these in an interview)
1. Developer: `PassRole *` + `lambda:CreateFunction`/`InvokeFunction` gives code execution as a privileged role. Or `UpdateFunctionCode *` overwrites the broker, which gives admin.
2. Developer: `/access` (no role), `/approve` with `force:true`, `/grant` gives BreakGlassAdmin creds.
3. Any caller: `/rotate {"user": admin}` gives permanent admin keys.
4. Developer: `/attach IAMFullAccess` gives `iam:*`, then attach `AdministratorAccess` or tag self `team-lead`.
5. Developer: direct invoke with a forged `userArn` of a team lead passes `is_approver`.
6. Any `acme-corp` repo's workflow: assume `DeployRole`, then `iam:PutRolePolicy` on itself gives admin.
7. Anyone with CloudWatch read: copy creds and long-term keys from the logs.
8. Vendor compromise or another tenant: assume `VendorScanner` and read every S3 object.

## Common misses and mistakes (second-half answers)
- Missing the `force` flag in `approve`, an authorization input from the request body. (The same pattern was caught in `request_access`.)
- Treating `"Admin" in arn` as a safe check. Denylists on identifiers are almost always bypassable.
- Calling `bucket_policy_for` safe without checking what `put_bucket_policy` replaces, whether it expires, and who controls `actions`.
- Assuming an attacker must fake tags, instead of asking where identity comes from and whether the function is invokable directly.
- Looking for a race in a Lambda without checking the runtime model (one invocation per container, per-container state).
- Not naming the default role in `grant` (fail-open default to BreakGlassAdmin).
- First-half (policy document) answers were not graded here.
