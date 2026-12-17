"""Focused tests for game rules, network handling, and persistence."""

import socket
import threading
import unittest

from server.board import GameBoard, GameSession
from server.database import DatabaseManager
from server.entities import Hellhound, Vampire
from server.server import GameServer
from client.network import NetworkClient
from client.gui import GameGUI
from shared.protocol import DISCONNECT, JOIN, LEADERBOARD, STATE, send_msg, recv_msg


class GameRulesTests(unittest.TestCase):
    def test_board_dimensions_and_wall_collision(self):
        board = GameBoard()
        self.assertEqual((board.WIDTH, board.HEIGHT), (12, 12))
        self.assertFalse(board.is_walkable((3, 0)))
        self.assertTrue(board.is_walkable((3, 1)))
        self.assertTrue(board.is_walkable((2, 1)))

    def test_key_room_opens_to_left_side(self):
        board = GameBoard()
        self.assertTrue(board.is_walkable((5, 1)))
        for position in ((4, 1), (3, 1), (2, 1)):
            self.assertTrue(board.is_walkable(position))

    def test_only_blue_holy_water_spawns_next_to_survivor(self):
        board = GameBoard()
        self.assertEqual(board.defenses, {(2, 1): "holy_water"})

    def test_vampire_summon_cooldown(self):
        vampire = Vampire(2, 2)
        self.assertFalse(vampire.can_summon())
        vampire.summon_cooldown = 0
        hound = vampire.summon_hound((2, 3))
        self.assertIsInstance(hound, Hellhound)
        self.assertEqual(vampire.summon_cooldown, 5)

    def test_hound_two_turn_lifespan(self):
        hound = Hellhound(1, 1)
        hound.tick()
        self.assertEqual(hound.remaining_turns, 1)
        self.assertFalse(hound.is_expired())
        hound.tick()
        self.assertTrue(hound.is_expired())

    def test_summoned_hound_spawns_three_steps_from_player(self):
        session = GameSession()
        session.board.vampire.stun_turns = 1
        session.board.vampire.summon_cooldown = 1
        state = session.move("RIGHT")
        self.assertEqual(len(state["hounds"]), 1)
        player = state["player"]
        hound = state["hounds"][0]
        distance = abs(hound["x"] - player["x"]) + abs(hound["y"] - player["y"])
        self.assertEqual(distance, 3)
        self.assertTrue(session.board.is_walkable((hound["x"], hound["y"])))

    def test_vampire_and_active_hound_both_chase_player(self):
        session = GameSession()
        session.board.vampire.move_to((11, 10))
        hound = Hellhound(0, 10)
        session.board.hounds.append(hound)
        vampire_start = session.board.vampire.position
        hound_start = hound.position
        session.move("RIGHT")
        self.assertNotEqual(session.board.vampire.position, vampire_start)
        self.assertNotEqual(hound.position, hound_start)

    def test_bfs_uses_opening_into_key_room(self):
        board = GameBoard()
        vampire = Vampire(2, 1)
        self.assertEqual(vampire.decide_move(board, (4, 1)), (3, 1))

    def test_portal_teleports_and_has_cooldown(self):
        session = GameSession()
        session.board.player.move_to((1, 9))
        session.move("DOWN")
        self.assertEqual(session.board.player.position, (10, 1))
        self.assertEqual(session.board.player.portal_cooldown, 2)
        session.board.player.move_to((1, 9))
        session.move("DOWN")
        self.assertEqual(session.board.player.position, (1, 10))
        session.move("UP")
        self.assertEqual(session.board.player.portal_cooldown, 0)
        session.move("DOWN")
        self.assertEqual(session.board.player.position, (10, 1))

    def test_holy_water_pickup_does_not_trigger_automatically(self):
        session = GameSession()
        session.move("RIGHT")
        self.assertEqual(session.board.vampire.stun_turns, 0)
        self.assertEqual(session.board.player.holy_water, 1)


    def test_state_serialization_and_restart(self):
        session = GameSession("Ada")
        session.move("RIGHT")
        self.assertEqual(session.to_dict()["username"], "Ada")
        self.assertEqual(session.to_dict()["turns"], 1)
        session.restart()
        self.assertEqual(session.to_dict()["turns"], 0)

    def test_exit_requires_all_keys(self):
        session = GameSession()
        session.board.player.move_to((10, 11))
        locked_state = session.move("RIGHT")
        self.assertFalse(locked_state["game_over"])
        session.board.player.keys_collected = 3
        session.board.player.move_to((10, 11))
        won_state = session.move("RIGHT")
        self.assertEqual(won_state["result"], "WIN")
        self.assertTrue(won_state["exit_gate"]["unlocked"])


