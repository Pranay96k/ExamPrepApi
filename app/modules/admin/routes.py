from fastapi import APIRouter, Depends

from app.core.auth import admin

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/me", dependencies=[Depends(admin)])
def admin_access() -> dict[str, str]:
    return {"role": "admin"}
