"""EcoOsh: Flask backend with SQLite accounts, citizen reports, and admin moderation API."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import wraps
import json
import os
from pathlib import Path
import re
import sqlite3
from typing import Any, Callable, Iterator
import uuid

from flask import Flask, jsonify, render_template, request, session
from werkzeug.security import check_password_hash, generate_password_hash

from services.live_data import fetch_live_snapshot, merge_live_station_data

BASE_DIR = Path(__file__).resolve().parent
SEED_DATA_PATH = BASE_DIR / "data" / "osh_eco_data.json"
DB_PATH = BASE_DIR / "data" / "eco_osh.db"

OSH_TIMEZONE = timezone(timedelta(hours=6))
SUPPORTED_LANGS = {"ru", "ky", "en"}
VALID_CATEGORIES = {"air", "water", "soil_waste", "noise_green"}
VALID_SEVERITIES = {"good", "moderate", "unhealthy", "critical"}
VALID_REPORT_STATUSES = {"open", "in_progress", "resolved", "rejected"}
CRITICAL_STATUSES = {"unhealthy", "critical"}

API_MESSAGES: dict[str, dict[str, str]] = {
    "auth_required": {
        "ru": "Войдите в аккаунт или зарегистрируйтесь для выполнения действия.",
        "ky": "Аракетти аткаруу үчүн аккаунтка кириңиз же катталыңыз.",
        "en": "Please sign in or register to perform this action.",
    },
    "admin_auth_required": {
        "ru": "Требуется авторизация администратора.",
        "ky": "Администратордун авторизациясы талап кылынат.",
        "en": "Administrator authentication is required.",
    },
    "admin_forbidden": {
        "ru": "Недостаточно прав. Требуется роль администратора.",
        "ky": "Укук жетишсиз. Администратор ролу талап кылынат.",
        "en": "Insufficient permissions. Administrator role required.",
    },
    "invalid_name": {
        "ru": "Укажите имя (минимум 2 символа).",
        "ky": "Аты-жөнүңүздү жазыңыз (кеминде 2 белги).",
        "en": "Please enter your name (at least 2 characters).",
    },
    "invalid_email": {
        "ru": "Введите корректный адрес электронной почты.",
        "ky": "Туура электрондук почта дарегин жазыңыз.",
        "en": "Please enter a valid email address.",
    },
    "invalid_password": {
        "ru": "Пароль должен содержать минимум 6 символов.",
        "ky": "Сыр сөз кеминде 6 белгиден турушу керек.",
        "en": "Password must be at least 6 characters long.",
    },
    "email_exists": {
        "ru": "Аккаунт с такой почтой уже зарегистрирован.",
        "ky": "Бул почта менен аккаунт мурунтан эле катталган.",
        "en": "An account with this email is already registered.",
    },
    "register_success": {
        "ru": "Аккаунт успешно создан.",
        "ky": "Аккаунт ийгиликтүү түзүлдү.",
        "en": "Account created successfully.",
    },
    "invalid_credentials": {
        "ru": "Неверная электронная почта или пароль.",
        "ky": "Электрондук почта же сыр сөз туура эмес.",
        "en": "Invalid email or password.",
    },
    "login_success": {
        "ru": "Вы вошли в систему.",
        "ky": "Системага ийгиликтүү кирдиңиз.",
        "en": "Signed in successfully.",
    },
    "logout_success": {
        "ru": "Вы вышли из аккаунта.",
        "ky": "Аккаунттан чыктыңыз.",
        "en": "Signed out successfully.",
    },
    "station_not_found": {
        "ru": "Станция не найдена.",
        "ky": "Станция табылган жок.",
        "en": "Monitoring station was not found.",
    },
    "invalid_title": {
        "ru": "Заголовок должен содержать минимум 4 символа.",
        "ky": "Аталыш кеминде 4 белгиден турушу керек.",
        "en": "Title must be at least 4 characters long.",
    },
    "invalid_category": {
        "ru": "Выбрана некорректная категория.",
        "ky": "Туура эмес категория тандалды.",
        "en": "Invalid category selected.",
    },
    "invalid_severity": {
        "ru": "Выбрана некорректная степень серьёзности.",
        "ky": "Коркунуч даражасы туура эмес тандалды.",
        "en": "Invalid severity level selected.",
    },
    "invalid_coords": {
        "ru": "Укажите корректные координаты широты и долготы.",
        "ky": "Туура кеңдик жана узундук координаттарын көрсөтүңүз.",
        "en": "Valid latitude and longitude coordinates are required.",
    },
    "coords_out_of_bounds": {
        "ru": "Координаты должны находиться в пределах города Ош.",
        "ky": "Координаттар Ош шаарынын чегинде болушу керек.",
        "en": "Coordinates must be within the Osh city area.",
    },
    "default_report_desc": {
        "ru": "Отправлено через карту EcoOsh.",
        "ky": "EcoOsh картасы аркылуу жөнөтүлдү.",
        "en": "Submitted via the EcoOsh community map.",
    },
    "report_created": {
        "ru": "Жалоба успешно отправлена.",
        "ky": "Арыз ийгиликтүү жөнөтүлдү.",
        "en": "Report submitted successfully.",
    },
    "report_not_found": {
        "ru": "Жалоба не найдена.",
        "ky": "Арыз табылган жок.",
        "en": "Report was not found.",
    },
    "report_deleted": {
        "ru": "Жалоба удалена.",
        "ky": "Арыз өчүрүлдү.",
        "en": "Report deleted.",
    },
    "invalid_status": {
        "ru": "Некорректный статус модерации.",
        "ky": "Модерация статусу туура эмес.",
        "en": "Invalid moderation status.",
    },
    "report_updated": {
        "ru": "Статус жалобы обновлён.",
        "ky": "Арыздын статусу жаңыртылды.",
        "en": "Report status updated.",
    },
}

# Bounding box around Osh city and immediate surroundings for report validation.
OSH_LAT_BOUNDS = (40.42, 40.62)
OSH_LNG_BOUNDS = (72.70, 72.92)
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

DEFAULT_ADMIN_EMAIL = os.environ.get("ECO_OSH_ADMIN_EMAIL", "admin@ecoosh.kg")
DEFAULT_ADMIN_PASSWORD = os.environ.get("ECO_OSH_ADMIN_PASSWORD", "AdminOsh2026!")

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("ECO_OSH_SECRET_KEY", "eco-osh-hackathon-secret-key")
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"


@contextmanager
def get_db_connection() -> Iterator[sqlite3.Connection]:
    """Yield a SQLite connection and guarantee it closes after the block."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def load_seed_data() -> dict[str, Any]:
    """Load static city metadata, monitoring stations, and initial seed reports."""
    with SEED_DATA_PATH.open("r", encoding="utf-8") as file:
        return json.load(file)