class DisplayCompatibilityTests(unittest.TestCase):
    def test_old_vampire_role_and_result_display_as_monster(self):
        self.assertEqual(GameGUI._display_role("Vampire"), "Monster")
        self.assertEqual(GameGUI._display_result("VAMPIRE_WIN"), "Monster wins")


class DatabaseTests(unittest.TestCase):
    def test_save_match_and_top_ten(self):
        database = DatabaseManager(":memory:")
        self.addCleanup(database.close)
        database.save_match("Ada", "WIN", 12, 880)
        entries = database.leaderboard()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["username"], "Ada")
        self.assertEqual(entries[0]["score"], 880)


class ProtocolTests(unittest.TestCase):
    def test_json_line_round_trip(self):
        left, right = socket.socketpair()
        try:
            send_msg(left, {"type": JOIN, "username": "Ada"})
            self.assertEqual(recv_msg(right)["type"], JOIN)
        finally:
            left.close()
            right.close()


class NetworkClientTests(unittest.TestCase):
    def test_client_receives_message_from_stub_server(self):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        received = threading.Event()
        messages = []
        server_errors = []

        def stub_server():
            connection = None
            reader = None
            try:
                connection, _ = listener.accept()
                reader = connection.makefile("rb")
                request = recv_msg(connection, reader)
                self.assertEqual(request["type"], JOIN)
                send_msg(connection, {"type": STATE, "state": {"turns": 0}})
                received.wait(2)
                recv_msg(connection, reader)
            except (AssertionError, OSError, ValueError) as error:
                server_errors.append(error)
            finally:
                if reader is not None:
                    reader.close()
                if connection is not None:
                    connection.close()
                listener.close()

        server_thread = threading.Thread(target=stub_server)
        server_thread.start()
        client = NetworkClient(lambda message: (messages.append(message), received.set()),
                               lambda error: None)
        client.connect("127.0.0.1", listener.getsockname()[1])
        client.send({"type": JOIN, "username": "Stub"})
        self.assertTrue(received.wait(2))
        self.assertEqual(messages[0]["type"], STATE)
        client.disconnect()
        server_thread.join(2)
        self.assertFalse(server_thread.is_alive())
        self.assertEqual(server_errors, [])


class GUIConnectionStatusTests(unittest.TestCase):
    def test_connection_status_updates_before_tutorial_exists(self):
        class Status:
            def __init__(self):
                self.value = None
                self.options = {}

            def set(self, value):
                self.value = value

            def configure(self, **options):
                self.options.update(options)

        gui = GameGUI.__new__(GameGUI)
        gui.status_var = Status()
        gui.status_label = Status()
        gui._set_connection(True)
        self.assertEqual(gui.status_var.value, "Connected")
        self.assertEqual(gui.status_label.options["foreground"], "green")


class ServerSessionTests(unittest.TestCase):
    def test_mock_client_join_and_disconnect(self):
        left, right = socket.socketpair()
        server = GameServer(database_path=":memory:")
        thread = threading.Thread(target=server._handle_client, args=(left, ("local", 0)))
        thread.start()
        try:
            reader = right.makefile("rb")
            send_msg(right, {"type": JOIN, "username": "Stub"})
            response = recv_msg(right, reader)
            self.assertEqual(response["type"], STATE)
            self.assertEqual(response["state"]["username"], "Stub")
            right.shutdown(socket.SHUT_RDWR)
            right.close()
            thread.join(2)
            self.assertFalse(thread.is_alive())
        finally:
            right.close()
            reader.close()
            server.stop()
            thread.join(2)

    def test_disconnect_isolated_between_client_threads(self):
        server = GameServer(database_path=":memory:")
        client_a, server_a = socket.socketpair()
        client_b, server_b = socket.socketpair()
        thread_a = threading.Thread(target=server._handle_client, args=(server_a, ("a", 0)))
        thread_b = threading.Thread(target=server._handle_client, args=(server_b, ("b", 0)))
        thread_a.start()
        thread_b.start()
        reader_a = client_a.makefile("rb")
        reader_b = client_b.makefile("rb")
        try:
            send_msg(client_a, {"type": JOIN, "username": "A"})
            recv_msg(client_a, reader_a)
            client_a.shutdown(socket.SHUT_RDWR)
            client_a.close()
            thread_a.join(2)
            self.assertFalse(thread_a.is_alive())

            send_msg(client_b, {"type": LEADERBOARD})
            self.assertEqual(recv_msg(client_b, reader_b)["type"], LEADERBOARD)
            send_msg(client_b, {"type": DISCONNECT})
            thread_b.join(2)
            self.assertFalse(thread_b.is_alive())
        finally:
            client_a.close()
            client_b.close()
            reader_a.close()
            reader_b.close()
            server.stop()
            thread_a.join(2)
            thread_b.join(2)


if __name__ == "__main__":
    unittest.main()
