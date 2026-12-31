"""Entry point of the closed Vercel preview. Docker and local runs do not use it.

The preview has no PostgreSQL: it runs on a throwaway SQLite file in /tmp,
filled with the demo projects from scripts/seed_demo_data.py on every cold
start, so changes are not kept. Sign-in is switched off and every request acts
as a demo admin. That is only safe behind Vercel Authentication, so this module
refuses to start anywhere else.
"""

import os
import secrets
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

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.pool import NullPool  # noqa: E402

import api  # noqa: E402
import api_auth  # noqa: E402
import database  # noqa: E402
from models import User  # noqa: E402
from scripts.seed_demo_data import DEMO_PROJECTS, seed_demo_project  # noqa: E402

app = api.create_app()

# configure_database() shares one SQLite connection between all threads, which
# suits the tests but not parallel requests: give each session its own.
database.engine = create_engine(
    os.environ["DATABASE_URL"],
    connect_args={"check_same_thread": False},
    poolclass=NullPool,
)
database._Session.configure(bind=database.engine)
database.create_all()

for _spec in DEMO_PROJECTS:
    seed_demo_project(_spec)

# "disabled" is not a password hash, so no password ever matches it.
_user = User(username="demo", password_hash="disabled", role="admin")
database.db.session.add(_user)
database.db.session.commit()
_DEMO_USER = {"id": _user.id, "username": _user.username, "role": _user.role}
database.db.session.remove()

app.dependency_overrides[api_auth.get_current_user] = lambda: dict(_DEMO_USER)

# Tells two server instances apart while checking the preview.
_INSTANCE = f"{os.getpid()}-{secrets.token_hex(3)}"


@app.middleware("http")
async def demo_instance_header(request, call_next):
    response = await call_next(request)
    response.headers["x-demo-instance"] = _INSTANCE
    return response
