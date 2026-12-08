"""Persistent forecasts. Interactive rows are capped. Evaluations are not trimmed for room."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass
from typing import Any

import numpy as np

from quantora_engine.models.errors import ChecksumMismatch, ModelError
from quantora_engine.store.sqlite import AppDB, AuditEntry, _insert_audit

KEEP_INTERACTIVE = 200
KEEP_EVALUATIONS = 10
MAX_FORECAST_BYTES = 256 * 1024 * 1024

_stamp_lock = threading.Lock()
_stamp_last = 0


def _stamp() -> int:
    """Millisecond time that still increases when two saves land in the same millisecond."""
    global _stamp_last
    with _stamp_lock:
        now = time.time_ns() // 1_000_000
        if now <= _stamp_last:
            now = _stamp_last + 1
        _stamp_last = now
        return now


def _history_full() -> ModelError:
    return ModelError(
        "models.history_full",
        "This forecast does not fit in the stored history.",
        "Clear forecast history, or shorten the evaluation.",
        status=409,
    )


@dataclass(frozen=True)
class ForecastRow:
    id: str
    created_at: int
    evaluation_id: str | None
    model_id: str
    model_name: str
    distribution: str
    channels: list[str]
    n: int
    h: int
    c: int
    checksum: str
    request: dict[str, Any]
    evidence: dict[str, Any]
    values: np.ndarray | None = None
    ts_future: np.ndarray | None = None
    timings: dict[str, Any] | None = None
    resources: dict[str, Any] | None = None


@dataclass(frozen=True)
class EvaluationRow:
    id: str
    created_at: int
    status: str
    config: dict[str, Any]
    metrics: dict[str, Any] | None
    origin_index: int
    small_sample: bool


class ForecastStore:
    def __init__(self, db: AppDB) -> None:
        self._db = db

    def save(self, result: Any) -> str:
        with self._db.tx() as conn:
            run_id = self._insert_forecast(conn, result)
            if result.evaluation_id is None:
                _prune_interactive(conn)
                while _bytes(conn) > MAX_FORECAST_BYTES:
                    oldest = conn.execute(
                        "SELECT id FROM forecasts WHERE evaluation_id IS NULL "
                        "ORDER BY created_at ASC, id ASC LIMIT 1"
                    ).fetchone()
                    if oldest is None or oldest["id"] == result.run_id:
                        conn.execute("DELETE FROM forecasts WHERE id = ?", (result.run_id,))
                        raise _history_full()
                    conn.execute("DELETE FROM forecasts WHERE id = ?", (oldest["id"],))
            if result.evidence.calibrated:
                _require_evaluation(conn, result.evidence.evaluation_id)
        return run_id

    def _insert_forecast(self, conn: Any, result: Any) -> str:
        stored = np.ascontiguousarray(result.values, dtype=np.float32)
        if stored.ndim != 3 or not np.isfinite(stored).all():
            raise ModelError(
                "models.bad_output",
                "A stored forecast needs a finite count, horizon and channels.",
                "The run was discarded.",
                status=422,
            )
        digest = hashlib.sha256(stored.tobytes()).hexdigest()
        future = np.ascontiguousarray(
            result.ts_future if result.ts_future is not None else np.zeros(0, dtype=np.int64),
            dtype=np.int64,
        )
        resources = dict(result.resources)
        resources["peak_footprint_mb"] = result.peak_footprint_mb
        fallback = result.evidence.fallback
        used = _bytes(conn)
        incoming = int(stored.nbytes)
        if result.evaluation_id is not None and used + incoming > MAX_FORECAST_BYTES:
            raise _history_full()
        conn.execute(
            "INSERT INTO forecasts ("
            "id, created_at, evaluation_id, origin_index, request_json, model_id, model_name, "
            "revision, weights_sha256, code_commit, backend_requested, backend_used, "
            'fallback_json, evidence_json, timings_json, resources_json, "values", n, h, c, '
            "channels_json, checksum, ts_future, distribution"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                result.run_id,
                _stamp(),
                result.evaluation_id,
                result.origin_index,
                _dump(result.request),
                result.used_id,
                result.model_name or result.used_id,
                result.revision,
                result.weights_sha256,
                result.code_commit,
                result.backend_requested,
                result.backend_used or result.evidence.backend_used,
                None if fallback is None else _dump(fallback),
                _dump(result.evidence.model_dump()),
                _dump(result.timings),
                _dump(resources),
                stored.tobytes(),
                int(stored.shape[0]),
                int(stored.shape[1]),
                int(stored.shape[2]),
                _dump(result.channels),
                digest,
                future.tobytes(),
                result.distribution,
            ),
        )
        return str(result.run_id)

    def get(self, forecast_id: str) -> ForecastRow | None:
        rows = self._db.execute("SELECT * FROM forecasts WHERE id = ?", (forecast_id,))
        if not rows:
            return None
        return _row(rows[0], blobs=True)

    def list_interactive(self) -> list[ForecastRow]:
        rows = self._db.execute(
            "SELECT id, created_at, evaluation_id, model_id, model_name, distribution, "
            "channels_json, n, h, c, checksum, request_json, evidence_json "
            "FROM forecasts WHERE evaluation_id IS NULL "
            "ORDER BY created_at DESC, id DESC"
        )
        return [_row(row, blobs=False) for row in rows]

    def clear_interactive(self) -> int:
        with self._db.tx() as conn:
            deleted = conn.execute("DELETE FROM forecasts WHERE evaluation_id IS NULL").rowcount
            _insert_audit(
                conn,
                AuditEntry("forecasts", "clear", detail={"deleted": int(deleted)}),
            )
        return int(deleted)

    def create_evaluation(
        self,
        evaluation_id: str,
        config: dict[str, Any],
        *,
        snapshot: dict[str, Any] | None = None,
        task_id: str | None = None,
        checkpoint: dict[str, Any] | None = None,
    ) -> None:
        """Insert the evaluation and, when a task id is given, its resume cursor, in one commit."""
        with self._db.tx() as conn:
            conn.execute(
                "INSERT INTO evaluations ("
                "id, created_at, status, config_json, metrics_json, origin_index, "
                "small_sample, snapshot_json"
                ") VALUES (?, ?, 'running', ?, NULL, 0, 1, ?)",
                (
                    evaluation_id,
                    _stamp(),
                    _dump(config),
                    None if snapshot is None else _dump(snapshot),
                ),
            )
            _prune_evaluations(conn, keep=evaluation_id)
            _write_checkpoint(conn, task_id, checkpoint)

    def commit_origin(
        self,
        result: Any,
        *,
        task_id: str | None,
        checkpoint: dict[str, Any],
        metrics: dict[str, Any],
        small_sample: bool,
        next_index: int,
    ) -> str:
        """Store one origin and the resume cursor in the same transaction."""
        with self._db.tx() as conn:
            run_id = self._insert_forecast(conn, result)
            updated = conn.execute(
                "UPDATE evaluations SET status = 'running', origin_index = ?, metrics_json = ?, "
                "small_sample = ? WHERE id = ?",
                (
                    next_index,
                    _dump(metrics),
                    1 if small_sample else 0,
                    result.evaluation_id,
                ),
            ).rowcount
            if updated == 0:
                raise ModelError(
                    "models.unknown",
                    "That evaluation is not stored.",
                    "Start the evaluation again.",
                    status=404,
                )
            _write_checkpoint(conn, task_id, checkpoint)
        return run_id

    def drop_from(self, evaluation_id: str, origin_index: int) -> None:
        """Delete origins at or after the resume cursor. A crash may have stored them already."""
        with self._db.tx() as conn:
            conn.execute(
                "DELETE FROM forecasts WHERE evaluation_id = ? "
                "AND (origin_index IS NULL OR origin_index >= ?)",
                (evaluation_id, origin_index),
            )

    def forecast_ids(self, evaluation_id: str) -> list[str]:
        rows = self._db.execute(
            "SELECT id FROM forecasts WHERE evaluation_id = ? "
            "ORDER BY origin_index ASC, created_at ASC, id ASC",
            (evaluation_id,),
        )
        return [str(row["id"]) for row in rows]

    def snapshot(self, evaluation_id: str) -> dict[str, Any] | None:
        rows = self._db.execute(
            "SELECT snapshot_json FROM evaluations WHERE id = ?", (evaluation_id,)
        )
        if not rows or rows[0]["snapshot_json"] is None:
            return None
        body = json.loads(rows[0]["snapshot_json"])
        return body if isinstance(body, dict) else None

    def set_status(self, evaluation_id: str, status: str, *, only_if: str | None = None) -> None:
        with self._db.tx() as conn:
            if only_if is None:
                conn.execute(
                    "UPDATE evaluations SET status = ? WHERE id = ?",
                    (status, evaluation_id),
                )
            else:
                conn.execute(
                    "UPDATE evaluations SET status = ? WHERE id = ? AND status = ?",
                    (status, evaluation_id, only_if),
                )

    def update_evaluation(
        self,
        evaluation_id: str,
        *,
        status: str,
        origin_index: int,
        metrics: dict[str, Any],
        small_sample: bool,
    ) -> None:
        with self._db.tx() as conn:
            found = conn.execute(
                "SELECT 1 FROM evaluations WHERE id = ?", (evaluation_id,)
            ).fetchone()
            if found is None:
                raise ModelError(
                    "models.unknown",
                    "That evaluation is not stored.",
                    "Start the evaluation again.",
                    status=404,
                )
            conn.execute(
                "UPDATE evaluations SET status = ?, origin_index = ?, metrics_json = ?, "
                "small_sample = ? WHERE id = ?",
                (
                    status,
                    origin_index,
                    _dump(metrics),
                    1 if small_sample else 0,
                    evaluation_id,
                ),
            )

    def get_evaluation(self, evaluation_id: str) -> EvaluationRow | None:
        rows = self._db.execute("SELECT * FROM evaluations WHERE id = ?", (evaluation_id,))
        if not rows:
            return None
        return _evaluation_row(rows[0])

    def list_evaluations(self) -> list[EvaluationRow]:
        rows = self._db.execute("SELECT * FROM evaluations ORDER BY created_at DESC, id DESC")
        return [_evaluation_row(row) for row in rows]


def _evaluation_row(row: Any) -> EvaluationRow:
    metrics = row["metrics_json"]
    return EvaluationRow(
        id=str(row["id"]),
        created_at=int(row["created_at"]),
        status=str(row["status"]),
        config=json.loads(row["config_json"]),
        metrics=None if metrics is None else json.loads(metrics),
        origin_index=int(row["origin_index"]),
        small_sample=bool(row["small_sample"]),
    )


def _write_checkpoint(conn: Any, task_id: str | None, checkpoint: dict[str, Any] | None) -> None:
    if task_id is None or checkpoint is None:
        return
    conn.execute(
        "UPDATE tasks SET checkpoint = ? WHERE id = ?",
        (json.dumps(checkpoint), task_id),
    )


def _dump(value: object) -> str:
    return json.dumps(value, allow_nan=False, separators=(",", ":"))


def _bytes(conn: Any) -> int:
    row = conn.execute('SELECT COALESCE(SUM(LENGTH("values")), 0) AS n FROM forecasts').fetchone()
    return int(row["n"])


def _prune_interactive(conn: Any) -> None:
    conn.execute(
        "DELETE FROM forecasts WHERE evaluation_id IS NULL AND id NOT IN ("
        "SELECT id FROM forecasts WHERE evaluation_id IS NULL "
        "ORDER BY created_at DESC, id DESC LIMIT ?)",
        (KEEP_INTERACTIVE,),
    )


def _prune_evaluations(conn: Any, *, keep: str) -> None:
    rows = conn.execute(
        "SELECT id FROM evaluations WHERE id != ? AND status != 'running' "
        "ORDER BY created_at DESC, id DESC LIMIT -1 OFFSET ?",
        (keep, KEEP_EVALUATIONS - 1),
    ).fetchall()
    for row in rows:
        conn.execute("DELETE FROM forecasts WHERE evaluation_id = ?", (row["id"],))
        conn.execute("DELETE FROM evaluations WHERE id = ?", (row["id"],))


def _require_evaluation(conn: Any, evaluation_id: str | None) -> None:
    if not evaluation_id:
        raise ModelError(
            "request.invalid",
            "A calibrated forecast needs an evaluation id.",
            "Store an evaluation first.",
            status=422,
        )
    found = conn.execute("SELECT 1 FROM evaluations WHERE id = ?", (evaluation_id,)).fetchone()
    if found is None:
        raise ModelError(
            "models.unknown",
            "That evaluation is not stored.",
            "Name an evaluation Quantora has stored.",
            status=404,
        )


def _row(row: Any, *, blobs: bool) -> ForecastRow:
    values = None
    future = None
    timings = None
    resources = None
    if blobs:
        raw = bytes(row["values"])
        digest = hashlib.sha256(raw).hexdigest()
        if digest != row["checksum"]:
            raise ChecksumMismatch(
                "The stored forecast does not match its checksum.",
                "Clear forecast history and run it again.",
            )
        values = np.frombuffer(raw, dtype=np.float32).reshape(row["n"], row["h"], row["c"]).copy()
        future = np.frombuffer(bytes(row["ts_future"]), dtype=np.int64).copy()
        timings = json.loads(row["timings_json"])
        resources = json.loads(row["resources_json"])
    return ForecastRow(
        id=str(row["id"]),
        created_at=int(row["created_at"]),
        evaluation_id=None if row["evaluation_id"] is None else str(row["evaluation_id"]),
        model_id=str(row["model_id"]),
        model_name=str(row["model_name"]),
        distribution=str(row["distribution"]),
        channels=list(json.loads(row["channels_json"])),
        n=int(row["n"]),
        h=int(row["h"]),
        c=int(row["c"]),
        checksum=str(row["checksum"]),
        request=json.loads(row["request_json"]),
        evidence=json.loads(row["evidence_json"]),
        values=values,
        ts_future=future,
        timings=timings,
        resources=resources,
    )
