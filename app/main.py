import os
from decimal import Decimal
from functools import wraps
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from starlette.exceptions import HTTPException

from app.api.routes import management, routes
from app.db import query, sessions
from app.domain import Problem
from app.providers.mock import Mock

app = FastAPI()


@app.get("/healthz")
def health():
    return {"ok": True}


@app.get("/readyz")
def ready():
    with sessions() as s:
        query(s, "select id from tenants limit 0")
    return health()


app.state.rpm = int(os.getenv("RPM", "60"))
if app.state.rpm < 1:
    raise RuntimeError("Invalid RPM")
app.state.provider = Mock(os.getenv("MOCK_PROFILE", "success"))
if os.getenv("ENABLE_OPENAI") == "1":
    from app.providers.openai import configured

    app.state.provider = configured()


def encode(value):
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (tuple, list)):
        return [encode(x) for x in value]
    if hasattr(value, "items"):
        return {k: encode(v) for k, v in value.items()}
    return value


# Convert money before FastAPI's default JSON encoder can turn it into a float.


def monetary(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        return encode(fn(*args, **kwargs))

    return wrapped


for router in (routes, management):
    for route in router.routes:
        if isinstance(route, APIRoute):
            route.endpoint = monetary(route.endpoint)
    app.include_router(router)


def failure(request, status, code):
    return JSONResponse(
        dict(
            code=code,
            message=code.lower().replace("_", " "),
            request_id=str(request.state.id),
        ),
        status_code=status,
    )


@app.exception_handler(Problem)
async def problem(request, exc):
    return failure(request, exc.status, exc.code)


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return failure(request, 422, "INVALID_REQUEST")


@app.exception_handler(HTTPException)
async def http_error(request, exc):
    return failure(request, exc.status_code, "HTTP_ERROR")


@app.middleware("http")
async def protect(request: Request, call_next):
    request.state.id = uuid4()
    try:
        if request.method in ("POST", "PUT"):
            if "content-length" not in request.headers:
                return failure(request, 411, "LENGTH_REQUIRED")
            if int(request.headers["content-length"]) > 16384:
                return failure(request, 413, "TOO_LARGE")
        response = await call_next(request)
    except IntegrityError:
        response = failure(request, 409, "WRITE_CONFLICT")
    except SQLAlchemyError:
        response = failure(request, 503, "DATABASE_UNAVAILABLE")
    except Exception:
        response = failure(request, 503, "SERVICE_UNAVAILABLE")
    response.headers["X-Request-ID"] = str(request.state.id)
    return response
