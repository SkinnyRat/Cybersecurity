# Code review practice #04: AWS IAM self-service access broker
# Task: find every bug / vulnerability / misconfiguration, name the class (CWE or
# IAM privesc technique), give an exact request/API call sequence, rate severity,
# propose a fix, and rank what you'd fix first. Bonus: which findings chain together?
# Tip: trace sources -> sinks first (who controls each value, which API call uses it),
# then read the policy documents as an attacker holding each principal.
# Context: Account 111111111111. Developers sign in via SSO and call this Lambda
# (behind API Gateway, IAM-authenticated; caller identity is in event["requestContext"]
# ["identity"]["userArn"]). It lets devs request temporary access to team buckets,
# and lets "team leads" approve. A third-party vendor (account 999999999999) runs
# nightly scans using the VendorScanner role. CI/CD uses the DeployRole.

import json, logging, os, time
import boto3

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("broker")

iam = boto3.client("iam")
sts = boto3.client("sts")

ACCOUNT = "111111111111"
APPROVER_TAG = os.environ.get("APPROVER_TAG", "team-lead")
ADMIN_ROLE_ARN = os.environ.get("ADMIN_ROLE_ARN", f"arn:aws:iam::{ACCOUNT}:role/BreakGlassAdmin")
PENDING = {}   # request_id -> request dict (warm-container memory)

# ---------------------------------------------------------------- policy documents

VENDOR_SCANNER_TRUST = {
    "Version": "2012-10-17",
    "Statement": [{
        "Effect": "Allow",
        "Principal": {"AWS": "arn:aws:iam::999999999999:root"},
        "Action": "sts:AssumeRole",
    }],
}

DEPLOY_ROLE_TRUST = {
    "Version": "2012-10-17",
    "Statement": [{
        "Effect": "Allow",
        "Principal": {"Federated": f"arn:aws:iam::{ACCOUNT}:oidc-provider/token.actions.githubusercontent.com"},
        "Action": "sts:AssumeRoleWithWebIdentity",
        "Condition": {
            "StringLike": {"token.actions.githubusercontent.com:sub": "repo:acme-corp/*"}
        },
    }],
}

VENDOR_SCANNER_POLICY = {
    "Version": "2012-10-17",
    "Statement": [
        {"Effect": "Allow", "Action": ["ec2:Describe*", "s3:List*", "s3:GetBucket*", "iam:Get*", "iam:List*"],
         "Resource": "*"},
        {"Effect": "Allow", "Action": "s3:GetObject", "Resource": "arn:aws:s3:::*"},
    ],
}

DEVELOPER_POLICY = {
    "Version": "2012-10-17",
    "Statement": [
        {"Effect": "Allow", "Action": ["lambda:CreateFunction", "lambda:InvokeFunction", "lambda:UpdateFunctionCode"],
         "Resource": "*"},
        {"Effect": "Allow", "Action": "iam:PassRole", "Resource": "*"},
        {"Effect": "Allow", "Action": ["execute-api:Invoke"],
         "Resource": f"arn:aws:execute-api:us-east-1:{ACCOUNT}:*/prod/POST/access"},
        {"Effect": "Allow", "NotAction": ["iam:*", "organizations:*", "account:*"], "Resource": "arn:aws:s3:::dev-*"},
    ],
}

TEAM_LEAD_POLICY = {
    "Version": "2012-10-17",
    "Statement": [
        {"Effect": "Allow",
         "Action": ["iam:CreatePolicyVersion", "iam:SetDefaultPolicyVersion", "iam:ListPolicyVersions",
                    "iam:AttachUserPolicy", "iam:DetachUserPolicy", "iam:CreateAccessKey"],
         "Resource": "*"},
        {"Effect": "Allow", "Action": "sts:AssumeRole", "Resource": "*",
         "Condition": {"BoolIfExists": {"aws:MultiFactorAuthPresent": "true"}}},
    ],
}

DEPLOY_ROLE_POLICY = {
    "Version": "2012-10-17",
    "Statement": [
        {"Effect": "Allow", "Action": ["cloudformation:*", "s3:*", "lambda:*", "apigateway:*"], "Resource": "*"},
        {"Effect": "Allow", "Action": ["iam:CreateRole", "iam:AttachRolePolicy", "iam:PutRolePolicy", "iam:PassRole"],
         "Resource": "*"},
    ],
}

