# python presence_server.py  (run on your VPS, port 8080)
import hashlib, os, re, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs

seen = {}  # nick -> (time, cosmetics)
LEGACY_LOOK = (
    r"(-1|[0-4]),(-1|[0-4]),(-1|[0-4]),[01],[0-9a-f]{6},"
    r"(0|[5-9][0-9]|1[0-4][0-9]|150),(-1|0),(-1|[0-9]|1[0-5])"
)
EXTENDED_LOOK = LEGACY_LOOK + r",(-1|0),(-1|0),(-1|0),(-1|0),(-1|0)"
MODEL_LOOK = EXTENDED_LOOK + r",(0|1|2)"
LOOK = r"(?:" + LEGACY_LOOK + r"|" + EXTENDED_LOOK + r"|" + MODEL_LOOK + r")"
codes = {}
STORE = os.environ.get("STORE", "codes")
ABC = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
os.makedirs(STORE, exist_ok=True)

# permanent player numbers, bound to a hardware hash: "hwid uid nick" lines
UID_FILE = os.path.join(STORE, "hwids.txt")
OLD_FILE = os.path.join(STORE, "uids.txt")  # numbers given by nick before
machines, nicks, old = {}, {}, {}
uid_lock = threading.Lock()
if os.path.isfile(OLD_FILE):
    with open(OLD_FILE) as f:
        for row in f:
            name, _, value = row.strip().partition(" ")
            if value.isdigit():
                old[name] = int(value)
if os.path.isfile(UID_FILE):
    with open(UID_FILE) as f:
        for row in f:
            parts = row.split()
            if len(parts) == 3 and parts[1].isdigit():
                machines[parts[0]] = nicks_uid = int(parts[1])
                nicks[parts[2]] = nicks_uid

events = []  # (number, room, nick, emote, time)
number = 0
changed = threading.Condition()
last_emote = {}

