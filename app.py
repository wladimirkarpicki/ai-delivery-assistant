"""Entry point of the closed Vercel preview. Docker and local runs do not use it.

The preview has no PostgreSQL: it runs on a throwaway SQLite file in /tmp,
filled with the demo projects from scripts/seed_demo_data.py on every cold
start, so changes are not kept. Sign-in is switched off and every request acts
as a demo admin. That is only safe behind Vercel Authentication, so this module
refuses to start anywhere else.
"""

import os
import secrets
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

if not os.environ.get("VERCEL"):
    raise RuntimeError(
        "app.py is the Vercel preview entry point; run api:create_app instead."
    )

# api.py resolves static/ and frontend/dist against the working directory.
os.chdir(Path(__file__).resolve().parent)

_DB_FILE = Path(f"/tmp/aida-demo-{os.getpid()}.db")
_DB_FILE.unlink(missing_ok=True)
os.environ["DATABASE_URL"] = f"sqlite:///{_DB_FILE}"
# Generated per process and never stored: nothing signs in with it.
os.environ.setdefault("JWT_SECRET_KEY", secrets.token_hex(32))

from sqlalchemy import create_engine, inspect  # noqa: E402
from sqlalchemy.pool import NullPool  # noqa: E402

import api  # noqa: E402
import api_auth  # noqa: E402
import database  # noqa: E402
from models import (  # noqa: E402
    ActionItem,
    Blocker,
    Decision,
    HistoryEvent,
    Meeting,
    Project,
    ProjectState,
    ReviewResolution,
    Risk,
    User,
)
from scripts.seed_demo_data import DEMO_PROJECTS, seed_demo_project  # noqa: E402

app = api.create_app()


@app.middleware("http")
async def _always_fresh_pages(request, call_next):
    """Vercel dates every deployed file the same, so a redeployed index.html or
    stylesheet keeps its old validators and browsers go on showing the old copy,
    whose script bundle no longer exists: a blank page. Only the hashed files
    under /assets/ may be cached."""
    if request.url.path.startswith("/assets/"):
        return await call_next(request)
    request.scope["headers"] = [
        (name, value)
        for name, value in request.scope["headers"]
        if name not in (b"if-none-match", b"if-modified-since")
    ]
    response = await call_next(request)
    for name in ("etag", "last-modified"):
        if name in response.headers:
            del response.headers[name]
    response.headers["cache-control"] = "no-store"
    return response

# configure_database() shares one SQLite connection between all threads, which
# suits the tests but not parallel requests: give each session its own.
database.engine = create_engine(
    os.environ["DATABASE_URL"],
    connect_args={"check_same_thread": False},
    poolclass=NullPool,
)
database._Session.configure(bind=database.engine)
database.create_all()



def _move_dates_to_now() -> None:
    """The seed script uses fixed dates. Shift them all together so that the
    newest meeting is two days old, which keeps the "last 30 days" figure and
    the activity chart alive whenever the preview is opened."""
    started = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=10)
    newest = max(meeting.created_at for meeting in Meeting.query.all())
    shift = timedelta(days=(started.date() - newest.date()).days - 2)
    models = (
        Project, ProjectState, Meeting, Risk, ActionItem,
        Blocker, Decision, HistoryEvent, ReviewResolution,
    )
    for model in models:
        for row in model.query.all():
            for column in inspect(model).column_attrs:
                value = getattr(row, column.key)
                if not isinstance(value, date):
                    continue
                # Leave values the database stamped just now.
                if isinstance(value, datetime) and value.replace(tzinfo=None) >= started:
                    continue
                setattr(row, column.key, value + shift)


for _spec in DEMO_PROJECTS:
    seed_demo_project(_spec)
_move_dates_to_now()

# "disabled" is not a password hash, so no password ever matches it.
_user = User(username="demo", password_hash="disabled", role="admin")
database.db.session.add(_user)
database.db.session.commit()
_DEMO_USER = {"id": _user.id, "username": _user.username, "role": _user.role}
database.db.session.remove()

app.dependency_overrides[api_auth.get_current_user] = lambda: dict(_DEMO_USER)
