"""Focused tests for multiplayer roles, turns, hazards, chat, and persistence."""

import socket
import threading
import time
import unittest
from queue import Queue
from unittest.mock import patch

from server.board import MultiplayerMatch
from server.entities import Hellhound
from server.repository import SQLiteMatchRepository
from server.server import GameServer
from shared.protocol import DISCONNECT, JOIN, recv_msg, send_msg
from client.viewmodel import GameViewModel


class MultiplayerRulesTests(unittest.TestCase):
    def setUp(self):
        self.survivor = "survivor-client"
        self.vampire = "vampire-client"
        self.match = MultiplayerMatch([
            (self.survivor, "Ada"),
            (self.vampire, "Vlad"),
        ])

    def test_turns_are_authoritative_and_day_gives_two_survivor_moves(self):
        with self.assertRaisesRegex(ValueError, "not your turn"):
            self.match.move(self.vampire, "LEFT")

        self.match.move(self.survivor, "UP")
        self.assertEqual(self.match.current_role, "Survivor")
        self.match.move(self.survivor, "UP")
        self.assertEqual(self.match.current_role, "Monster")
        self.match.move(self.vampire, "DOWN")
        self.assertEqual(self.match.current_role, "Survivor")
        self.assertEqual(self.match.phase_rounds, 1)

    def test_night_spawns_and_expires_hound_at_dawn(self):
        for _ in range(6):
            self.match.move(self.survivor, "UP")
            self.match.move(self.survivor, "UP")
            self.match.move(self.vampire, "DOWN")

        self.assertEqual(self.match.phase, "Night")
        self.assertEqual(len(self.match.board.hounds), 1)
        hound = self.match.board.hounds[0]
        vampire = self.match.board.vampire
        self.assertEqual(
            abs(hound.x - vampire.x) + abs(hound.y - vampire.y), 1)

        for _ in range(6):
            self.match.move(self.survivor, "UP")
            self.match.move(self.vampire, "DOWN")

        self.assertEqual(self.match.phase, "Day")
        self.assertEqual(self.match.board.hounds, [])

    def test_hound_moves_two_tiles_toward_survivor(self):
        player = self.match.board.player
        player.move_to((1, 1))
        hound = Hellhound(5, 1)
        self.match._hound = hound
        self.match.board.hounds = [hound]

        self.match._move_hound()

        self.assertEqual(hound.position, (3, 1))

    def test_holy_water_only_affects_targets_in_range_and_consumes_flask(self):
        player = self.match.board.player
        vampire = self.match.board.vampire
        player.move_to((8, 10))
        player.holy_water = 1
        vampire.move_to((10, 10))
        hound = Hellhound(9, 10)
        self.match._hound = hound
        self.match.board.hounds = [hound]
        self.match.phase = "Night"

        self.match.use_holy_water(self.survivor)

        distance = abs(vampire.x - player.x) + abs(vampire.y - player.y)
        self.assertGreater(distance, 2)
        self.assertEqual(vampire.stun_turns, 2)
        self.assertEqual(player.holy_water, 0)
        self.assertIsNone(self.match._hound)
        self.assertTrue(self.match._holy_water_banished_hound)
        self.assertNotEqual(vampire.position, self.match.board.exit_gate)

    def test_holy_water_does_not_affect_distant_targets(self):
        player = self.match.board.player
        vampire = self.match.board.vampire
        player.holy_water = 1
        vampire.move_to((8, 8))
        hound = Hellhound(6, 6)
        self.match._hound = hound
        self.match.board.hounds = [hound]
        self.match.phase = "Night"
        original_vampire_position = vampire.position

        self.match.use_holy_water(self.survivor)

        self.assertEqual(vampire.position, original_vampire_position)
        self.assertEqual(vampire.stun_turns, 0)
        self.assertIs(self.match._hound, hound)
        self.assertEqual(player.holy_water, 0)

    def test_holy_water_is_only_usable_on_survivor_turn(self):
        self.match.board.player.holy_water = 1
        self.match.current_role = "Monster"
        with self.assertRaisesRegex(ValueError, "not your turn"):
            self.match.use_holy_water(self.survivor)

    def test_rematch_swaps_roles_and_state_uses_key_names(self):
        self.assertEqual(self.match.role_for(self.survivor), "Survivor")
        self.match.restart()
        self.assertEqual(self.match.role_for(self.survivor), "Monster")
        state = self.match.to_dict(self.vampire)
        self.assertIn("keys_collected", state["player"])
        self.assertIn("keys", state)


