import logging
import os
import re
import secrets
import time
from datetime import timedelta
from functools import wraps

import psycopg
from flask import Blueprint, abort, g, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from stanner import config, db

bp = Blueprint("auth", __name__)
log = logging.getLogger("stanner.web")

MIN_PASSWORD, MAX_PASSWORD = 8, 128
MAX_FAILURES, WINDOW = 5, 15 * 60
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_DUMMY_HASH = generate_password_hash("not-a-real-password")
_failures: dict[tuple, list[float]] = {}


def _secret_key() -> str:
    if key := os.getenv("SECRET_KEY"):
        return key
    path = config.DATA_DIR / "secret_key"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(secrets.token_hex(32))
    return path.read_text().strip()


def init_app(app):
    app.config.update(
        SECRET_KEY=_secret_key(),
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE", "false").lower() == "true",
        PERMANENT_SESSION_LIFETIME=timedelta(days=14),
        MAX_CONTENT_LENGTH=64 * 1024,
    )
    app.register_blueprint(bp)
    app.jinja_env.globals["csrf_token"] = csrf_token


def current_user() -> dict | None:
    if "user" not in g:
        uid = session.get("uid")
        rows = db.query("SELECT id, email, home_lat, home_lon FROM users WHERE id = %(id)s",
                        {"id": uid}) if uid else []
        g.user = rows[0] if rows else None
    return g.user


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user():
            if request.path.startswith("/api/"):
                return jsonify(error="login required"), 401
            return redirect(url_for("auth.login"))
        return view(*args, **kwargs)

    return wrapped


def csrf_token() -> str:
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def check_csrf():
    sent = request.form.get("csrf") or request.headers.get("X-CSRF-Token", "")
    real = session.get("csrf", "")
    if not real or not secrets.compare_digest(sent.encode(), real.encode()):
        log.warning("rejected a missing or stale form token on %s %s", request.method, request.path)
        abort(400, "This form expired. Go back, reload the page and try again.")


def _sign_in(user_id: int):
    session.clear()
    session["uid"] = user_id
    session.permanent = True
    csrf_token()


def _form_page(template: str, error: str | None = None, status: int = 200):
    return render_template(template, error=error, email=request.form.get("email", "")), status


def _recent_failures(key: tuple) -> list[float]:
    now = time.monotonic()
    return [t for t in _failures.get(key, []) if now - t < WINDOW]


def _account_page(error: str | None = None, status: int = 200):
    user = current_user()
    follows = db.query("SELECT mbid, name, kind FROM user_follows WHERE user_id = %(u)s ORDER BY lower(name), mbid",
                       {"u": user["id"]})
    return render_template("account.html", error=error, email=user["email"], follows=follows), status


@bp.get("/account")
@login_required
def account():
    return _account_page()


@bp.post("/account/unfollow")
@login_required
def remove_follow():
    check_csrf()
    db.query("DELETE FROM user_follows WHERE user_id = %(u)s AND mbid = %(m)s RETURNING mbid",
             {"u": current_user()["id"], "m": request.form.get("mbid", "")[:36]})
    return redirect(url_for("auth.account"))


@bp.post("/account/delete")
@login_required
def delete_account():
    check_csrf()
    user = current_user()
    key = (request.remote_addr, user["email"])
    recent = _recent_failures(key)
    if len(recent) >= MAX_FAILURES:
        return _account_page("Too many attempts. Try again in 15 minutes.", 429)
    stored = db.query("SELECT password_hash FROM users WHERE id = %(id)s", {"id": user["id"]})
    if not check_password_hash(stored[0]["password_hash"], request.form.get("password", "")[:MAX_PASSWORD + 1]):
        _failures[key] = recent + [time.monotonic()]
        return _account_page("Wrong password. Your account was not deleted.", 401)
    db.query("DELETE FROM users WHERE id = %(id)s RETURNING id", {"id": user["id"]})
    _failures.pop(key, None)
    session.clear()
    return redirect(url_for("landing"))


@bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user():
        return redirect(url_for("dashboard"))
    if request.method == "GET":
        return _form_page("register.html")
    check_csrf()
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    if len(email) > 254 or not _EMAIL.fullmatch(email):
        return _form_page("register.html", "Enter a valid email address.", 400)
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        return _form_page("register.html", f"Use a password of {MIN_PASSWORD} to {MAX_PASSWORD} characters.", 400)
    if password != request.form.get("confirm", ""):
        return _form_page("register.html", "The passwords don't match.", 400)
    try:
        rows = db.query("INSERT INTO users (email, password_hash) VALUES (%(e)s, %(h)s) RETURNING id",
                        {"e": email, "h": generate_password_hash(password)})
    except psycopg.errors.UniqueViolation:
        return _form_page("register.html", "An account with that email already exists.", 409)
    _sign_in(rows[0]["id"])
    return redirect(url_for("dashboard"))


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user():
        return redirect(url_for("dashboard"))
    if request.method == "GET":
        return _form_page("login.html")
    check_csrf()
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")[:MAX_PASSWORD + 1]
    key = (request.remote_addr, email)
    recent = _recent_failures(key)
    if len(recent) >= MAX_FAILURES:
        return _form_page("login.html", "Too many attempts. Try again in 15 minutes.", 429)
    rows = db.query("SELECT id, password_hash FROM users WHERE email = %(e)s", {"e": email})
    ok = check_password_hash(rows[0]["password_hash"] if rows else _DUMMY_HASH, password)
    if not (rows and ok):
        _failures[key] = recent + [time.monotonic()]
        return _form_page("login.html", "Wrong email or password.", 401)
    _failures.pop(key, None)
    _sign_in(rows[0]["id"])
    return redirect(url_for("dashboard"))


@bp.post("/logout")
def logout():
    check_csrf()
    session.clear()
    return redirect(url_for("landing"))
