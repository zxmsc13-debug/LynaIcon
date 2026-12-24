# python presence_server.py  (run on your VPS, port 8080)
import os, re, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

seen = {}

class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def do_GET(self):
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
        if not 0 < size <= 16:
            return self.send_error(400)
        nick = self.rfile.read(size).decode("ascii", "ignore")
        if not re.fullmatch(r"[A-Za-z0-9_]{3,16}", nick):
            return self.send_error(400)
        now = time.time()
        for name, last in list(seen.items()):
            if now - last > 60:
                seen.pop(name, None)
        if len(seen) < 5000:
            seen[nick.lower()] = now
        body = "\n".join(list(seen)).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass

ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", 8080))), Handler).serve_forever()
