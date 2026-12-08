"""Tiny client for Steam's UI debugging port (Chrome DevTools Protocol).

Steam's Game Mode menus run in a web engine. When the file
~/.steam/steam/.cef-enable-remote-debugging exists (Decky Loader creates it),
Steam listens on 127.0.0.1:8080 and lets local programs run JavaScript in the UI.
Standard library only.
"""
import base64
import json
import os
import socket
import struct
import urllib.request

PORT = 8080


def find_page(title="SharedJSContext"):
    with urllib.request.urlopen("http://127.0.0.1:%d/json" % PORT, timeout=2) as r:
        for p in json.load(r):
            if p.get("title") == title:
                return p["webSocketDebuggerUrl"]
    return None


class CDP:
    def __init__(self, ws_url, timeout=5):
        hostport, path = ws_url[len("ws://"):].split("/", 1)
        host, port = hostport.split(":")
        self.sock = socket.create_connection((host, int(port)), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((
            "GET /%s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\n"
            "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n" % (path, hostport, key)).encode())
        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("handshake failed")
            resp += chunk
        if b" 101 " not in resp.split(b"\r\n", 1)[0]:
            raise ConnectionError(resp.split(b"\r\n", 1)[0].decode(errors="replace"))
        self.buf = resp.split(b"\r\n\r\n", 1)[1]
        self.next_id = 1
        self.events = []

    def fileno(self):
        return self.sock.fileno()

    # ---- websocket framing ----
    def _send(self, text):
        data = text.encode()
        mask = os.urandom(4)
        n = len(data)
        if n < 126:
            hdr = struct.pack("!BB", 0x81, 0x80 | n)
        elif n < 65536:
            hdr = struct.pack("!BBH", 0x81, 0x80 | 126, n)
        else:
            hdr = struct.pack("!BBQ", 0x81, 0x80 | 127, n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(hdr + mask + masked)

    def _need(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("closed")
            self.buf += chunk

    def _frame(self):
        self._need(2)
        b0, b1 = self.buf[0], self.buf[1]
        n = b1 & 0x7F
        off = 2
        if n == 126:
            self._need(4)
            n = struct.unpack("!H", self.buf[2:4])[0]
            off = 4
        elif n == 127:
            self._need(10)
            n = struct.unpack("!Q", self.buf[2:10])[0]
            off = 10
        self._need(off + n)
        payload, self.buf = self.buf[off:off + n], self.buf[off + n:]
        return b0, payload

    def recv(self):
        """Next complete JSON message."""
        data = b""
        while True:
            b0, payload = self._frame()
            op = b0 & 0x0F
            if op == 8:
                raise ConnectionError("closed by Steam")
            if op == 9:      # ping -> ignore (Steam doesn't require pong)
                continue
            data += payload
            if b0 & 0x80:
                return json.loads(data)

    def has_buffered(self):
        return bool(self.buf)

    # ---- CDP ----
    def call(self, method, **params):
        i = self.next_id
        self.next_id += 1
        self._send(json.dumps({"id": i, "method": method, "params": params}))
        while True:
            msg = self.recv()
            if msg.get("id") == i:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                return msg.get("result")
            self.events.append(msg)

    def eval(self, expr):
        r = self.call("Runtime.evaluate", expression=expr, returnByValue=True,
                      awaitPromise=True)
        if r.get("exceptionDetails"):
            raise RuntimeError(r["exceptionDetails"].get("exception", {})
                               .get("description", str(r["exceptionDetails"])))
        return r["result"].get("value")

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


if __name__ == "__main__":
    import sys
    c = CDP(find_page(sys.argv[2] if len(sys.argv) > 2 else "SharedJSContext"))
    print(json.dumps(c.eval(sys.argv[1]), indent=1))
