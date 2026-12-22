import heapq
import json
import sys
from collections import defaultdict, deque, Counter
from datetime import datetime, timezone

WINDOW = 600          # 10 minutes in seconds
BRUTE_THRESHOLD = 5   # failures for one (ip, user) inside WINDOW
SPRAY_THRESHOLD = 3   # distinct users failed by one ip inside WINDOW
LATENESS = 300        # how far behind the newest event an event may arrive


def parse_ts(iso):
    dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


def to_iso(ts):
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_event(rec):
    """One raw record -> event dict, or None if irrelevant/malformed."""
    try:
        if rec.get("eventName") != "ConsoleLogin":
            return None
        result = (rec.get("responseElements") or {}).get("ConsoleLogin")
        if result not in ("Success", "Failure"):
            return None
        return {
            "ts": parse_ts(rec["eventTime"]),
            "ip": rec["sourceIPAddress"],
            "user": (rec.get("userIdentity") or {}).get("userName"),  # None for root/federated
            "ok": result == "Success",
            "mfa": (rec.get("additionalEventData") or {}).get("MFAUsed"),
        }
    except (KeyError, ValueError, TypeError, AttributeError):
        return None


def alert(kind, ts, **fields):
    return {"type": kind, "time": to_iso(ts), **fields}


class Detector:
    def __init__(self, lateness=LATENESS):
        self.lateness = lateness
        self.buf = []            # min-heap of (ts, seq, event): the reorder buffer
        self.seq = 0             # tie-breaker so the heap never compares dicts
        self.newest = 0          # newest event time seen
        self.released = 0        # time of the last event handed to _process
        self.dropped = 0         # events that arrived too late to order
        self.last_sweep = 0

        self.pair_win = defaultdict(deque)    # (ip, user) -> failure timestamps
        self.ip_win = defaultdict(deque)      # ip -> (ts, user) failures
        self.ip_users = defaultdict(Counter)  # ip -> user -> failures in window
        self.last_fail = {}                   # pair -> last failure while over threshold
        self.brute_alerted = {}               # pair -> time of last brute-force alert
        self.spray_alerted = {}               # ip -> time of last spraying alert

    # ---- public API ----
    def ingest(self, rec):
        """Feed one raw record; returns the alerts it caused (possibly none)."""
        e = parse_event(rec)
        if e is None:
            return []
        if e["ts"] < self.released:       # older than something already processed
            self.dropped += 1
            return []
        heapq.heappush(self.buf, (e["ts"], self.seq, e))
        self.seq += 1
        self.newest = max(self.newest, e["ts"])
        return self._release(self.newest - self.lateness)

    def flush(self):
        """Call at shutdown / end of stream: process whatever is still buffered."""
        return self._release(float("inf"))

    # ---- internals ----
    def _release(self, upto):
        alerts = []
        while self.buf and self.buf[0][0] <= upto:
            ts, _, e = heapq.heappop(self.buf)
            self.released = ts
            alerts += self._process(e)
        return alerts

    @staticmethod
    def _should_alert(seen, key, ts):
        """Alert once per key per WINDOW so a continuing attack doesn't spam."""
        last = seen.get(key)
        if last is None or ts - last > WINDOW:
            seen[key] = ts
            return True
        return False

    def _trim_ip(self, ip, cutoff):
        iw, users = self.ip_win[ip], self.ip_users[ip]
        while iw and iw[0][0] <= cutoff:
            _, old = iw.popleft()
            users[old] -= 1
            if users[old] == 0:
                del users[old]

    def _sweep(self, now):
        """Drop idle state so memory stays bounded (spoofed-IP floods)."""
        cutoff = now - WINDOW
        for pair, w in list(self.pair_win.items()):
            while w and w[0] <= cutoff:
                w.popleft()
            if not w:
                del self.pair_win[pair]
        for ip in list(self.ip_win):
            self._trim_ip(ip, cutoff)
            if not self.ip_win[ip]:
                del self.ip_win[ip], self.ip_users[ip]
        for d in (self.last_fail, self.brute_alerted, self.spray_alerted):
            for k in [k for k, t in d.items() if t < cutoff]:
                del d[k]
        self.last_sweep = now

    def _process(self, e):
        ts, ip, user = e["ts"], e["ip"], e["user"]
        pair = (ip, user)
        alerts = []
        if ts - self.last_sweep >= WINDOW:
            self._sweep(ts)

        if e["ok"]:
            if e["mfa"] == "No":
                alerts.append(alert("no_mfa_login", ts, ip=ip, user=user))
            # success "follows" failures: same ip+user, within WINDOW of the last
            # failure that had the pair over the threshold
            lf = self.last_fail.pop(pair, None)
            if lf is not None and ts - lf <= WINDOW:
                alerts.append(alert("compromised", ts, ip=ip, user=user))
            return alerts

        if user is None:
            return alerts  # can't attribute the failure to a user

        # --- brute force: per (ip, user) ---
        w = self.pair_win[pair]
        w.append(ts)
        while w and w[0] <= ts - WINDOW:
            w.popleft()
        if len(w) >= BRUTE_THRESHOLD:
            self.last_fail[pair] = ts
            if self._should_alert(self.brute_alerted, pair, ts):
                alerts.append(alert("brute_force", ts, ip=ip, user=user,
                                    failures=len(w), window_start=to_iso(w[0])))

        # --- spraying: per ip, distinct users ---
        self.ip_win[ip].append((ts, user))
        self.ip_users[ip][user] += 1
        self._trim_ip(ip, ts - WINDOW)
        users = self.ip_users[ip]
        if len(users) >= SPRAY_THRESHOLD and self._should_alert(self.spray_alerted, ip, ts):
            alerts.append(alert("spraying", ts, ip=ip, users=sorted(users)))
        return alerts


if __name__ == "__main__":
    with open(sys.argv[1]) as f:
        records = json.load(f).get("Records", [])

    det = Detector()
    for rec in records:                    # stand-in for a live feed (queue, tail, stream)
        for a in det.ingest(rec):
            print(json.dumps(a, indent=2))
    for a in det.flush():                  # end of stream
        print(json.dumps(a, indent=2))
    print(f"Late events dropped: {det.dropped}", file=sys.stderr)



