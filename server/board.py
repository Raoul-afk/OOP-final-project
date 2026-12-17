"""Board layout and per-player game-session rules."""

import random

from server.entities import Hellhound, Player, Vampire


class GameBoard:
    WIDTH = 12
    HEIGHT = 12
    WALLS = {
        (3, 0), (3, 2), (3, 3), (3, 5), (3, 6), (3, 7),
        (3, 9), (3, 10), (3, 11), (7, 0), (7, 1), (7, 2), (7, 4),
        (7, 5), (7, 6), (7, 8), (7, 9), (7, 10), (7, 11),
        (1, 4), (2, 4), (4, 4), (5, 4), (8, 7), (9, 7), (10, 7),
    }

    def __init__(self):
        self.player = Player(1, 1)
        self.vampire = Vampire(10, 10)
        self.hounds = []
        self.keys = {(5, 1), (9, 4), (5, 10)}
        self.defenses = {(2, 1): "holy_water"}
        self.portals = ((1, 10), (10, 1))
        self.exit_gate = (11, 11)
        self.turns = 0
        self.game_over = False
        self.result = None

    def is_walkable(self, position):
        x, y = position
        return 0 <= x < self.WIDTH and 0 <= y < self.HEIGHT and position not in self.WALLS


class GameSession:
    DIRECTIONS = {
        "UP": (0, -1), "DOWN": (0, 1), "LEFT": (-1, 0), "RIGHT": (1, 0),
        "W": (0, -1), "S": (0, 1), "A": (-1, 0), "D": (1, 0),
    }

    def __init__(self, username="Player"):
        self.username = username
        self.board = GameBoard()

    @property
    def score(self):
        if self.board.result != "WIN":
            return 0
        return max(1000 - self.board.turns * 10, 100)

    def restart(self):
        self.board = GameBoard()

    def _occupied(self, position):
        return (position == self.board.player.position or
                position == self.board.vampire.position or
                any(hound.position == position for hound in self.board.hounds))

    def _resolve_player_tile(self, allow_portal=True):
        board = self.board
        player = board.player
        if player.position in board.keys:
            board.keys.remove(player.position)
            player.keys_collected += 1
        defense = board.defenses.pop(player.position, None)
        if defense == "garlic":
            board.vampire.stun_turns = 2
        elif defense == "holy_water":
            board.player.holy_water += 1

        if allow_portal and player.position in board.portals:
            destination = board.portals[1] if player.position == board.portals[0] else board.portals[0]
            if destination not in GameBoard.WALLS:
                player.move_to(destination)
                player.portal_cooldown = 2

        if player.keys_collected >= 3 and player.position == board.exit_gate:
            player.escaped = True
            board.game_over = True
            board.result = "WIN"

    def _check_enemy_collision(self):
        player = self.board.player
        if (self.board.vampire.position == player.position or
                any(hound.position == player.position for hound in self.board.hounds)):
            player.alive = False
            self.board.game_over = True
            self.board.result = "LOSS"

    def _move_enemy(self, enemy):
        destination = enemy.decide_move(self.board, self.board.player.position)
        if destination != enemy.position:
            enemy.move_to(destination)
        self._check_enemy_collision()

    def _free_summon_tile(self):
        player_position = self.board.player.position
        candidates = [
            (x, y)
            for y in range(GameBoard.HEIGHT)
            for x in range(GameBoard.WIDTH)
            if abs(x - player_position[0]) + abs(y - player_position[1]) == 3
            and self.board.is_walkable((x, y))
            and not self._occupied((x, y))
        ]
        return random.choice(candidates) if candidates else None

    def move(self, direction):
        board = self.board
        if board.game_over:
            return self.to_dict()
        delta = self.DIRECTIONS.get(str(direction).upper())
        if delta is None:
            raise ValueError("Move must be an arrow direction or WASD key")

        board.turns += 1
        player = board.player
        portal_on_cooldown = player.portal_cooldown > 0
        vampire_was_stunned = bool(board.vampire.stun_turns)
        player.move(*delta, board)
        self._resolve_player_tile(allow_portal=not portal_on_cooldown)
        if portal_on_cooldown:
            player.portal_cooldown -= 1
        if board.game_over:
            return self.to_dict()

        vampire = board.vampire
        if vampire.stun_turns:
            if vampire_was_stunned:
                vampire.stun_turns -= 1
        else:
            self._move_enemy(vampire)
        if board.game_over:
            return self.to_dict()

        for hound in list(board.hounds):
            self._move_enemy(hound)
            hound.tick()
            if hound.is_expired():
                board.hounds.remove(hound)
            if board.game_over:
                return self.to_dict()

        if vampire.summon_cooldown:
            vampire.summon_cooldown -= 1
        if vampire.can_summon():
            position = self._free_summon_tile()
            if position is not None:
                hound = vampire.summon_hound(position)
                if hound is not None:
                    board.hounds.append(hound)
                    self._check_enemy_collision()
        return self.to_dict()

    def to_dict(self):
        board = self.board
        return {
            "username": self.username,
            "width": board.WIDTH,
            "height": board.HEIGHT,
            "player": {"x": board.player.x, "y": board.player.y,
                       "keys_collected": board.player.keys_collected,
                       "holy_water": board.player.holy_water,
                       "alive": board.player.alive,
                       "escaped": board.player.escaped, "portal_cooldown": board.player.portal_cooldown},
            "vampire": {"x": board.vampire.x, "y": board.vampire.y,
                        "summon_cooldown": board.vampire.summon_cooldown,
                        "stun_turns": board.vampire.stun_turns},
            "hounds": [{"x": h.x, "y": h.y, "remaining_turns": h.remaining_turns}
                       for h in board.hounds],
            "keys": [{"x": x, "y": y} for x, y in sorted(board.keys)],
            "defenses": [{"x": x, "y": y, "kind": kind}
                         for (x, y), kind in sorted(board.defenses.items())],
            "portals": [{"x": x, "y": y} for x, y in board.portals],
            "exit_gate": {"x": board.exit_gate[0], "y": board.exit_gate[1],
                          "unlocked": board.player.keys_collected >= 3},
            "walls": [{"x": x, "y": y} for x, y in sorted(GameBoard.WALLS)],
            "turns": board.turns,
            "game_over": board.game_over,
            "result": board.result,
            "score": self.score,
        }


