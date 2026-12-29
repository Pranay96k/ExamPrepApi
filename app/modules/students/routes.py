import os
from datetime import date
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.core.auth import Identity, student, supabase_url
from app.modules.exams.routes import ExamSlug

router = APIRouter(prefix="/students", tags=["students"])


class StudentProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    exam: ExamSlug
    language: Literal["mr", "en"]
    target_date: date
    daily_minutes: int = Field(ge=15, le=480, strict=True)


class OnboardingStatus(BaseModel):
    profile: StudentProfile | None


def profile_request(identity: Identity, profile: StudentProfile | None = None) -> dict | None:
    key = os.getenv("SUPABASE_PUBLISHABLE_KEY")
    if not key:
        raise HTTPException(503, "Student profile storage is unavailable")
    columns = "exam,language,target_date,daily_minutes"
    url = f"{supabase_url()}/rest/v1/student_profiles"
    headers = {"apikey": key, "Authorization": f"Bearer {identity.token}"}
    try:
        if profile is None:
            response = httpx.get(
                url, params={"select": columns, "user_id": f"eq.{identity.user_id}"},
                headers=headers, timeout=5,
            )
        else:
            response = httpx.post(
                url, params={"on_conflict": "user_id", "select": columns},
                headers={**headers, "Prefer": "resolution=merge-duplicates,return=representation"},
                json={"user_id": str(identity.user_id), **profile.model_dump(mode="json")},
                timeout=5,
            )
        if profile is not None and response.status_code in {400, 409}:
            if response.json().get("code") in {"23514", "23503"}:
                raise HTTPException(422, "Select a published exam")
        response.raise_for_status()
        rows = response.json()
        if not isinstance(rows, list) or len(rows) > 1 or (profile is not None and not rows):
            raise ValueError("Unexpected profile response")
        return StudentProfile.model_validate(rows[0]).model_dump() if rows else None
    except (httpx.HTTPError, ValueError) as error:
        raise HTTPException(502, "Student profile storage is unavailable") from error


@router.get("/me", response_model=OnboardingStatus)
def get_profile(identity: Identity = Depends(student)) -> OnboardingStatus:
    return OnboardingStatus(profile=profile_request(identity))


@router.put("/me", response_model=OnboardingStatus)
def save_profile(profile: StudentProfile, identity: Identity = Depends(student)) -> OnboardingStatus:
    return OnboardingStatus(profile=profile_request(identity, profile))
