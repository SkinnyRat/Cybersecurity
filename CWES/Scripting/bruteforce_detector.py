import json
import sys
from collections import defaultdict, deque, Counter
from datetime import datetime, timezone

WINDOW = 600          # 10 minutes in seconds
BRUTE_THRESHOLD = 5   # failures for one (ip, user) inside WINDOW
SPRAY_THRESHOLD = 3   # distinct users failed by one ip inside WINDOW


def parse_ts(iso):
    dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())

def to_iso(ts):
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_events(records):
    """Keep only well-formed ConsoleLogin events, sorted by time."""
    events = []
    for rec in records:
        try:
            if rec.get("eventName") != "ConsoleLogin":
                continue
            result = (rec.get("responseElements") or {}).get("ConsoleLogin")
            if result not in ("Success", "Failure"):
                continue
            events.append({
                "ts": parse_ts(rec["eventTime"]),
                "ip": rec["sourceIPAddress"],
                "user": (rec.get("userIdentity") or {}).get("userName"),  # None for root/federated
                "ok": result == "Success",
                "mfa": (rec.get("additionalEventData") or {}).get("MFAUsed"),
            })
        except (KeyError, ValueError, TypeError, AttributeError):
            continue  # malformed record: skip, never fatal
    events.sort(key=lambda e: e["ts"])
    return events


def analyze(records):
    pair_win = defaultdict(deque)    # (ip, user) -> deque of failure timestamps
    ip_win = defaultdict(deque)      # ip -> deque of (ts, user) failures
    ip_users = defaultdict(Counter)  # ip -> user -> failures currently in window
    brute, spray, no_mfa = {}, {}, []

    for e in load_events(records):
        ts, ip, user = e["ts"], e["ip"], e["user"]
        pair = (ip, user)

        if e["ok"]:
            if e["mfa"] == "No":
                no_mfa.append({"time": to_iso(ts), "ip": ip, "user": user})
            # Success "follows" the failures if same ip+user and within WINDOW
            # of the last failure that kept the pair over the threshold.
            hit = brute.get(pair)
            if hit and ts - hit["last_fail"] <= WINDOW:
                hit["compromised"] = True
            continue

        if user is None:
            continue  # can't attribute the failure to a user

        # --- brute force: per (ip, user) ---
        w = pair_win[pair]
        w.append(ts)
        while w and w[0] <= ts - WINDOW:
            w.popleft()
        if len(w) >= BRUTE_THRESHOLD:
            hit = brute.setdefault(pair, {"ip": ip, "user": user, "failures": 0, "compromised": False})
            hit.update(window_start=w[0], last_fail=ts)
            hit["failures"] = max(hit["failures"], len(w))

        # --- spraying: per ip, distinct users in window ---
        iw, users = ip_win[ip], ip_users[ip]
        iw.append((ts, user))
        users[user] += 1
        while iw and iw[0][0] <= ts - WINDOW:
            _, old = iw.popleft()
            users[old] -= 1
            if users[old] == 0:
                del users[old]
        if len(users) >= SPRAY_THRESHOLD:
            spray[ip] = {"ip": ip, "users": sorted(users), "window_start": iw[0][0], "window_end": ts}

    return {
        "brute_force": [
            {"ip": h["ip"], "user": h["user"], "failures": h["failures"],
             "window_start": to_iso(h["window_start"]), "window_end": to_iso(h["last_fail"]),
             "compromised": h["compromised"]}
            for h in brute.values()
        ],
        "spraying": [
            {**s, "window_start": to_iso(s["window_start"]), "window_end": to_iso(s["window_end"])}
            for s in spray.values()
        ],
        "no_mfa_logins": no_mfa,
    }


if __name__ == "__main__":
    with open(sys.argv[1]) as f:
        data = json.load(f)
    print(json.dumps(analyze(data.get("Records", [])), indent=2))
