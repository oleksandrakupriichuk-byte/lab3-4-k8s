import asyncio
import socket

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import get_settings
from app.db import SessionLocal, engine
from app.errors import ApiError
from app.metrics import setup_metrics, update_task_gauges
from app.routers.emergency_calls import router
from app.routers.tasks import router as tasks_router
from app.task_crud import reap_expired_leases

app = FastAPI(title="Emergency Calls Service")
app.include_router(router)
app.include_router(tasks_router)
setup_metrics(app)

TASK_GAUGE_UPDATE_INTERVAL_S = 5.0


async def _update_task_gauges_loop() -> None:
    while True:
        await asyncio.sleep(TASK_GAUGE_UPDATE_INTERVAL_S)
        try:
            async with SessionLocal() as session:
                await update_task_gauges(session)
                await reap_expired_leases(session)
        except Exception:
            pass


@app.get("/livez")
async def livez() -> Response:
    return Response(status_code=200)


@app.on_event("startup")
async def _startup_delay() -> None:
    delay = get_settings().startup_delay_s
    if delay:
        await asyncio.sleep(delay)


@app.on_event("startup")
async def _start_task_gauges_loop() -> None:
    app.state.task_gauges_task = asyncio.create_task(_update_task_gauges_loop())


@app.on_event("shutdown")
async def _stop_task_gauges_loop() -> None:
    app.state.task_gauges_task.cancel()


@app.on_event("shutdown")
async def _dispose_engine() -> None:
    await engine.dispose()


class PodHeaderMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Pod"] = get_settings().pod_name or socket.gethostname()
        return response


app.add_middleware(PodHeaderMiddleware)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    first_error = exc.errors()[0]
    loc = first_error["loc"]
    field = loc[-1] if len(loc) >= 2 and isinstance(loc[-1], str) else None
    return JSONResponse(status_code=400, content={"error": first_error["msg"], "field": field})


@app.exception_handler(ApiError)
async def api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"error": exc.message, "field": exc.field})


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=500, content={"error": "internal server error"})
