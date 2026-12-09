# Code review practice #01: Flask file-sharing service
# Task: find every bug / vulnerability, name the class (CWE), describe a concrete
# exploit, rate severity, propose a fix, and rank what you'd fix first.

import os, sqlite3, hashlib, subprocess, pickle, base64, random, string
from flask import Flask, request, session, send_file, jsonify, redirect

app = Flask(__name__)
app.secret_key = "dev-secret-123"
UPLOAD_DIR = "/var/app/uploads"
db = sqlite3.connect("app.db", check_same_thread=False)

def hash_pw(pw):
    return hashlib.md5(pw.encode()).hexdigest()

@app.route("/login", methods=["POST"])
def login():
    user = request.form["username"]
    pw = request.form["password"]
    row = db.execute(
        f"SELECT id, is_admin FROM users WHERE username='{user}' AND pw='{hash_pw(pw)}'"
    ).fetchone()
    if row:
        session["uid"], session["admin"] = row
        return redirect(request.args.get("next", "/"))
    return jsonify(error=f"No such user or bad password for {user}"), 401

@app.route("/files/<int:file_id>")
def get_file(file_id):
    if "uid" not in session:
        return "login required", 401
    name = db.execute("SELECT path FROM files WHERE id=?", (file_id,)).fetchone()[0]
    return send_file(os.path.join(UPLOAD_DIR, name))

@app.route("/upload", methods=["POST"])
def upload():
    f = request.files["file"]
    dest = os.path.join(UPLOAD_DIR, request.form.get("dir", ""), f.filename)
    f.save(dest)
    db.execute("INSERT INTO files(owner, path) VALUES (?, ?)", (session["uid"], dest))
    db.commit()
    return "ok"

@app.route("/reset", methods=["POST"])
def reset():
    email = request.form["email"]
    token = "".join(random.choices(string.ascii_letters + string.digits, k=8))
    db.execute("UPDATE users SET reset_token=? WHERE email=?", (token, email))
    db.commit()
    send_mail(email, f"https://{request.headers['Host']}/reset/{token}")
    return "If the account exists, an email was sent."

@app.route("/prefs", methods=["POST"])
def prefs():
    data = base64.b64decode(request.cookies.get("prefs", ""))
    return jsonify(pickle.loads(data))

@app.route("/admin/export")
def export():
    if request.args.get("admin") == "1" or session.get("admin"):
        fmt = request.args.get("fmt", "csv")
        subprocess.run(f"python export.py --format {fmt}", shell=True)
        return send_file("/tmp/export.out")
    return "forbidden", 403
