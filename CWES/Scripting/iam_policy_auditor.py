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

import sys, json, fnmatch

SEVERITY_ORDER = {
    "critical": 0,
    "high": 1,
    "medium": 2,
    "low": 3,
}

privesc_actions = {
    "iam:createpolicyversion",
    "iam:setdefaultpolicyversion",
    "iam:attachuserpolicy",
    "iam:attachrolepolicy",
    "iam:putuserpolicy",
    "iam:putrolepolicy",
    "iam:createaccesskey",
    "iam:updateassumerolepolicy",
}

def _as_list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]

def covers(patterns, action):
    """True if any policy action pattern (may contain * or ?) grants this concrete action."""
    return any(fnmatch.fnmatchcase(action, p) for p in patterns)

def evaluate_statement(statement: dict) -> list[tuple[str, str, str]]:
    """Return a list of (severity, rule, actions) tuples if the statement is a finding, else an empty list."""

    result = []
    effect = statement.get("Effect", "").lower()
    if effect != "allow":
        return result

    actions = [a.lower() for a in _as_list(statement.get("Action"))]
    not_actions = _as_list(statement.get("NotAction"))
    resources = _as_list(statement.get("Resource"))
    principal = statement.get("Principal")
    has_condition = bool(statement.get("Condition"))

    has_wildcard_resource = "*" in resources
    is_public_principal = principal == "*" or (
        isinstance(principal, dict) and "*" in _as_list(principal.get("AWS"))
    )

    rules = [
        ("critical", "admin_wildcard", "*" in actions and has_wildcard_resource),
        ("high", "not_action", bool(not_actions) and has_wildcard_resource),
        ("high", "passrole_star", covers(actions, "iam:passrole") and has_wildcard_resource),
        ("high", "privesc_action", any(covers(actions, d) for d in privesc_actions)),
        ("medium", "public_principal", is_public_principal and not has_condition),
    ]
    
    for severity, rule, matched in rules:
        if matched:
            result.append((severity, rule, actions))

    return result


def audit(policies):
    findings = []
    for policy in policies:
        name = policy.get("name")
        doc = policy.get("document")

        try:
            if not isinstance(doc, dict) or "Statement" not in doc:
                raise ValueError("Missing or invalid Statement block")

            statements = _as_list(doc["Statement"])

            for i, statement in enumerate(statements):
                result = evaluate_statement(statement)

                for severity, rule, actions in result:
                    findings.append({
                        "policy": name,
                        "statement": i,
                        "severity": severity,
                        "rule": rule,
                        "detail": f"{actions}"
                    })

        except Exception as e:
            findings.append({
                "policy": name,
                "statement": None,
                "severity": "medium",
                "rule": "malformed",
                "detail": f"Malformed policy ({e}): {doc}"
            })

    sorted_findings = sorted(
        findings,
        key=lambda item: SEVERITY_ORDER.get(item["severity"].lower(), 99)
    )
    return sorted_findings


if __name__ == "__main__":
    with open(sys.argv[1]) as f:
        data = json.load(f)
    print(json.dumps(audit(data.get("policies", [])), indent=2))