# ---------------------------------------------------------------- helpers

def caller(event):
    return event["requestContext"]["identity"]["userArn"]


def is_approver(user_arn):
    name = user_arn.split("/")[-1]
    tags = iam.list_user_tags(UserName=name)["Tags"]
    return any(t["Key"] == APPROVER_TAG for t in tags)


def bucket_policy_for(bucket, principal_arn, actions):
    doc = f'''{{
        "Version": "2012-10-17",
        "Statement": [{{
            "Effect": "Allow",
            "Principal": {{"AWS": "{principal_arn}"}},
            "Action": {json.dumps(actions)},
            "Resource": ["arn:aws:s3:::{bucket}", "arn:aws:s3:::{bucket}/*"]
        }}]
    }}'''
    return doc


# ---------------------------------------------------------------- handlers

def request_access(event):
    body = json.loads(event["body"])
    req = {
        "id": str(int(time.time() * 1000)),
        "user": caller(event),
        "bucket": body["bucket"],
        "actions": body.get("actions", ["s3:GetObject"]),
        "role": body.get("role"),
        "hours": int(body.get("hours", 1)),
        "approved": False,
    }
    PENDING[req["id"]] = req
    log.info("access requested: %s", json.dumps(req))
    return {"statusCode": 202, "body": json.dumps({"request_id": req["id"]})}


def approve(event):
    body = json.loads(event["body"])
    req = PENDING.get(body["request_id"])
    if not req:
        return {"statusCode": 404, "body": "no such request"}
    if not is_approver(caller(event)) and not body.get("force"):
        return {"statusCode": 403, "body": "not an approver"}

    req["approved"] = True
    log.info("approved %s by %s", req["id"], caller(event))
    return {"statusCode": 200, "body": json.dumps({"approved": req["id"]})}


def grant(event):
    body = json.loads(event["body"])
    req = PENDING[body["request_id"]]
    if not req["approved"]:
        return {"statusCode": 403, "body": "not approved"}

    policy = bucket_policy_for(req["bucket"], req["user"], req["actions"])
    boto3.client("s3").put_bucket_policy(Bucket=req["bucket"], Policy=policy)

    role_arn = req["role"] or ADMIN_ROLE_ARN
    creds = sts.assume_role(
        RoleArn=role_arn,
        RoleSessionName=req["user"].split("/")[-1],
        DurationSeconds=req["hours"] * 3600,
    )["Credentials"]
    log.info("issued creds %s", creds)

    del PENDING[req["id"]]
    return {"statusCode": 200, "body": json.dumps({
        "AccessKeyId": creds["AccessKeyId"],
        "SecretAccessKey": creds["SecretAccessKey"],
        "SessionToken": creds["SessionToken"],
        "Expiration": creds["Expiration"].isoformat(),
    })}


def rotate_key(event):
    body = json.loads(event["body"])
    user = body.get("user") or caller(event).split("/")[-1]
    for k in iam.list_access_keys(UserName=user)["AccessKeyMetadata"]:
        iam.delete_access_key(UserName=user, AccessKeyId=k["AccessKeyId"])
    key = iam.create_access_key(UserName=user)["AccessKey"]
    log.info("rotated key for %s: %s", user, key)
    return {"statusCode": 200, "body": json.dumps(key, default=str)}


def attach_managed(event):
    body = json.loads(event["body"])
    user = caller(event).split("/")[-1]
    arn = body.get("policy_arn", "arn:aws:iam::aws:policy/ReadOnlyAccess")
    if "Admin" in arn:
        return {"statusCode": 403, "body": "no admin policies"}
    iam.attach_user_policy(UserName=user, PolicyArn=arn)
    return {"statusCode": 200, "body": "attached " + arn}


ROUTES = {"/access": request_access, "/approve": approve, "/grant": grant,
          "/rotate": rotate_key, "/attach": attach_managed}


def handler(event, context):
    fn = ROUTES.get(event.get("path"))
    if not fn:
        return {"statusCode": 404, "body": "not found"}
    try:
        return fn(event)
    except Exception as e:
        log.exception("failed")
        return {"statusCode": 500, "body": repr(e)}
