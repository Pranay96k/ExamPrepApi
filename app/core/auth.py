import os
from dataclasses import dataclass
from functools import lru_cache
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Identity:
    user_id: UUID
    token: str
    is_admin: bool
    assurance: str


def supabase_url() -> str:
    url = os.getenv("SUPABASE_URL", "").rstrip("/")
    if not url.startswith("https://"):
        raise HTTPException(503, "Authentication is unavailable")
    return url


@lru_cache(maxsize=4)
def jwks(issuer: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(f"{issuer}/.well-known/jwks.json", timeout=4)


def authenticate(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
) -> Identity:
    invalid = HTTPException(401, "Valid sign-in required", headers={"WWW-Authenticate": "Bearer"})
    if credentials is None:
        raise invalid
    issuer = f"{supabase_url()}/auth/v1"
    token = credentials.credentials
    try:
        algorithm = jwt.get_unverified_header(token).get("alg")
        if algorithm not in {"ES256", "RS256"}:
            raise invalid
        key = jwks(issuer).get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token, key.key, algorithms=[algorithm], issuer=issuer, audience="authenticated",
            options={"require": ["sub", "exp", "iss", "aud"]},
        )
        if claims.get("role") != "authenticated":
            raise invalid
        metadata = claims.get("app_metadata")
        return Identity(
            UUID(claims["sub"]), token,
            isinstance(metadata, dict) and metadata.get("app_role") == "admin",
            claims.get("aal", "aal1"),
        )
    except jwt.PyJWKClientConnectionError as error:
        raise HTTPException(503, "Authentication is unavailable") from error
    except (jwt.PyJWTError, ValueError, TypeError, AttributeError) as error:
        raise invalid from error


def student(identity: Identity = Depends(authenticate)) -> Identity:
    if identity.is_admin:
        raise HTTPException(403, "Student access required")
    return identity


def admin(identity: Identity = Depends(authenticate)) -> Identity:
    if not identity.is_admin or identity.assurance != "aal2":
        raise HTTPException(403, "Administrator role and MFA required")
    return identity
