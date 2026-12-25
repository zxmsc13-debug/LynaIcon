# python presence_server.py  (run on your VPS, port 8080)
import hashlib, os, re, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

seen = {}  # nick -> (time, cosmetics)
LOOK = r"(-1|[0-4]),(-1|[0-4]),(-1|[0-4]),[01],[0-9a-f]{6},(0|[5-9][0-9]|1[0-4][0-9]|150)"
codes = {}
STORE = os.environ.get("STORE", "codes")
ABC = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
os.makedirs(STORE, exist_ok=True)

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

    def do_GET(self):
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
        body = b"LynaVisual presence server works"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        try:
            size = int(self.headers.get("Content-Length", 0))
        except ValueError:
            size = 0
        if self.path == "/c":
            return self.save_config(size)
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
        body = "\n".join(name + "|" + worn if shares and worn else name
                         for name, (_, worn) in list(seen.items())).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass

ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", 8080))), Handler).serve_forever()
