import csv
import hashlib
import io
import json
import os
from typing import Annotated, Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.auth import Identity, admin, student, supabase_url
from app.modules.exams.routes import ExamSlug, catalog_request
from app.modules.imports.routes import MAX_BYTES, PreflightInput, check_csv
from app.modules.students.routes import profile_request
from app.modules.study_planner.routes import make_plan, study_day, today_snapshot

admin_router = APIRouter(prefix="/admin/practice", tags=["admin practice"])
student_router = APIRouter(prefix="/practice", tags=["practice"])
TEXT = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
SUMMARY = "id,exam,title,paper_year,source_reference,published_at,question_count,topic"
TopicTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]


class PaperInput(PreflightInput):
    exam: ExamSlug
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    paper_year: int | None = Field(default=None, ge=1900, le=2100, strict=True)
    source_reference: TEXT
    key_reference: TEXT
    reuse_basis: TEXT
    topic: TopicTitle | None = None


class PublishInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key_verified: Literal[True]


class Submission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answers: list[Literal["A", "B", "C", "D"] | None] = Field(min_length=1, max_length=200)


def result_row(rows: list) -> dict:
    if not rows:
        raise HTTPException(404, "Practice paper not found")
    return rows[0]


def practice_rpc(identity: Identity, name: str, payload: dict) -> bool:
    key = os.getenv("SUPABASE_PUBLISHABLE_KEY")
    if not key:
        raise HTTPException(503, "Practice storage is unavailable")
    try:
        response = httpx.post(
            f"{supabase_url()}/rest/v1/rpc/{name}", json=payload, timeout=5,
            headers={"apikey": key, "Authorization": f"Bearer {identity.token}"},
        )
        if response.status_code in {400, 409}:
            error_code = response.json().get("code")
            if error_code == "22023":
                raise HTTPException(422, "Submit one entry per question")
            if error_code == "23514":
                raise HTTPException(409, "The syllabus topic changed before publication")
        response.raise_for_status()
        if not isinstance(response.json(), bool):
            raise ValueError("Unexpected practice storage response")
        return response.json()
    except (httpx.HTTPError, ValueError) as error:
        raise HTTPException(502, "Practice storage is unavailable") from error


@admin_router.get("/papers")
def list_drafts(identity: Identity = Depends(admin)):
    return catalog_request(identity, "practice_papers", params={
        "select": "id,title,exam,paper_year,published_at,topic", "order": "imported_at.desc", "limit": 100,
    })


@admin_router.post("/papers", status_code=201)
def import_paper(paper: PaperInput, identity: Identity = Depends(admin)):
    try:
        if len(paper.csv_text.encode("utf-8")) > MAX_BYTES:
            raise HTTPException(413, "CSV exceeds 128 KiB")
        report = check_csv(paper.csv_text)
        if report.issues:
            raise HTTPException(422, "Run CSV validation and fix the reported issues")
        reader = csv.reader(io.StringIO(paper.csv_text.removeprefix("\ufeff"), newline=""), strict=True)
        next(reader)
        questions = []
        for row in reader:
            if any(value.strip() for value in row):
                prompt, *options, answer = [value.strip() for value in row]
                questions.append({"prompt": prompt, "options": options, "answer": answer.upper()})
    except (csv.Error, UnicodeError) as error:
        raise HTTPException(422, "Use a valid UTF-8 CSV") from error

    syllabus = catalog_request(identity, "published_exams", params={
        "slug": f"eq.{paper.exam}", "select": "slug,content",
    })
    if not syllabus:
        raise HTTPException(422, "Choose a published exam")
    if paper.topic is not None and not any(
        topic["title"] == paper.topic for topic in syllabus[0]["content"]["topics"]
    ):
        raise HTTPException(422, "Choose a topic from the published syllabus")
    # Duplicate detection uses the normalized paper text. Changing a key or
    # metadata cannot create a second copy of the same exam paper.
    content = [{"prompt": q["prompt"], "options": q["options"]} for q in questions]
    digest = hashlib.sha256(json.dumps(content, ensure_ascii=False).encode("utf-8")).hexdigest()
    return result_row(catalog_request(identity, "practice_papers", "POST", body={
        **paper.model_dump(exclude={"csv_text", "rights_confirmed"}),
        "questions": questions, "content_hash": digest,
    }))


@admin_router.get("/papers/{paper_id}")
def review_paper(paper_id: UUID, identity: Identity = Depends(admin)):
    return result_row(catalog_request(identity, "practice_papers", params={"id": f"eq.{paper_id}"}))


@admin_router.post("/papers/{paper_id}/publish")
def publish_paper(paper_id: UUID, approval: PublishInput, identity: Identity = Depends(admin)):
    if not practice_rpc(identity, "publish_practice_paper", {"p_paper": str(paper_id)}):
        raise HTTPException(404, "Practice paper not found")
    return {"published": True}


def selected_exam(identity: Identity) -> str:
    profile = profile_request(identity)
    if profile is None:
        raise HTTPException(409, "Complete student onboarding first")
    return profile["exam"]


@student_router.get("/today")
def today(identity: Identity = Depends(student)):
    snapshot = today_snapshot(identity)
    return {**snapshot, "plan": make_plan(identity, snapshot, study_day())}


@student_router.get("/papers")
def browse_papers(
    identity: Identity = Depends(student),
    topic: Annotated[str | None, Query(min_length=1, max_length=160)] = None,
    year: Annotated[int | None, Query(ge=1900, le=2100)] = None,
):
    params = {
        "exam": f"eq.{selected_exam(identity)}", "select": f"{SUMMARY},submitted_at",
        "order": "published_at.desc", "limit": 100,
    }
    if topic is not None:
        params["topic"] = f"eq.{topic}"
    if year is not None:
        params["paper_year"] = f"eq.{year}"
    return catalog_request(identity, "student_practice_papers", params=params)


def paper_result(identity: Identity, paper_id: UUID) -> dict | None:
    rows = catalog_request(identity, "practice_results", params={
        "paper_id": f"eq.{paper_id}", "select": "correct,incorrect,skipped,breakdown",
    })
    if not rows:
        return None
    row = rows[0]
    return {**row, "score": row["correct"] - row["incorrect"] / 4}


@student_router.get("/papers/{paper_id}")
def open_paper(paper_id: UUID, identity: Identity = Depends(student)):
    paper = result_row(catalog_request(identity, "published_practice_papers", params={
        "id": f"eq.{paper_id}", "exam": f"eq.{selected_exam(identity)}", "select": f"{SUMMARY},questions",
    }))
    return {**paper, "result": paper_result(identity, paper_id)}


@student_router.post("/papers/{paper_id}/submit")
def submit_paper(paper_id: UUID, submission: Submission, identity: Identity = Depends(student)):
    if not practice_rpc(identity, "submit_practice_paper", {
        "p_paper": str(paper_id), "p_answers": submission.answers,
    }):
        raise HTTPException(404, "Practice paper not found")
    result = paper_result(identity, paper_id)
    if result is None:
        raise HTTPException(502, "Practice result is unavailable")
    return result
