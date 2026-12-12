"""Local drawings made by the user on an Asset chart."""

import json
from typing import Annotated, Literal, Self
from uuid import UUID

from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, field_validator, model_validator

from quantora_engine.api.deps import Ctx
from quantora_engine.api.routes.bars import Timeframe

router = APIRouter(prefix="/instruments/{instrument_id}/drawings", tags=["drawings"])


class Anchor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    price: FiniteFloat
    ts: Annotated[int, Field(strict=True, ge=0, le=8_640_000_000_000_000)] | None = None


DrawingColor = Literal["amber", "green", "red", "blue", "cyan", "purple", "pink", "gray"]


class DrawingInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shape: Literal["level", "trend", "rectangle", "fibonacci"]
    anchors: list[Anchor] = Field(min_length=1, max_length=2)
    color: DrawingColor = "cyan"
    label: str = Field(default="", max_length=80)

    @field_validator("label")
    @classmethod
    def normalize_label(cls, value: str) -> str:
        label = value.strip()
        if any(ord(char) < 32 or char in "\x85\u2028\u2029" for char in label):
            raise ValueError("A drawing label must fit on one line.")
        return label

    @model_validator(mode="after")
    def validate_anchors(self) -> Self:
        if self.shape == "level":
            if len(self.anchors) != 1 or self.anchors[0].ts is not None:
                raise ValueError("A horizontal level requires one price.")
        elif (
            len(self.anchors) != 2
            or any(anchor.ts is None for anchor in self.anchors)
            or self.anchors[0] == self.anchors[1]
        ):
            raise ValueError("This drawing requires two distinct time and price anchors.")
        elif self.shape in ("rectangle", "fibonacci") and (
            self.anchors[0].ts == self.anchors[1].ts
            or self.anchors[0].price == self.anchors[1].price
        ):
            raise ValueError("Choose two different times and prices.")
        return self


class ManualDrawing(DrawingInput):
    id: UUID
    color: DrawingColor
    label: str


@router.get("")
def list_drawings(instrument_id: int, tf: Timeframe, ctx: Ctx) -> list[ManualDrawing]:
    ctx.instruments.get(instrument_id)
    rows = ctx.app_db.execute(
        "SELECT id, shape, anchors_json, color, label FROM manual_drawings"
        " WHERE instrument_id = ? AND tf = ? ORDER BY rowid",
        (instrument_id, tf),
    )
    return [
        ManualDrawing.model_validate(
            {
                "id": row["id"],
                "shape": row["shape"],
                "anchors": json.loads(row["anchors_json"]),
                "color": row["color"],
                "label": row["label"],
            }
        )
        for row in rows
    ]


@router.put("/{drawing_id}")
def put_drawing(
    instrument_id: int, tf: Timeframe, drawing_id: UUID, body: DrawingInput, ctx: Ctx
) -> ManualDrawing:
    with ctx.app_db.tx() as conn:
        ctx.instruments.get(instrument_id)
        row = conn.execute(
            "INSERT INTO manual_drawings (instrument_id, tf, id, shape, anchors_json, color, label)"
            " VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (instrument_id, tf, id) DO UPDATE"
            " SET shape = excluded.shape, anchors_json = excluded.anchors_json,"
            " color = COALESCE(?, manual_drawings.color),"
            " label = COALESCE(?, manual_drawings.label) RETURNING color, label",
            (
                instrument_id,
                tf,
                str(drawing_id),
                body.shape,
                json.dumps(body.model_dump()["anchors"]),
                body.color,
                body.label,
                body.color if "color" in body.model_fields_set else None,
                body.label if "label" in body.model_fields_set else None,
            ),
        ).fetchone()
        assert row is not None
    return ManualDrawing(
        id=drawing_id,
        shape=body.shape,
        anchors=body.anchors,
        color=row["color"],
        label=row["label"],
    )


@router.delete("/{drawing_id}", status_code=204)
def delete_drawing(instrument_id: int, tf: Timeframe, drawing_id: UUID, ctx: Ctx) -> Response:
    ctx.instruments.get(instrument_id)
    with ctx.app_db.tx() as conn:
        conn.execute(
            "DELETE FROM manual_drawings WHERE instrument_id = ? AND tf = ? AND id = ?",
            (instrument_id, tf, str(drawing_id)),
        )
    return Response(status_code=204)
