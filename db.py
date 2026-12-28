"""SQLite database and persistent module settings."""

import copy
import json
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    guild_id INTEGER NOT NULL, name TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY (guild_id, name)
);
CREATE TABLE IF NOT EXISTS levels (
    guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL, xp INTEGER NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);
CREATE TABLE IF NOT EXISTS lockdown (
    channel_id INTEGER PRIMARY KEY, guild_id INTEGER NOT NULL, previous TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS giveaways (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL, number INTEGER NOT NULL,
    channel_id INTEGER NOT NULL, message_id INTEGER, host_id INTEGER NOT NULL,
    prize TEXT NOT NULL, winners INTEGER NOT NULL, role_id INTEGER,
    status TEXT NOT NULL DEFAULT 'active',
    ends_at INTEGER NOT NULL, remaining INTEGER,
    winner_ids TEXT NOT NULL DEFAULT '[]', drawn_ids TEXT NOT NULL DEFAULT '[]',
    announced INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS entries (
    giveaway_id INTEGER NOT NULL, user_id INTEGER NOT NULL, PRIMARY KEY (giveaway_id, user_id)
);
CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL, number INTEGER NOT NULL,
    thread_id INTEGER UNIQUE, message_id INTEGER, user_id INTEGER NOT NULL,
    category TEXT NOT NULL, subject TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open',
    claimed_by INTEGER, created_at INTEGER NOT NULL, closed_at INTEGER
);
CREATE TABLE IF NOT EXISTS ticket_blacklist (
    guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL, reason TEXT, added_by INTEGER NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);
"""


class Settings(dict):
    """Settings of one module on one server. Read from memory, because every message needs them."""

    def __init__(self, db, guild_id, name, defaults):
        super().__init__(copy.deepcopy(defaults))
        self.db, self.guild_id, self.name = db, guild_id, name
        row = db.one("SELECT data FROM settings WHERE guild_id = ? AND name = ?", guild_id, name)
        if row:
            self.update(json.loads(row["data"]))

    def change(self, **values):
        self.update(values)
        self.db.run("INSERT OR REPLACE INTO settings VALUES (?, ?, ?)",
                    self.guild_id, self.name, json.dumps(self, ensure_ascii=False))


class Database:
    def __init__(self, path):
        if path != ":memory:":
            path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.cache = {}

    def run(self, sql, *args):
        return self.db.execute(sql, args)

    def one(self, sql, *args):
        return self.db.execute(sql, args).fetchone()

    def all(self, sql, *args):
        return self.db.execute(sql, args).fetchall()

    def settings(self, guild_id, name, defaults):
        key = guild_id, name
        if key not in self.cache:
            self.cache[key] = Settings(self, guild_id, name, defaults)
        return self.cache[key]
