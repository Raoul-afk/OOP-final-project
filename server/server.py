"""Authoritative, threaded TCP server for two-player matches."""

import socket
import threading

from server.board import GameSession, MultiplayerMatch
from server.database import DatabaseManager
from shared.protocol import (
    CHAT,
    CHAT_BROADCAST,
    DISCONNECT,
    ERROR,
    GAME_OVER,
    JOIN,
    LEADERBOARD,
    MOVE,
    OPPONENT_LEFT,
    RESTART,
    STATE,
    USE_HOLY_WATER,
    recv_msg,
    send_msg,
)


class GameServer:
    def __init__(
        self, host="0.0.0.0", port=50505, database_path="game_data.db", repository=None
    ):
        self.host = host
        self.port = port
        self.database = DatabaseManager(database_path, repository=repository)
        self.listener = None
        self.running = False
        self.client_threads = set()
        self.client_sockets = set()
        self.thread_lock = threading.RLock()
        self.match_lock = threading.RLock()
        self.members = {}
        self.waiting_players = []
        self._database_closed = False

    def serve_forever(self):
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.listener.settimeout(1)
        self.listener.bind((self.host, self.port))
        self.listener.listen()
        self.running = True
        print(
            "Dungeon Escape server listening on {}:{}".format(
                *self.listener.getsockname()
            )
        )
        try:
            while self.running:
                try:
                    client, address = self.listener.accept()
                except socket.timeout:
                    continue
                except OSError:
                    if self.running:
                        raise
                    break
                thread = threading.Thread(
                    target=self._handle_client, args=(client, address), daemon=True
                )
                with self.thread_lock:
                    self.client_threads.add(thread)
                    self.client_sockets.add(client)
                thread.start()
        finally:
            self.stop()

    def stop(self):
        self.running = False
        if self.listener is not None:
            try:
                self.listener.close()
            except OSError:
                pass
        with self.thread_lock:
            clients = list(self.client_sockets)
            threads = list(self.client_threads)
        for client in clients:
            try:
                client.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                client.close()
            except OSError:
                pass
        current = threading.current_thread()
        for thread in threads:
            if thread is not current and thread.ident is not None:
                thread.join(timeout=2)
        if not self._database_closed:
            self.database.close()
            self._database_closed = True

    def _send(self, client, message):
        try:
            send_msg(client, message)
            return True
        except (OSError, ValueError):
            return False

    def _send_error(self, client, error):
        self._send(client, {"type": ERROR, "message": str(error)})

    def _waiting_state(self, username):
        state = GameSession(username).to_dict()
        state.update(
            {
                "role": None,
                "players": [{"username": username, "role": None}],
                "phase": "Day",
                "day_night": "Day",
                "phase_round": 0,
                "current_role": None,
                "your_turn": False,
                "waiting": True,
                "waiting_rematch": False,
            }
        )
        state["player"]["holy_water"] = 0
        return state

    def _join(self, client, message):
        username = str(message.get("username", "Player")).strip()[:24] or "Player"
        with self.match_lock:
            if client in self.members:
                raise ValueError("This connection has already joined")
            self.members[client] = {
                "username": username,
                "match": None,
                "restart_requested": False,
            }
            self.waiting_players.append(client)
            if len(self.waiting_players) >= 2:
                first = self.waiting_players.pop(0)
                second = self.waiting_players.pop(0)
                match = MultiplayerMatch(
                    [
                        (first, self.members[first]["username"]),
                        (second, self.members[second]["username"]),
                    ]
                )
                self.members[first]["match"] = match
                self.members[second]["match"] = match
                self._send_match_states(match)
            else:
                self._send(
                    client,
                    {"type": STATE, "state": self._waiting_state(username)},
                )

    def _match_clients(self, match):
        return list(match.players)

    def _send_match_states(self, match, waiting_rematch=False):
        newly_completed = match._game_over and not getattr(match, "saved", False)
        if newly_completed:
            self._save_match(match)
        for client in self._match_clients(match):
            state = match.to_dict(
                client,
                waiting_rematch=waiting_rematch,
            )
            self._send(client, {"type": STATE, "state": state})
        if newly_completed:
            for client in self._match_clients(match):
                self._send(
                    client,
                    {
                        "type": GAME_OVER,
                        "result": match._result,
                        "role": match.role_for(client),
                        "score": match.to_dict(client)["score"],
                        "turns": match.turns,
                    },
                )

    def _save_match(self, match):
        if getattr(match, "saved", False):
            return
        winner = (match._result or "").replace("_WIN", "")
        for client, username in match.players.items():
            role = match.role_for(client)
            result = "WIN" if role.upper() == winner else "LOSS"
            score = match.to_dict(client)["score"]
            self.database.save_match(username, result, match.turns, score, role=role)
        match.saved = True

    def _leaderboard(self, client):
        self._send(
            client,
            {"type": LEADERBOARD, "entries": self.database.leaderboard()},
        )

    def _chat(self, client, message):
        text = message.get("message", message.get("text", ""))
        if not isinstance(text, str):
            raise ValueError("Chat message must be text")
        text = text.strip()[:500]
        if not text:
            raise ValueError("Chat message cannot be empty")
        with self.match_lock:
            member = self.members.get(client)
            if member is None:
                raise ValueError("Join before chatting")
            match = member["match"]
            peers = self._match_clients(match) if match else [client]
            role = match.role_for(client) if match else None
            broadcast = {
                "type": CHAT_BROADCAST,
                "username": member["username"],
                "role": role,
                "message": text,
                "text": text,
            }
            for peer in peers:
                self._send(peer, broadcast)

    def _restart(self, client):
        with self.match_lock:
            member = self.members.get(client)
            if member is None:
                raise ValueError("Join before restarting")
            match = member["match"]
            if match is None:
                raise ValueError("Waiting for an opponent")
            if not match._game_over:
                raise ValueError("The match is not over")
            member["restart_requested"] = True
            clients = self._match_clients(match)
            if all(self.members.get(peer, {}).get("restart_requested") for peer in clients):
                match.restart()
                for peer in clients:
                    self.members[peer]["restart_requested"] = False
                self._send_match_states(match)
            else:
                self._send_match_states(match, waiting_rematch=True)

    def _act(self, client, message):
        with self.match_lock:
            member = self.members.get(client)
            if member is None:
                raise ValueError("Join before acting")
            match = member["match"]
            if match is None:
                raise ValueError("Waiting for an opponent")
            if message["type"] == MOVE:
                match.move(client, message.get("direction", ""))
            else:
                match.use_holy_water(client)
            self._send_match_states(match)

    def _disconnect_member(self, client):
        with self.match_lock:
            member = self.members.pop(client, None)
            if member is None:
                return
            if client in self.waiting_players:
                self.waiting_players.remove(client)
            match = member["match"]
            if match is None:
                return
            peers = [peer for peer in match.players if peer != client]
            for peer in peers:
                peer_member = self.members.get(peer)
                if peer_member is None:
                    continue
                peer_member["match"] = None
                peer_member["restart_requested"] = False
                if peer not in self.waiting_players:
                    self.waiting_players.append(peer)
                self._send(
                    peer,
                    {
                        "type": OPPONENT_LEFT,
                        "username": member["username"],
                    },
                )
                self._send(
                    peer,
                    {
                        "type": STATE,
                        "state": self._waiting_state(peer_member["username"]),
                    },
                )

    def _handle_client(self, client, address):
        reader = None
        with self.thread_lock:
            self.client_sockets.add(client)
            self.client_threads.add(threading.current_thread())
        try:
            client.settimeout(120)
            reader = client.makefile("rb")
            print("Client connected: {}".format(address))
            while True:
                try:
                    message = recv_msg(client, reader)
                except ValueError as error:
                    self._send_error(client, error)
                    continue
                if message is None or message.get("type") == DISCONNECT:
                    break
                kind = message.get("type")
                try:
                    if kind == JOIN:
                        self._join(client, message)
                    elif kind == LEADERBOARD:
                        self._leaderboard(client)
                    elif kind == RESTART:
                        self._restart(client)
                    elif kind in (MOVE, USE_HOLY_WATER):
                        self._act(client, message)
                    elif kind == CHAT:
                        self._chat(client, message)
                    else:
                        raise ValueError("Unknown message type")
                except (ValueError, TypeError, KeyError) as error:
                    self._send_error(client, error)
        except (ConnectionResetError, BrokenPipeError, OSError) as error:
            print("Client {} disconnected with a socket error: {}".format(address, error))
        finally:
            self._disconnect_member(client)
            if reader is not None:
                try:
                    reader.close()
                except OSError:
                    pass
            try:
                client.close()
            except OSError:
                pass
            with self.thread_lock:
                self.client_threads.discard(threading.current_thread())
                self.client_sockets.discard(client)
            print("Client disconnected: {}".format(address))


if __name__ == "__main__":
    GameServer().serve_forever()
