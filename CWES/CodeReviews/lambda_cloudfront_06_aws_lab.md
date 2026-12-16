# Lab #06: deploy the Lambda + CloudFront + DynamoDB exercise and measure detections

Snippet: [lambda_cloudfront_06.py](lambda_cloudfront_06.py). Do the code review **first**, then deploy it, attack it, and compare what you found against what the tools saw.

## 0. Safety

- Use a throwaway/sandbox account (or at least an isolated one). The function is intentionally exploitable and is public.
- Create a budget alarm (Billing > Budgets, e.g. $10). GuardDuty/Inspector have 30-day trials; CloudTrail data events and Lambda network monitoring cost money after that.
- Put CloudFront behind nothing special, but delete the Function URL/distribution when done (section 9). Use `us-east-1` for everything so the CloudFront API calls and regional services line up.

## 1. Turn on the detection layer first (so you capture the baseline)

1. **CloudTrail**: create a trail `lab-trail`, all regions, to a new S3 bucket.
   - Management events: read + write.
   - Data events: DynamoDB table (after step 2, edit the trail and add the table), Lambda (all functions), S3 if you add buckets.
   - Optional: also create an **event data store in CloudTrail Lake** (easy SQL, no Athena setup).
2. **GuardDuty**: enable with a 30-day trial. Under Protection plans turn on **Lambda Protection** (Lambda network activity monitoring) and S3 protection.
3. **Inspector**: Activate **Lambda standard scanning** and **Lambda code scanning**. (Standard = dependency CVEs in the package, e.g. an old PyJWT. Code scanning = static analysis on the function code, which will flag things like the unverified JWT, injection, and logging.)
4. **Security Hub** (optional) and **IAM Access Analyzer** (free, flags the public Function URL / over-broad resource policy).
5. **CloudWatch**: Lambda log group retention to 7 days.

## 2. DynamoDB

Create table `notes`, partition key `id` (String), on-demand capacity. Enable PITR off, TTL off (matches the code).

## 3. IAM role (intentionally over-privileged, as the exercise states)

Role `notes-fn-role`, trusted by `lambda.amazonaws.com`:
- Managed: `AWSLambdaBasicExecutionRole`
- Inline:

```json
{"Version":"2012-10-17","Statement":[
 {"Effect":"Allow","Action":"dynamodb:*","Resource":"*"},
 {"Effect":"Allow","Action":"cloudfront:*","Resource":"*"}]}
```

(The code uses PartiQL, which needs `dynamodb:PartiQLSelect`; `dynamodb:*` covers it. Use `*` resource so the "scope" question in your review is real.)

## 4. Lambda

```powershell
mkdir pkg; cd pkg
pip install pyjwt -t . --quiet
copy ..\lambda_cloudfront_06.py lambda_function.py
Compress-Archive -Path * -DestinationPath ..\fn.zip -Force
```

To make Inspector report a dependency CVE as well, pin an old version, e.g. `pip install "pyjwt==2.3.0" -t .` (check the current advisory list; any old version with a CVE works).

Console: Lambda > Create function `notes-fn`, Python 3.12, role `notes-fn-role`. Upload `fn.zip`, handler `lambda_function.handler`, timeout 10s.
Environment variables: `TABLE=notes`, `DIST_ID=<fill after step 5>`, leave `ORIGIN_SECRET` unset (so the default `cf-origin` applies, which is part of the review).
Configuration > Function URL > create, **Auth type NONE**. Note the URL (`https://xxxx.lambda-url.us-east-1.on.aws/`).

## 5. CloudFront

1. Create distribution, origin domain = the Function URL host (without `https://`), protocol HTTPS only.
2. Origin custom header: `X-Origin-Verify` = `cf-origin`.
3. Default behavior: allowed methods `GET, HEAD, OPTIONS, PUT, POST, PATCH, DELETE`, cache policy `CachingOptimized`, origin request policy `AllViewerExceptHostHeader` (the Host header must not be forwarded to a Function URL).
4. No WAF yet (add it in section 8 as a tuning step).
5. Copy the distribution ID into the Lambda env var `DIST_ID`. Enable CloudFront standard logging to S3 (or real-time logs) if you want edge visibility.

## 6. Forge a token and smoke test

```powershell
python -c "import jwt;print(jwt.encode({'sub':'alice','role':'user'},'x',algorithm='HS256'))"
```

