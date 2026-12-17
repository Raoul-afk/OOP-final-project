"""Newline-delimited JSON messages shared by the client and server."""

import json


MAX_MESSAGE_BYTES = 4096


JOIN = "JOIN"
MOVE = "MOVE"
RESTART = "RESTART"
STATE = "STATE"
GAME_OVER = "GAME_OVER"
LEADERBOARD = "LEADERBOARD"
ERROR = "ERROR"
DISCONNECT = "DISCONNECT"
CHAT = "CHAT"
CHAT_BROADCAST = "CHAT_BROADCAST"
USE_HOLY_WATER = "USE_HOLY_WATER"
OPPONENT_LEFT = "OPPONENT_LEFT"


def send_msg(sock, message):
    """Send one JSON message, terminated by a newline."""
    payload = json.dumps(message, separators=(",", ":")).encode("utf-8")
    if len(payload) > MAX_MESSAGE_BYTES:
        raise ValueError("Protocol message exceeds 4096 bytes")
    payload += b"\n"
    sock.sendall(payload)


def recv_msg(sock, reader=None):
    """Receive one bounded JSON line; malformed lines do not poison the stream."""
    if reader is not None:
        line = reader.readline(MAX_MESSAGE_BYTES + 2)
        if line and not line.endswith(b"\n"):
            while line and not line.endswith(b"\n"):
                line = reader.readline(MAX_MESSAGE_BYTES + 2)
            raise ValueError("Protocol message exceeds 4096 bytes")
    else:
        chunks = bytearray()
        while True:
            part = sock.recv(1)
            if not part:
                if not chunks:
                    return None
                raise ConnectionError("Connection closed during a message")
            if part == b"\n":
                line = bytes(chunks)
                break
            chunks.extend(part)
            if len(chunks) > MAX_MESSAGE_BYTES:
                while True:
                    part = sock.recv(1)
                    if not part or part == b"\n":
                        break
                raise ValueError("Protocol message exceeds 4096 bytes")
    if not line:
        return None
    if line.endswith(b"\r"):
        line = line[:-1]
    if len(line) > MAX_MESSAGE_BYTES:
        raise ValueError("Protocol message exceeds 4096 bytes")
    try:
        message = json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("Invalid JSON protocol message") from error
    if not isinstance(message, dict) or not isinstance(message.get("type"), str):
        raise ValueError("Protocol messages must be objects with a string type")
    return message
