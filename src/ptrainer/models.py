"""Pydantic v2 models mirroring the ptrainer SQLite schema."""

from __future__ import annotations

from datetime import date as date_type
from typing import Literal

from pydantic import BaseModel, ConfigDict

DayType = Literal["rest", "training"]
MealSource = Literal["manual", "label_photo", "dish_photo", "estimate"]


class Day(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    date: date_type
    day_type: DayType | None = None
    kcal_target: int | None = None
    protein_target: int | None = None
    notes: str | None = None


class Meal(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int | None = None
    date: date_type
    time: str | None = None
    description: str
    source: MealSource = "manual"
    kcal: int | None = None
    protein_g: float | None = None
    carbs_g: float | None = None
    fat_g: float | None = None
    confidence: str | None = None
    created_at: str | None = None


class Food(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int | None = None
    name: str
    brand: str | None = None
    barcode: str | None = None
    per_100g_kcal: float | None = None
    per_100g_protein: float | None = None
    per_100g_carbs: float | None = None
    per_100g_fat: float | None = None
    serving_desc: str | None = None
    serving_g: float | None = None
    tags: str | None = None
    created_at: str | None = None


class Session(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int | None = None
    date: date_type
    split: str | None = None
    duration_min: int | None = None
    session_rpe: float | None = None
    notes: str | None = None
    created_at: str | None = None


class Set(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int | None = None
    session_id: int
    exercise: str
    set_no: int
    weight_kg: float | None = None
    reps: int | None = None
    rir: float | None = None
    flags: str | None = None
    created_at: str | None = None


class Exercise(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    muscle_groups: str | None = None
    equipment: str | None = None
    constraint_tags: str | None = None


class Constraint(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int | None = None
    tag: str
    description: str
    active_from: date_type | None = None
    active_to: date_type | None = None


class RawNote(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int | None = None
    session_id: int | None = None
    date: date_type | None = None
    content: str
    created_at: str | None = None


class Research(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int | None = None
    title: str
    authors: str | None = None
    year: int | None = None
    tags: str | None = None
    file_name: str | None = None
    full_text: str | None = None
    created_at: str | None = None


class Bodyweight(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    date: date_type
    weight_kg: float
    created_at: str | None = None


class Insight(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int | None = None
    date: date_type
    kind: str
    content: str
    created_at: str | None = None
