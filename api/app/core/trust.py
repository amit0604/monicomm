"""The site's own certificate authorities, trusted for the api's outgoing TLS.

Sites on a closed network sign their servers (Grafana, the LLM server, SSO, LDAP) with their own CA,
which no public bundle has. An admin adds its certificate on Admin > Data sources > Trusted
certificates; it is kept in the config volume (trusted-ca.pem, PEM, public certificates only) and
trusted on top of the usual bundle by every outgoing connection that checks certificates.
"""

import contextlib
import os
import ssl
import tempfile
import threading
from pathlib import Path

import certifi

from app.core.config import get_settings

FILENAME = "trusted-ca.pem"
MAX_BYTES = 256 * 1024
MAX_CERTS = 20
BEGIN = "-----BEGIN CERTIFICATE-----"

_lock = threading.Lock()
_cached: tuple[tuple[int, int] | None, ssl.SSLContext] | None = None


class BadCertificate(ValueError):
    """code: empty, too_big, not_pem, too_many, unreadable, not_ca."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def path() -> Path:
    return Path(get_settings().config_dir) / FILENAME


def ca_file() -> str | None:
    """The PEM file, for clients that take a path (LDAP), or None if there is none."""
    p = path()
    return str(p) if p.is_file() else None


def _describe(cert: dict) -> dict:
    def name(part: object) -> str:
        fields = dict(kv for rdn in part or () for kv in rdn)  # type: ignore[union-attr]
        return str(fields.get("commonName") or fields.get("organizationName") or "?")

    return {
        "subject": name(cert.get("subject")),
        "issuer": name(cert.get("issuer")),
        "not_after": str(cert.get("notAfter", "")),
        "serial": str(cert.get("serialNumber", "")),
    }


def parse(pem: str) -> list[dict]:
    """Check PEM text holds CA certificates only; returns their subject, issuer and expiry."""
    pem = pem.strip()
    if not pem:
        raise BadCertificate("empty")
    if len(pem.encode()) > MAX_BYTES:
        raise BadCertificate("too_big")
    if BEGIN not in pem or "PRIVATE KEY" in pem:
        raise BadCertificate("not_pem")
    if pem.count(BEGIN) > MAX_CERTS:
        raise BadCertificate("too_many")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    try:
        ctx.load_verify_locations(cadata=pem)
    except (ssl.SSLError, ValueError):
        raise BadCertificate("unreadable") from None
    found = ctx.get_ca_certs()  # only certificates marked as a CA
    if len(found) < pem.count(BEGIN):
        raise BadCertificate("not_ca")
    return [_describe(c) for c in found]


def current() -> list[dict]:
    p = path()
    if not p.is_file():
        return []
    try:
        return parse(p.read_text(encoding="ascii", errors="replace"))
    except BadCertificate:
        return []


def save(pem: str) -> list[dict]:
    found = parse(pem)
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".trusted-ca.")
    with os.fdopen(fd, "w", encoding="ascii", newline="\n") as f:
        f.write(pem.strip() + "\n")
    os.chmod(tmp, 0o644)  # public certificates
    os.replace(tmp, p)
    return found


def clear() -> None:
    path().unlink(missing_ok=True)


def _stamp() -> tuple[int, int] | None:
    try:
        st = path().stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def ssl_context() -> ssl.SSLContext:
    """The usual bundle plus the site's CAs. Rebuilt only when trusted-ca.pem changes."""
    global _cached
    stamp = _stamp()
    with _lock:
        if _cached is not None and _cached[0] == stamp:
            return _cached[1]
        ctx = ssl.create_default_context(cafile=certifi.where())
        if stamp is not None:
            # a damaged file: the usual bundle only (Admin then shows no certificates)
            with contextlib.suppress(ssl.SSLError, OSError):
                ctx.load_verify_locations(cafile=str(path()))
        _cached = (stamp, ctx)
        return ctx


def verify(check: bool = True) -> ssl.SSLContext | bool:
    """For httpx's verify=: the site-aware context, or False when the check is turned off."""
    return ssl_context() if check else False
