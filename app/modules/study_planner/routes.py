from datetime import date, datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.auth import Identity, student
from app.modules.exams.routes import catalog_request

router = APIRouter(prefix="/study-plans", tags=["study plans"])
INDIA = timezone(timedelta(hours=5, minutes=30))
TopicTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
MIN_ANSWERED_FOR_WEAK_TOPIC = 5


class PlanAdjustment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    study_day: date
    daily_minutes: int | None = Field(default=None, ge=15, le=480, strict=True)
    focus_topic: TopicTitle | None = None


def study_day() -> date:
    return datetime.now(INDIA).date()


def today_snapshot(identity: Identity) -> dict:
    rows = catalog_request(identity, "rpc/student_today", "POST", body={})
    if not rows:
        raise HTTPException(409, "Complete student onboarding first")
    return rows[0]


def pick_topic(topics: list[dict], override: str | None, day: date) -> tuple[dict | None, str]:
    if override:
        selected = next((topic for topic in topics if topic["title"] == override), None)
        if selected:
            return selected, "chosen"

    weak = [
        topic for topic in topics
        if topic["answered"] >= MIN_ANSWERED_FOR_WEAK_TOPIC
        and topic["correct"] * 10 < topic["answered"] * 7
    ]
    if weak:
        return min(weak, key=lambda topic: (
            topic["correct"] / topic["answered"], -topic["answered"], topic["position"],
        )), "weak_topic"

    if topics:
        untried = [topic for topic in topics if topic["attempts"] == 0]
        small_sample = [topic for topic in topics if topic["answered"] < MIN_ANSWERED_FOR_WEAK_TOPIC]
        choices = untried or small_sample or topics
        return choices[day.toordinal() % len(choices)], "syllabus_rotation"

    return None, "syllabus_rotation"


def make_plan(identity: Identity, snapshot: dict, day: date) -> dict:
    profile = snapshot["profile"]
    rows = catalog_request(identity, "study_plan_preferences", params={
        "exam": f"eq.{profile['exam']}", "study_day": f"eq.{day}", "select": "daily_minutes,focus_topic",
    })
    adjustment = rows[0] if rows else {}
    minutes = adjustment.get("daily_minutes") or profile["daily_minutes"]
    remaining_days = (date.fromisoformat(profile["target_date"]) - day).days
    focus, reason = pick_topic(snapshot["topics"], adjustment.get("focus_topic"), day)
    phase = "past_target" if remaining_days < 0 else "final_review" if remaining_days <= 14 else "steady"
    plan = {
        "study_day": day.isoformat(), "days_to_target": remaining_days, "phase": phase,
        "daily_minutes": minutes, "focus": focus, "focus_reason": reason,
        "adjustment": {
            "daily_minutes": adjustment.get("daily_minutes"),
            "focus_topic": focus["title"] if reason == "chosen" else None,
        },
        "activities": [],
    }
    if focus is None:
        return plan

    revision_minutes = minutes * (40 if phase == "steady" else 30) // 100
    recall_minutes = minutes * (20 if phase == "steady" else 30) // 100
    practice_minutes = minutes - revision_minutes - recall_minutes
    approved = catalog_request(identity, "student_practice_papers", params={
        "exam": f"eq.{profile['exam']}", "topic": f"eq.{focus['title']}", "submitted_at": "is.null",
        "question_count": f"lte.{practice_minutes}", "order": "question_count,published_at,id",
        "select": "id,title,question_count", "limit": 1,
    })
    latest = snapshot.get("latest")
    if approved:
        activity = {"kind": "practice", "minutes": practice_minutes, "paper": approved[0]}
    elif latest and latest.get("topic") == focus["title"]:
        activity = {"kind": "review_attempt", "minutes": practice_minutes, "paper": latest}
    else:
        activity = {"kind": "self_check", "minutes": practice_minutes}

    plan["activities"] = [
        {"kind": "read", "minutes": revision_minutes},
        activity,
        {"kind": "recall", "minutes": recall_minutes},
    ]
    return plan


@router.put("/today")
def adjust_today(adjustment: PlanAdjustment, identity: Identity = Depends(student)):
    day = study_day()
    if adjustment.study_day != day:
        raise HTTPException(409, "The study day changed. Reload Today and try again")
    snapshot = today_snapshot(identity)
    if adjustment.focus_topic is not None and not any(
        topic["title"] == adjustment.focus_topic for topic in snapshot["topics"]
    ):
        raise HTTPException(422, "Choose a topic from the current published syllabus")
    # PostgREST only upserts on this composite key. Database RLS enforces
    # ownership and the active study day even when called directly.
    key = {"student_id": str(identity.user_id), "exam": snapshot["profile"]["exam"], "study_day": day.isoformat()}
    write_adjustment(identity, {**adjustment.model_dump(mode="json"), **key})
    return {"saved": True}


def write_adjustment(identity: Identity, update: dict) -> None:
    catalog_request(
        identity, "study_plan_preferences", "POST",
        params={"on_conflict": "student_id,exam,study_day"},
        body=update, prefer="resolution=merge-duplicates,return=representation",
    )
