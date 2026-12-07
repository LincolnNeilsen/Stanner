import logging
import os
import re
import secrets
import time
from datetime import timedelta
from functools import wraps

import psycopg
from flask import Blueprint, abort, g, jsonify, redirect, render_template, request, session, url_for
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

from stanner import config, db

bp = Blueprint("auth", __name__)
log = logging.getLogger("stanner.web")

MIN_PASSWORD, MAX_PASSWORD = 8, 128
MAX_NAME = 60
PREFERENCES = {"units": ("km", "mi"), "concert_order": ("date", "best")}
SAVED = {"preferences": "Preferences saved.", "location": "Saved location removed.",
         "password": "Password changed. Other devices have been logged out."}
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
    if proxies := int(os.getenv("TRUSTED_PROXIES") or 0):
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=proxies, x_proto=proxies)
    app.register_blueprint(bp)
    app.jinja_env.globals["csrf_token"] = csrf_token


def current_user() -> dict | None:
    if "user" not in g:
        uid = session.get("uid")
        rows = db.query("""SELECT id, email, display_name, home_lat, home_lon, units, concert_order, is_admin FROM users
                           WHERE id = %(id)s AND session_version = %(v)s""",
                        {"id": uid, "v": session.get("version", 0)}) if uid else []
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


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user()["is_admin"]:
            abort(404)
        return view(*args, **kwargs)

    return login_required(wrapped)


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


def _sign_in(user_id: int, version: int = 0, remember: bool = True):
    session.clear()
    session["uid"] = user_id
    session["version"] = version
    session.permanent = remember
    csrf_token()


def _form_page(template: str, error: str | None = None, status: int = 200):
    return render_template(template, error=error, email=request.form.get("email", ""),
                           name=request.form.get("name", "")), status


def _recent_failures(key: tuple) -> list[float]:
    now = time.monotonic()
    return [t for t in _failures.get(key, []) if now - t < WINDOW]


def _profile_page(errors: dict | None = None, status: int = 200):
    user = current_user()
    follows = db.query("""SELECT f.mbid, a.name, a.kind FROM user_follows f JOIN artists a ON a.id = f.mbid
                          WHERE f.user_id = %(u)s ORDER BY lower(a.name), f.mbid""", {"u": user["id"]})
    return render_template("profile.html", errors=errors or {}, saved=SAVED.get(request.args.get("saved")),
                           user=user, follows=follows, minimum=MIN_PASSWORD, maximum=MAX_PASSWORD), status


def _password_problem(section: str, wrong: str):
    user = current_user()
    key = (request.remote_addr, user["email"])
    recent = _recent_failures(key)
    if len(recent) >= MAX_FAILURES:
        return _profile_page({section: "Too many attempts. Try again in 15 minutes."}, 429)
    stored = db.query("SELECT password_hash FROM users WHERE id = %(id)s", {"id": user["id"]})
    if not check_password_hash(stored[0]["password_hash"], request.form.get("password", "")[:MAX_PASSWORD + 1]):
        _failures[key] = recent + [time.monotonic()]
        return _profile_page({section: wrong}, 401)
    _failures.pop(key, None)
    return None


@bp.get("/profile")
@login_required
def profile():
    return _profile_page()


@bp.post("/profile/preferences")
@login_required
def save_preferences():
    check_csrf()
    chosen = {name: request.form.get(name) for name in PREFERENCES}
    if any(chosen[name] not in allowed for name, allowed in PREFERENCES.items()):
        abort(400)
    db.query("UPDATE users SET units = %(units)s, concert_order = %(concert_order)s WHERE id = %(id)s RETURNING id",
             {**chosen, "id": current_user()["id"]})
    return redirect(url_for("auth.profile", saved="preferences"))


@bp.post("/profile/location/remove")
@login_required
def remove_location():
    check_csrf()
    db.query("UPDATE users SET home_lat = NULL, home_lon = NULL WHERE id = %(id)s RETURNING id",
             {"id": current_user()["id"]})
    return redirect(url_for("auth.profile", saved="location"))


@bp.post("/profile/password")
@login_required
def change_password():
    check_csrf()
    new = request.form.get("new", "")
    if not MIN_PASSWORD <= len(new) <= MAX_PASSWORD:
        return _profile_page({"password": f"Use a new password of {MIN_PASSWORD} to {MAX_PASSWORD} characters."}, 400)
    if new != request.form.get("confirm", ""):
        return _profile_page({"password": "The new passwords don't match."}, 400)
    if problem := _password_problem("password", "Wrong current password. Nothing was changed."):
        return problem
    user_id = current_user()["id"]
    rows = db.query("""UPDATE users SET password_hash = %(h)s, session_version = session_version + 1
                       WHERE id = %(id)s RETURNING session_version""",
                    {"h": generate_password_hash(new), "id": user_id})
    _sign_in(user_id, rows[0]["session_version"])
    return redirect(url_for("auth.profile", saved="password"))


@bp.post("/profile/unfollow")
@login_required
def remove_follow():
    check_csrf()
    db.query("DELETE FROM user_follows WHERE user_id = %(u)s AND mbid = %(m)s RETURNING mbid",
             {"u": current_user()["id"], "m": request.form.get("mbid", "")[:36]})
    return redirect(url_for("auth.profile"))


@bp.post("/profile/delete")
@login_required
def delete_account():
    check_csrf()
    if problem := _password_problem("delete", "Wrong password. Your account was not deleted."):
        return problem
    db.query("DELETE FROM users WHERE id = %(id)s RETURNING id", {"id": current_user()["id"]})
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
    name = " ".join(request.form.get("name", "").split())
    if not 1 <= len(name) <= MAX_NAME or "\x00" in name:
        return _form_page("register.html", f"Enter a display name of up to {MAX_NAME} characters.", 400)
    if len(email) > 254 or not _EMAIL.fullmatch(email):
        return _form_page("register.html", "Enter a valid email address.", 400)
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        return _form_page("register.html", f"Use a password of {MIN_PASSWORD} to {MAX_PASSWORD} characters.", 400)
    if password != request.form.get("confirm", ""):
        return _form_page("register.html", "The passwords don't match.", 400)
    if not request.form.get("agree"):
        return _form_page("register.html", "Agree to the privacy policy to create an account.", 400)
    try:
        rows = db.query("""WITH added AS (
                             INSERT INTO users (email, password_hash, display_name)
                             VALUES (%(e)s, %(h)s, %(n)s) RETURNING id
                           ), favorites AS (
                             INSERT INTO user_groups (user_id, name, favorite) SELECT id, 'Favorites', true FROM added
                           )
                           SELECT id FROM added""",
                        {"e": email, "h": generate_password_hash(password), "n": name})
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
    rows = db.query("SELECT id, password_hash, session_version FROM users WHERE email = %(e)s", {"e": email})
    ok = check_password_hash(rows[0]["password_hash"] if rows else _DUMMY_HASH, password)
    if not (rows and ok):
        _failures[key] = recent + [time.monotonic()]
        return _form_page("login.html", "Wrong email or password.", 401)
    _failures.pop(key, None)
    _sign_in(rows[0]["id"], rows[0]["session_version"], bool(request.form.get("remember")))
    return redirect(url_for("dashboard"))


@bp.post("/logout")
def logout():
    check_csrf()
    session.clear()
    return redirect(url_for("landing"))
