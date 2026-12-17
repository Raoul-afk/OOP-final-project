"""Game entities and enemy pathfinding."""

from abc import ABC, abstractmethod
from collections import deque


class Entity(ABC):
    def __init__(self, x, y):
        self.x = x
        self.y = y

    @property
    @abstractmethod
    def kind(self):
        """Return the entity's display category."""

    @property
    def position(self):
        return self.x, self.y

    def move_to(self, position):
        self.x, self.y = position

    def move(self, dx, dy, board):
        destination = self.x + dx, self.y + dy
        if board.is_walkable(destination):
            self.move_to(destination)
            return True
        return False


class Player(Entity):
    def __init__(self, x, y):
        super().__init__(x, y)
        self.keys_collected = 0
        self.holy_water = 0
        self.alive = True
        self.escaped = False
        self.portal_cooldown = 0

    @property
    def kind(self):
        return "player"


class Enemy(Entity):
    @abstractmethod
    def decide_move(self, board, target_pos):
        """Return the next coordinate along a shortest walkable path."""

    def _bfs_move(self, board, target_pos):
        start = self.position
        if start == target_pos:
            return start
        queue = deque([start])
        first_step = {start: None}
        directions = ((0, -1), (1, 0), (0, 1), (-1, 0))
        while queue:
            current = queue.popleft()
            for dx, dy in directions:
                neighbor = current[0] + dx, current[1] + dy
                if neighbor in first_step or not board.is_walkable(neighbor):
                    continue
                first_step[neighbor] = neighbor if current == start else first_step[current]
                if neighbor == target_pos:
                    return first_step[neighbor]
                queue.append(neighbor)
        return start


class Vampire(Enemy):
    def __init__(self, x, y):
        super().__init__(x, y)
        self.summon_cooldown = 5
        self.stun_turns = 0

    @property
    def kind(self):
        return "vampire"

    def decide_move(self, board, target_pos):
        return self._bfs_move(board, target_pos)

    def can_summon(self):
        return self.summon_cooldown == 0

    def summon_hound(self, position):
        if not self.can_summon():
            return None
        self.summon_cooldown = 5
        return Hellhound(*position)


class Hellhound(Enemy):
    def __init__(self, x, y):
        super().__init__(x, y)
        self.remaining_turns = 2

    @property
    def kind(self):
        return "hellhound"

    def decide_move(self, board, target_pos):
        return self._bfs_move(board, target_pos)

    def tick(self):
        self.remaining_turns -= 1

    def is_expired(self):
        return self.remaining_turns <= 0
