# AWS SAM / CloudFormation Security Review Checklist

A practical first-pass checklist for reviewing AWS SAM and CloudFormation templates without reading every line sequentially.

## 1. Quick keyword hunt

Use `Ctrl+F` in your editor, or `Ctrl+Shift+F` for project-wide searches.

| Search term | What to inspect | Why it matters |
|---|---|---|
| `*` | Wildcard principals, resources, and actions | May indicate overly broad access |
| `NONE` | `AuthType: NONE`, `Authorizer: NONE` | May expose endpoints without authentication |
| `AdministratorAccess` | Attached managed policies | Gives very broad administrative permissions |
| `admin` | Admin routes, tokens, roles, and functions | May reveal sensitive administrative functionality |
| `Public` | Public-access settings | May expose resources to the internet |
| `Principal` | IAM and resource-policy principals | Identifies who can access a resource |
| `Action` | IAM and resource-policy actions | Identifies what an allowed principal can do |
| `Resource` | IAM resource scope | Identifies which resources permissions apply to |
| `Password` | Parameters and environment variables | May reveal hardcoded credentials |
| `Token` | Parameters, outputs, and environment variables | May reveal exposed authentication secrets |
| `Secret` | Secrets Manager and SSM references | Check secret storage and access scope |
| `FunctionUrlConfig` | Lambda Function URLs | Check whether a function is directly internet-accessible |
| `DataTraceEnabled` | API Gateway stage settings | Request/response data may be written to logs |
| `LATEST` | Lambda layer and dependency references | May make deployments non-reproducible or mutable |
| `Timeout` | Lambda timeout settings | Check for excessive execution limits and abuse potential |

**Important:** A keyword match is a lead, not automatically a vulnerability. Inspect the surrounding resource, policy, principal, and conditions.

## 2. Useful VS Code regular-expression searches

In VS Code, open project search with `Ctrl+Shift+F` and enable the `.*` regular-expression option.

### A. Potentially broad wildcard permissions

```regex
Principal:\s*['"]?\*|Resource:\s*['"]?\*|Action:\s*['"]?\*
```

Look for wildcard principals, resources, or actions. Check whether the wildcard is in a resource policy or identity policy and whether conditions narrow the access.

### B. Authentication disabled

```regex
AuthType:\s*NONE|Authorizer:\s*NONE|ApiKeyRequired:\s*false
```

Inspect the affected API route or Lambda Function URL. Confirm whether another authentication or authorization control exists in application code.

### C. Excessive IAM privileges

```regex
AdministratorAccess|PowerUserAccess|iam:\*|s3:\*|dynamodb:\*|Action:.*\*
```

Check which execution role receives the permission, which resources it applies to, and whether the application actually needs it.

### D. Possible hardcoded secrets

```regex
(?i)(password|passwd|secret|token|api.?key)\s*:\s*['"]?[^!{][^\r\n]*
```

This is intentionally broad and will produce false positives, including ordinary parameter declarations. Review matches manually. Also inspect outputs and environment-variable references.

### E. Potentially exposed Lambda functions

```regex
FunctionUrlConfig|AuthType:\s*NONE|Authorizer:\s*NONE
```

Check whether the function URL or API route is publicly invokable and what the function's execution role can access.

## 3. Six-pass review workflow

### Pass 1 — Internet exposure

Search for:

- `Type: Api`
- `FunctionUrlConfig`
- `AuthType`
- `Authorizer`
- `Principal: '*'`
- `PublicAccessBlockConfiguration`

Ask:

- Can an unauthenticated internet user reach this resource?
- Are any API routes explicitly exempted from the default authorizer?
- Are S3 buckets, SQS queues, or other resources publicly accessible?
- Are public-access-block settings disabled?

### Pass 2 — IAM permissions

Search for:

- `Policies`
- `AdministratorAccess`
- `PowerUserAccess`
- `Action`
- `Resource`
- `iam:*`
- `s3:*`
- `dynamodb:*`

Ask:

- What execution role does each Lambda use?
- If this function is compromised, what can an attacker do?
- Are permissions scoped to specific resource ARNs?
- Does the function need every granted action?
- Can the role create or modify IAM identities, policies, or credentials?

### Pass 3 — Resource policies

Search for:

- `BucketPolicy`
- `QueuePolicy`
- `Principal`
- `Allow`
- `Condition`

Ask:

- Who can access this resource?
- Are anonymous or cross-account principals allowed?
- Are permissions broader than necessary?
- Are conditions used to constrain access?
- Can an external principal read, write, delete, or change resource permissions?

