import os
from datetime import date
from typing import Annotated, Literal
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, StringConstraints, model_validator

from app.core.auth import Identity, admin, student, supabase_url

student_router = APIRouter(prefix="/exams", tags=["exams"])
admin_router = APIRouter(prefix="/admin/exams", tags=["admin exams"])
SLUG_PATTERN = r"^[a-z0-9]+(-[a-z0-9]+)*$"
ExamSlug = Annotated[str, StringConstraints(max_length=80, pattern=SLUG_PATTERN)]
SlugPath = Annotated[str, Path(max_length=80, pattern=SLUG_PATTERN)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
CatalogLabel = Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)]
Locale = Literal["en", "mr"]
ReviewPoint = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
Excerpt = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1200)]


class Topic(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Title
    description: str = Field(default="", max_length=1500)
    title_en: CatalogLabel = ""
    title_mr: CatalogLabel = ""
    description_en: str = Field(default="", max_length=1500)
    description_mr: str = Field(default="", max_length=1500)


class StudySource(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topic: Title
    title: Title
    url: HttpUrl
    source_date: date
    language: Locale
    locator: CatalogLabel = ""
    reuse_basis: ReviewPoint
    excerpt: Excerpt

    @model_validator(mode="after")
    def check_source_url(self):
        if self.url.scheme != "https" or self.url.username or self.url.password:
            raise ValueError("Use a public HTTPS source URL without credentials")
        return self


class StageExercise(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["mains", "interview", "specialized"]
    language: Locale
    title: Title
    prompt: Excerpt
    checklist: list[ReviewPoint] = Field(min_length=1, max_length=8)


class ExamContent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Title
    family: CatalogLabel = ""
    stage: CatalogLabel = ""
    description: str = Field(default="", max_length=2000)
    source_title: Annotated[str, StringConstraints(strip_whitespace=True, max_length=160)] = ""
    source_url: str = Field(default="", max_length=1000, pattern=r"^(?:|https://[^\s]+)$")
    topics: list[Topic] = Field(default_factory=list, max_length=100)
    effective_cycle: CatalogLabel = ""
    source_date: date | None = None
    reuse_basis: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] = ""
    study_sources: list[StudySource] = Field(default_factory=list, max_length=20)
    stage_exercises: list[StageExercise] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def validate_topic_references(self):
        titles = {topic.title for topic in self.topics}
        if len(titles) != len(self.topics):
            raise ValueError("Use a unique identifier title for each syllabus topic")
        if any(source.topic not in titles for source in self.study_sources):
            raise ValueError("Each study source must reference a topic in this syllabus")
        return self


class CreateExam(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slug: ExamSlug
    draft: ExamContent


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(gt=0, strict=True)


class Publication(Revision):
    review_confirmed: bool = False


class EditExam(Revision):
    draft: ExamContent


class ExamSummary(BaseModel):
    slug: ExamSlug
    name: str
    family: str | None = None
    stage: str | None = None
    version: int


class PublishedExam(BaseModel):
    slug: ExamSlug
    content: ExamContent
    version: int


class AdminExam(BaseModel):
    slug: ExamSlug
    draft: ExamContent
    draft_revision: int
    published: ExamContent | None
    published_version: int


def catalog_request(identity: Identity, resource: str, method: str = "GET", *,
                    params: dict | None = None, body: dict | None = None,
                    prefer: str = "return=representation") -> list:
    key = os.getenv("SUPABASE_PUBLISHABLE_KEY")
    if not key:
        raise HTTPException(503, "Exam storage is unavailable")
    try:
        response = httpx.request(
            method, f"{supabase_url()}/rest/v1/{resource}",
            params=params, json=body, timeout=5,
            headers={
                "apikey": key, "Authorization": f"Bearer {identity.token}",
                "Prefer": prefer,
            },
        )
        if response.status_code == 409:
            raise HTTPException(409, "That exam already exists or was changed")
        response.raise_for_status()
        records = response.json()
        if not isinstance(records, list):
            raise ValueError("Unexpected catalog response")
        return records
    except (httpx.HTTPError, ValueError) as error:
        raise HTTPException(502, "Exam storage is unavailable") from error


def one_exam(rows: list) -> dict:
    if not rows:
        raise HTTPException(404, "Exam not found")
    return rows[0]


@student_router.get("", response_model=list[ExamSummary], response_model_exclude_unset=True)
def list_exams(identity: Identity = Depends(student)) -> list[ExamSummary]:
    rows = catalog_request(
        identity, "published_exams", params={
            "order": "slug",
            "select": "slug,version,name:content->>name,family:content->>family,stage:content->>stage",
        },
    )
    return [ExamSummary.model_validate(row) for row in rows]


@student_router.get("/{slug}/syllabus", response_model=PublishedExam, response_model_exclude_unset=True)
def get_syllabus(slug: SlugPath, identity: Identity = Depends(student)) -> dict:
    return one_exam(catalog_request(identity, "published_exams", params={"slug": f"eq.{slug}"}))


@admin_router.get("", response_model=list[AdminExam], response_model_exclude_unset=True)
def admin_exams(identity: Identity = Depends(admin)) -> list:
    return catalog_request(identity, "exam_catalog", params={"order": "slug"})


@admin_router.post("", response_model=AdminExam, response_model_exclude_unset=True, status_code=201)
def create_exam(exam: CreateExam, identity: Identity = Depends(admin)) -> dict:
    return one_exam(catalog_request(identity, "exam_catalog", "POST", body=exam.model_dump(mode="json", exclude_unset=True)))


def write_revision(identity: Identity, slug: str, revision: int, values: dict) -> dict:
    rows = catalog_request(
        identity, "exam_catalog", "PATCH",
        params={"slug": f"eq.{slug}", "draft_revision": f"eq.{revision}"},
        body={**values, "draft_revision": revision + 1},
    )
    if not rows:
        raise HTTPException(409, "Exam draft changed. Reload before retrying")
    return rows[0]


@admin_router.put("/{slug}", response_model=AdminExam, response_model_exclude_unset=True)
def edit_exam(slug: SlugPath, edit: EditExam, identity: Identity = Depends(admin)) -> dict:
    return write_revision(identity, slug, edit.revision, {"draft": edit.draft.model_dump(mode="json", exclude_unset=True)})


def requires_source_review(draft: ExamContent, published_version: int) -> bool:
    translated = any(
        topic.title_en or topic.title_mr or topic.description_en or topic.description_mr
        for topic in draft.topics
    )
    return bool(
        not published_version or draft.study_sources or draft.stage_exercises or translated
        or draft.source_date or draft.effective_cycle or draft.reuse_basis
    )


def has_official_source(draft: ExamContent) -> bool:
    try:
        url = urlsplit(draft.source_url)
        host = url.hostname or ""
        official = any(host == domain or host.endswith(f".{domain}")
                       for domain in ("mpsc.gov.in", "mpsconline.gov.in"))
        return official and not url.username and not url.password
    except ValueError:
        return False


@admin_router.post("/{slug}/publish", response_model=AdminExam, response_model_exclude_unset=True)
def publish_exam(slug: SlugPath, change: Publication, identity: Identity = Depends(admin)) -> dict:
    row = AdminExam.model_validate(one_exam(catalog_request(
        identity, "exam_catalog", params={"slug": f"eq.{slug}"},
    )))
    if row.draft_revision != change.revision:
        raise HTTPException(409, "Exam draft changed. Reload before publishing")
    if not row.draft.topics:
        raise HTTPException(422, "Add at least one topic before publishing")
    draft = row.draft
    if requires_source_review(draft, row.published_version):
        if not all((draft.family, draft.stage, draft.source_title, draft.effective_cycle,
                    draft.source_date, draft.reuse_basis)) or not has_official_source(draft):
            raise HTTPException(422, "Add the official MPSC source, family, stage, cycle, date and reuse basis")
        if not change.review_confirmed:
            raise HTTPException(422, "Confirm the source and editorial review before publishing")
    return write_revision(identity, slug, change.revision, {
        "published": draft.model_dump(mode="json", exclude_unset=True), "published_version": row.published_version + 1,
    })
