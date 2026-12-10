# Code review practice #02: Flask "wallet" API
# Task: find every bug / vulnerability, name the class (CWE), describe a concrete
# exploit, rate severity, propose a fix, and rank what you'd fix first.
# Bonus: which findings chain together?

import hashlib, hmac, json, os, random, re, sqlite3, time, secrets
import jwt, requests, yaml
from flask import Flask, request, jsonify, g, render_template_string
from flask_cors import CORS

app = Flask(__name__)
CORS(app, supports_credentials=True, origins="*")

SECRET = os.environ.get("JWT_SECRET", "changeme")
WEBHOOK_KEY = os.environ.get("WEBHOOK_KEY", "").encode()

def get_db():
    if "db" not in g:
        g.db = sqlite3.connect("wallet.db")
        g.db.row_factory = sqlite3.Row
    return g.db

def auth_required(fn):
    def wrapper(*args, **kwargs):
        token = request.headers.get("Authorization", "").replace("Bearer ", "")
        try:
            g.user = jwt.decode(token, SECRET, algorithms=["HS256"])
        except Exception as e:
            app.logger.warning("auth failed for token %s: %s", token, e)
            return jsonify(error="unauthorized"), 401
        return fn(*args, **kwargs)
    wrapper.__name__ = fn.__name__
    return wrapper

@app.post("/register")
def register():
    data = request.get_json()
    if not re.match(r"^([a-zA-Z0-9]+)+@example\.com$", data["email"]):
        return jsonify(error="bad email"), 400
    salt = secrets.token_hex(8)
    pw = hashlib.sha256((salt + data["password"]).encode()).hexdigest()
    db = get_db()
    db.execute(
        "INSERT INTO users (username, email, pw, salt, role, balance) VALUES (?,?,?,?,?,?)",
        (data["username"], data["email"], pw, salt, data.get("role", "user"), 100.0),
    )
    db.commit()
    app.logger.info("registered %s", data)
    return jsonify(ok=True)

@app.post("/login")
def login():
    data = request.get_json()
    u = get_db().execute("SELECT * FROM users WHERE username = ?", (data["username"],)).fetchone()
    if not u:
        return jsonify(error="no such user"), 404
    pw = hashlib.sha256((u["salt"] + data["password"]).encode()).hexdigest()
    if pw != u["pw"]:
        return jsonify(error="wrong password"), 401
    return jsonify(token=jwt.encode({"id": u["id"], "role": u["role"]}, SECRET, algorithm="HS256"))

@app.get("/accounts/<int:uid>")
@auth_required
def account(uid):
    row = get_db().execute("SELECT id, username, email, balance FROM users WHERE id = ?", (uid,)).fetchone()
    return jsonify(dict(row))

@app.get("/search")
@auth_required
def search():
    q = request.args.get("q", "")
    rows = get_db().execute(f"SELECT id, username FROM users WHERE username LIKE '%{q}%'").fetchall()
    return jsonify([dict(r) for r in rows])

@app.post("/transfer")
@auth_required
def transfer():
    data = request.get_json()
    db = get_db()
    me = db.execute("SELECT balance FROM users WHERE id = ?", (g.user["id"],)).fetchone()
    if me["balance"] < data["amount"]:
        return jsonify(error="insufficient funds"), 400
    time.sleep(0.05)  # simulate fraud-check latency
    db.execute("UPDATE users SET balance = balance - ? WHERE id = ?", (data["amount"], g.user["id"]))
    db.execute("UPDATE users SET balance = balance + ? WHERE id = ?", (data["amount"], data["to"]))
    db.commit()
    return jsonify(ok=True)

@app.put("/settings")
@auth_required
def settings():
    db = get_db()
    for key, value in request.get_json().items():
        db.execute(f"UPDATE users SET {key} = ? WHERE id = ?", (value, g.user["id"]))
    db.commit()
    return jsonify(ok=True)

@app.post("/import")
@auth_required
def import_contacts():
    contacts = yaml.load(request.data, Loader=yaml.Loader)
    return jsonify(count=len(contacts))

@app.post("/avatar")
@auth_required
def avatar():
    r = requests.get(request.get_json()["url"], timeout=5)
    return r.content, 200, {"Content-Type": r.headers.get("Content-Type", "image/png")}

@app.post("/reset-token")
def reset_token():
    email = request.get_json()["email"]
    token = hashlib.md5(f"{email}{int(time.time())}{random.randint(0, 999)}".encode()).hexdigest()
    db = get_db()
    db.execute("UPDATE users SET reset_token = ? WHERE email = ?", (token, email))
    db.commit()
    return jsonify(ok=True)

@app.post("/webhook")
def webhook():
    sig = request.headers.get("X-Signature", "")
    expected = hmac.new(WEBHOOK_KEY, request.data, hashlib.sha256).hexdigest()
    if sig == expected:
        body = json.loads(request.data)
        db = get_db()
        db.execute("UPDATE users SET balance = balance + ? WHERE id = ?", (body["amount"], body["user"]))
        db.commit()
        return jsonify(ok=True)
    return "", 403

@app.get("/profile/<username>")
def profile(username):
    return render_template_string(f"<h1>Profile of {username}</h1>")
