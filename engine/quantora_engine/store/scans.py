"""Finished research scans (app database): runs, their hits and what was skipped."""

import json
from dataclasses import dataclass
from typing import Any

from quantora_engine.store.sqlite import AppDB, AuditEntry, _insert_audit

KEEP_RUNS = 10


@dataclass(frozen=True)
class RunRow:
    id: int
    created_at: int
    status: str
    config: dict[str, Any]
    matched: int
    scanned: int
    skipped_count: int
    definitions_version: str
    notes: list[str]


def _run(row: Any) -> RunRow:
    return RunRow(
        id=int(row["id"]),
        created_at=int(row["created_at"]),
        status=str(row["status"]),
        config=json.loads(row["config"]),
        matched=int(row["matched"]),
        scanned=int(row["scanned"]),
        skipped_count=int(row["skipped_count"]),
        definitions_version=str(row["definitions_version"]),
        notes=json.loads(row["notes"]),
    )


class ScanRepo:
    def __init__(self, db: AppDB) -> None:
        self._db = db

    def finish_run(
        self,
        *,
        created_at: int,
        config: dict[str, Any],
        matched: int,
        scanned: int,
        hits: list[dict[str, Any]],
        skipped: list[dict[str, Any]],
        definitions_version: str,
        notes: list[str],
    ) -> int:
        """Write a completed run with its hits and skipped rows, prune to the newest
        `KEEP_RUNS` runs and audit it (counts only), all in one transaction. Returns the id."""
        with self._db.tx() as conn:
            cur = conn.execute(
                "INSERT INTO scan_runs (created_at, status, config, matched, scanned, "
                "skipped_count, definitions_version, notes) "
                "VALUES (?, 'completed', ?, ?, ?, ?, ?, ?)",
                (
                    created_at,
                    json.dumps(config),
                    matched,
                    scanned,
                    len(skipped),
                    definitions_version,
                    json.dumps(notes),
                ),
            )
            run_id = int(cur.lastrowid or 0)
            conn.executemany(
                "INSERT INTO scan_hits (run_id, rank, instrument_id, symbol, features, caveats) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (
                        run_id,
                        rank,
                        h["instrument_id"],
                        h["symbol"],
                        json.dumps(h["features"], allow_nan=False),
                        json.dumps(h["caveats"], allow_nan=False),
                    )
                    for rank, h in enumerate(hits)
                ],
            )
            conn.executemany(
                "INSERT INTO scan_skipped (run_id, instrument_id, symbol, reason) "
                "VALUES (?, ?, ?, ?)",
                [(run_id, s["instrument_id"], s["symbol"], s["reason"]) for s in skipped],
            )
            conn.execute(
                "DELETE FROM scan_runs WHERE id NOT IN "
                "(SELECT id FROM scan_runs ORDER BY created_at DESC, id DESC LIMIT ?)",
                (KEEP_RUNS,),
            )
            _insert_audit(
                conn,
                AuditEntry(
                    "scan",
                    "run",
                    detail={
                        "run_id": run_id,
                        "matched": matched,
                        "scanned": scanned,
                        "skipped": len(skipped),
                    },
                ),
            )
        return run_id

    def list_runs(self) -> list[RunRow]:
        rows = self._db.execute("SELECT * FROM scan_runs ORDER BY created_at DESC, id DESC")
        return [_run(r) for r in rows]

    def get_run(self, run_id: int) -> RunRow | None:
        rows = self._db.execute("SELECT * FROM scan_runs WHERE id = ?", (run_id,))
        return _run(rows[0]) if rows else None

    def hits(self, run_id: int) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT instrument_id, symbol, features, caveats FROM scan_hits "
            "WHERE run_id = ? ORDER BY rank",
            (run_id,),
        )
        return [
            {
                "instrument_id": int(r["instrument_id"]),
                "symbol": r["symbol"],
                "features": json.loads(r["features"]),
                "caveats": json.loads(r["caveats"]),
            }
            for r in rows
        ]

    def skipped(self, run_id: int) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT instrument_id, symbol, reason FROM scan_skipped WHERE run_id = ? "
            "ORDER BY symbol, instrument_id",
            (run_id,),
        )
        return [
            {"instrument_id": int(r["instrument_id"]), "symbol": r["symbol"], "reason": r["reason"]}
            for r in rows
        ]
