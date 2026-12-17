"""Application state and network actions for the graphical client."""

import threading

from client.network import NetworkClient
from shared.protocol import CHAT, JOIN, LEADERBOARD, MOVE, RESTART, USE_HOLY_WATER


class GameViewModel:
    RETRY_DELAYS = (1, 2, 4)

    def __init__(self, on_change):
        self.on_change = on_change
        self.network = None
        self.state = None
        self.connection_status = "disconnected"
        self.username = "Player"
        self.host = ""
        self.port = ""
        self._generation = 0
        self._retry_count = 0
        self._retry_timer = None
        self._intentional_disconnect = False
        self._lock = threading.RLock()

    def connect(self, host, port, username):
        with self._lock:
            self._cancel_retry()
            self._generation += 1
            self._intentional_disconnect = False
            self._retry_count = 0
            self.host = host
            self.port = port
            self.username = username or "Player"
            self.state = None
            generation = self._generation
        self._set_status("connecting", "Connecting...")
        threading.Thread(
            target=self._open_connection, args=(generation,), daemon=True
        ).start()

    def _open_connection(self, generation):
        network = NetworkClient(
            lambda message: self._handle_message(generation, message),
            lambda error: self._connection_lost(generation, error),
        )
        with self._lock:
            if generation != self._generation or self._intentional_disconnect:
                return
            previous = self.network
            self.network = network
        if previous is not None:
            previous.disconnect()
        try:
            network.connect(self.host, self.port)
            network.send({"type": JOIN, "username": self.username})
        except (ConnectionError, OSError, ValueError) as error:
            network.disconnect()
            self._connection_lost(generation, str(error))
            return
        with self._lock:
            if (generation != self._generation or self._intentional_disconnect
                    or self.network is not network or not network.connected):
                network.disconnect()
                return
            self._retry_count = 0
        self._set_status("connected", "Connected")

    def _handle_message(self, generation, message):
        with self._lock:
            if generation != self._generation:
                return
            if message.get("type") == "STATE":
                self.state = message.get("state")
        self.on_change("message", message)

    def _connection_lost(self, generation, error):
        with self._lock:
            if generation != self._generation or self._intentional_disconnect:
                return
            if self.network is None and self._retry_timer is not None:
                return
            network = self.network
            self.network = None
            self.state = None
            retry_number = self._retry_count
            if retry_number < len(self.RETRY_DELAYS):
                delay = self.RETRY_DELAYS[retry_number]
                self._retry_count += 1
                self.connection_status = "retrying"
                self._retry_timer = threading.Timer(
                    delay, self._open_connection, args=(generation,))
                self._retry_timer.daemon = True
                self._retry_timer.start()
                status_message = "Server unreachable; retrying..."
            else:
                self.connection_status = "failed"
                status_message = "Server unreachable; reconnect attempts failed."
        if network is not None:
            network.disconnect()
        self.on_change("connection", (self.connection_status, status_message, error))

    def _set_status(self, status, message):
        with self._lock:
            self.connection_status = status
        self.on_change("connection", (status, message, None))

    def _cancel_retry(self):
        if self._retry_timer is not None:
            self._retry_timer.cancel()
            self._retry_timer = None

    def _send(self, message):
        with self._lock:
            network = self.network
            connected = self.connection_status == "connected"
        if not connected or network is None:
            return False
        try:
            network.send(message)
        except (ConnectionError, OSError, ValueError):
            return False
        return True

    def send_move(self, direction):
        return self._send({"type": MOVE, "direction": direction})

    def use_holy_water(self):
        return self._send({"type": USE_HOLY_WATER})

    def send_chat(self, text):
        text = text.strip()
        if not text:
            return False
        return self._send({"type": CHAT, "message": text})

    def request_leaderboard(self):
        return self._send({"type": LEADERBOARD})

    def restart(self):
        return self._send({"type": RESTART})

    def disconnect(self):
        with self._lock:
            self._intentional_disconnect = True
            self._generation += 1
            self._cancel_retry()
            network = self.network
            self.network = None
        if network is not None:
            network.disconnect()
        self._set_status("disconnected", "Disconnected")
