"""Durable run state and OS-backed single-runner locking."""
from __future__ import annotations

import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .models import Config, Plan


def atomic_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


@contextmanager
def run_lock(run_dir: Path) -> Iterator[None]:
    run_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    handle = (run_dir / "runner.lock").open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            if not handle.read(1):
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise RuntimeError("Another coordinator already owns this run") from exc
        else:
            import fcntl
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError("Another coordinator already owns this run") from exc
        yield
    finally:
        handle.close()


class Store:
    def __init__(self, run_dir: Path):
        self.run_dir = run_dir.resolve()
        self.run_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(self.run_dir / "state.sqlite3", timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY, spec TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
                attempts INTEGER NOT NULL DEFAULT 0, result TEXT, error TEXT);
            CREATE TABLE IF NOT EXISTS attempts (
                task_id TEXT NOT NULL, number INTEGER NOT NULL, status TEXT NOT NULL,
                started REAL NOT NULL, ended REAL, result TEXT, error TEXT,
                PRIMARY KEY(task_id,number));
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp REAL NOT NULL,
                kind TEXT NOT NULL, task_id TEXT, data TEXT NOT NULL);
        """)

    def close(self) -> None:
        self.db.close()

    def get(self, key: str, default=None):
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, key: str, value: object) -> None:
        with self.db:
            self.db.execute("INSERT INTO meta VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value, ensure_ascii=False)))

    def event(self, kind: str, task_id: str | None = None, **data) -> None:
        with self.db:
            self.db.execute("INSERT INTO events(timestamp,kind,task_id,data) VALUES (?,?,?,?)", (time.time(), kind, task_id, json.dumps(data, ensure_ascii=False)))

    def initialize(self, plan: Plan, config: Config, repo: Path, base: str) -> None:
        if self.get("plan") is not None:
            raise RuntimeError("Run already exists; use resume")
        with self.db:
            values = {"version": 1, "plan": plan.to_dict(), "config": config.to_dict(), "repo": str(repo.resolve()), "base_commit": base, "created_at": time.time(), "status": "pending"}
            self.db.executemany("INSERT INTO meta VALUES (?,?)", [(k, json.dumps(v, ensure_ascii=False)) for k, v in values.items()])
            self.db.executemany("INSERT INTO tasks(id,spec) VALUES (?,?)", [(t.id, json.dumps(plan.to_dict()["tasks"][i], ensure_ascii=False)) for i, t in enumerate(plan.tasks)])
        atomic_json(self.run_dir / "plan.json", plan.to_dict())
        atomic_json(self.run_dir / "config.json", config.to_dict())
        self.event("run_created", base_commit=base)

    def rows(self) -> dict[str, dict]:
        result = {}
        for raw in self.db.execute("SELECT * FROM tasks ORDER BY rowid"):
            row = dict(raw)
            row["spec"] = json.loads(row["spec"])
            row["result"] = json.loads(row["result"]) if row["result"] else None
            result[row["id"]] = row
        return result

    def set_status(self, task_id: str, status: str, error: str | None = None) -> None:
        with self.db:
            self.db.execute("UPDATE tasks SET status=?,error=? WHERE id=?", (status, error, task_id))
        self.event("task_status", task_id, status=status, error=error)

    def begin_attempt(self, task_id: str) -> int:
        with self.db:
            row = self.db.execute("SELECT attempts FROM tasks WHERE id=?", (task_id,)).fetchone()
            number = row[0] + 1
            self.db.execute("UPDATE tasks SET attempts=?,status='running',error=NULL WHERE id=?", (number, task_id))
            self.db.execute("INSERT INTO attempts(task_id,number,status,started) VALUES (?,?,'running',?)", (task_id, number, time.time()))
        self.event("task_started", task_id, attempt=number)
        return number

    def finish_attempt(self, task_id: str, number: int, status: str, result: dict | None = None, error: str | None = None) -> None:
        encoded = json.dumps(result, ensure_ascii=False) if result is not None else None
        with self.db:
            self.db.execute("UPDATE attempts SET status=?,ended=?,result=?,error=? WHERE task_id=? AND number=?", (status, time.time(), encoded, error, task_id, number))
            self.db.execute("UPDATE tasks SET status=?,result=?,error=? WHERE id=?", (status, encoded, error, task_id))
        self.event("task_finished", task_id, attempt=number, status=status, error=error)

    def recover_interrupted(self, task_id: str) -> None:
        with self.db:
            self.db.execute("UPDATE attempts SET status='interrupted',ended=? WHERE task_id=? AND status='running'", (time.time(), task_id))
            self.db.execute("UPDATE tasks SET status='pending',error=NULL WHERE id=?", (task_id,))
        self.event("task_recovered", task_id)

    def events(self) -> list[dict]:
        return [{**dict(r), "data": json.loads(r["data"])} for r in self.db.execute("SELECT * FROM events ORDER BY id")]

    def snapshot(self) -> dict:
        return {"run_id": self.run_dir.name, "run_dir": str(self.run_dir), "status": self.get("status"), "goal": self.get("plan", {}).get("goal"), "repo": self.get("repo"), "base_commit": self.get("base_commit"), "integration": self.get("integration"), "summary": self.get("summary"), "run_error": self.get("run_error"), "tasks": list(self.rows().values())}
