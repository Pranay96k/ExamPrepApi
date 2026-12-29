import csv
import io
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.auth import admin

router = APIRouter(prefix="/admin/imports", tags=["admin imports"])
COLUMNS = ["question", "option_a", "option_b", "option_c", "option_d", "answer"]
MAX_BYTES = 128 * 1024
MAX_ROWS = 200


class PreflightInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    csv_text: str = Field(min_length=1, max_length=MAX_BYTES)
    rights_confirmed: Literal[True]


class Issue(BaseModel):
    line: int
    message: str


class PreflightReport(BaseModel):
    rows: int = 0
    valid_rows: int = 0
    issues: list[Issue] = Field(default_factory=list)


def check_csv(content: str) -> PreflightReport:
    report = PreflightReport()
    reader = csv.reader(io.StringIO(content.removeprefix("\ufeff"), newline=""), strict=True)
    if next(reader, None) != COLUMNS:
        report.issues.append(Issue(line=1, message="Use the exact six column headers shown in the template."))
        return report

    seen = set()
    for row in reader:
        if not row or all(not value.strip() for value in row):
            continue
        report.rows += 1
        if report.rows > MAX_ROWS:
            report.issues.append(Issue(line=reader.line_num, message="Use at most 200 questions per file."))
            break

        fields = [value.strip() for value in row]
        question = " ".join(fields[0].split()).casefold()
        if len(fields) != len(COLUMNS) or not all(fields):
            issue = "Fill all six columns for this question."
        elif len(fields[0]) > 3000 or any(len(value) > 800 for value in fields[1:5]):
            issue = "Keep questions under 3,001 characters and options under 801 characters."
        elif fields[5].upper() not in {"A", "B", "C", "D"}:
            issue = "Answer must be A, B, C, or D."
        elif len({" ".join(value.split()).casefold() for value in fields[1:5]}) != 4:
            issue = "Use four distinct answer options."
        elif question in seen:
            issue = "This question duplicates another valid row in the file."
        else:
            seen.add(question)
            report.valid_rows += 1
            continue
        report.issues.append(Issue(line=reader.line_num, message=issue))

    if not report.rows:
        report.issues.append(Issue(line=1, message="Include at least one question."))
    return report


@router.post("/preflight", response_model=PreflightReport, dependencies=[Depends(admin)])
async def preflight(request: Request) -> PreflightReport:
    # Bound the encoded request before materializing or decoding JSON.
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BYTES * 3:
            raise HTTPException(413, "Import request is too large")
        body.extend(chunk)
    try:
        data = PreflightInput.model_validate_json(body)
    except ValidationError as error:
        raise HTTPException(422, "Upload CSV text and confirm permission to use the material") from error
    try:
        if len(data.csv_text.encode("utf-8")) > MAX_BYTES:
            raise HTTPException(413, "CSV exceeds 128 KiB")
        return check_csv(data.csv_text)
    except (csv.Error, UnicodeError):
        return PreflightReport(issues=[Issue(line=1, message="Use a valid UTF-8 CSV file with properly quoted fields.")])
