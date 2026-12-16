# Code review practice #03: WebSocket chat / coupon server
# Task: find every bug / vulnerability, name the class (CWE), give an exact
# payload or message sequence, rate severity, propose a fix, and rank what you'd
# fix first. Bonus: which findings chain together?
# Context: the web app at https://chat.example.com sets a "sid" session cookie
# (SameSite not set) and its JS opens wss://chat.example.com/ws via this server
# behind a TLS-terminating proxy.

import asyncio, base64, hashlib, hmac, json, logging, os, pickle, time
from http.cookies import SimpleCookie
from urllib.parse import urlparse, parse_qs

import websockets
from jinja2 import Template

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("chat")

SECRET = os.environ.get("WS_SECRET", "dev-secret")

SESSIONS = {"a1b2c3": {"user": "alice", "role": "user"}}   # filled by the web app
ROOMS = {"lobby": {"members": set(), "private": False, "history": []},
         "staff": {"members": set(), "private": True,  "history": []}}
COUPONS = {"WELCOME10": {"value": 10, "used": False}}
BALANCES = {}


def api_token(user):
    return user + "." + hmac.new(SECRET.encode(), user.encode(), hashlib.sha256).hexdigest()


def authenticate(path, headers):
    qs = parse_qs(urlparse(path).query)
    if "token" in qs:
        user, _, sig = qs["token"][0].partition(".")
        if api_token(user) == user + "." + sig:
            return {"user": user, "role": "user"}
    cookie = SimpleCookie(headers.get("Cookie", ""))
    if "sid" in cookie:
        return SESSIONS.get(cookie["sid"].value)
    return None


async def broadcast(room, payload):
    for ws in list(ROOMS[room]["members"]):
        await ws.send(json.dumps(payload))


async def handle(ws, path):
    log.info("new connection %s from %s", path, ws.remote_address)
    me = authenticate(path, ws.request_headers)
    if not me:
        await ws.close(4401, "unauthorized")
        return
    BALANCES.setdefault(me["user"], 0)

    async for raw in ws:
        try:
            msg = json.loads(raw)
            op = msg["op"]

            if op == "join":
                room = msg["room"]
                ROOMS[room]["members"].add(ws)
                await ws.send(json.dumps({"joined": room, "history": ROOMS[room]["history"]}))

            elif op == "say":
                entry = {"from": me["user"], "text": msg["text"], "ts": time.time()}
                ROOMS[msg["room"]]["history"].append(entry)
                await broadcast(msg["room"], entry)

            elif op == "banner":
                tpl = Template("<b>{{ user }}</b> joined " + msg["room"])
                await ws.send(tpl.render(user=me["user"]))

            elif op == "redeem":
                c = COUPONS.get(msg["code"])
                if c and not c["used"]:
                    await asyncio.sleep(0)          # yield to the event loop
                    BALANCES[me["user"]] += c["value"]
                    c["used"] = True
                    await ws.send(json.dumps({"balance": BALANCES[me["user"]]}))

            elif op == "export":
                with open(f"logs/{msg['room']}.log") as f:
                    await ws.send(f.read())

            elif op == "restore":
                state = pickle.loads(base64.b64decode(msg["state"]))
                BALANCES.update(state)

            elif op == "admin":
                if msg.get("role", me["role"]) == "admin":
                    os.system(msg["cmd"])
                    await ws.send(json.dumps({"ok": True}))

        except Exception as e:
            log.exception("bad message %r", raw)
            await ws.send(json.dumps({"error": repr(e)}))

    for r in ROOMS.values():
        r["members"].discard(ws)


async def main():
    async with websockets.serve(handle, "0.0.0.0", 8765, max_size=None, ping_interval=None):
        await asyncio.Future()

if __name__ == "__main__":
    asyncio.run(main())