class MultiplayerMatch:
    """Authoritative shared board and turn scheduler for a two-player match."""

    def __init__(self, players):
        if len(players) != 2:
            raise ValueError("A match requires exactly two players")
        self.players = {client: username for client, username in players}
        self.roles = {
            players[0][0]: "Survivor",
            players[1][0]: "Monster",
        }
        self.board = GameBoard()
        self.phase = "Day"
        self.phase_rounds = 0
        self.turns = 0
        self.current_role = "Survivor"
        self._cycle_index = 0
        self._game_over = False
        self._result = None
        self._hound = None
        self._holy_water_banished_hound = False

    def role_for(self, client):
        return self.roles[client]

    def restart(self):
        self.roles = {
            client: ("Monster" if role == "Survivor" else "Survivor")
            for client, role in self.roles.items()
        }
        self.board = GameBoard()
        self.phase = "Day"
        self.phase_rounds = 0
        self.turns = 0
        self.current_role = "Survivor"
        self._cycle_index = 0
        self._game_over = False
        self._result = None
        self._hound = None
        self._holy_water_banished_hound = False

    def _occupied(self, position, exclude=None):
        occupied = {self.board.player.position, self.board.vampire.position}
        occupied.update(hound.position for hound in self.board.hounds)
        if exclude is not None:
            occupied.discard(exclude)
        return position in occupied

    def _finish(self, result):
        self._game_over = True
        self._result = result

    def _check_collision(self):
        player_position = self.board.player.position
        if self.board.vampire.position == player_position or any(
            hound.position == player_position for hound in self.board.hounds
        ):
            self.board.player.alive = False
            self._finish("MONSTER_WIN")

    def _resolve_survivor_tile(self, allow_portal=True):
        player = self.board.player
        if player.position in self.board.keys:
            self.board.keys.remove(player.position)
            player.keys_collected += 1
        defense = self.board.defenses.pop(player.position, None)
        if defense == "holy_water":
            player.holy_water += 1
        elif defense == "garlic":
            self.board.vampire.stun_turns = max(
                self.board.vampire.stun_turns, 2
            )

        if allow_portal and player.position in self.board.portals:
            destination = (
                self.board.portals[1]
                if player.position == self.board.portals[0]
                else self.board.portals[0]
            )
            if not self._occupied(destination):
                player.move_to(destination)
                player.portal_cooldown = 2

        if player.keys_collected >= 3 and player.position == self.board.exit_gate:
            player.escaped = True
            self._finish("SURVIVOR_WIN")
        self._check_collision()

    def _bfs_step(self, start, target, blocked=()):
        from collections import deque

        blocked = set(blocked)
        queue = deque([start])
        first_step = {start: None}
        while queue:
            current = queue.popleft()
            for dx, dy in ((0, -1), (1, 0), (0, 1), (-1, 0)):
                neighbor = current[0] + dx, current[1] + dy
                if (
                    neighbor in first_step
                    or not self.board.is_walkable(neighbor)
                    or (neighbor in blocked and neighbor != target)
                ):
                    continue
                first_step[neighbor] = (
                    neighbor if current == start else first_step[current]
                )
                if neighbor == target:
                    return first_step[neighbor]
                queue.append(neighbor)
        return start

    def _move_vampire(self, direction_delta):
        vampire = self.board.vampire
        if vampire.stun_turns:
            vampire.stun_turns -= 1
            return
        vampire.move(*direction_delta, self.board)
        self._check_collision()

    def _move_hound(self):
        if self._hound is None or self._game_over:
            return
        blocked = {self.board.vampire.position}
        for _ in range(2):
            step = self._bfs_step(
                self._hound.position, self.board.player.position, blocked
            )
            if not self.board.is_walkable(step):
                break
            self._hound.move_to(step)
            self._check_collision()
            if self._game_over:
                return
        if not self._game_over:
            self._hound.tick()
            if self._hound.is_expired():
                self.board.hounds.clear()
                self._hound = None

    def _spawn_hound(self):
        if self._holy_water_banished_hound:
            return
        vampire_position = self.board.vampire.position
        for dx, dy in ((0, -1), (1, 0), (0, 1), (-1, 0)):
            position = vampire_position[0] + dx, vampire_position[1] + dy
            if self.board.is_walkable(position) and not self._occupied(position):
                self._hound = Hellhound(*position)
                self._hound.remaining_turns = 6
                self.board.hounds = [self._hound]
                return

    def move(self, client, direction):
        if self._game_over:
            raise ValueError("The match is over")
        role = self.role_for(client)
        if role != self.current_role:
            raise ValueError("It is not your turn")
        direction_delta = GameSession.DIRECTIONS.get(str(direction).upper())
        if direction_delta is None:
            raise ValueError("Move must be an arrow direction or WASD key")

        self.turns += 1
        if role == "Survivor":
            player = self.board.player
            portal_on_cooldown = player.portal_cooldown > 0
            player.move(*direction_delta, self.board)
            self._resolve_survivor_tile(allow_portal=not portal_on_cooldown)
            if portal_on_cooldown:
                player.portal_cooldown -= 1
        else:
            self._move_vampire(direction_delta)
            if self.phase == "Night" and not self._game_over:
                self._move_hound()

        if self._game_over:
            return
        self._cycle_index += 1
        roles_this_cycle = ("Survivor", "Survivor", "Monster") if self.phase == "Day" else (
            "Survivor", "Monster"
        )
        if self._cycle_index >= len(roles_this_cycle):
            self._cycle_index = 0
            self.phase_rounds += 1
            if self.phase_rounds >= 6:
                self.phase_rounds = 0
                if self.phase == "Day":
                    self.phase = "Night"
                    self._spawn_hound()
                else:
                    self.phase = "Day"
                    self.board.hounds.clear()
                    self._hound = None
                    self._holy_water_banished_hound = False
        next_roles = ("Survivor", "Survivor", "Monster") if self.phase == "Day" else (
            "Survivor", "Monster"
        )
        self.current_role = next_roles[self._cycle_index]
        self._check_collision()

    def use_holy_water(self, client):
        if self._game_over:
            raise ValueError("The match is over")
        role = self.role_for(client)
        if role != "Survivor":
            raise ValueError("Only the Survivor can use holy water")
        if role != self.current_role:
            raise ValueError("It is not your turn")
        player = self.board.player
        if player.holy_water < 1:
            raise ValueError("No holy water in inventory")

        vampire = self.board.vampire
        old_distance = abs(vampire.x - player.x) + abs(vampire.y - player.y)
        frontier = [(vampire.position, 0)]
        visited = {vampire.position}
        candidates = []
        while frontier:
            position, distance = frontier.pop(0)
            if distance:
                candidates.append((position, distance))
            if distance == 2:
                continue
            for dx, dy in ((0, -1), (1, 0), (0, 1), (-1, 0)):
                neighbor = position[0] + dx, position[1] + dy
                if (
                    neighbor in visited
                    or not self.board.is_walkable(neighbor)
                    or neighbor == self.board.exit_gate
                    or neighbor == player.position
                    or any(h.position == neighbor for h in self.board.hounds)
                ):
                    continue
                visited.add(neighbor)
                frontier.append((neighbor, distance + 1))

        farther = [
            (position, distance) for position, distance in candidates
            if abs(position[0] - player.x) + abs(position[1] - player.y) > old_distance
        ]
        if old_distance <= 3:
            if farther:
                destination, _ = max(
                    farther,
                    key=lambda candidate: (
                        candidate[1],
                        abs(candidate[0][0] - player.x)
                        + abs(candidate[0][1] - player.y),
                    ),
                )
                vampire.move_to(destination)
            vampire.stun_turns = max(vampire.stun_turns, 2)

        hound = self._hound
        if hound is not None:
            hound_distance = abs(hound.x - player.x) + abs(hound.y - player.y)
            if hound_distance <= 3:
                self.board.hounds.clear()
                self._hound = None
                if self.phase == "Night":
                    self._holy_water_banished_hound = True

        player.holy_water -= 1
        self._check_collision()

    def to_dict(self, client, waiting=False, waiting_rematch=False):
        board = self.board
        player = board.player
        vampire = board.vampire
        role = self.role_for(client)
        winner = self._result
        score = 0
        if winner == role.upper() + "_WIN":
            score = max(1000 - self.turns * 10, 100)
        return {
            "username": self.players[client],
            "role": role,
            "players": [
                {"username": username, "role": self.roles[player_id]}
                for player_id, username in self.players.items()
            ],
            "width": board.WIDTH,
            "height": board.HEIGHT,
            "phase": self.phase,
            "day_night": self.phase,
            "phase_round": self.phase_rounds,
            "current_role": self.current_role,
            "your_turn": role == self.current_role and not self._game_over,
            "player": {
                "x": player.x,
                "y": player.y,
                "keys_collected": player.keys_collected,
                "alive": player.alive,
                "escaped": player.escaped,
                "portal_cooldown": player.portal_cooldown,
                "holy_water": player.holy_water,
            },
            "vampire": {
                "x": vampire.x,
                "y": vampire.y,
                "summon_cooldown": vampire.summon_cooldown,
                "stun_turns": vampire.stun_turns,
            },
            "hounds": [
                {
                    "x": hound.x,
                    "y": hound.y,
                    "remaining_turns": hound.remaining_turns,
                }
                for hound in board.hounds
            ],
            "keys": [{"x": x, "y": y} for x, y in sorted(board.keys)],
            "defenses": [
                {"x": x, "y": y, "kind": kind}
                for (x, y), kind in sorted(board.defenses.items())
            ],
            "portals": [{"x": x, "y": y} for x, y in board.portals],
            "exit_gate": {
                "x": board.exit_gate[0],
                "y": board.exit_gate[1],
                "unlocked": player.keys_collected >= 3,
            },
            "walls": [{"x": x, "y": y} for x, y in sorted(GameBoard.WALLS)],
            "turns": self.turns,
            "round": self.phase_rounds,
            "game_over": self._game_over,
            "result": self._result,
            "score": score,
            "waiting": waiting,
            "waiting_rematch": waiting_rematch,
        }
