# Threat model exercise: "DocuVault" customer document upload (AWS)

## Scenario
A fintech lets customers upload ID documents (passport, utility bill) for KYC checks. Staff review them in an internal portal. About 200k uploads a month. Data is PII and regulated.

## Architecture

```
 Customer browser/mobile app
        │ (1) HTTPS, JWT from Cognito
        ▼
 CloudFront ──► API Gateway (REST) ──► Lambda "get-upload-url"
                                          │ returns pre-signed S3 PUT URL (expiry 1h)
        ┌─────────────────────────────────┘
        ▼ (2) client PUTs file directly
 S3 bucket "kyc-uploads" (SSE-S3, versioning off)
        │ (3) S3 event notification
        ▼
 SQS queue ──► Lambda "process-doc" (role: s3:*, textract:*, dynamodb:*)
                  │  ├─► Textract (OCR)
                  │  ├─► 3rd-party fraud API (API key in Lambda env var)
                  │  └─► DynamoDB "kyc-records" (name, DOB, doc number, S3 key)
                  ▼
        SNS topic ──► email to ops@company.com ("New doc: <name>, <doc number>")

 Staff (SSO via Okta SAML) ──► Internal review portal on EC2 (public ALB, IP allowlist)
        │  portal EC2 instance profile: s3:GetObject on kyc-uploads/*, dynamodb:*
        ▼
 Reads the S3 object and DynamoDB record, then marks it approved or rejected

 Ops/devs: shared "dev-admin" IAM user, access keys in a team password manager
 Logging: CloudTrail enabled (management events only), the Lambdas log to CloudWatch
 Dev and prod: same AWS account, separate S3 buckets
```

**Trust boundaries:** internet ↔ AWS edge, customer ↔ staff, your account ↔ third-party API, dev ↔ prod.

**Crown jewels:** passport/ID copies in S3, PII (DOB, doc number) in DynamoDB, dev/ops AWS credentials.

---

## My answer (summary)

**Chain A (external customer → data breach)**
1. Check whether the backend really verifies Cognito JWTs.
2. Upload a malicious doc to get RCE/SSRF in `process-doc` (vulnerable deps).
3. Use that to read DynamoDB.
4. Use the over-broad role to enumerate S3 and exfil other customers' docs.

**Chain B (compromised dev laptop)**
1. Compromise a dev laptop (IP allowlisted), then access prod data.

**Both chains:** try to delete the CloudTrail logs using `s3:*`.

**Textract:** I don't know how to attack it.

---


## Grading

**Rating:** strong attack-path thinking. The gaps are missing mitigations and the "boring" misconfigurations.

### What was right
- Crown jewels and trust boundaries are sensible. AWS creds for devs/ops are the one most people forget.
- Chain A is realistic. The over-broad role (`s3:*`, `dynamodb:*`) is the root cause, and the blast radius was spotted.
- Anti-forensics on CloudTrail is a good instinct.
- Textract is a managed service, so own exposure is shared-responsibility. The real risk is trusting its output (see miss #5).

### Corrections
1. **Step 1 is slightly off.** API Gateway verifies Cognito JWTs natively with a Cognito authorizer, so "does it verify?" is a config check, not a likely bug. The realistic flaws are in the pre-signed URL:
   - No `Content-Type` or size condition, so any file and any size (5 GB) can be uploaded.
   - If the S3 key comes from client input, a customer can overwrite another customer's doc (IDOR / path traversal).
   - A 1-hour expiry means a leaked URL stays usable.
   - Fix: pre-signed **POST** with `content-length-range`, and a server-generated key such as `customerId/uuid`.
2. **The "if the IAM role is shared" condition isn't needed.** The diagram already gives `process-doc` `s3:*`, so the pivot works anyway.
3. **The CloudTrail bucket isn't in the diagram.** The better CloudTrail finding is that it logs **management events only**. S3 `GetObject` and DynamoDB reads are not logged, so the exfil in chain A would be invisible.
   - Enable S3 and DynamoDB data events.
   - Turn on log file validation.
   - Ship logs to a separate log-archive account with Object Lock.
4. **Chain B:** the IP allowlist is on the portal ALB, not on AWS API access. The laptop's value is the shared `dev-admin` static keys (no MFA, no attribution).

### Missed threats
| # | Threat | Mitigation |
|---|---|---|
| 1 | **Shared `dev-admin` IAM user** with static keys. No attribution (repudiation), no MFA. | IAM Identity Center with SSO and short-lived creds, MFA, no IAM users. |
| 2 | **Dev and prod in one account.** A dev compromise equals a prod compromise. | Separate accounts under AWS Organizations, with SCPs. |
| 3 | **SNS email contains PII** (name and doc number) in plaintext to a shared mailbox. Information disclosure outside your controls. | Send only a record ID. |
| 4 | **Portal EC2:** public ALB, `dynamodb:*`, probably IMDSv1. SSRF or RCE gives the instance profile creds. | Require IMDSv2, least-privilege role, put the portal behind SSO or a VPN. |
| 5 | **Stored XSS and injection into the staff portal.** Filenames, OCR text, and metadata are attacker-controlled and rendered to staff (customer→staff boundary). | Output-encode, treat OCR output as untrusted. |
| 6 | **Insider threat:** any staff member can browse any record. No role separation, no audit of views, no four-eyes review. | Scoped roles, per-record access logging, alerts on bulk access. |
| 7 | **S3 uses SSE-S3 with no versioning.** Ransomware or malicious delete is permanent, and there's no key-level access control. | SSE-KMS with a tight key policy, versioning, MFA delete or Object Lock, Block Public Access. |
| 8 | **Third-party fraud API:** key in a Lambda env var, and PII sent off-platform. | Secrets Manager with rotation, vendor/DPA review. |
| 9 | **No WAF.** Cognito and the upload endpoint can be abused for stuffing, DoS, and storage cost. | AWS WAF rate rules and bot control. |
| 10 | **No malware scan** on uploads. **SQS has no DLQ and no encryption**, so a poison message loops (DoS). | GuardDuty Malware Protection for S3, SQS KMS, DLQ. |

### Top 3 (suggested ranking)
1. **Over-privileged roles and shared static admin keys.** Biggest blast radius, and the root of both chains.
2. **No data-event logging.** The breach can't be detected or investigated.
3. **Untrusted upload → process → portal pipeline.** Covers pre-signed URL abuse, parsing exploits, and XSS against staff.

---

## Lessons for next time
- Give a **mitigation for every threat**, using a specific AWS-native control (per-function least-privilege roles, VPC endpoints with bucket policy conditions, GuardDuty, and so on).
- Always finish with a **ranked top 3** and the reason for the ranking.
- Look for **defaults and "boring" misconfigs** (shared creds, single account, logging gaps, PII in notifications), not only exploit chains.
- Name the **attacker type** (external customer, malicious insider, compromised dependency) and walk the flows in order.
- Use STRIDE as a checklist per component or data flow.
