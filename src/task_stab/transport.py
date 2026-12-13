import socket


class NotConnected(Exception):
    """No byte reached the printer."""


class Uncertain(Exception):
    """Some bytes may have reached the printer."""


def send(host, port, data, connect_timeout, send_timeout):
    try:
        s = socket.create_connection((host, port), timeout=connect_timeout)
    except OSError as e:
        raise NotConnected(f"{type(e).__name__}: {e}") from e
    try:
        s.settimeout(send_timeout)
        s.sendall(data)
        s.shutdown(socket.SHUT_WR)
    except OSError as e:
        raise Uncertain(f"{type(e).__name__}: {e}") from e
    finally:
        s.close()
    return "sent"
