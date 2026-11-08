"""Sign-in for the Android app, which shows this web app inside its own window."""

from __future__ import annotations

from contextlib import closing

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse

from .. import db, notify

router = APIRouter()


@router.get("/app/enter")
def app_enter(request: Request):
    """A valid device token in the Authorization header starts a normal web session, then opens the home page.

    The token travels in a header, never in the URL, so it cannot end up in a log or a history. Like the
    password login, the session lasts 30 days; the app signs in again each time it starts and on expiry.
    shortcut: revoking a device stops new sign-ins, but a session it already started lives until it expires.
    """
    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header.lower().startswith("bearer ") else None
    with closing(db.connect(request.app.state.db_path)) as conn:
        user = notify.verify_token(conn, token)
    if user is None:
        return JSONResponse(
            {"error": "Invalid or revoked token."}, status_code=401, headers={"WWW-Authenticate": "Bearer"}
        )
    request.session.clear()
    request.session["uid"] = user["id"]
    request.session["username"] = user["username"]
    return RedirectResponse("/", status_code=303)
