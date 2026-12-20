import json
from datetime import datetime
from collections import deque, Counter

WINDOW = 600 # 10 minutes in seconds 

IPdict = {
    # IP 
    #   timestamps deque(timestamp, username) 
    #   flagged after 5 failed attempts in 10 minutes
    #   alert after successful login if flagged 
    #   usernames Counter(username: count) 
    #   alarm to sound if IP has more than 3 usernames in 10 minutes 
}

example = {
  "eventTime": "2026-12-01T10:15:30Z",
  "eventName": "ConsoleLogin",
  "sourceIPAddress": "203.0.113.5",
  "userIdentity": {"type": "IAMUser", "userName": "alice"},
  "responseElements": {"ConsoleLogin": "Failure"},
  "additionalEventData": {"MFAUsed": "No"}
}

def convert_iso_to_timestamp(iso_string):
    dt = datetime.fromisoformat(iso_string.replace("Z", "+00:00"))
    return int(dt.timestamp())


def push(win, counts, ts, user):
    win.append((ts, user))
    counts[user] += 1
    while win and win[0][0] <= ts-WINDOW:
        _, old = win.popleft()
        counts[old] -= 1
        if counts[old] == 0: 
            del counts[old] 

def process_log_entry(log_entry):
    try:
        ip_address = log_entry.get('sourceIPAddress')
        iso_timestamp = log_entry.get('eventTime')
        username = (log_entry.get('userIdentity') or {}).get('userName')
        timestamp_seconds = convert_iso_to_timestamp(iso_timestamp)
        login_failure = (log_entry.get('responseElements') or {}).get('ConsoleLogin') == 'Failure'

        if ip_address not in IPdict:
            entry = IPdict.setdefault(ip_address, {
                'timestamps': deque(),
                'flagged': False,
                'alert': False,
                'usernames': Counter(),
                'alarm': False,
            })
        
        if ip_address in IPdict:
            if login_failure:
                push(IPdict[ip_address]['timestamps'], IPdict[ip_address]['usernames'], timestamp_seconds, username)
                
                if len(IPdict[ip_address]['timestamps']) >= 5:
                    IPdict[ip_address]['flagged'] = True 
                
                if len(IPdict[ip_address]['usernames']) >= 3:
                    IPdict[ip_address]['alarm'] = True

            if not login_failure and IPdict[ip_address]['flagged']:
                IPdict[ip_address]['alert'] = True

            if not login_failure and not IPdict[ip_address]['alert']:
                IPdict[ip_address]['flagged'] = False
                #IPdict[ip_address]['alarm'] = False

    except Exception as e:
        print(f"Error processing log entry: {e}")

processed_entry = process_log_entry(example)
print(json.dumps(IPdict, indent=2, default=str))


