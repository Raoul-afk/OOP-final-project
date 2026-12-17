"""Persistence boundary for completed multiplayer matches."""

import sqlite3
import threading
from abc import ABC, abstractmethod


class MatchRepository(ABC):
    @abstractmethod
    def save_match(self, username, role, result, turns, score):
        """Persist one player's result in a completed match."""

    @abstractmethod
    def leaderboard(self, limit=10):
        """Return the best individual match results."""

    @abstractmethod
    def close(self):
        """Release repository resources."""


class SQLiteMatchRepository(MatchRepository):
    def __init__(self, database_path="game_data.db"):
        self.database_path = database_path
        self._lock = threading.RLock()
        self._connection = sqlite3.connect(database_path, check_same_thread=False)
        with self._lock:
            self._connection.execute(
                "CREATE TABLE IF NOT EXISTS players "
                "(id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE)"
            )
            self._connection.execute(
                "CREATE TABLE IF NOT EXISTS matches "
                "(id INTEGER PRIMARY KEY, username TEXT NOT NULL, result TEXT NOT NULL, "
                "turns INTEGER NOT NULL, score INTEGER NOT NULL, "
                "timestamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
            )
            columns = {
                row[1] for row in self._connection.execute("PRAGMA table_info(matches)")
            }
            if "role" not in columns:
                self._connection.execute(
                    "ALTER TABLE matches ADD COLUMN role TEXT NOT NULL DEFAULT 'Survivor'"
                )
            self._connection.commit()

    def save_match(self, username, role, result, turns, score):
        with self._lock:
            with self._connection:
                self._connection.execute(
                    "INSERT OR IGNORE INTO players (username) VALUES (?)", (username,)
                )
                self._connection.execute(
                    "INSERT INTO matches (username, role, result, turns, score) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (username, role, result, turns, score),
                )

    def leaderboard(self, limit=10):
        with self._lock:
            rows = self._connection.execute(
                "SELECT username, role, result, turns, score, timestamp FROM matches "
                "ORDER BY score DESC, turns ASC, timestamp ASC LIMIT ?",
                (max(0, int(limit)),),
            ).fetchall()
        return [
            {
                "username": row[0],
                "role": row[1],
                "result": row[2],
                "turns": row[3],
                "score": row[4],
                "timestamp": row[5],
            }
            for row in rows
        ]

    def close(self):
        with self._lock:
            self._connection.close()
