# Code review practice #06: Lambda (Function URL) behind CloudFront, notes saved in DynamoDB
#
# Setup: CloudFront distribution -> Lambda Function URL (origin, AuthType NONE).
#   Cache policy forwards the "Authorization" header only on /api/*; /api/* uses CachingOptimized
#   otherwise. The execution role allows dynamodb:* on the table and cloudfront:* on *.
#   Users send "Authorization: Bearer <JWT>" issued by our identity provider.
# Task: list every problem (chain them where you can), say who can reach it and how bad it is.
import base64, json, logging, os, time, urllib.request, uuid
import boto3, jwt  # PyJWT

log = logging.getLogger()
log.setLevel(logging.INFO)
ddb = boto3.client("dynamodb")
cf = boto3.client("cloudfront")
TABLE = os.environ["TABLE"]
DIST_ID = os.environ["DIST_ID"]
ORIGIN_SECRET = os.environ.get("ORIGIN_SECRET", "cf-origin")


def resp(code, body, headers=None):
    h = {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*",
         "Access-Control-Allow-Credentials": "true", "Cache-Control": "public, max-age=300"}
    h.update(headers or {})
    return {"statusCode": code, "headers": h, "body": json.dumps(body, default=str)}


def whoami(headers):
    tok = headers.get("authorization", "").replace("Bearer ", "")
    claims = jwt.decode(tok, options={"verify_signature": False})
    return claims["sub"], claims.get("role", "user")


def handler(event, context):
    log.info("event: %s", json.dumps(event))
    headers = {k.lower(): v for k, v in event["headers"].items()}
    if headers.get("x-origin-verify") != ORIGIN_SECRET and not headers.get("via"):
        return resp(403, {"error": "direct access not allowed"})

    method = event["requestContext"]["http"]["method"]
    path = event["rawPath"]
    qs = event.get("queryStringParameters") or {}
    ip = headers.get("x-forwarded-for", "").split(",")[0]
    country = headers.get("cloudfront-viewer-country", "??")
    try:
        user, role = whoami(headers)

        if method == "POST" and path == "/api/notes":
            body = event["body"]
            if event.get("isBase64Encoded"):
                body = base64.b64decode(body).decode()
            note = json.loads(body)
            note.setdefault("id", str(uuid.uuid4()))
            note.setdefault("owner", user)
            note["ip"], note["country"], note["ts"] = ip, country, int(time.time())
            ddb.put_item(TableName=TABLE, Item={k: {"S": str(v)} for k, v in note.items()})
            cf.create_invalidation(DistributionId=DIST_ID, InvalidationBatch={
                "Paths": {"Quantity": 1, "Items": ["/api/notes*"]},
                "CallerReference": str(time.time())})
            return resp(201, {"id": note["id"]})

        if method == "GET" and path == "/api/notes":
            owner = qs.get("owner", user)
            r = ddb.execute_statement(
                Statement=f"SELECT * FROM \"{TABLE}\" WHERE owner = '{owner}'")
            return resp(200, r["Items"])

        if method == "GET" and path.startswith("/api/notes/"):
            r = ddb.get_item(TableName=TABLE, Key={"id": {"S": path.split("/")[-1]}})
            return resp(200, r.get("Item", {}))

        if method == "POST" and path == "/api/preview":
            url = json.loads(event["body"])["url"]
            return resp(200, {"preview": urllib.request.urlopen(url, timeout=5).read()[:2000].decode(errors="ignore")})

        if method == "POST" and path == "/api/admin/invalidate":
            if country == "US" or role == "admin":
                dist = qs.get("dist", DIST_ID)
                paths = json.loads(event["body"]).get("paths", ["/*"])
                cf.create_invalidation(DistributionId=dist, InvalidationBatch={
                    "Paths": {"Quantity": len(paths), "Items": paths},
                    "CallerReference": str(time.time())})
                return resp(200, {"invalidated": paths})

        if path == "/login-redirect":
            return {"statusCode": 302, "headers": {"Location": qs.get("next", "/")}}

        host = headers.get("x-forwarded-host") or headers.get("host")
        return resp(404, {"error": "not found", "try": f"https://{host}/api/notes"})
    except Exception as e:
        log.exception("failed")
        return resp(500, {"error": repr(e), "event": event})
