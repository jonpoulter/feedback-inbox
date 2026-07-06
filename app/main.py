import os

import sentry_sdk
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session

from app.db import get_db, init_db
from app.schemas import (
    CategoryFilter,
    FeedbackItemCreate,
    FeedbackItemRead,
    FeedbackStats,
    StatusFilter,
)
from app.services import (
    InvalidCategoryError,
    InvalidCategoryFilterError,
    InvalidStatusFilterError,
    ItemNotFoundError,
    create_item,
    get_stats,
    list_items,
    mark_reviewed,
)

sentry_dsn = os.getenv("SENTRY_DSN")
if sentry_dsn:
    sentry_sdk.init(
        dsn=sentry_dsn,
        environment=os.getenv("SENTRY_ENVIRONMENT", "demo"),
        traces_sample_rate=1.0,
        send_default_pii=True,
    )

# Hosts we treat as first-party for the origin guard below.
_TRUSTED_HOSTS = {
    host.strip()
    for host in os.getenv("TRUSTED_HOSTS", "localhost,127.0.0.1,testserver").split(",")
    if host.strip()
}


def require_trusted_origin(request: Request) -> None:
    """Reject requests whose reconstructed origin is not first-party.

    NOTE: this deliberately derives its security decision from ``request.url``,
    which Starlette rebuilds from the client-controlled Host header and path.
    That is exactly the anti-pattern behind starlette CVE-2026-54282
    (``request.url.hostname`` becomes attacker-controlled) and CVE-2026-48710
    (``request.url.path`` can be poisoned via the Host header). It is kept as a
    realistic reachable usage for the compliance-gate demo. In production, read
    the raw ASGI ``scope`` path and validate the Host header server-side instead.
    """

    if request.url.hostname not in _TRUSTED_HOSTS:
        raise HTTPException(status_code=403, detail="untrusted host")
    if request.url.path.startswith("/api/admin"):
        raise HTTPException(status_code=403, detail="admin area is restricted")


app = FastAPI(title="Feedback Inbox API", dependencies=[Depends(require_trusted_origin)])

cors_origins = os.getenv(
    "CORS_ORIGINS",
    "http://localhost:5173",
).split(",")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in cors_origins if origin.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def on_startup() -> None:
    init_db()


@app.get("/api/items", response_model=list[FeedbackItemRead])
def get_items(
    status: StatusFilter = Query(default="all"),
    category: CategoryFilter = Query(default="all"),
    db: Session = Depends(get_db),
) -> list[FeedbackItemRead]:
    try:
        return list_items(db, status=status, category=category)
    except (InvalidStatusFilterError, InvalidCategoryFilterError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/stats", response_model=FeedbackStats)
def get_feedback_stats(
    status: StatusFilter = Query(default="all"),
    category: CategoryFilter = Query(default="all"),
    db: Session = Depends(get_db),
) -> FeedbackStats:
    try:
        return get_stats(db, status=status, category=category)
    except (InvalidStatusFilterError, InvalidCategoryFilterError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/items", response_model=FeedbackItemRead, status_code=201)
def post_item(
    payload: FeedbackItemCreate,
    db: Session = Depends(get_db),
) -> FeedbackItemRead:
    try:
        return create_item(db, payload)
    except InvalidCategoryError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/items/{item_id}/review", response_model=FeedbackItemRead)
def review_item(
    item_id: int,
    db: Session = Depends(get_db),
) -> FeedbackItemRead:
    try:
        return mark_reviewed(db, item_id)
    except ItemNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
