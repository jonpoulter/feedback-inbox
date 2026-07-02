import logging
import os

import sentry_sdk
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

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

logger = logging.getLogger("app.main")

app = FastAPI(title="Feedback Inbox API")


class ServerErrorJSONMiddleware(BaseHTTPMiddleware):
    """Convert unhandled exceptions into JSON 500 responses.

    Starlette's built-in ServerErrorMiddleware runs *outside* CORSMiddleware,
    so its plain-text 500s reach the browser without CORS headers and surface
    as an opaque "Failed to fetch" instead of a real error. This middleware is
    registered inside CORSMiddleware so its JSON response flows back through
    CORS and gets the appropriate Access-Control-Allow-Origin header. The
    exception is still forwarded to Sentry so observability is preserved.
    """

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        try:
            return await call_next(request)
        except Exception as exc:  # noqa: BLE001 - deliberately catch-all
            sentry_sdk.capture_exception(exc)
            logger.exception("Unhandled error processing %s %s", request.method, request.url.path)
            return JSONResponse(
                status_code=500,
                content={"detail": "Internal Server Error"},
            )


cors_origins = os.getenv(
    "CORS_ORIGINS",
    "http://localhost:5173",
).split(",")

# Order matters: add the error-to-JSON middleware first, then CORS, so that
# CORSMiddleware ends up *outside* it. Error responses then pass back through
# CORS and receive the Access-Control-Allow-Origin header.
app.add_middleware(ServerErrorJSONMiddleware)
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
