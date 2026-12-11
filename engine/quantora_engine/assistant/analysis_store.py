"""Persist revisioned chart-only overlays and short-lived, unapplied drafts."""

import json
import time
import uuid

from quantora_engine.assistant.schemas import AnalysisDraft, AnalysisKey, AnalysisSnapshot
from quantora_engine.core.errors import EngineError, NotFound
from quantora_engine.store.sqlite import AppDB

DRAFT_TTL_MS = 5 * 60 * 1000


class AnalysisChanged(EngineError):
    status = 409

    def __init__(self) -> None:
        super().__init__("assistant.analysis_changed", "Chart analysis changed. Run it again.")


def _key(key: AnalysisKey) -> str:
    return json.dumps([key.instrument_id, key.tf, key.source, key.sessions])


def _decode(raw: str | None, revision: int, *, can_undo: bool = False) -> AnalysisSnapshot | None:
    if raw is None:
        return None
    return AnalysisSnapshot.model_validate_json(raw).model_copy(
        update={"revision": revision, "can_undo": can_undo}
    )


class AnalysisStore:
    def __init__(self, db: AppDB) -> None:
        self.db = db

    def state(self, key: AnalysisKey) -> tuple[int, AnalysisSnapshot | None]:
        rows = self.db.execute(
            "SELECT revision, current_json, applied_draft FROM chart_analysis "
            "WHERE dataset_key = ?",
            (_key(key),),
        )
        if not rows:
            return 0, None
        revision = int(rows[0]["revision"])
        return revision, _decode(
            rows[0]["current_json"], revision, can_undo=rows[0]["applied_draft"] is not None
        )

    def draft(
        self, key: AnalysisKey, base_revision: int, snapshot: AnalysisSnapshot
    ) -> AnalysisDraft:
        draft_id = uuid.uuid4().hex
        now = time.time_ns() // 1_000_000
        with self.db.tx() as conn:
            conn.execute("DELETE FROM chart_analysis_draft WHERE expires_ms <= ?", (now,))
            conn.execute(
                "INSERT INTO chart_analysis_draft VALUES (?, ?, ?, ?, ?)",
                (
                    draft_id,
                    _key(key),
                    base_revision,
                    snapshot.model_dump_json(),
                    now + DRAFT_TTL_MS,
                ),
            )
        return AnalysisDraft(draft_id=draft_id, snapshot=snapshot)

    def apply(self, draft_id: str) -> AnalysisSnapshot:
        with self.db.tx() as conn:
            retry = conn.execute(
                "SELECT revision, current_json FROM chart_analysis WHERE applied_draft = ?",
                (draft_id,),
            ).fetchone()
            if retry is not None:
                result = _decode(retry["current_json"], retry["revision"], can_undo=True)
                assert result is not None
                return result
            draft = conn.execute(
                "SELECT * FROM chart_analysis_draft WHERE id = ? AND expires_ms > ?",
                (draft_id, time.time_ns() // 1_000_000),
            ).fetchone()
            if draft is None:
                raise NotFound(
                    "That chart analysis is no longer available.", code="assistant.draft"
                )
            key = draft["dataset_key"]
            row = conn.execute(
                "SELECT revision, current_json FROM chart_analysis WHERE dataset_key = ?", (key,)
            ).fetchone()
            revision = int(row["revision"]) if row else 0
            if revision != draft["base_revision"]:
                raise AnalysisChanged()
            current = row["current_json"] if row else None
            conn.execute(
                """INSERT INTO chart_analysis VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(dataset_key) DO UPDATE SET revision = excluded.revision,
                       current_json = excluded.current_json, previous_json = excluded.previous_json,
                       applied_draft = excluded.applied_draft""",
                (key, revision + 1, draft["snapshot_json"], current, draft_id),
            )
            conn.execute("DELETE FROM chart_analysis_draft WHERE id = ?", (draft_id,))
            result = _decode(draft["snapshot_json"], revision + 1, can_undo=True)
            assert result is not None
            return result

    def undo(self, key: AnalysisKey, revision: int) -> AnalysisSnapshot | None:
        with self.db.tx() as conn:
            row = conn.execute(
                """SELECT revision, previous_json, applied_draft FROM chart_analysis
                   WHERE dataset_key = ?""",
                (_key(key),),
            ).fetchone()
            if row is None or row["revision"] != revision or row["applied_draft"] is None:
                raise AnalysisChanged()
            conn.execute(
                """UPDATE chart_analysis SET revision = ?, current_json = previous_json,
                       previous_json = NULL, applied_draft = NULL WHERE dataset_key = ?""",
                (revision + 1, _key(key)),
            )
            return _decode(row["previous_json"], revision + 1)
