# Code review practice #05 (2/3): Lambda code for the SAM template (src/app.py)
import base64, json, logging, os, pickle, time, urllib.request
import boto3
import yaml
from jinja2 import Template

log = logging.getLogger()
log.setLevel(logging.INFO)

ddb = boto3.resource("dynamodb").Table(os.environ["TABLE"])
s3 = boto3.client("s3")
ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN", "changeme")


def resp(code, body, ctype="application/json"):
    return {"statusCode": code, "headers": {"Content-Type": ctype},
            "body": body if isinstance(body, str) else json.dumps(body, default=str)}


def authorizer(event, context):
    token = event.get("authorizationToken", "")
    log.info("auth attempt: %s", json.dumps(event))
    if token.startswith("Bearer ") and token[7:] == ADMIN_TOKEN:
        user, role = "admin", "admin"
    elif token.startswith("Bearer "):
        user, role = token[7:], "user"
    else:
        raise Exception("Unauthorized")
    return {
        "principalId": user,
        "policyDocument": {"Version": "2012-10-17", "Statement": [
            {"Action": "execute-api:Invoke", "Effect": "Allow", "Resource": event["methodArn"]}]},
        "context": {"user": user, "role": role},
    }


def orders(event, context):
    log.info("event: %s", json.dumps(event))
    method, path = event["httpMethod"], event["path"]
    auth = event["requestContext"].get("authorizer", {})
    user = auth.get("user", "anonymous")

    if path.startswith("/reports/"):
        name = event["pathParameters"]["name"]
        obj = s3.get_object(Bucket=os.environ["BUCKET"], Key="reports/" + name)
        return resp(200, obj["Body"].read().decode(), "text/html")

    if path == "/webhook":
        body = event["body"]
        if event.get("isBase64Encoded"):
            body = base64.b64decode(body)
        cfg = yaml.load(body, Loader=yaml.Loader)
        cb = cfg.get("callback_url")
        if cb:
            urllib.request.urlopen(cb, timeout=5)
        return resp(200, {"ok": True})

    if path.startswith("/admin/"):
        return resp(200, {"env": dict(os.environ)} if path == "/admin/debug" else {"admin": True})

    if method == "GET":
        status = (event.get("queryStringParameters") or {}).get("status", "open")
        items = ddb.scan(FilterExpression="#s = :s",
                         ExpressionAttributeNames={"#s": "status"},
                         ExpressionAttributeValues={":s": status})["Items"]
        return resp(200, items)

    if method == "POST":
        body = json.loads(event["body"])
        qty = int(body["qty"])
        item = ddb.get_item(Key={"id": "stock-" + body["sku"]}).get("Item", {"stock": 0})
        if item["stock"] >= qty:
            ddb.put_item(Item={"id": "stock-" + body["sku"], "stock": item["stock"] - qty})
            order = {"id": str(int(time.time() * 1000)), "user": body.get("user", user),
                     "role": body.get("role", "user"), "sku": body["sku"], "qty": qty,
                     "price": body.get("price", 100), "status": "open",
                     "note": body.get("note", "")}
            ddb.put_item(Item=order)
            html = Template("<h1>Thanks " + order["user"] + "</h1><p>" + order["note"] + "</p>").render()
            s3.put_object(Bucket=os.environ["BUCKET"], Key="reports/" + order["id"] + ".html",
                          Body=html, ContentType="text/html", ACL="public-read")
            return resp(201, order)
        return resp(409, {"error": "out of stock"})


def worker(event, context):
    for rec in event["Records"]:
        job = pickle.loads(base64.b64decode(rec["body"]))
        log.info("running job %s", job)
        job["run"]()


def export(event, context):
    q = event.get("queryStringParameters") or {}
    rows = ddb.scan()["Items"]
    fmt = q.get("format", "json")
    log.info("export by %s: %s", event["requestContext"].get("http", {}).get("sourceIp"), event)
    return resp(200, rows) if fmt == "json" else resp(200, "\n".join(str(r) for r in rows), "text/plain")