def init_db() -> None:
    """Create SQLite tables and seed initial admin user and sample citizen reports."""
    seed = load_seed_data()
    now_iso = datetime.now(OSH_TIMEZONE).isoformat(timespec="seconds")

    with get_db_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'user',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS citizen_reports (
                id TEXT PRIMARY KEY,
                user_id INTEGER,
                author_name TEXT NOT NULL,
                title TEXT NOT NULL,
                category TEXT NOT NULL,
                severity TEXT NOT NULL,
                lat REAL NOT NULL,
                lng REAL NOT NULL,
                description TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open',
                admin_note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id)
            )
            """
        )

        admin_row = conn.execute(
            "SELECT id FROM users WHERE role = 'admin' LIMIT 1"
        ).fetchone()
        if admin_row is None:
            conn.execute(
                """
                INSERT INTO users (full_name, email, password_hash, role, created_at)
                VALUES (?, ?, ?, 'admin', ?)
                """,
                (
                    "Администратор EcoOsh",
                    DEFAULT_ADMIN_EMAIL.lower(),
                    generate_password_hash(DEFAULT_ADMIN_PASSWORD),
                    now_iso,
                ),
            )

        report_count = conn.execute("SELECT COUNT(*) FROM citizen_reports").fetchone()[0]
        if report_count == 0:
            for item in seed.get("citizen_reports", []):
                conn.execute(
                    """
                    INSERT INTO citizen_reports (
                        id, user_id, author_name, title, category, severity,
                        lat, lng, description, status, admin_note, created_at
                    ) VALUES (?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item["id"],
                        item.get("author_name", "Житель Оша"),
                        item["title"],
                        item["category"],
                        item["severity"],
                        item["lat"],
                        item["lng"],
                        item["description"],
                        item.get("status", "open"),
                        item.get("admin_note", ""),
                        item.get("created_at", now_iso),
                    ),
                )
        conn.commit()