class RepositoryAndProtocolTests(unittest.TestCase):
    def test_repository_persists_role_score_and_result(self):
        repository = SQLiteMatchRepository(":memory:")
        try:
            repository.save_match("Ada", "Survivor", "WIN", 5, 950)
            entry = repository.leaderboard()[0]
            self.assertEqual(
                (entry["username"], entry["role"], entry["score"]),
                ("Ada", "Survivor", 950))
        finally:
            repository.close()

    def test_completed_match_saves_winner_and_loser_scores_with_roles(self):
        server = GameServer(database_path=":memory:")
        match = MultiplayerMatch([
            ("survivor-client", "Ada"),
            ("vampire-client", "Vlad"),
        ])
        match.turns = 12
        match._finish("SURVIVOR_WIN")
        try:
            server._save_match(match)
            entries = server.database.leaderboard()
            scores = {
                (entry["username"], entry["role"], entry["result"]): entry["score"]
                for entry in entries
            }
            self.assertEqual(scores[("Ada", "Survivor", "WIN")], 880)
            self.assertEqual(scores[("Vlad", "Monster", "LOSS")], 0)
        finally:
            server.stop()

    def test_malformed_protocol_line_does_not_drop_socket(self):
        sender, receiver = socket.socketpair()
        try:
            sender.sendall(b"{broken}\n" + b'{"type":"CHAT","message":"ok"}\n')
            with self.assertRaises(ValueError):
                recv_msg(receiver)
            self.assertEqual(recv_msg(receiver)["message"], "ok")
        finally:
            sender.close()
            receiver.close()

    def test_oversized_protocol_line_is_rejected_and_stream_recovers(self):
        sender, receiver = socket.socketpair()
        try:
            sender.sendall(b"x" * 4097 + b"\n" + b'{"type":"CHAT"}\n')
            with self.assertRaisesRegex(ValueError, "4096"):
                recv_msg(receiver)
            self.assertEqual(recv_msg(receiver)["type"], "CHAT")
        finally:
            sender.close()
            receiver.close()


class MultiplayerServerTests(unittest.TestCase):
    def test_chat_broadcast_and_opponent_left_notification(self):
        server = GameServer(database_path=":memory:")
        client_a, server_a = socket.socketpair()
        client_b, server_b = socket.socketpair()
        thread_a = threading.Thread(
            target=server._handle_client, args=(server_a, ("a", 0)))
        thread_b = threading.Thread(
            target=server._handle_client, args=(server_b, ("b", 0)))
        reader_a = client_a.makefile("rb")
        reader_b = client_b.makefile("rb")
        thread_a.start()
        thread_b.start()
        try:
            send_msg(client_a, {"type": JOIN, "username": "Ada"})
            self.assertTrue(recv_msg(client_a, reader_a)["state"]["waiting"])
            send_msg(client_b, {"type": JOIN, "username": "Vlad"})
            state_a = recv_msg(client_a, reader_a)["state"]
            state_b = recv_msg(client_b, reader_b)["state"]
            self.assertEqual(state_a["role"], "Survivor")
            self.assertEqual(state_b["role"], "Monster")

            send_msg(client_b, {"type": "CHAT", "message": "Hello"})
            self.assertEqual(
                recv_msg(client_a, reader_a)["message"], "Hello")
            vampire_chat = recv_msg(client_b, reader_b)
            self.assertEqual(vampire_chat["message"], "Hello")
            self.assertEqual(vampire_chat["role"], "Monster")

            send_msg(client_a, {"type": DISCONNECT})
            thread_a.join(2)
            self.assertFalse(thread_a.is_alive())
            self.assertEqual(recv_msg(client_b, reader_b)["type"], "OPPONENT_LEFT")
        finally:
            client_a.close()
            client_b.close()
            reader_a.close()
            reader_b.close()
            server.stop()
            thread_a.join(2)
            thread_b.join(2)

    def test_viewmodels_connect_chat_and_receive_disconnect_over_tcp(self):
        server = GameServer(host="127.0.0.1", port=0, database_path=":memory:")
        server_thread = threading.Thread(target=server.serve_forever)
        server_thread.start()
        survivor_updates = Queue()
        vampire_updates = Queue()
        survivor = GameViewModel(
            lambda kind, payload: survivor_updates.put((kind, payload)))
        vampire = GameViewModel(
            lambda kind, payload: vampire_updates.put((kind, payload)))

        def find_message(updates, kind, predicate=None):
            deadline = time.time() + 4
            while time.time() < deadline:
                update_kind, payload = updates.get(timeout=max(0.1, deadline - time.time()))
                if (update_kind == "message" and payload.get("type") == kind
                        and (predicate is None or predicate(payload))):
                    return payload
            self.fail("Timed out waiting for {}".format(kind))

        try:
            for _ in range(100):
                if server.running and server.listener is not None:
                    break
                time.sleep(0.01)
            self.assertTrue(server.running)
            port = server.listener.getsockname()[1]
            survivor.connect("127.0.0.1", str(port), "Ada")
            find_message(
                survivor_updates, "STATE",
                lambda message: message["state"].get("waiting"))
            vampire.connect("127.0.0.1", str(port), "Vlad")
            survivor_state = find_message(
                survivor_updates, "STATE",
                lambda message: message["state"].get("role") == "Survivor")
            vampire_state = find_message(
                vampire_updates, "STATE",
                lambda message: message["state"].get("role") == "Monster")
            self.assertTrue(survivor_state["state"]["your_turn"])
            self.assertFalse(vampire_state["state"]["your_turn"])

            self.assertTrue(vampire.send_chat("Hello"))
            self.assertEqual(
                find_message(vampire_updates, "CHAT_BROADCAST")["role"], "Monster")
            self.assertEqual(
                find_message(survivor_updates, "CHAT_BROADCAST")["message"], "Hello")

            survivor.disconnect()
            self.assertEqual(
                find_message(vampire_updates, "OPPONENT_LEFT")["username"], "Ada")
        finally:
            survivor.disconnect()
            vampire.disconnect()
            server.stop()
            server_thread.join(3)
            self.assertFalse(server_thread.is_alive())


