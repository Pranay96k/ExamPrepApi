import os
import re
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.core.auth import supabase_url

router = APIRouter(prefix="/auth", tags=["authentication"])


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(
        min_length=3,
        max_length=254,
        description="Email address; in development, also accepts the configured DEV_LOGIN_USERNAME.",
    )
    password: SecretStr = Field(min_length=1, max_length=1024, json_schema_extra={"writeOnly": True})


class LoginResponse(BaseModel):
    access_token: str
    refresh_token: str
    expires_in: int
    expires_at: int | None = None
    token_type: Literal["bearer"]


@router.post(
    "/login",
    response_model=LoginResponse,
    summary="Sign in with email and password",
    description=(
        "Exchanges Supabase Auth credentials for a session. Use the returned access token "
        "as a Bearer token on protected API operations. In local development only, the configured "
        "DEV_LOGIN_USERNAME is accepted and mapped to DEV_LOGIN_EMAIL. Credentials and provider errors "
        "are not logged or returned."
    ),
)
def login(payload: LoginRequest, response_headers: Response) -> LoginResponse:
    publishable_key = os.getenv("SUPABASE_PUBLISHABLE_KEY", "").strip()
    if not publishable_key:
        raise HTTPException(503, "Authentication is unavailable")

    account_email = payload.email.strip()
    if "@" not in account_email:
        configured_username = os.getenv("DEV_LOGIN_USERNAME", "").strip()
        configured_email = os.getenv("DEV_LOGIN_EMAIL", "").strip()
        if (
            os.getenv("APP_ENV", "production").strip().lower() != "development"
            or not configured_username
            or not configured_email
            or account_email != configured_username
        ):
            raise HTTPException(401, "Invalid email or password")
        account_email = configured_email
    elif not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", account_email):
        raise HTTPException(401, "Invalid email or password")

    try:
        response = httpx.post(
            f"{supabase_url()}/auth/v1/token",
            params={"grant_type": "password"},
            headers={"apikey": publishable_key, "Content-Type": "application/json"},
            json={"email": account_email, "password": payload.password.get_secret_value()},
            timeout=8,
        )
    except httpx.RequestError as error:
        raise HTTPException(503, "Authentication is temporarily unavailable") from error

    if response.status_code == 429:
        raise HTTPException(429, "Too many sign-in attempts. Try again shortly.")
    if response.status_code in {400, 401}:
        raise HTTPException(401, "Invalid email or password")
    if not response.is_success:
        raise HTTPException(503, "Authentication is temporarily unavailable")

    try:
        session = LoginResponse.model_validate(response.json())
        response_headers.headers["Cache-Control"] = "no-store"
        response_headers.headers["Pragma"] = "no-cache"
        return session
    except (ValueError, TypeError) as error:
        raise HTTPException(502, "Authentication provider returned an invalid session") from error
