"""CRUD for research sessions, runs, evidence, reports and messages (app.sqlite)."""

import hashlib
import json
import time
import uuid
from collections.abc import Callable
from typing import Any

from quantora_engine.research.types import Evidence
from quantora_engine.store.sqlite import AppDB

MAX_RUNS = 200
MAX_BYTES = 256 * 1024 * 1024


def params_hash(tool: str, params: dict[str, Any]) -> str:
    canonical = json.dumps([tool, params], sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


class ResearchStore:
    def __init__(self, db: AppDB, clock: Callable[[], float] = time.time) -> None:
        self._db = db
        self._clock = clock

    def _now(self) -> int:
        return int(self._clock() * 1000)

    # -- sessions and messages --------------------------------------------

    def create_session(self, title: str) -> str:
        sid = uuid.uuid4().hex[:12]
        now = self._now()
        with self._db.tx() as conn:
            conn.execute(
                "INSERT INTO research_sessions (id, title, created, updated) VALUES (?, ?, ?, ?)",
                (sid, title[:120], now, now),
            )
        return sid

    def add_message(self, session_id: str, role: str, content: str, run_id: str | None) -> None:
        now = self._now()
        with self._db.tx() as conn:
            conn.execute(
                "INSERT INTO research_messages (session_id, role, content, run_id, ts) "
                "VALUES (?, ?, ?, ?, ?)",
                (session_id, role, content, run_id, now),
            )
            conn.execute("UPDATE research_sessions SET updated = ? WHERE id = ?", (now, session_id))

    def sessions(self, query: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT id, title, created, updated FROM research_sessions"
        args: tuple[Any, ...] = ()
        if query:
            sql += (
                " WHERE title LIKE ? ESCAPE '\\' OR id IN "
                "(SELECT session_id FROM research_runs WHERE question LIKE ? ESCAPE '\\')"
            )
            like = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            args = (like, like)
        return [dict(r) for r in self._db.execute(sql + " ORDER BY updated DESC", args)]

    def messages(self, session_id: str) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT role, content, run_id, ts FROM research_messages WHERE session_id = ? "
            "ORDER BY id",
            (session_id,),
        )
        return [dict(r) for r in rows]

    # -- runs --------------------------------------------------------------

    def create_run(
        self,
        session_id: str,
        question: str,
        *,
        backend: str | None = None,
        models: dict[str, Any] | None = None,
        settings: dict[str, Any] | None = None,
    ) -> str:
        rid = uuid.uuid4().hex[:12]
        with self._db.tx() as conn:
            conn.execute(
                "INSERT INTO research_runs (id, session_id, question, status, backend, "
                "models_json, settings_json, started) VALUES (?, ?, ?, 'running', ?, ?, ?, ?)",
                (
                    rid,
                    session_id,
                    question,
                    backend,
                    json.dumps(models or {}),
                    json.dumps(settings or {}),
                    self._now(),
                ),
            )
        self.prune()
        return rid

    def update_run(self, run_id: str, **fields: Any) -> None:
        allowed = {"plan_json", "status", "cost_usd_micros", "finished", "models_json"}
        if not set(fields) <= allowed:
            raise ValueError(f"Unknown run fields: {sorted(set(fields) - allowed)}")
        assignments = ", ".join(f"{k} = ?" for k in fields)
        with self._db.tx() as conn:
            conn.execute(
                f"UPDATE research_runs SET {assignments} WHERE id = ?",  # noqa: S608 - fixed names
                (
                    *[
                        v if not isinstance(v, (dict, list)) else json.dumps(v)
                        for v in fields.values()
                    ],
                    run_id,
                ),
            )

    def run(self, run_id: str) -> dict[str, Any] | None:
        rows = self._db.execute("SELECT * FROM research_runs WHERE id = ?", (run_id,))
        return dict(rows[0]) if rows else None

    # -- evidence ----------------------------------------------------------

    def add_evidence(self, run_id: str, ev: Evidence) -> str:
        """Store one piece of evidence and return its short id (E1, E2, ...). The same tool
        with the same parameters in the same run is stored once and returns the same id."""
        phash = params_hash(ev.tool, ev.params)
        with self._db.tx() as conn:
            existing = conn.execute(
                "SELECT id FROM research_evidence WHERE run_id = ? AND tool = ? AND params_hash = ?"
                " AND as_of_ms = ? AND kind = ?",
                (run_id, ev.tool, phash, ev.as_of_ms, ev.kind),
            ).fetchone()
            if existing is not None:
                return str(existing["id"])
            n = conn.execute(
                "SELECT COUNT(*) AS n FROM research_evidence WHERE run_id = ?", (run_id,)
            ).fetchone()["n"]
            eid = f"E{int(n) + 1}"
            conn.execute(
                "INSERT INTO research_evidence (run_id, id, kind, tool, params_hash, dataset_json,"
                " as_of_ms, summary_json, quality_flags_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    eid,
                    ev.kind,
                    ev.tool,
                    phash,
                    json.dumps(ev.dataset),
                    ev.as_of_ms,
                    json.dumps(ev.summary, allow_nan=False),
                    json.dumps(ev.quality_flags),
                ),
            )
        return eid

    def evidence(self, run_id: str) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT id, kind, tool, params_hash, dataset_json, as_of_ms, summary_json, "
            "quality_flags_json FROM research_evidence WHERE run_id = ? "
            "ORDER BY CAST(SUBSTR(id, 2) AS INTEGER)",
            (run_id,),
        )
        return [
            {
                "id": r["id"],
                "kind": r["kind"],
                "tool": r["tool"],
                "params_hash": r["params_hash"],
                "dataset": json.loads(r["dataset_json"]),
                "as_of_ms": r["as_of_ms"],
                "summary": json.loads(r["summary_json"]),
                "quality_flags": json.loads(r["quality_flags_json"]),
            }
            for r in rows
        ]

    # -- reports -----------------------------------------------------------

    def save_report(
        self, run_id: str, report: dict[str, Any], rendered_md: str, validator: dict[str, Any]
    ) -> None:
        with self._db.tx() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO research_reports (run_id, report_json, rendered_md, "
                "validator_json) VALUES (?, ?, ?, ?)",
                (run_id, json.dumps(report), rendered_md, json.dumps(validator)),
            )

    def report(self, run_id: str) -> dict[str, Any] | None:
        rows = self._db.execute("SELECT * FROM research_reports WHERE run_id = ?", (run_id,))
        if not rows:
            return None
        r = rows[0]
        return {
            "report": json.loads(r["report_json"]),
            "rendered_md": r["rendered_md"],
            "validator": json.loads(r["validator_json"]),
        }

    # -- retention ---------------------------------------------------------

    def clear(self) -> int:
        with self._db.tx() as conn:
            n = int(conn.execute("SELECT COUNT(*) AS n FROM research_runs").fetchone()["n"])
            conn.execute("DELETE FROM research_sessions")
            conn.execute("DELETE FROM research_runs")
        return n

    def size_bytes(self) -> int:
        row = self._db.execute(
            "SELECT (SELECT COALESCE(SUM(LENGTH(summary_json) + LENGTH(dataset_json)), 0) "
            "FROM research_evidence) + (SELECT COALESCE(SUM(LENGTH(report_json) + "
            "LENGTH(rendered_md) + LENGTH(validator_json)), 0) FROM research_reports) AS b"
        )[0]
        return int(row["b"])

    def prune(self) -> None:
        """Keep the last MAX_RUNS runs, and drop the oldest finished ones while over MAX_BYTES.
        Sessions left with no runs are removed. Never touches a running run."""
        with self._db.tx() as conn:
            conn.execute(
                "DELETE FROM research_runs WHERE status != 'running' AND id NOT IN "
                "(SELECT id FROM research_runs ORDER BY started DESC, id DESC LIMIT ?)",
                (MAX_RUNS,),
            )
        while self.size_bytes() > MAX_BYTES:
            with self._db.tx() as conn:
                old = conn.execute(
                    "SELECT id FROM research_runs WHERE status != 'running' "
                    "ORDER BY started ASC, id ASC LIMIT 1"
                ).fetchone()
                if old is None:
                    break
                conn.execute("DELETE FROM research_runs WHERE id = ?", (old["id"],))
        with self._db.tx() as conn:
            conn.execute(
                "DELETE FROM research_sessions WHERE id NOT IN "
                "(SELECT session_id FROM research_runs) AND id NOT IN "
                "(SELECT session_id FROM research_messages WHERE ts > ?)",
                (self._now() - 60_000,),
            )
