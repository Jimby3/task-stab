import socket
import threading
import time


class FakePrinter:
    """Threaded TCP listener. mode: ok, stall_after(n), close_after(n). For refuse, use a closed port."""

    def __init__(self, mode="ok", n=0):
        self.mode, self.n = mode, n
        self.received = []  # one bytes object per connection
        self.connections = 0
        self.active = 0
        self.max_active = 0
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(5)
        self.port = self.srv.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(c,), daemon=True).start()

    def _handle(self, c):
        self.connections += 1
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        buf = b""
        idx = len(self.received)
        self.received.append(buf)
        try:
            while True:
                chunk = c.recv(4096)
                if not chunk:
                    break
                buf += chunk
                self.received[idx] = buf
                if self.mode in ("stall_after", "close_after") and len(buf) >= self.n:
                    if self.mode == "close_after":
                        c.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\x01\x00\x00\x00\x00\x00\x00\x00")
                        break
                    time.sleep(60)  # stall: never read again
                    break
        finally:
            self.active -= 1
            c.close()

    def close(self):
        self.srv.close()


def closed_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port
