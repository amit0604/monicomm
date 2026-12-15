"""Slow requests in the log: any api request over SLOW_S seconds is logged with its path and time,
so a slow page can be traced to the request behind it (docker logs <api> | grep "slow request").
Every response also carries a Server-Timing header, shown in the browser's Network tab."""

import logging
import time

from fastapi import FastAPI, Request

log = logging.getLogger("app.timing")
SLOW_S = 1.0


def install(app: FastAPI) -> None:
    @app.middleware("http")
    async def timed(request: Request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        took = time.perf_counter() - start
        response.headers["Server-Timing"] = f"app;dur={took * 1000:.0f}"
        if took >= SLOW_S:
            log.warning(
                "slow request: %s %s took %.1f s (status %d)",
                request.method,
                request.url.path,  # the path only: no query string
                took,
                response.status_code,
            )
        return response