### Pass 4 — Secrets and sensitive data

Search for:

- `Password`
- `Token`
- `Secret`
- `Environment`
- `Outputs`
- `DataTraceEnabled`

Ask:

- Are credentials hardcoded in template defaults?
- Are secrets injected into functions that do not need them?
- Are secrets exposed through CloudFormation outputs?
- Are request or response payloads logged?
- Are secrets stored in Secrets Manager or SSM Parameter Store with appropriately scoped access?

### Pass 5 — Supply chain

Search for:

- `Layers`
- `LATEST`
- `CodeUri`
- `Runtime`
- External AWS account IDs

Ask:

- Are third-party Lambda layers or dependencies used?
- Are versions pinned and reviewed?
- Who controls the referenced account or artifact?
- Can the deployment process pull mutable or untrusted code?
- Are build artifacts and dependencies integrity-checked?

### Pass 6 — Availability and abuse

Search for:

- `Timeout`
- `MemorySize`
- `ReservedConcurrentExecutions`
- `BatchSize`
- `VisibilityTimeout`
- `Throttling`

Ask:

- Can unauthenticated users trigger expensive operations?
- Are API throttling and concurrency limits configured?
- Are Lambda timeouts and memory allocations appropriate?
- For SQS-triggered Lambdas, is the queue visibility timeout appropriate for the function timeout and batch settings?
- Can repeated or duplicate messages cause harmful side effects?

## 4. First-pass checklist

Use this when triaging a template quickly.

- [ ] Search for `NONE`: identify unauthenticated API routes and Lambda Function URLs.
- [ ] Search for `Principal`: inspect anonymous and cross-account resource access.
- [ ] Search for `AdministratorAccess`: identify functions with administrative permissions.
- [ ] Search for `*`: inspect wildcard principals, IAM resources, and actions.
- [ ] Search for `Password` and `Token`: inspect defaults, environment variables, and outputs.
- [ ] Search for `LATEST`: identify unpinned layers or dependencies.
- [ ] Review each Lambda's execution role and accessible resources.
- [ ] Review S3 bucket public-access-block settings and bucket policies.
- [ ] Review SQS queue policies and who can send messages.
- [ ] Review API Gateway authorizers, route-level overrides, and throttling.
- [ ] Review logging and whether sensitive data can enter logs.
- [ ] Review the CI/CD pipeline: who can change source, build artifacts, deployment configuration, and deployment-role permissions.

## 5. Four-question mental model

For each resource, ask:

1. **Exposure:** Who can reach this?
2. **Identity:** Which IAM role or identity does it execute as?
3. **Permission:** What can that identity do?
4. **Trust:** Who can modify the code, configuration, policies, or deployment process?

Think in attack paths, not just isolated findings.

Example:

- **Exposure:** Anyone can send messages to an SQS queue.
- **Identity:** A Lambda function consumes those messages.
- **Permission:** The Lambda execution role has `AdministratorAccess`.
- **Trust:** An attacker may be able to influence the code or artifact deployed to the function.

The public queue alone does not prove code execution. Inspect the consumer code to determine whether attacker-controlled messages can trigger an exploitable behaviour. If code execution is achieved, then assess the impact of the execution role's permissions.

## 6. Useful tools

| Tool | Purpose |
|---|---|
| [Checkov](https://www.checkov.io/) | Scans infrastructure-as-code templates for security misconfigurations |
| [cfn-lint](https://github.com/aws-cloudformation/cfn-lint) | Checks CloudFormation template syntax and resource configuration |
| [Cloudsplaining](https://github.com/salesforce/cloudsplaining) | Analyses AWS IAM policies for excessive permissions |
| [IAM Access Analyzer](https://docs.aws.amazon.com/IAM/latest/UserGuide/what-is-access-analyzer.html) | Helps identify external access and validate IAM policies |

Example Checkov invocation:

```bash
pip install checkov
checkov -f sam_deploy_05_template.yaml
```

Automated scanners are useful second opinions. They do not replace application-code review, deployment-pipeline review, or validation of real exploitability.

## 7. Suggested review order

When time is limited, prioritise:

1. Unauthenticated internet entry points.
2. Public resource policies (especially S3 and SQS).
3. Lambda execution-role permissions.
4. Secrets and sensitive-data exposure.
5. CI/CD permissions and artifact integrity.
6. Third-party dependencies and layers.
7. Logging, availability, and cost-abuse controls.

**Goal:** Triage a 200-line template in roughly 5–10 minutes, identify suspicious sections, then investigate those sections and their connected application code and pipeline.
