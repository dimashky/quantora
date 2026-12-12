"""CRUD for assistant sessions, messages and chart drawings (app.sqlite)."""

import json
import time
import uuid
from collections.abc import Callable
from typing import Any

from quantora_engine.store.sqlite import AppDB

MAX_MESSAGES_KEPT = 400


class AssistantStore:
    def __init__(self, db: AppDB, clock: Callable[[], float] = time.time) -> None:
        self._db = db
        self._clock = clock

    def _now(self) -> int:
        return int(self._clock() * 1000)

    # -- sessions ----------------------------------------------------------

    def create_session(self, title: str, *, confirmed: bool) -> str:
        sid = uuid.uuid4().hex[:12]
        now = self._now()
        with self._db.tx() as conn:
            conn.execute(
                "INSERT INTO assistant_sessions (id, title, confirmed, created, updated) "
                "VALUES (?, ?, ?, ?, ?)",
                (sid, title[:120], int(confirmed), now, now),
            )
        return sid

    def session(self, sid: str) -> dict[str, Any] | None:
        rows = self._db.execute(
            "SELECT id, title, confirmed, created, updated FROM assistant_sessions WHERE id = ?",
            (sid,),
        )
        return dict(rows[0]) if rows else None

    def sessions(self) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT id, title, confirmed, created, updated FROM assistant_sessions "
            "ORDER BY updated DESC LIMIT 100"
        )
        return [dict(r) for r in rows]

    def confirm(self, sid: str) -> None:
        with self._db.tx() as conn:
            conn.execute("UPDATE assistant_sessions SET confirmed = 1 WHERE id = ?", (sid,))

    def add_message(
        self,
        sid: str,
        role: str,
        content: str,
        actions: list[dict[str, Any]] | None = None,
        *,
        result: dict[str, Any] | None = None,
    ) -> int:
        now = self._now()
        with self._db.tx() as conn:
            cursor = conn.execute(
                "INSERT INTO assistant_messages "
                "(session_id, role, content, actions_json, ts, result_json) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    sid,
                    role,
                    content,
                    json.dumps(actions) if actions else None,
                    now,
                    json.dumps(result) if result else None,
                ),
            )
            conn.execute("UPDATE assistant_sessions SET updated = ? WHERE id = ?", (now, sid))

            assert cursor.lastrowid is not None
            return cursor.lastrowid

    def messages(self, sid: str) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT role, content, actions_json, ts FROM assistant_messages "
            "WHERE session_id = ? ORDER BY id",
            (sid,),
        )
        out = []
        for r in rows:
            d = dict(r)
            d["actions"] = json.loads(d.pop("actions_json")) if r["actions_json"] else []
            out.append(d)
        return out

    def result(self, sid: str, result_id: int) -> dict[str, Any] | None:
        rows = self._db.execute(
            "SELECT result_json FROM assistant_messages WHERE session_id = ? AND id = ?",
            (sid, result_id),
        )
        if not rows or not rows[0]["result_json"]:
            return None
        value: dict[str, Any] = json.loads(rows[0]["result_json"])
        return value

    def clear(self) -> None:
        with self._db.tx() as conn:
            conn.execute("DELETE FROM assistant_sessions")
            conn.execute("DELETE FROM chart_drawings")
            conn.execute("DELETE FROM chart_analysis_draft")
            conn.execute("DELETE FROM chart_analysis")

    # -- drawings ----------------------------------------------------------

    def add_drawing(
        self,
        *,
        instrument_id: int,
        tf: str,
        shape: str,
        points: list[dict[str, float]],
        label: str,
        session_id: str | None,
        evidence_ids: list[str],
        color: str = "amber",
    ) -> dict[str, Any]:
        did = uuid.uuid4().hex[:12]
        now = self._now()
        with self._db.tx() as conn:
            conn.execute(
                "INSERT INTO chart_drawings (id, instrument_id, tf, shape, points_json, label, "
                "session_id, evidence_json, ts, color) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    did,
                    instrument_id,
                    tf,
                    shape,
                    json.dumps(points),
                    label,
                    session_id,
                    json.dumps(evidence_ids),
                    now,
                    color,
                ),
            )
        drawing = self.drawing(did)
        assert drawing is not None
        return drawing

    def drawing(self, did: str) -> dict[str, Any] | None:
        rows = self._db.execute(
            "SELECT id, instrument_id, tf, shape, points_json, label, created_by, session_id, "
            "evidence_json, deleted, ts, color FROM chart_drawings WHERE id = ?",
            (did,),
        )
        return _drawing(rows[0]) if rows else None

    def drawings(self, instrument_id: int, tf: str | None = None) -> list[dict[str, Any]]:
        sql = (
            "SELECT id, instrument_id, tf, shape, points_json, label, created_by, session_id, "
            "evidence_json, deleted, ts, color FROM chart_drawings "
            "WHERE instrument_id = ? AND deleted = 0"
        )
        args: tuple[Any, ...] = (instrument_id,)
        if tf is not None:
            sql += " AND tf = ?"
            args += (tf,)
        return [_drawing(r) for r in self._db.execute(sql + " ORDER BY ts", args)]

    def set_deleted(self, did: str, deleted: bool) -> bool:
        with self._db.tx() as conn:
            cur = conn.execute(
                "UPDATE chart_drawings SET deleted = ? WHERE id = ?", (int(deleted), did)
            )
            return cur.rowcount > 0


def _drawing(r: Any) -> dict[str, Any]:
    d = dict(r)
    d["points"] = json.loads(d.pop("points_json"))
    d["evidence_ids"] = json.loads(d.pop("evidence_json"))
    d["deleted"] = bool(d["deleted"])
    return d
