"""Durable canonical campaign snapshots and in-flight turns."""
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from .character_bonuses import CAMPAIGN_ID
from .character_identity import normalize_snapshot
from .progression import add_progression_defaults


CANON_MODES = ("strict", "sandbox")
DIRECTOR_MODES = ("smooth", "proactive")


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


class Store:
    def __init__(self, path, initial_state=None, default_preset=None, *, campaign_loader=None):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        try:
            self.initialize(initial_state, default_preset, campaign_loader)
        except BaseException:
            self.close()
            raise

    def initialize(self, initial_state, default_preset, campaign_loader):
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY, value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS turns (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                request_id TEXT UNIQUE NOT NULL,
                active INTEGER NOT NULL DEFAULT 0,
                record TEXT
            );
            CREATE TABLE IF NOT EXISTS pending (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                job TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS queued (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                action TEXT NOT NULL
            );
        """)
        private = None
        if campaign_loader and not self.db.execute(
            "SELECT 1 FROM settings WHERE key = 'private_context'"
        ).fetchone():
            initial_state, private = campaign_loader()
            default_preset = private.get("default_preset") or next(iter(private["presets"]))
        values = {"initial_state": initial_state, "preset": default_preset, "auto_images": True,
                  "director_mode": "smooth", "canon_mode": "strict"}
        if private is not None:
            values["private_context"] = private
        with self.db:
            self.db.executemany(
                "INSERT OR IGNORE INTO settings VALUES (?, ?)",
                [(key, encode(value)) for key, value in values.items() if value is not None],
            )
            self.migrate_waterdeep_snapshots("waterdeep_progression_v3", add_progression_defaults)

    def migrate_waterdeep_snapshots(self, migration, backfill):
        if self.db.execute("SELECT 1 FROM settings WHERE key = ?", (migration,)).fetchone():
            return

        initial_row = self.db.execute(
            "SELECT value FROM settings WHERE key = 'initial_state'"
        ).fetchone()
        if not initial_row:
            return
        initial = json.loads(initial_row[0])
        if not isinstance(initial, dict) or initial.get("campaign_id") != CAMPAIGN_ID:
            return
        if backfill(initial):
            self.db.execute(
                "UPDATE settings SET value = ? WHERE key = 'initial_state'", (encode(initial),)
            )

        rows = self.db.execute("SELECT id, record FROM turns WHERE record IS NOT NULL").fetchall()
        for turn_id, payload in rows:
            record = json.loads(payload)
            pre_changed = backfill(record.get("pre_state"))
            post_changed = backfill(record.get("post_state"))
            if pre_changed or post_changed:
                self.db.execute(
                    "UPDATE turns SET record = ? WHERE id = ?", (encode(record), turn_id)
                )

        pending_row = self.db.execute("SELECT job FROM pending").fetchone()
        pending = json.loads(pending_row[0]) if pending_row else None
        if pending and backfill(pending.get("pre_state")):
            self.db.execute("UPDATE pending SET job = ?", (encode(pending),))
        self.db.execute("INSERT INTO settings VALUES (?, ?)", (migration, encode(True)))

    def close(self):
        self.db.close()

    def setting(self, key, default=None):
        row = self.db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        if row is None and key == "canon_mode":
            return "strict"
        if row is None and key == "director_mode":
            return "smooth"
        value = json.loads(row[0]) if row is not None else default
        return normalize_snapshot(value) if key == "initial_state" else value

    def set_setting(self, key, value):
        with self.db:
            self.db.execute(
                "INSERT INTO settings(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, encode(value))
            )

    def pending(self):
        row = self.db.execute("SELECT job FROM pending").fetchone()
        if row:
            job = json.loads(row[0])
            normalize_snapshot(job.get("pre_state"), legacy=not job.get("public_identity_version"))
            return job

    def queued(self):
        row = self.db.execute("SELECT action FROM queued").fetchone()
        return json.loads(row[0]) if row else None

    def seen(self, request_id):
        return self.db.execute(
            "SELECT 1 FROM turns WHERE request_id = ?", (request_id,)
        ).fetchone() is not None

    def reserve(self, action):
        cursor = self.db.execute(
            "INSERT INTO turns(request_id) VALUES (?)", (action["request_id"],)
        )
        action["id"] = cursor.lastrowid

    def queue(self, action):
        with self.db:
            self.reserve(action)
            self.db.execute("INSERT INTO queued VALUES (1, ?)", (encode(action),))

    def begin(self, job, *, from_queue=False):
        with self.db:
            if from_queue:
                self.db.execute("DELETE FROM queued")
            elif not job["regenerate"]:
                self.reserve(job)
            job["public_identity_version"] = 1
            self.db.execute("INSERT INTO pending VALUES (1, ?)", (encode(job),))

    def checkpoint(self, job):
        with self.db:
            self.db.execute("UPDATE pending SET job = ?", (encode(job),))

    def finish(self, record):
        with self.db:
            self.db.execute(
                "UPDATE turns SET active = 1, record = ? WHERE id = ?",
                (encode({**record, "public_identity_version": 1}), record["id"]),
            )
            self.db.execute("DELETE FROM pending")

    def records(self, *, before=None, include_timing=False):
        fields = """json_remove(record, '$.pre_state', '$.post_state', '$.resolution', '$.preset', '$.director_mode', '$.canon_mode', '$.prep_context', '$.directives', '$.timing',
                               '$.worldbook_requested', '$.narration_queries', '$.memory_note', '$.mechanics_diagnostics', '$.public_identity_version')"""
        if include_timing:
            fields += """, CASE WHEN json_extract(record, '$.mode') = 'ic'
                                  AND json_type(record, '$.timing.elapsed_seconds') = 'integer'
                            THEN record -> '$.timing'
                            WHEN json_extract(record, '$.mode') = 'ic'
                                  AND json_type(record, '$.resolution.elapsed_seconds') = 'integer'
                            THEN json_object('elapsed_seconds', record -> '$.resolution.elapsed_seconds',
                                             'reason', record -> '$.resolution.time_reason',
                                             'end_time', record -> '$.post_state.scene.time') END"""
        query = f"SELECT {fields} FROM turns WHERE active = 1"
        params = ()
        if before is not None:
            query += " AND id < ?"
            params = (before,)
        with closing(self.db.execute(query + " ORDER BY id", params)) as cursor:
            records = []
            for payload, *timing in cursor:
                record = json.loads(payload)
                if timing and timing[0]:
                    record["timing"] = json.loads(timing[0])
                records.append(record)
            return records

    def memory(self, *, before, max_chars=80000):
        notes = []
        query = """
            SELECT json_extract(record, '$.memory_note')
            FROM turns
            WHERE active = 1 AND id < ? AND json_extract(record, '$.mode') = 'ic'
            ORDER BY id DESC
        """
        with closing(self.db.execute(query, (before,))) as cursor:
            for (note,) in cursor:
                if len(note or "") > max_chars:
                    break
                if note:
                    notes.append(note)
                    max_chars -= len(note)
        return list(reversed(notes))

    def latest(self):
        row = self.db.execute(
            "SELECT record FROM turns WHERE active = 1 ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if row:
            record = json.loads(row[0])
            for key in ("pre_state", "post_state"):
                normalize_snapshot(record.get(key), legacy=not record.get("public_identity_version"))
            return record

    def state(self):
        row = self.db.execute(
            "SELECT json_extract(record, '$.post_state'), json_extract(record, '$.public_identity_version') "
            "FROM turns WHERE active = 1 ORDER BY id DESC LIMIT 1"
        ).fetchone()
        state = normalize_snapshot(json.loads(row[0]), legacy=not row[1]) if row else self.setting("initial_state")
        if ruleset := self.setting("ruleset_id"):
            state["ruleset_id"] = ruleset
        return state

    def update_current_state(self, mutate):
        """Apply a player edit to the active snapshot within one write transaction."""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if self.pending():
                raise ValueError("请先处理未完成的回合。")
            latest = self.db.execute(
                "SELECT id, json_extract(record, '$.post_state'), json_extract(record, '$.public_identity_version') FROM turns "
                "WHERE active = 1 ORDER BY id DESC LIMIT 1"
            ).fetchone()
            state = normalize_snapshot(json.loads(latest[1]), legacy=not latest[2]) if latest else self.setting("initial_state")
            result = mutate(state)
            if latest:
                self.db.execute(
                    "UPDATE turns SET record = json_set(record, '$.post_state', json(?)) WHERE id = ?",
                    (encode(state), latest[0]),
                )
            else:
                self.db.execute("UPDATE settings SET value = ? WHERE key = 'initial_state'", (encode(state),))
        return result

    def rewind(self, target):
        with self.db:
            if target and not self.db.execute(
                "SELECT 1 FROM turns WHERE active = 1 AND id = ?", (target,)
            ).fetchone():
                raise ValueError("找不到要保留的回合。")
            self.db.execute("UPDATE turns SET active = 0 WHERE id > ?", (target,))
            self.db.execute("DELETE FROM pending")
            self.db.execute("DELETE FROM queued")
