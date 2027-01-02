"""A pretend AI server on this machine's own loopback, for tests only."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

KEY = "pretend-key"


def says(text, **extra):
    return {"choices": [{"message": {"role": "assistant", "content": text}, **extra}]}


class FakeAI:
    """Use it in a `with` block. Set the rest to change its answers."""

    def __init__(self):
        self.status = 200
        self.reply = says("Nevermore.")
        self.models = []
        self.requests = []  # (path, headers, JSON body or None)

    def __enter__(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                fake.requests.append((self.path, self.headers, None))
                self._send(200, {"data": fake.models})

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                fake.requests.append((self.path, self.headers, json.loads(body)))
                self._send(fake.status, fake.reply)

            def _send(self, status, answer):
                data = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        Thread(target=self._server.serve_forever, args=(0.02,), daemon=True).start()
        self.url = f"http://127.0.0.1:{self._server.server_port}/v1"
        return self

    def __exit__(self, *_):
        self._server.shutdown()
        self._server.server_close()
