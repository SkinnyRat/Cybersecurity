# Coding exercise: IAM policy auditor (target: < 100 lines, stdlib only)
#
# Usage: python iam_policy_auditor.py sample_policies.json
# Input: {"policies": [{"name": str, "document": <IAM policy JSON>}, ...]}
#
# Report (print as JSON) a list of findings, one per offending statement:
#   {"policy": name, "statement": index, "severity": "critical|high|medium", "rule": str, "detail": str}
# Sort by severity (critical first), then policy name.
#
# Rules (only Effect == "Allow" statements are audited; Deny is ignored):
#   admin_wildcard   critical  Action is "*" (or contains "*") AND Resource is "*"
#   not_action       high      uses NotAction with Resource "*"  (allows everything except X)
#   passrole_star    high      iam:PassRole (or iam:*, or *) on Resource "*"
#   privesc_action   high      any of these actions, matched case-insensitively and through wildcards
#                              ("iam:Create*" and "iam:*" both count), on any resource:
#                                iam:CreatePolicyVersion, iam:SetDefaultPolicyVersion, iam:AttachUserPolicy,
#                                iam:AttachRolePolicy, iam:PutUserPolicy, iam:PutRolePolicy,
#                                iam:CreateAccessKey, iam:UpdateAssumeRolePolicy
#   public_principal medium    Principal is "*" or {"AWS": "*"} with NO Condition block
#
# Edge cases the real world will throw at you (all appear in the sample):
#   - "Statement" may be a single dict instead of a list
#   - "Action" / "Resource" may be a string or a list
#   - action names are case-insensitive, wildcards ("*", "?") can appear mid-string (use fnmatch)
#   - a malformed policy must not crash the run: report it as
#       {"policy": name, "statement": null, "severity": "medium", "rule": "malformed", "detail": "..."}
#   - one statement can trigger several rules; emit one finding per rule
#
# Questions to answer in a comment at the bottom when done:
#   1. Why is "Effect: Deny" ignored here, and what does that make this tool unable to tell you?
#   2. Name one privesc path this rule list misses (hint: iam:PassRole + a compute service).

import json
import sys


def audit(policies):
    findings = []
    # TODO
    return findings


if __name__ == "__main__":
    with open(sys.argv[1]) as f:
        data = json.load(f)
    print(json.dumps(audit(data.get("policies", [])), indent=2))
