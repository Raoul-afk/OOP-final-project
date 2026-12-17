"""Backward-compatible database facade over the match repository."""

from server.repository import SQLiteMatchRepository

class DatabaseManager:
    def __init__(self, database_path="game_data.db", lock=None, repository=None):
        self.database_path = database_path
        self.repository = (
            repository if repository is not None else SQLiteMatchRepository(database_path)
        )

    def save_match(self, username, result, turns, score, role="Survivor"):
        self.repository.save_match(username, role, result, turns, score)

    def leaderboard(self):
        return self.repository.leaderboard()

    def close(self):
        self.repository.close()