def serialize_user(row: sqlite3.Row | None) -> dict[str, Any] | None:
    """Convert a user database row to a safe public dictionary."""
    if row is None:
        return None
    return {
        "id": row["id"],
        "full_name": row["full_name"],
        "email": row["email"],
        "role": row["role"],
        "created_at": row["created_at"],
    }


def serialize_report(row: sqlite3.Row) -> dict[str, Any]:
    """Convert a citizen report row into an API-ready dictionary."""
    return {
        "id": row["id"],
        "user_id": row["user_id"],
        "author_name": row["author_name"],
        "author_email": row["author_email"] if "author_email" in row.keys() else None,
        "title": row["title"],
        "category": row["category"],
        "severity": row["severity"],
        "lat": row["lat"],
        "lng": row["lng"],
        "description": row["description"],
        "status": row["status"],
        "admin_note": row["admin_note"],
        "created_at": row["created_at"],
    }


def get_current_user() -> dict[str, Any] | None:
    """Fetch the currently authenticated user from the session."""
    user_id = session.get("user_id")
    if not user_id:
        return None

    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT id, full_name, email, role, created_at FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    return serialize_user(row)


def get_request_lang() -> str:
    """Resolve requested UI language from query param or X-Lang header."""
    raw = (request.args.get("lang") or request.headers.get("X-Lang") or "ru").strip().lower()
    return raw if raw in SUPPORTED_LANGS else "ru"


def msg(key: str) -> str:
    """Return a localized API message for the current request language."""
    lang = get_request_lang()
    bundle = API_MESSAGES.get(key, {})
    return bundle.get(lang) or bundle.get("ru", key)


def localize_record(record: dict[str, Any], lang: str) -> dict[str, Any]:
    """Return a shallow localized copy of a station or city dictionary."""
    localized = dict(record)
    translations = localized.pop("i18n", None)
    if isinstance(translations, dict) and lang in translations:
        localized.update(translations[lang])
    return localized


def login_required(handler: Callable[..., Any]) -> Callable[..., Any]:
    """Require an authenticated user session for protected endpoints."""
    @wraps(handler)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        user = get_current_user()
        if user is None:
            return jsonify({"error": msg("auth_required")}), 401
        return handler(*args, current_user=user, **kwargs)

    return wrapped


def admin_required(handler: Callable[..., Any]) -> Callable[..., Any]:
    """Require an authenticated administrator session."""
    @wraps(handler)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        user = get_current_user()
        if user is None:
            return jsonify({"error": msg("admin_auth_required")}), 401
        if user["role"] != "admin":
            return jsonify({"error": msg("admin_forbidden")}), 403
        return handler(*args, current_user=user, **kwargs)

    return wrapped


def compute_average_score(stations: list[dict[str, Any]], category: str) -> int:
    """Return rounded average score for a given monitoring category."""
    matching = [s["score"] for s in stations if s.get("category") == category]
    if not matching:
        return 0
    return round(sum(matching) / len(matching))


def filter_stations(
    stations: list[dict[str, Any]],
    category: str,
    status: str,
    search: str,
) -> list[dict[str, Any]]:
    """Filter monitoring stations by category, status, and text query."""
    query = search.strip().lower()
    results = []

    for station in stations:
        if category != "all" and station.get("category") != category:
            continue
        if status != "all" and station.get("status") != status:
            continue
        if query:
            haystack = f"{station.get('name', '')} {station.get('district', '')}".lower()
            if query not in haystack:
                continue
        results.append(station)

    return results


@app.before_request
def ensure_initialized() -> None:
    """Ensure SQLite tables exist before handling requests."""
    init_db()


@app.route("/")
def index() -> str:
    """Render the main interactive environmental map interface."""
    return render_template("index.html")


@app.route("/admin")
def admin_dashboard() -> str:
    """Render the admin moderation dashboard."""
    return render_template("admin.html")


