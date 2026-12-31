from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app import admin, api
from app.db import get_session

app = FastAPI(title="SupportDesk")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    if request.url.path.startswith("/api"):
        response.headers["Cache-Control"] = "no-store"
    return response


app.include_router(api.router)
app.include_router(admin.public)
app.include_router(admin.router)


@app.get("/health")
def health() -> dict[str, str]:
    """The process is up."""
    return {"status": "ok"}


@app.get("/health/ready")
def ready(session: Annotated[Session, Depends(get_session)]) -> dict[str, str]:
    """The process can serve traffic: database reachable and migrated."""
    try:
        session.execute(text("SELECT 1 FROM customers LIMIT 1"))
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="database unavailable") from exc
    return {"status": "ready"}


# The built React app. Absent in development, where Vite serves it. Mounted last so that it
# never hides an API route.
WEB = Path(__file__).parent.parent / "web" / "dist"
if WEB.is_dir():
    app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
