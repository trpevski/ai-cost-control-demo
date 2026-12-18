import os
from hashlib import sha256
from hmac import compare_digest
from typing import Annotated
from uuid import UUID

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import TENANT, secret
from app.db import one, sessions
from app.domain import Problem


def identity(
    c: Annotated[
        HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))
    ],
) -> UUID | None:
    tokens = [secret(k) for k in ("ADMIN_TOKEN", "TENANT_TOKEN", "HMAC_SECRET")]
    identities: list[UUID | None] = [None, TENANT]
    for pair in filter(None, os.getenv("EXTRA_TENANTS", "").split(",")):
        identifier, token = pair.split("=")
        if len(token) < 32:
            raise RuntimeError("Invalid token")
        tokens.insert(-1, token)
        identities.append(UUID(identifier))
    if len(set(tokens)) != len(tokens):
        raise RuntimeError("Secrets must differ")
    digest = sha256((c.credentials if c else "").encode()).digest()
    for token, tenant_id in zip(tokens[:-1], identities, strict=True):
        if compare_digest(sha256(token.encode()).digest(), digest):
            return tenant_id
    raise Problem("UNAUTHORIZED", 401)


def admin(t=Depends(identity)):
    if t is not None:
        raise Problem("FORBIDDEN", 403)


def tenant(t=Depends(identity)):
    if t is None:
        raise Problem("FORBIDDEN", 403)
    with sessions() as s:
        if not one(s, "select id from tenants where id=:t and active", t=t):
            raise Problem("FORBIDDEN", 403)
    return t