@app.route("/api/auth/me", methods=["GET"])
def auth_me() -> Any:
    """Return the currently signed-in user profile or null."""
    return jsonify({"user": get_current_user()})


@app.route("/api/auth/register", methods=["POST"])
def auth_register() -> Any:
    """Create a new citizen account and start a session."""
    payload = request.get_json(silent=True) or {}
    full_name = str(payload.get("full_name", "")).strip()
    email = str(payload.get("email", "")).strip().lower()
    password = str(payload.get("password", ""))

    if len(full_name) < 2:
        return jsonify({"error": msg("invalid_name")}), 400
    if not EMAIL_PATTERN.match(email):
        return jsonify({"error": msg("invalid_email")}), 400
    if len(password) < 6:
        return jsonify({"error": msg("invalid_password")}), 400

    now_iso = datetime.now(OSH_TIMEZONE).isoformat(timespec="seconds")
    password_hash = generate_password_hash(password)

    try:
        with get_db_connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO users (full_name, email, password_hash, role, created_at)
                VALUES (?, ?, ?, 'user', ?)
                """,
                (full_name, email, password_hash, now_iso),
            )
            conn.commit()
            user_id = cursor.lastrowid
            row = conn.execute(
                "SELECT id, full_name, email, role, created_at FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
    except sqlite3.IntegrityError:
        return jsonify({"error": msg("email_exists")}), 409

    session["user_id"] = user_id
    return jsonify({"message": msg("register_success"), "user": serialize_user(row)}), 201


@app.route("/api/auth/login", methods=["POST"])
def auth_login() -> Any:
    """Authenticate an existing user or administrator."""
    payload = request.get_json(silent=True) or {}
    email = str(payload.get("email", "")).strip().lower()
    password = str(payload.get("password", ""))

    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT id, full_name, email, password_hash, role, created_at FROM users WHERE email = ?",
            (email,),
        ).fetchone()

    if row is None or not check_password_hash(row["password_hash"], password):
        return jsonify({"error": msg("invalid_credentials")}), 401

    session["user_id"] = row["id"]
    return jsonify({"message": msg("login_success"), "user": serialize_user(row)})


@app.route("/api/auth/logout", methods=["POST"])
def auth_logout() -> Any:
    """Clear the active user session."""
    session.clear()
    return jsonify({"message": msg("logout_success")})


def get_enriched_stations(lang: str, force_refresh: bool = False) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    """Return seed data, localized stations enriched with live telemetry, and live snapshot."""
    seed = load_seed_data()
    air_stations = [s for s in seed["stations"] if s.get("category") == "air"]
    snapshot = fetch_live_snapshot(air_stations, force_refresh=force_refresh)

    enriched = []
    for station in seed["stations"]:
        localized = localize_record(station, lang)
        live_air = snapshot["air_by_id"].get(station["id"])
        enriched.append(merge_live_station_data(localized, live_air, lang))

    return seed, enriched, snapshot


@app.route("/api/overview", methods=["GET"])
def get_overview() -> Any:
    """Return city-wide metadata and aggregated environmental indicators for Osh."""
    lang = get_request_lang()
    force_refresh = request.args.get("refresh") == "1"
    seed, stations, snapshot = get_enriched_stations(lang, force_refresh=force_refresh)

    with get_db_connection() as conn:
        visible_reports_count = conn.execute(
            "SELECT COUNT(*) FROM citizen_reports WHERE status != 'rejected'"
        ).fetchone()[0]
        critical_reports = conn.execute(
            """
            SELECT COUNT(*) FROM citizen_reports
            WHERE status != 'rejected' AND severity IN ('unhealthy', 'critical')
            """
        ).fetchone()[0]

    avg_aqi = compute_average_score(stations, "air")
    avg_wqi = compute_average_score(stations, "water")
    active_alerts = sum(1 for s in stations if s.get("status") in CRITICAL_STATUSES)

    category_counts = {
        cat: sum(1 for s in stations if s.get("category") == cat)
        for cat in VALID_CATEGORIES
    }

    return jsonify(
        {
            "city": localize_record(seed["city"], lang),
            "live_mode": snapshot["is_live"],
            "weather": snapshot["weather"],
            "summary": {
                "total_stations": len(stations),
                "average_air_aqi": avg_aqi,
                "average_water_wqi": avg_wqi,
                "active_alerts": active_alerts,
                "citizen_reports_count": visible_reports_count,
                "critical_reports_count": critical_reports,
                "category_counts": category_counts,
            },
        }
    )


@app.route("/api/stations", methods=["GET"])
def get_stations() -> Any:
    """Return filtered monitoring stations and heatmap intensity points."""
    lang = get_request_lang()
    force_refresh = request.args.get("refresh") == "1"
    category = request.args.get("category", "all").strip().lower()
    status = request.args.get("status", "all").strip().lower()
    search = request.args.get("search", "")

    _, stations, snapshot = get_enriched_stations(lang, force_refresh=force_refresh)
    filtered = filter_stations(stations, category, status, search)
    heat_points = [
        [station["lat"], station["lng"], station.get("severity_weight", 0.5)]
        for station in filtered
    ]

    return jsonify(
        {
            "count": len(filtered),
            "live_mode": snapshot["is_live"],
            "stations": filtered,
            "heat_points": heat_points,
        }
    )


@app.route("/api/stations/<station_id>", methods=["GET"])
def get_station_detail(station_id: str) -> Any:
    """Return detailed telemetry for a single monitoring station."""
    lang = get_request_lang()
    _, stations, _ = get_enriched_stations(lang)
    station = next((s for s in stations if s["id"] == station_id), None)

    if station is None:
        return jsonify({"error": msg("station_not_found")}), 404

    return jsonify({"station": station})


@app.route("/api/reports", methods=["GET"])
def list_public_reports() -> Any:
    """List non-rejected citizen environmental reports for the public map."""
    with get_db_connection() as conn:
        rows = conn.execute(
            """
            SELECT * FROM citizen_reports
            WHERE status != 'rejected'
            ORDER BY created_at DESC
            """
        ).fetchall()

    reports = [serialize_report(row) for row in rows]
    return jsonify({"count": len(reports), "reports": reports})


@app.route("/api/reports", methods=["POST"])
@login_required
def create_report(current_user: dict[str, Any]) -> Any:
    """Create a new citizen environmental report linked to the signed-in user."""
    payload = request.get_json(silent=True) or {}
    title = str(payload.get("title", "")).strip()
    description = str(payload.get("description", "")).strip()
    category = str(payload.get("category", "")).strip().lower()
    severity = str(payload.get("severity", "moderate")).strip().lower()

    if len(title) < 4:
        return jsonify({"error": msg("invalid_title")}), 400
    if category not in VALID_CATEGORIES:
        return jsonify({"error": msg("invalid_category")}), 400
    if severity not in VALID_SEVERITIES:
        return jsonify({"error": msg("invalid_severity")}), 400

    try:
        lat = float(payload.get("lat"))
        lng = float(payload.get("lng"))
    except (TypeError, ValueError):
        return jsonify({"error": msg("invalid_coords")}), 400

    if not (OSH_LAT_BOUNDS[0] <= lat <= OSH_LAT_BOUNDS[1] and OSH_LNG_BOUNDS[0] <= lng <= OSH_LNG_BOUNDS[1]):
        return jsonify({"error": msg("coords_out_of_bounds")}), 400

    report_id = f"rep-{uuid.uuid4().hex[:6]}"
    created_at = datetime.now(OSH_TIMEZONE).isoformat(timespec="seconds")
    final_description = description or msg("default_report_desc")

    with get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO citizen_reports (
                id, user_id, author_name, title, category, severity,
                lat, lng, description, status, admin_note, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', '', ?)
            """,
            (
                report_id,
                current_user["id"],
                current_user["full_name"],
                title,
                category,
                severity,
                round(lat, 6),
                round(lng, 6),
                final_description,
                created_at,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM citizen_reports WHERE id = ?",
            (report_id,),
        ).fetchone()

    return (
        jsonify({"message": msg("report_created"), "report": serialize_report(row)}),
        201,
    )