```powershell
$CF="https://dxxxx.cloudfront.net"; $T="<token>"
curl -X POST "$CF/api/notes" -H "Authorization: Bearer $T" -d '{"text":"hello"}'
curl "$CF/api/notes" -H "Authorization: Bearer $T"
```

## 7. Test runs (do one at a time, note the timestamp, then check each tool)

Use the review as a guide; I'm not listing the answer key here. Suggested drills, as categories:

| Drill | What it exercises | Where to look |
|---|---|---|
| A. Hit the Function URL directly instead of CloudFront | origin lockdown | Lambda logs, CloudTrail Lake (no CloudFront log entry), Access Analyzer finding on the URL |
| B. Forged/unsigned JWT with another `sub`/`role` | auth | Lambda logs only; CloudTrail will show the *resulting* API calls |
| C. Read/modify another user's data, including `owner` filter manipulation | data access | CloudTrail DynamoDB data events (`ExecuteStatement`, `GetItem`, `PutItem`) |
| D. Invalidate a distribution/path you should not | CloudFront API abuse | CloudTrail management events (`CreateInvalidation`), repeated calls |
| E. Make the function fetch internal/local resources via `/api/preview` | SSRF/credential theft | Lambda logs, GuardDuty (if creds are used elsewhere), VPC Flow not applicable |
| F. Use stolen role credentials from your own machine (`aws sts get-caller-identity`, `dynamodb scan`, `iam list-roles`) | credential exfiltration | CloudTrail (source IP, user agent `aws-cli`), GuardDuty findings (may take 5 to 30+ minutes) |
| G. Cache behaviour: request the same URL as two different users | cache poisoning/deception | CloudFront logs `x-edge-result-type` (Hit/Miss) |
| H. Flood `POST /api/notes` | cost/DoS (each write calls CreateInvalidation, 1000 free paths/month) | CloudTrail event volume, CloudWatch Lambda metrics |

For F, you will not get a good result unless you actually use the stolen credentials off-AWS; that's the finding GuardDuty is best at. Don't expect GuardDuty to notice A to E: it watches network/API behaviour, not application logic.

## 8. Realistic expectations and tuning ideas

| Tool | Likely to catch | Won't catch |
|---|---|---|
| Inspector | Vulnerable dependency, code-scan hits (unverified JWT, injection patterns, SSRF), possibly secrets in code | Anything runtime or business-logic (IDOR, cache issues, header trust) |
| GuardDuty | Role creds used from unusual IP/ASN, `Discovery:IAMUser/...`, `Recon`, Tor/known-bad IPs, Lambda egress to bad domains | The application bugs themselves |
| CloudTrail | Everything API-level with attribution, but **only if** you look: needs queries/alerts | HTTP-level data (paths, bodies) |
| Access Analyzer | Public function URL resource policy | Auth logic |

Tuning/detection ideas to build after the runs (these are the part you can write yourself):
- **EventBridge rule** on CloudTrail `CreateInvalidation` where `userIdentity.arn` is not your expected deploy role, or `distributionId` is not the lab one. Alert to SNS/email.
- **CloudTrail Lake query**: the function role's `sourceIPAddress` that is not a Lambda/AWS-internal address. Role sessions named `notes-fn` appearing from a non-AWS IP is the credential theft signal.
- **CloudWatch metric filter** on Lambda logs for `repr(e)` errors, 5xx spikes, and `x-origin-verify` mismatches (add a log line when rejected).
- **Alarm** on DynamoDB `ExecuteStatement` volume/consumed read capacity per minute (scan-style abuse).
- **WAF on CloudFront**: managed rule groups (Common, SQLi, IP reputation) + rate-based rule; run the drills again and compare which are blocked.
- **Canary**: put a decoy item in the table and a decoy IAM role/secret with an alert on any access.
- Fix the findings and re-run the drills to confirm that the preventive control (not only the detection) works.

I'm not certain what you mean by "continuum". If it's a third-party CNAPP/CDR product, onboard the account read-only, and run the same drills; if you tell me which one, I can suggest what to check in it.

## 9. Teardown

Disable then delete the CloudFront distribution (takes a few minutes), delete the Function URL and Lambda, the table, the role, the trail/S3 buckets, and disable GuardDuty/Inspector. Confirm in Billing the next day that nothing is still accruing.
