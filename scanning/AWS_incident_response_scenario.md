# AWS Security Engineer Interview: Incident Response Scenario

Format: staged incident, candidate responds at each stage, then debrief.

---

## Stage 1: The page (02:14 UTC)

Mid-size SaaS, ~40 accounts in an AWS Organization (prod, dev, log-archive, security-tooling).

- **GuardDuty (prod, High):** `UnauthorizedAccess:IAMUser/InstanceCredentialExfiltration.OutsideAWS`. Credentials for `app-backend-ec2-role` (attached to a public-facing web app instance) used from an external VPS IP in an unexpected country. First seen 01:52.
- **CloudWatch:** spike in `ListBuckets` / `GetObject` from the same role.
- **Context:** app behind an ALB, older Node.js, **IMDSv1**, org-wide CloudTrail to the log-archive account, role permissions unknown.

### Candidate answer (summary)
Deny-all inline policy, "deactivate the access key", hypothesis of RCE/rev shell then IMDS theft, then scope blast radius.

### Feedback
- Good: attacker-minded hypothesis, correct phase ordering, scoping instinct.
- **SSRF to IMDSv1** is the more likely vector than RCE (no code execution needed).
- **Roles have no access keys.** Use IAM "Revoke active sessions" (`AWSRevokeOlderSessions`, deny conditioned on `aws:TokenIssueTime`).
- Blanket deny-all causes a self-inflicted outage and **doesn't remove the attacker**: they can re-fetch creds from IMDS. Isolate the instance (quarantine SG, remove from target group).
- **Preserve evidence first:** EBS snapshot, memory capture, don't stop/terminate, tag as under investigation.
- Missed **role chaining** (`sts:AssumeRole`, `iam:PassRole`).
- Scope via CloudTrail filtered on session/access key ID, not just role name.

---

## Stage 2: Escalation (02:41 UTC)

- ALB returning 5xx (the deny-all broke the app). VP asks "can we turn it back on?"
- CloudTrail (Athena, by session ID):
  - 01:52 `ListBuckets`
  - 01:55-02:09 `GetObject` on `customer-uploads-prod`, ~14k objects, ~38 GB (data events enabled here)
  - **01:58 `sts:AssumeRole` into `deploy-artifacts-role` in dev (success)**
- Role policy: `s3:*` on `*`, `sts:AssumeRole` on `arn:aws:iam::*:role/deploy-*`, `secretsmanager:GetSecretValue` on `*`.
- 02:36 dev GuardDuty: the `deploy-artifacts-role` session created IAM user `svc-backup-sync` with an access key.

### Candidate answer (summary)
"We're cooked, org compromised." Didn't see why deny-all doesn't stop dev. Proposed deleting the root account/org, rotating root creds, forensic throwaway instance, rotate secrets, CloudTrail data events for exfil scope, PDPA/PDPC notification.

### Feedback
- **Not org-wide compromise.** Evidence shows one role session in one dev account. (The finding label in the scenario was misleading: it is IAM persistence by an assumed role, not root.) Assume worst, scope with evidence, stay proportionate.
- **Why deny-all didn't help:** `AssumeRole` issued *new independent STS credentials* (up to 1 hr when chained). The deny on the prod role doesn't follow them. The IAM user's access key is long-lived and unrelated to any role.
  - Revoke sessions on `deploy-artifacts-role`; deactivate key; export then delete/lock the user; tighten the role's trust policy (likely a wildcard prod principal).
  - **SCP deny-all** (with IR-role exception) on the affected OU/account is the org-level "freeze" button.
- **Don't delete the org:** destroys CloudTrail, evidence and recovery path. Check CloudTrail for `userIdentity.type = Root` before drastic root actions; rotating root creds/MFA is hygiene.
- **VP answer:** No, not until rebuilt. Maintenance page; redeploy from known-good AMI, **IMDSv2 required, hop limit 1**, new least-privilege role, SSRF fixed or WAF-blocked.
- **Secrets:** `GetSecretValue` is a CloudTrail management event, so you can see which secrets were actually read and prioritize rotation. Env vars/disk secrets on the instance are compromised regardless. `deploy-artifacts-role` implies **supply-chain risk**: verify build artifacts and pipelines.
- **Exfil scope:** CloudTrail log file validation (digest files) detects tampering; log-archive account with Object Lock prevents erasure. Data events only cover enabled buckets, so with `s3:*` on `*` other reads may be unlogged.
- **Comms:** PDPA: assess if notifiable (significant harm or 500+ individuals); notify PDPC within 3 calendar days of that assessment, plus affected individuals. CSA only if CII owner. Also legal/DPO, CISO, AWS Support case, exec comms, GDPR 72h if EU users.

