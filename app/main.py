from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel

from app.modules.admin.routes import router as admin_router
from app.modules.auth.routes import router as auth_router
from app.modules.exams.routes import admin_router as exam_admin_router, student_router as exam_router
from app.modules.assessments.routes import admin_router as practice_admin_router, student_router as practice_router
from app.modules.imports.routes import router as imports_router
from app.modules.mentor.routes import router as mentor_router
from app.modules.students.routes import router as students_router
from app.modules.study_planner.routes import router as plans_router


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"


app = FastAPI(title="ExamPrep API", version="1.0.0")
app.include_router(mentor_router, prefix="/api/v1")
app.include_router(auth_router, prefix="/api/v1")
app.include_router(students_router, prefix="/api/v1")
app.include_router(plans_router, prefix="/api/v1")
app.include_router(admin_router, prefix="/api/v1")
app.include_router(imports_router, prefix="/api/v1")
app.include_router(practice_admin_router, prefix="/api/v1")
app.include_router(practice_router, prefix="/api/v1")
app.include_router(exam_router, prefix="/api/v1")
app.include_router(exam_admin_router, prefix="/api/v1")


@app.get("/api/v1/health", response_model=HealthResponse, tags=["system"])
def health() -> HealthResponse:
    return HealthResponse()
