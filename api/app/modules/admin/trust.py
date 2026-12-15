"""Admin page API for the site's certificate authorities (Data sources > Trusted certificates).
Signed-in admins only.

GET    /api/v1/admin/trust   the trusted CA certificates (subject, issuer, expiry)
PUT    /api/v1/admin/trust   {pem}: replace them (PEM, CA certificates only, no private key)
DELETE /api/v1/admin/trust   trust only the usual bundle again
"""

import logging

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from app.core import trust
from app.modules.admin.router import AdminDep

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/admin/trust", tags=["admin"])


class TrustIn(BaseModel):
    pem: str = Field(min_length=1, max_length=trust.MAX_BYTES)


@router.get("")
def read(_admin: AdminDep) -> dict:
    return {"certificates": trust.current()}


@router.put("")
def save(body: TrustIn, admin: AdminDep) -> dict:
    try:
        found = trust.save(body.pem)
    except trust.BadCertificate as e:
        raise HTTPException(400, e.code) from None
    log.info("admin: %s set %d trusted CA certificate(s)", admin.name, len(found))
    return {"certificates": found}


@router.delete("", status_code=204)
def clear(admin: AdminDep) -> Response:
    trust.clear()
    log.info("admin: %s removed the trusted CA certificates", admin.name)
    return Response(status_code=204)