# parties: code -> {token: (time, nick, server, lines)}; kept in memory only
parties = {}
party_lock = threading.Lock()
PARTY_TTL = 12
PARTY_SIZE = 8
NUMBER = r"-?[0-9]{1,8}"
PARTY_POS = rf"P {NUMBER} {NUMBER} {NUMBER} [a-z0-9_.:/-]{{1,64}}"
PARTY_MARK = rf"M {NUMBER} {NUMBER} {NUMBER} [^\x00-\x1f\x7f§]{{1,32}}"
PARTY_PING = rf"G {NUMBER} {NUMBER} {NUMBER} [a-z0-9_.:/-]{{1,64}} {NUMBER}( [0-5])?"
# extra rows: pattern and how many of each one request may carry
PARTY_EXTRA = (
    (rf"V {NUMBER} {NUMBER} {NUMBER} {NUMBER} {NUMBER} {NUMBER}", 1),
    (rf"C {NUMBER} [^\x00-\x1f\x7f§]{{1,100}}", 3),
    (rf"A (sos|death|totem|armor) {NUMBER}( {NUMBER} {NUMBER} {NUMBER} [a-z0-9_.:/-]{{1,64}})?", 4),
    (rf"T [A-Za-z0-9_]{{3,16}} {NUMBER}", 1),
    (r"W [a-z0-9_.:-]{1,64}", 1),
    (r"I (-|[0-9]{1,2}:[a-z0-9_]{1,64}:[0-9]{1,2}:[0-9]{1,3}:[01](;[0-9]{1,2}:[a-z0-9_]{1,64}:[0-9]{1,2}:[0-9]{1,3}:[01]){0,40})", 1),
)
PARTY_ORDER = r"(K|L) [A-Za-z0-9_]{3,16}|O [01]"
leaders = {}  # code -> {"token", "closed", "banned"}


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def reply(self, text):
        body = text.encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def save_config(self, size):
        if not 6 < size <= 16000:
            return self.send_error(400)
        data = self.rfile.read(size)
        if not re.fullmatch(rb"LYNA1:[A-Za-z0-9+/=]+", data):
            return self.send_error(400)
        # the same config always gets the same code
        code = "".join(ABC[b % 32] for b in hashlib.sha256(data).digest()[:8])
        if code not in codes:
            if len(codes) >= 5000:
                codes.pop(next(iter(codes)))
            codes[code] = data.decode()
            if len(os.listdir(STORE)) < 5000:
                with open(os.path.join(STORE, code), "wb") as f:
                    f.write(data)
        self.reply(code)

    def send_emote(self, size):
        global number
        if not 0 < size <= 256:
            return self.send_error(400)
        text = self.rfile.read(size).decode("ascii", "ignore")
        match = re.fullmatch(r"([A-Za-z0-9_]{3,16}) ([0-9]) ([0-9a-f]{16})", text)
        if not match:
            return self.send_error(400)
        nick, emote, room = match.groups()
        with changed:
            now = time.time()
            if now - last_emote.get(nick.lower(), 0) >= 0.8:
                if len(last_emote) > 5000:
                    last_emote.clear()
                last_emote[nick.lower()] = now
                number += 1
                events.append((number, room, nick, emote, now))
                del events[:-500]
                changed.notify_all()
        self.reply("ok")

    def give_uid(self, size):
        if not 0 < size <= 128:
            return self.send_error(400)
        text = self.rfile.read(size).decode("ascii", "ignore")
        match = re.fullmatch(r"([A-Za-z0-9_]{3,16}) ([0-9a-f]{64}) ([0-9]{1,5})", text)
        if not match:
            return self.send_error(400)
        name, hwid, claim = match.group(1).lower(), match.group(2), int(match.group(3))
        with uid_lock:
            uid = machines.get(hwid)
            if uid is None:
                if len(machines) >= 20000:
                    return self.send_error(503)
                taken = set(machines.values())
                # keep the number given by nick before, or the one the client remembers
                uid = old.get(name) or claim
                if not uid or uid in taken:
                    uid = max(taken | set(old.values()), default=0) + 1
                machines[hwid] = uid
            elif nicks.get(name) == uid:
                return self.reply(str(uid))
            nicks[name] = uid
            with open(UID_FILE, "a") as f:
                f.write(f"{hwid} {uid} {name}\n")
        self.reply(str(uid))

    def party(self, size):
        # "CODE token nick server [leave]", then an optional "P x y z dim" up to 16 "M x y z name"
        # and one "G x y z dim id" (a marker placed with the mouse wheel)
        if not 0 < size <= 12288:
            return self.send_error(400)
        rows = self.rfile.read(size).decode("utf-8", "ignore").split("\n")
        head = re.fullmatch(
            r"([A-Z2-9]{8}) ([0-9a-f]{32}) ([A-Za-z0-9_]{3,16}) ([0-9a-f]{16})( leave)?", rows[0])
        body = rows[1:]
        positions = [r for r in body if re.fullmatch(PARTY_POS, r)]
        marks = [r for r in body if re.fullmatch(PARTY_MARK, r)]
        pings = [r for r in body if re.fullmatch(PARTY_PING, r)]
        orders = [r for r in body if re.fullmatch(PARTY_ORDER, r)]
        extra = 0
        for pattern, limit in PARTY_EXTRA:
            found = sum(1 for r in body if re.fullmatch(pattern, r))
            if found > limit:
                return self.send_error(400)
            extra += found
        if (not head or len(orders) > 1 or len(positions) > 1 or len(marks) > 16 or len(pings) > 1
                or len(positions) + len(marks) + len(pings) + len(orders) + extra != len(body)):
            return self.send_error(400)
        code, token, nick, server, leave = head.groups()
        now = time.time()
        with party_lock:
            for key, members in list(parties.items()):
                for t, m in list(members.items()):
                    if now - m[0] > PARTY_TTL:
                        del members[t]
                if not members:
                    del parties[key]
            for key in list(leaders):
                if key not in parties:
                    del leaders[key]
            members = parties.get(code, {})
            if leave:
                members.pop(token, None)
                return self.reply("ok")
            lead = leaders.get(code)
            if lead and nick.lower() in lead["banned"]:
                return self.reply("kicked")
            # the same player after a restart replaces the old entry
            for t, m in list(members.items()):
                if t != token and m[1].lower() == nick.lower():
                    del members[t]
                    if lead and lead["token"] == t:
                        lead["token"] = token
            if token not in members:
                if lead and lead["closed"] and lead["token"] != token:
                    return self.reply("closed")
                if len(members) >= PARTY_SIZE or code not in parties and len(parties) >= 2000:
                    return self.reply("full")
            # orders are not passed on to the others
            members[token] = (now, nick, server, [r for r in body if r not in orders])
            parties[code] = members
            lead = leaders.setdefault(code, {"token": token, "closed": False, "banned": set()})
            if lead["token"] not in members:
                lead["token"] = next(iter(members))
            if orders and lead["token"] == token:
                what, _, value = orders[0].partition(" ")
                if what == "O":
                    lead["closed"] = value == "1"
                for t, m in list(members.items()):
                    if t != token and m[1].lower() == value.lower():
                        if what == "L":
                            lead["token"] = t
                        elif what == "K":
                            lead["banned"].add(value.lower())
                            del members[t]
            lines = ["ok", f"H {members[lead['token']][1]} {int(lead['closed'])}"]
            for t, (_, other, where, rows) in members.items():
                if t != token:
                    lines.append(f"U {other} {where}")
                    lines.extend(rows)
        self.reply("\n".join(lines))

    def wait_emotes(self, query):
        # held open until somebody in the room dances, 25 seconds at most
        try:
            after = int(query.get("after", ["-1"])[0])
        except ValueError:
            return self.send_error(400)
        room = query.get("room", [""])[0]
        end = time.time() + 25
        found = []
        with changed:
            # -1 or a number from before a restart: only tell the current number
            while 0 <= after <= number:
                now = time.time()
                found = [e for e in events if e[1] == room and e[0] > after and now - e[4] < 3]
                if found or now >= end:
                    break
                changed.wait(end - now)
            now = time.time()
            lines = [str(number)] + [f"{e[2]} {e[3]} {int((now - e[4]) * 1000)}" for e in found]
        self.reply("\n".join(lines))

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/uid":
            nick = parse_qs(url.query).get("nick", [""])[0].lower()
            return self.reply(str(nicks.get(nick, 0)))
        if url.path == "/emotes":
            return self.wait_emotes(parse_qs(url.query))
        found = re.fullmatch(r"/c/([A-Z2-9]{8})", self.path)
        if found:
            code = found.group(1)
            path = os.path.join(STORE, code)
            if code in codes:
                return self.reply(codes[code])
            if os.path.isfile(path):
                with open(path) as f:
                    return self.reply(f.read())
            return self.send_error(404)
        # lets you check in a browser that the server is running
        self.reply("LynaVisual presence server works")

    def do_POST(self):
        try:
            size = int(self.headers.get("Content-Length", 0))
        except ValueError:
            size = 0
        if self.path == "/uid":
            return self.give_uid(size)
        if self.path == "/c":
            return self.save_config(size)
        if self.path == "/emote":
            return self.send_emote(size)
        if self.path == "/party":
            return self.party(size)
        if not 0 < size <= 256:
            return self.send_error(400)
        # "nick" from old versions, "nick|cosmetics" from new ones
        text = self.rfile.read(size).decode("ascii", "ignore")
        nick, shares, look = text.partition("|")
        if not re.fullmatch(r"[A-Za-z0-9_]{3,16}", nick) or shares and not re.fullmatch(LOOK, look):
            return self.send_error(400)
        now = time.time()
        for name, (last, _) in list(seen.items()):
            if now - last > 60:
                seen.pop(name, None)
        if len(seen) < 5000 or nick.lower() in seen:
            seen[nick.lower()] = (now, look)
        # old versions only understand plain nicks
        self.reply("\n".join(name + "|" + worn if shares and worn else name
                             for name, (_, worn) in list(seen.items())))

    def log_message(self, *args):
        pass

ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", 8080))), Handler).serve_forever()