@app.route("/api/admin/reports", methods=["GET"])
@admin_required
def admin_list_reports(current_user: dict[str, Any]) -> Any:
    """Return all citizen reports, filterable by status, category, severity, and search."""
    status_filter = request.args.get("status", "all").strip().lower()
    category_filter = request.args.get("category", "all").strip().lower()
    severity_filter = request.args.get("severity", "all").strip().lower()
    search_query = request.args.get("search", "").strip().lower()

    clauses: list[str] = []
    params: list[Any] = []

    if status_filter != "all":
        clauses.append("r.status = ?")
        params.append(status_filter)
    if category_filter != "all":
        clauses.append("r.category = ?")
        params.append(category_filter)
    if severity_filter != "all":
        clauses.append("r.severity = ?")
        params.append(severity_filter)
    if search_query:
        clauses.append("(LOWER(r.title) LIKE ? OR LOWER(r.description) LIKE ? OR LOWER(r.author_name) LIKE ?)")
        like_term = f"%{search_query}%"
        params.extend([like_term, like_term, like_term])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    with get_db_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT r.*, u.email AS author_email
            FROM citizen_reports r
            LEFT JOIN users u ON r.user_id = u.id
            {where_sql}
            ORDER BY r.created_at DESC
            """,
            params,
        ).fetchall()

        status_rows = conn.execute(
            "SELECT status, COUNT(*) AS total FROM citizen_reports GROUP BY status"
        ).fetchall()
        users_count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]

    counts = {status: 0 for status in VALID_REPORT_STATUSES}
    for row in status_rows:
        counts[row["status"]] = row["total"]

    return jsonify(
        {
            "reports": [serialize_report(row) for row in rows],
            "stats": {
                "total": sum(counts.values()),
                "open": counts["open"],
                "in_progress": counts["in_progress"],
                "resolved": counts["resolved"],
                "rejected": counts["rejected"],
                "users_count": users_count,
            },
        }
    )


@app.route("/api/admin/reports/<report_id>", methods=["PATCH", "DELETE"])
@admin_required
def admin_modify_report(report_id: str, current_user: dict[str, Any]) -> Any:
    """Update moderation status/note or delete a citizen report."""
    with get_db_connection() as conn:
        existing = conn.execute(
            "SELECT * FROM citizen_reports WHERE id = ?",
            (report_id,),
        ).fetchone()

        if existing is None:
            return jsonify({"error": msg("report_not_found")}), 404

        if request.method == "DELETE":
            conn.execute("DELETE FROM citizen_reports WHERE id = ?", (report_id,))
            conn.commit()
            return jsonify({"message": msg("report_deleted")})

        payload = request.get_json(silent=True) or {}
        new_status = str(payload.get("status", existing["status"])).strip().lower()
        new_note = str(payload.get("admin_note", existing["admin_note"])).strip()

        if new_status not in VALID_REPORT_STATUSES:
            return jsonify({"error": msg("invalid_status")}), 400

        conn.execute(
            """
            UPDATE citizen_reports
            SET status = ?, admin_note = ?
            WHERE id = ?
            """,
            (new_status, new_note, report_id),
        )
        conn.commit()

        updated = conn.execute(
            """
            SELECT r.*, u.email AS author_email
            FROM citizen_reports r
            LEFT JOIN users u ON r.user_id = u.id
            WHERE r.id = ?
            """,
            (report_id,),
        ).fetchone()

    return jsonify({"message": msg("report_updated"), "report": serialize_report(updated)})


@app.route("/api/admin/users", methods=["GET"])
@admin_required
def admin_list_users(current_user: dict[str, Any]) -> Any:
    """Return registered users and their submitted report counts."""
    with get_db_connection() as conn:
        rows = conn.execute(
            """
            SELECT u.id, u.full_name, u.email, u.role, u.created_at,
                   COUNT(r.id) AS reports_count
            FROM users u
            LEFT JOIN citizen_reports r ON r.user_id = u.id
            GROUP BY u.id
            ORDER BY u.created_at DESC
            """
        ).fetchall()

    users = [
        {
            "id": row["id"],
            "full_name": row["full_name"],
            "email": row["email"],
            "role": row["role"],
            "created_at": row["created_at"],
            "reports_count": row["reports_count"],
        }
        for row in rows
    ]
    return jsonify({"count": len(users), "users": users})


init_db()

if __name__ == "__main__":
    app.run(debug=True, host="127.0.0.1", port=5000)
