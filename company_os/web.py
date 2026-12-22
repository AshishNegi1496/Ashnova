"""The owner's dashboard. Plain server-rendered pages; works on a phone."""
import json
import sqlite3
from importlib import resources
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from . import actions, activity, calendar, clock, control, owner, research
from .connectors import registry
from .db import connect

COOKIE = "company_os"
STATUS_WORDS = {
    "waiting": "Waiting for you", "approved": "Approved", "rejected": "Rejected", "replaced": "Edited",
    "cancelled": "Cancelled", "expired": "Approval went stale", "executing": "Going out",
    "rehearsed": "Rehearsed, not sent", "done": "Sent", "failed": "Failed", "needs_check": "Check by hand",
    "queued": "Queued", "running": "Running", "blocked": "Could not start", "skipped": "Skipped",
    "finished": "Finished", "missed": "Missed",
    "guess": "Guess", "sourced": "Sourced", "disputed": "Disputed", "idea": "Idea", "draft": "Draft",
}
TASK_WORDS = STATUS_WORDS | {"done": "Finished"}


class NotSignedIn(Exception):
    pass


class BadForm(Exception):
    pass


def create_app(db_path: Path) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    templates = Jinja2Templates(directory=str(resources.files("company_os") / "templates"))
    templates.env.filters |= {"when": clock.show, "words": STATUS_WORDS.__getitem__, "task_words": TASK_WORDS.__getitem__}

    def database():
        conn = connect(db_path)
        try:
            yield conn
        finally:
            conn.close()

    Db = Annotated[sqlite3.Connection, Depends(database)]

    def signed_in(request: Request, conn: Db) -> owner.OwnerSession:
        who = owner.session(conn, request.cookies.get(COOKIE))
        if who is None:
            raise NotSignedIn
        return who

    Owner = Annotated[owner.OwnerSession, Depends(signed_in)]

    def owner_form(who: Owner, csrf: Annotated[str, Form()] = "") -> owner.OwnerSession:
        if csrf != who.csrf:
            raise BadForm
        return who

    OwnerForm = Annotated[owner.OwnerSession, Depends(owner_form)]

    @app.middleware("http")
    async def headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path != "/style.css":
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(NotSignedIn)
    async def to_sign_in(_request, _error):
        return RedirectResponse("/sign-in", 303)

    @app.exception_handler(BadForm)
    async def bad_form(request, _error):
        return message(request, "This page was out of date. Go back, reload it and try again.", 403)

    @app.exception_handler(actions.Refused)
    async def refused(request, error):
        return message(request, str(error), 409)

    def message(request, text, status) -> HTMLResponse:
        return templates.TemplateResponse(request, "message.html", {"text": text}, status_code=status)

    def page(request, conn, who, name, **context) -> HTMLResponse:
        shared = {
            "csrf": who.csrf, "control": control.state(conn), "here": name,
            "waiting_count": conn.execute(
                "SELECT COUNT(*) FROM actions WHERE status IN ('waiting', 'needs_check')").fetchone()[0],
        }
        return templates.TemplateResponse(request, f"{name}.html", shared | context)

    @app.get("/style.css")
    def style():
        css = (resources.files("company_os") / "templates" / "style.css").read_text(encoding="utf-8")
        return Response(css, media_type="text/css")

    @app.get("/sign-in")
    def sign_in_page(request: Request):
        return templates.TemplateResponse(request, "sign_in.html", {"error": ""})

    @app.post("/sign-in")
    def sign_in(request: Request, conn: Db, password: Annotated[str, Form()] = ""):
        try:
            token = owner.sign_in(conn, password)
        except owner.SignInRefused as error:
            return templates.TemplateResponse(request, "sign_in.html", {"error": str(error)}, status_code=401)
        response = RedirectResponse("/", 303)
        response.set_cookie(COOKIE, token, httponly=True, samesite="strict",
                            secure=request.url.scheme == "https",
                            max_age=int(owner.SESSION_LENGTH.total_seconds()))
        return response

    @app.post("/sign-out")
    def sign_out(conn: Db, who: OwnerForm):
        owner.sign_out(conn, who)
        return RedirectResponse("/sign-in", 303)

    @app.get("/")
    def home(request: Request, conn: Db, who: Owner):
        run = conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
        tasks = conn.execute(
            "SELECT t.*, a.name AS agent_name FROM tasks t JOIN agents a ON a.key = t.agent "
            "WHERE run_id = ? ORDER BY priority", (run["id"],)).fetchall() if run else []
        seen = control.state(conn)["worker_seen_at"]
        alive = bool(seen) and (clock.now() - clock.parse(seen)).total_seconds() < 180
        return page(
            request, conn, who, "home", run=run, tasks=tasks, alive=alive, seen=seen, budget=control.budget(conn),
            waiting=conn.execute(
                "SELECT x.*, a.name AS agent_name FROM actions x JOIN agents a ON a.key = x.agent "
                "WHERE x.status IN ('waiting', 'needs_check') ORDER BY x.id LIMIT 5").fetchall(),
            log=conn.execute("SELECT * FROM activity_log ORDER BY id DESC LIMIT 8").fetchall())

    @app.get("/approvals")
    def approvals(request: Request, conn: Db, who: Owner):
        rows = conn.execute("SELECT x.*, a.name AS agent_name FROM actions x JOIN agents a ON a.key = x.agent "
                            "ORDER BY x.id DESC LIMIT 200").fetchall()
        return page(request, conn, who, "approvals",
                    open=[r for r in reversed(rows) if r["status"] in ("waiting", "needs_check")],
                    past=[r for r in rows if r["status"] not in ("waiting", "needs_check")])

    @app.get("/approvals/{action_id}")
    def approval(request: Request, conn: Db, who: Owner, action_id: int):
        action = actions.get(conn, action_id)
        return page(
            request, conn, who, "approval", action=action, payload=json.loads(action["payload"]),
            kind=actions.KINDS[action["kind"]], connected=action["kind"] in registry,
            agent=conn.execute("SELECT name FROM agents WHERE key = ?", (action["agent"],)).fetchone()["name"],
            history=conn.execute("SELECT * FROM activity_log WHERE subject = ? ORDER BY id",
                                 (f"action:{action_id}",)).fetchall())

    @app.post("/approvals/{action_id}/decide")
    def decide(conn: Db, who: OwnerForm, action_id: int, decision: Annotated[str, Form()],
               seen: Annotated[str, Form()], note: Annotated[str, Form()] = ""):
        if decision not in ("approve", "reject"):
            raise BadForm
        actions.decide(conn, who, action_id, decision == "approve", seen, note.strip())
        return RedirectResponse(f"/approvals/{action_id}", 303)

    @app.post("/approvals/{action_id}/edit")
    async def edit(request: Request, conn: Db, who: OwnerForm, action_id: int):
        form = await request.form()
        # Browsers send line breaks as \r\n. Only text fields can be edited.
        payload = {
            key: str(form[f"field:{key}"]).replace("\r\n", "\n")
            if isinstance(value, str) and f"field:{key}" in form else value
            for key, value in json.loads(actions.get(conn, action_id)["payload"]).items()
        }
        return RedirectResponse(f"/approvals/{actions.revise(conn, who, action_id, payload)}", 303)

    @app.post("/approvals/{action_id}/cancel")
    def cancel(conn: Db, who: OwnerForm, action_id: int):
        actions.cancel(conn, who, action_id)
        return RedirectResponse(f"/approvals/{action_id}", 303)

    @app.post("/approvals/{action_id}/checked")
    def checked(conn: Db, who: OwnerForm, action_id: int, went_out: Annotated[str, Form()]):
        if went_out not in ("yes", "no"):
            raise BadForm
        actions.settle_check(conn, who, action_id, went_out == "yes")
        return RedirectResponse(f"/approvals/{action_id}", 303)

    @app.post("/pause")
    def pause(conn: Db, who: OwnerForm, reason: Annotated[str, Form()] = ""):
        control.pause(conn, "owner", reason.strip() or "Paused by you.")
        return RedirectResponse("/", 303)

    @app.post("/resume")
    def resume(conn: Db, who: OwnerForm):
        control.resume(conn, who)
        return RedirectResponse("/", 303)

    @app.get("/research")
    def research_page(request: Request, conn: Db, who: Owner):
        return page(request, conn, who, "research", topics=research.topics(conn))

    @app.get("/calendar")
    def calendar_page(request: Request, conn: Db, who: Owner):
        return page(request, conn, who, "calendar", items=calendar.upcoming(conn))

    @app.get("/team")
    def team(request: Request, conn: Db, who: Owner):
        agents = conn.execute("SELECT a.*, m.name AS manager FROM agents a LEFT JOIN agents m "
                              "ON m.key = a.reports_to ORDER BY a.rowid").fetchall()
        return page(request, conn, who, "team", departments=[
            (d, [a for a in agents if a["department"] == d["key"]])
            for d in conn.execute("SELECT * FROM departments ORDER BY rowid").fetchall()])

    @app.post("/team/{key}")
    def department(conn: Db, who: OwnerForm, key: str, paused: Annotated[str, Form()]):
        try:
            control.set_department_paused(conn, who, key, paused == "yes")
        except LookupError as error:
            raise BadForm from error
        return RedirectResponse("/team", 303)

    @app.post("/budget")
    def budget(conn: Db, who: OwnerForm, rupees: Annotated[int, Form(ge=0, le=10_000_000)]):
        control.set_budget(conn, who, rupees)
        return RedirectResponse("/", 303)

    @app.get("/activity")
    def log(request: Request, conn: Db, who: Owner, before: int | None = None):
        rows = conn.execute("SELECT * FROM activity_log WHERE id < ? ORDER BY id DESC LIMIT 100",
                            (before or 2**62,)).fetchall()
        return page(request, conn, who, "activity", rows=rows, broken=activity.first_broken_entry(conn),
                    names=dict(conn.execute("SELECT key, name FROM agents").fetchall()))

    return app
