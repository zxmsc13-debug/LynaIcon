# python presence_server.py  (run on your VPS, port 8080)
import hashlib, os, re, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs

seen = {}  # nick -> (time, cosmetics)
LOOK = r"(-1|[0-4]),(-1|[0-4]),(-1|[0-4]),[01],[0-9a-f]{6},(0|[5-9][0-9]|1[0-4][0-9]|150)"
codes = {}
STORE = os.environ.get("STORE", "codes")
ABC = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
os.makedirs(STORE, exist_ok=True)

events = []  # (number, room, nick, emote, time)
number = 0
changed = threading.Condition()
last_emote = {}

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
        if not 0 < size <= 64:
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
        if self.path == "/c":
            return self.save_config(size)
        if self.path == "/emote":
            return self.send_emote(size)
        if not 0 < size <= 64:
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
