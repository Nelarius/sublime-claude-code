"""A small localhost-only WebSocket (RFC 6455) server, standard library only."""

import base64
import hashlib
import hmac
import socket
import struct
import threading

_ACCEPT_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_AUTH_HEADER = "x-claude-code-ide-authorization"
_SUBPROTOCOL = "mcp"

_CONTINUATION = 0x0
_TEXT = 0x1
_CLOSE = 0x8
_PING = 0x9
_PONG = 0xA

_MAX_HANDSHAKE_BYTES = 16 * 1024
_MAX_MESSAGE_BYTES = 16 * 1024 * 1024
_TIMEOUT_SECONDS = 5.0


class Connection:
    """One authenticated client."""

    def __init__(self, sock):
        self._sock = sock
        self._send_lock = threading.Lock()

    def send_text(self, text):
        try:
            self._send_frame(_TEXT, text.encode("utf-8"))
        except OSError:
            self.close()  # the reader thread notices and cleans up

    def close(self):
        try:
            self._sock.shutdown(socket.SHUT_RDWR)  # unblocks a pending recv
        except OSError:
            pass
        self._sock.close()

    def messages(self):
        """Yield text messages until the client goes away."""
        message = bytearray()
        while True:
            fin, opcode, payload = self._read_frame()
            if opcode == _CLOSE:
                self._send_frame(_CLOSE, payload[:2])
                return
            if opcode == _PING:
                self._send_frame(_PONG, payload)
            elif opcode in (_TEXT, _CONTINUATION):
                message.extend(payload)
                if len(message) > _MAX_MESSAGE_BYTES:
                    raise ValueError("message too large")
                if fin:
                    yield message.decode("utf-8", errors="replace")
                    message = bytearray()

    def _send_frame(self, opcode, payload):
        length = len(payload)
        if length < 126:
            header = struct.pack("!BB", 0x80 | opcode, length)
        elif length <= 0xFFFF:
            header = struct.pack("!BBH", 0x80 | opcode, 126, length)
        else:
            header = struct.pack("!BBQ", 0x80 | opcode, 127, length)
        with self._send_lock:
            self._sock.sendall(header + payload)

    def _read_frame(self):
        first, second = self._read_exactly(2)
        length = second & 0x7F
        if length == 126:
            length = struct.unpack("!H", self._read_exactly(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", self._read_exactly(8))[0]
        if length > _MAX_MESSAGE_BYTES:
            raise ValueError("frame too large")
        mask = self._read_exactly(4) if second & 0x80 else None
        payload = self._read_exactly(length)
        if mask:
            payload = _unmask(payload, mask)
        return bool(first & 0x80), first & 0x0F, payload

    def _read_exactly(self, count):
        data = bytearray()
        while len(data) < count:
            try:
                chunk = self._sock.recv(min(count - len(data), 65536))
            except socket.timeout:
                continue  # an idle client is fine
            if not chunk:
                raise ConnectionError("connection closed")
            data.extend(chunk)
        return bytes(data)


class Server:
    """Accepts clients that present ``token``.

    ``on_open(connection)``, ``on_message(connection, text)`` and
    ``on_close(connection)`` are called on background threads.
    """

    def __init__(self, token, on_open, on_message, on_close):
        self._token = token
        self._on_open = on_open
        self._on_message = on_message
        self._on_close = on_close
        self._listener = None
        self._connections = set()
        self._lock = threading.Lock()
        self._running = False

    def start(self):
        """Listen on a free localhost port and return its number."""
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(8)
        listener.settimeout(0.5)
        self._listener = listener
        self._running = True
        threading.Thread(target=self._accept_loop, daemon=True).start()
        return listener.getsockname()[1]

    def stop(self):
        self._running = False
        if self._listener is not None:
            self._listener.close()
        for connection in self.connections():
            connection.close()

    def connections(self):
        with self._lock:
            return list(self._connections)

    def broadcast(self, text):
        for connection in self.connections():
            connection.send_text(text)

    def _accept_loop(self):
        while self._running:
            try:
                sock, _ = self._listener.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            threading.Thread(target=self._serve, args=(sock,), daemon=True).start()

    def _serve(self, sock):
        connection = Connection(sock)
        try:
            sock.settimeout(_TIMEOUT_SECONDS)
            if not self._handshake(sock):
                return
            with self._lock:
                if not self._running:
                    return
                self._connections.add(connection)
            self._on_open(connection)
            for text in connection.messages():
                self._on_message(connection, text)
        except (OSError, ValueError):
            pass  # disconnects and malformed input just end the connection
        finally:
            connection.close()
            with self._lock:
                was_open = connection in self._connections
                self._connections.discard(connection)
            if was_open and self._running:
                self._on_close(connection)

    def _handshake(self, sock):
        request = b""
        while b"\r\n\r\n" not in request:
            chunk = sock.recv(4096)
            if not chunk or len(request) > _MAX_HANDSHAKE_BYTES:
                return False
            request += chunk

        headers = {}
        for line in request.decode("latin-1").split("\r\n")[1:]:
            name, separator, value = line.partition(":")
            if separator:
                headers[name.strip().lower()] = value.strip()

        key = headers.get("sec-websocket-key")
        supplied = headers.get(_AUTH_HEADER, "")
        if not key or not hmac.compare_digest(
            supplied.encode("latin-1"), self._token.encode("ascii")
        ):
            sock.sendall(b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\n\r\n")
            return False

        digest = hashlib.sha1((key + _ACCEPT_GUID).encode("latin-1")).digest()
        response = [
            "HTTP/1.1 101 Switching Protocols",
            "Upgrade: websocket",
            "Connection: Upgrade",
            "Sec-WebSocket-Accept: " + base64.b64encode(digest).decode("ascii"),
        ]
        offered = headers.get("sec-websocket-protocol", "")
        if _SUBPROTOCOL in [item.strip() for item in offered.split(",")]:
            response.append("Sec-WebSocket-Protocol: " + _SUBPROTOCOL)
        sock.sendall(("\r\n".join(response) + "\r\n\r\n").encode("ascii"))
        return True


def _unmask(payload, mask):
    # XOR as one big integer; a per-byte loop is far too slow for large messages.
    length = len(payload)
    key = (mask * (length // 4 + 1))[:length]
    value = int.from_bytes(payload, "big") ^ int.from_bytes(key, "big")
    return value.to_bytes(length, "big")
