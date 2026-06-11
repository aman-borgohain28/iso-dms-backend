"""
Sentry initialization. No-op if SENTRY_DSN is unset.

Call init_sentry() exactly once at process startup, before the FastAPI app
is instantiated. The before_send filter drops expected client errors
(HTTPException with status_code < 500) so the dashboard reflects only
genuine server faults.
"""
import os
from typing import Any, Optional

import sentry_sdk
from fastapi import HTTPException
from sentry_sdk.integrations.fastapi import FastApiIntegration
from sentry_sdk.integrations.sqlalchemy import SqlalchemyIntegration
from sentry_sdk.integrations.starlette import StarletteIntegration


def _before_send(event: dict, hint: dict) -> Optional[dict]:
    exc_info = hint.get("exc_info")
    if exc_info:
        exc = exc_info[1]
        # Drop expected 4xx — they are normal authz / validation outcomes,
        # not faults we want to be paged about.
        if isinstance(exc, HTTPException) and exc.status_code < 500:
            return None
    return event


def init_sentry() -> bool:
    """Returns True if Sentry was initialized, False if skipped."""
    dsn = os.getenv("SENTRY_DSN")
    if not dsn:
        return False

    environment = os.getenv("SENTRY_ENVIRONMENT", "development")
    traces_sample_rate = float(os.getenv("SENTRY_TRACES_SAMPLE_RATE", "0.0"))

    sentry_sdk.init(
        dsn=dsn,
        environment=environment,
        traces_sample_rate=traces_sample_rate,
        send_default_pii=False,
        integrations=[
            StarletteIntegration(),
            FastApiIntegration(),
            SqlalchemyIntegration(),
        ],
        before_send=_before_send,
    )
    return True


def set_user_context(user_id: int, role: str) -> None:
    """Attach minimal user identity to the current Sentry scope.
    Email is deliberately omitted to minimize PII surface."""
    sentry_sdk.set_user({"id": str(user_id), "role": role})
