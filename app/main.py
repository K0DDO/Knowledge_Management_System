from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.ai_client import close_clients
from app.audit import AuditRecorder
from app.db import init_db
from app.routes_ai import router as ai_router
from app.routes_kb import audit_router
from app.routes_kb import router as kb_router

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield
    await close_clients()


app = FastAPI(
    title="Team Knowledge Base",
    description="Система знаний команды: поиск по своим данным + память с источниками",
    version="2.0.0",
    lifespan=lifespan,
)

app.include_router(kb_router)
app.include_router(ai_router)
app.include_router(audit_router)


@app.exception_handler(RequestValidationError)
async def audited_validation_error(request: Request, exc: RequestValidationError):
    route = request.scope.get("route")
    action = f"{request.method} {getattr(route, 'path', request.url.path)}"
    AuditRecorder(action, jsonable_encoder(exc.body)).write(
        "error", error=f"validation_error: {jsonable_encoder(exc.errors())}"
    )
    return await request_validation_exception_handler(request, exc)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/favicon.ico", include_in_schema=False)
@app.get("/favicon.svg", include_in_schema=False)
def favicon() -> FileResponse:
    return FileResponse(STATIC_DIR / "favicon.svg", media_type="image/svg+xml")
