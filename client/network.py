"""Threaded network client with callbacks independent of Tkinter."""

import select
import socket
import threading

from shared.protocol import DISCONNECT, recv_msg, send_msg


class NetworkClient:
    CONNECT_TIMEOUT = 5
    SOCKET_TIMEOUT = 5

    def __init__(self, on_message, on_disconnect):
        self.on_message = on_message
        self.on_disconnect = on_disconnect
        self.sock = None
        self.receiver = None
        self.connected = False
        self.send_lock = threading.Lock()

    def connect(self, host, port):
        client = socket.create_connection(
            (host, int(port)), timeout=self.CONNECT_TIMEOUT)
        client.settimeout(self.SOCKET_TIMEOUT)
        self.sock = client
        self.connected = True
        self.receiver = threading.Thread(target=self._receive, daemon=True)
        self.receiver.start()

    def send(self, message):
        sock = self.sock
        if not self.connected or sock is None:
            raise ConnectionError("Not connected to the game server")
        try:
            with self.send_lock:
                send_msg(sock, message)
        except (ConnectionRefusedError, ConnectionResetError, BrokenPipeError,
                socket.timeout, OSError) as error:
            self._close()
            self.on_disconnect(str(error))
            raise

    def _receive(self):
        error_message = "Server closed the connection"
        try:
            while self.connected and self.sock is not None:
                sock = self.sock
                readable, _, _ = select.select([sock], [], [], 1.0)
                if not readable:
                    continue
                try:
                    message = recv_msg(sock)
                except ValueError:
                    continue
                if message is None:
                    break
                self.on_message(message)
        except (ConnectionRefusedError, ConnectionResetError, BrokenPipeError,
                socket.timeout, OSError, ConnectionError) as error:
            error_message = str(error)
        finally:
            was_connected = self.connected
            self._close()
            if was_connected:
                self.on_disconnect(error_message)

    def disconnect(self):
        if self.connected and self.sock is not None:
            try:
                with self.send_lock:
                    send_msg(self.sock, {"type": DISCONNECT})
            except (ConnectionRefusedError, ConnectionResetError, BrokenPipeError,
                    socket.timeout, OSError, ValueError):
                pass
        self._close()

    def _close(self):
        self.connected = False
        sock = self.sock
        self.sock = None
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