---

## Stage 3: Persistence and prevention (03:20 UTC)

After SCP freeze, session revocation, and deleting the IAM user, pre-SCP CloudTrail shows (02:50) the `svc-backup-sync` key:
- `ec2:RunInstances` in `ap-southeast-3` and `eu-central-2`: 20x `c6i.8xlarge`.
- `iam:CreateRole` with a trust policy naming an **unknown external AWS account**.

### Candidate answer (summary)
Crypto/botnet; IAM credential report for persistence; top 5: IAM auditing, root keys/MFA, role separation, preserved logs, billing alarms that block c6i instances.

### Feedback
- **Cryptomining** is correct: terminate instances, sweep all regions (incl. opt-in) and other compute, AWS Support abuse/billing case, region-deny SCP.
- **The external-trust role is the real danger (missed):** a backdoor that survives user deletion and session revocation. Delete after exporting; check which policies were attached; query CloudTrail for `AssumeRole` from that external account; run **IAM Access Analyzer** org-wide for external trust; treat anything it touched as compromised.
- **Persistence hunt:** the credential report covers IAM *users* only. Pivot on attacker IPs/session IDs/key IDs across all accounts and regions from 01:52 for: `CreateUser`, `CreateAccessKey`, `CreateLoginProfile`, `UpdateLoginProfile`, `CreateRole`, `UpdateAssumeRolePolicy`, `AttachRolePolicy`, `PutRolePolicy`, `CreateOpenIDConnectProvider`, `CreateSAMLProvider`. Also check Lambda, EventBridge rules, EC2 user data, shared AMIs/snapshots, S3 bucket policy changes, KMS grants, key pairs.
- **Top 5 graded:** IAM auditing (good, vague); root keys/MFA (hygiene, not on this attack path); role separation (strong); preserved logs (detection, not prevention); billing alarms (alert, not block; blocking needs an SCP).

### Preferred top 5, mapped to the attack chain

| Chain step | Control that breaks it |
|---|---|
| SSRF to IMDS credential theft | **IMDSv2 required, hop limit 1**, plus SSRF fix or WAF rule |
| `s3:*` on `*`, `GetSecretValue` on `*` | **Least-privilege instance role**, scoped bucket and secret ARNs |
| AssumeRole pivot into dev | **Tight cross-account trust** (specific principal, conditions), permission boundaries |
| New user, backdoor role, other regions | **SCPs**: region deny; deny `iam:CreateUser`/`CreateAccessKey` outside approved roles; deny `CreateRole` with external trust |
| Slow detection and response | **Org-wide GuardDuty** + EventBridge auto-response (isolate instance, revoke sessions), S3 data events on sensitive buckets, log-archive account with Object Lock |

---

## Overall debrief

**Strengths:** attacker-minded thinking, structured answers, good forensics instinct (snapshot, throwaway analysis instance), compliance awareness (PDPA/PDPC).

**Recurring misses**
1. **Chaining and persistence** (deny-all not following chained sessions, external-trust backdoor role, users-only credential report).
2. **Precision on AWS mechanics** (no keys on roles, billing alarms don't block, deny-all side effects).
3. **Proportionality** (delete the org / "cooked"). Contain narrowly, escalate on evidence.
4. **Defaults** (IMDSv1, wildcard permissions) are the root causes; reach for them first.

### Answer template

> Preserve, then contain (isolate instance, revoke sessions, SCP). Scope with CloudTrail from the attacker's identity across all accounts and regions. Hunt specifically for persistence and chaining. Eradicate and rebuild from known-good. Communicate on the legal clock. Then fix root causes, ordered by where they break the chain.

### Possible next scenarios
- Public S3 bucket / data leak
- Ransomware via KMS key deletion
- Insider with legitimate access