class GameViewModelTests(unittest.TestCase):
    def test_disconnect_retries_with_bounded_exponential_backoff(self):
        timers = []
        retry_started = threading.Event()

        class FakeTimer:
            def __init__(self, delay, callback, args=()):
                self.delay = delay
                self.callback = callback
                self.args = args
                self.cancelled = False
                timers.append(self)

            def start(self):
                pass

            def cancel(self):
                self.cancelled = True

            def fire(self):
                if not self.cancelled:
                    self.callback(*self.args)

        class FailingNetwork:
            def __init__(self, on_message, on_disconnect):
                self.on_disconnect = on_disconnect
                self.connected = False

            def connect(self, host, port):
                raise ConnectionRefusedError("offline")

            def disconnect(self):
                self.connected = False

        updates = []
        def record_update(kind, payload):
            updates.append((kind, payload))
            if kind == "connection" and payload[0] == "retrying":
                retry_started.set()

        with patch("client.viewmodel.NetworkClient", FailingNetwork), patch(
                "client.viewmodel.threading.Timer", FakeTimer):
            view_model = GameViewModel(record_update)
            view_model.connect("127.0.0.1", "50505", "Ada")
            self.assertTrue(retry_started.wait(1))
            self.assertEqual(timers[0].delay, 1)
            timers[0].fire()
            self.assertEqual(timers[1].delay, 2)
            timers[1].fire()
            self.assertEqual(timers[2].delay, 4)
            timers[2].fire()
            self.assertEqual(view_model.connection_status, "failed")
            self.assertIn("failed", updates[-1][1][1])
            view_model.disconnect()

    def test_view_model_stores_state_without_gui_dependencies(self):
        connected = threading.Event()

        class FakeNetwork:
            def __init__(self, on_message, on_disconnect):
                self.on_message = on_message
                self.connected = False

            def connect(self, host, port):
                self.connected = True

            def send(self, message):
                self.sent = message

            def disconnect(self):
                self.connected = False

        updates = []
        def record_update(kind, payload):
            updates.append((kind, payload))
            if kind == "connection" and payload[0] == "connected":
                connected.set()

        with patch("client.viewmodel.NetworkClient", FakeNetwork):
            view_model = GameViewModel(record_update)
            view_model.connect("127.0.0.1", "50505", "Ada")
            self.assertTrue(connected.wait(1))
            state = {"role": "Survivor", "your_turn": True}
            view_model.network.on_message({"type": "STATE", "state": state})
            self.assertIs(view_model.state, state)
            self.assertEqual(updates[-1], ("message", {"type": "STATE", "state": state}))
            view_model.disconnect()


if __name__ == "__main__":
    unittest.main()
