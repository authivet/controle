from __future__ import annotations

import io
import math
import os
import sqlite3
import sys
import textwrap
import threading
import uuid
import webbrowser
from datetime import datetime
from pathlib import Path

from flask import Flask, Response, jsonify, render_template, request, send_file, send_from_directory
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else RESOURCE_DIR
BASE_DIR = RESOURCE_DIR
DATA_DIR = Path(os.environ.get("ATELIER_DATA_DIR", APP_DIR / "data"))
UPLOAD_DIR = DATA_DIR / "uploads"
DATABASE = DATA_DIR / "atelier.db"

ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}
PRIORITIES = ("critique", "haute", "normale", "basse")
DEFECT_STATUSES = ("serviceable", "repairable", "out_of_tolerance")
INSPECTION_TYPES = ("fan", "general")
INSPECTION_VIEWS = {
    "fan": ("front", "rear"),
    "general": ("left", "right"),
}
INSPECTION_VIEW_LABELS = {
    ("fan", "front"): "Fan blades · Front view",
    ("fan", "rear"): "Fan blades · Rear view",
    ("general", "left"): "Inspection générale · Left side",
    ("general", "right"): "Inspection générale · Right side",
}
MOVEMENT_STATUSES = ("planifie", "present", "sorti")
SETTING_CATEGORIES = ("defect_types", "engine_models", "workshop_zones", "workshop_statuses")
PREFERENCE_KEYS = ("workshop_name", "default_priority", "inspection_note")

PRIORITY_LABELS = {
    "critique": "Critique",
    "haute": "Haute",
    "normale": "Normale",
    "basse": "Basse",
}

DEFECT_STATUS_LABELS = {
    "serviceable": "Serviceable",
    "repairable": "Repairable",
    "out_of_tolerance": "Defect out of tolerance",
}

PRIORITY_ORDER_SQL = """
    CASE priority
        WHEN 'critique' THEN 1
        WHEN 'haute' THEN 2
        WHEN 'normale' THEN 3
        ELSE 4
    END
"""


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(
        __name__,
        static_folder=str(RESOURCE_DIR / "static"),
        template_folder=str(RESOURCE_DIR / "templates"),
    )
    app.config.update(
        DATABASE=str(DATABASE),
        UPLOAD_DIR=str(UPLOAD_DIR),
        MAX_CONTENT_LENGTH=8 * 1024 * 1024,
    )

    if test_config:
        app.config.update(test_config)

    Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)
    Path(app.config["UPLOAD_DIR"]).mkdir(parents=True, exist_ok=True)
    if hasattr(app, "teardown_appcontext"):
        app.teardown_appcontext(close_db)

    with app.app_context():
        init_db()

    @app.before_request
    def require_online_password():
        username = os.environ.get("ATELIER_USERNAME", "").strip()
        password = os.environ.get("ATELIER_PASSWORD", "").strip()
        if not username or not password or request.path == "/health":
            return None
        authorization = request.authorization
        if authorization and authorization.username == username and authorization.password == password:
            return None
        return Response(
            "Authentification requise.",
            401,
            {"WWW-Authenticate": 'Basic realm="Atelier PW1500G"'},
        )

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/health")
    def health():
        return jsonify({"status": "ok", "application": "atelier-pw1500g"})

    @app.get("/api/engines")
    def list_engines():
        rows = get_db().execute(
            f"""
            SELECT
                e.*,
                COUNT(d.id) AS defect_count,
                COALESCE(SUM(CASE WHEN d.defect_status = 'out_of_tolerance' THEN 1 ELSE 0 END), 0)
                    AS critical_defect_count
            FROM engines e
            LEFT JOIN defects d ON d.engine_id = e.id
            GROUP BY e.id
            ORDER BY {PRIORITY_ORDER_SQL}, e.updated_at DESC, e.id ASC
            """
        ).fetchall()
        return jsonify([dict(row) for row in rows])

    @app.get("/api/engines/<int:engine_id>")
    def get_engine(engine_id: int):
        engine = fetch_engine(engine_id)
        if not engine:
            return jsonify({"error": "Moteur introuvable."}), 404
        return jsonify(engine)

    @app.post("/api/engines")
    def create_engine():
        try:
            payload = validate_engine_payload(request.get_json(silent=True) or {})
        except ValueError as error:
            return jsonify({"error": str(error)}), 400

        db = get_db()
        try:
            cursor = db.execute(
                """
                INSERT INTO engines (
                    serial_number, manufacturer, model, work_order, customer, workshop_zone,
                    status, priority, received_at, movement_status, planned_exit_at, notes, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    payload["serial_number"],
                    payload["manufacturer"],
                    payload["model"],
                    payload["work_order"],
                    payload["customer"],
                    payload["workshop_zone"],
                    payload["status"],
                    payload["priority"],
                    payload["received_at"],
                    payload["movement_status"],
                    payload["planned_exit_at"],
                    payload["notes"],
                    now_iso(),
                ),
            )
            db.commit()
        except sqlite3.IntegrityError:
            return jsonify({"error": "Ce numéro de série existe déjà."}), 409
        return jsonify(fetch_engine(cursor.lastrowid)), 201

    @app.put("/api/engines/<int:engine_id>")
    def update_engine(engine_id: int):
        if not fetch_engine(engine_id):
            return jsonify({"error": "Moteur introuvable."}), 404

        try:
            payload = validate_engine_payload(request.get_json(silent=True) or {})
        except ValueError as error:
            return jsonify({"error": str(error)}), 400

        db = get_db()
        try:
            db.execute(
                """
                UPDATE engines
                SET serial_number = ?, manufacturer = ?, model = ?, work_order = ?, customer = ?,
                    workshop_zone = ?, status = ?, priority = ?, received_at = ?,
                    movement_status = ?, planned_exit_at = ?, notes = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    payload["serial_number"],
                    payload["manufacturer"],
                    payload["model"],
                    payload["work_order"],
                    payload["customer"],
                    payload["workshop_zone"],
                    payload["status"],
                    payload["priority"],
                    payload["received_at"],
                    payload["movement_status"],
                    payload["planned_exit_at"],
                    payload["notes"],
                    now_iso(),
                    engine_id,
                ),
            )
            db.commit()
        except sqlite3.IntegrityError:
            return jsonify({"error": "Ce numéro de série existe déjà."}), 409
        return jsonify(fetch_engine(engine_id))

    @app.delete("/api/engines/<int:engine_id>")
    def delete_engine(engine_id: int):
        db = get_db()
        photos = db.execute(
            "SELECT photo_filename FROM defects WHERE engine_id = ? AND photo_filename IS NOT NULL",
            (engine_id,),
        ).fetchall()
        cursor = db.execute("DELETE FROM defects WHERE engine_id = ?", (engine_id,))
        engine_cursor = db.execute("DELETE FROM engines WHERE id = ?", (engine_id,))
        db.commit()
        if not engine_cursor.rowcount:
            return jsonify({"error": "Moteur introuvable."}), 404

        for photo in photos:
            (Path(app.config["UPLOAD_DIR"]) / photo["photo_filename"]).unlink(missing_ok=True)
        return "", 204

    @app.patch("/api/engines/<int:engine_id>/priority")
    def update_priority(engine_id: int):
        priority = str((request.get_json(silent=True) or {}).get("priority", "")).lower()
        if priority not in PRIORITIES:
            return jsonify({"error": "Priorité invalide."}), 400

        db = get_db()
        cursor = db.execute(
            "UPDATE engines SET priority = ?, updated_at = ? WHERE id = ?",
            (priority, now_iso(), engine_id),
        )
        db.commit()
        if not cursor.rowcount:
            return jsonify({"error": "Moteur introuvable."}), 404
        return jsonify(fetch_engine(engine_id))

    @app.get("/api/defects")
    def list_defects():
        rows = get_db().execute(
            """
            SELECT d.*, e.serial_number, e.model
            FROM defects d
            JOIN engines e ON e.id = d.engine_id
            ORDER BY d.created_at DESC, d.id DESC
            """
        ).fetchall()
        return jsonify([defect_to_dict(row) for row in rows])

    @app.post("/api/engines/<int:engine_id>/defects")
    def create_defect(engine_id: int):
        if not fetch_engine(engine_id):
            return jsonify({"error": "Moteur introuvable."}), 404

        form = request.form
        required_fields = ("location", "defect_type", "defect_status", "x", "y")
        missing = [field for field in required_fields if not str(form.get(field, "")).strip()]
        if missing:
            return jsonify({"error": "Veuillez renseigner les champs obligatoires."}), 400

        defect_status = form["defect_status"].strip().lower()
        if defect_status not in DEFECT_STATUSES:
            return jsonify({"error": "Statut du défaut invalide."}), 400

        try:
            x, y, blade_number = parse_defect_position(form)
            inspection_type, view_side = parse_defect_view(form)
        except ValueError:
            return jsonify({"error": "Position du défaut invalide."}), 400

        try:
            photo_filename = save_photo(request.files.get("photo"))
        except ValueError as error:
            return jsonify({"error": str(error)}), 400
        created_at = now_iso()
        db = get_db()
        cursor = db.execute(
            """
            INSERT INTO defects (
                engine_id, location, defect_type, severity, defect_status, observation,
                photo_filename, comment, x, y, blade_number, inspection_type, view_side, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                engine_id,
                form["location"].strip(),
                form["defect_type"].strip(),
                defect_status,
                defect_status,
                form.get("observation", "").strip(),
                photo_filename,
                form.get("comment", "").strip(),
                x,
                y,
                blade_number,
                inspection_type,
                view_side,
                created_at,
            ),
        )
        db.execute(
            "UPDATE engines SET updated_at = ? WHERE id = ?",
            (created_at, engine_id),
        )
        db.commit()
        row = db.execute(
            """
            SELECT d.*, e.serial_number, e.model
            FROM defects d
            JOIN engines e ON e.id = d.engine_id
            WHERE d.id = ?
            """,
            (cursor.lastrowid,),
        ).fetchone()
        return jsonify(defect_to_dict(row)), 201

    @app.put("/api/defects/<int:defect_id>")
    def update_defect(defect_id: int):
        db = get_db()
        current = db.execute("SELECT * FROM defects WHERE id = ?", (defect_id,)).fetchone()
        if not current:
            return jsonify({"error": "Défaut introuvable."}), 404

        form = request.form
        required_fields = ("location", "defect_type", "defect_status", "x", "y")
        missing = [field for field in required_fields if not str(form.get(field, "")).strip()]
        if missing:
            return jsonify({"error": "Veuillez renseigner les champs obligatoires."}), 400

        defect_status = form["defect_status"].strip().lower()
        if defect_status not in DEFECT_STATUSES:
            return jsonify({"error": "Statut du défaut invalide."}), 400

        try:
            x, y, blade_number = parse_defect_position(form)
            inspection_type, view_side = parse_defect_view(form)
            new_photo = save_photo(request.files.get("photo"))
        except ValueError as error:
            return jsonify({"error": str(error)}), 400

        photo_filename = new_photo or current["photo_filename"]
        updated_at = now_iso()
        db.execute(
            """
            UPDATE defects
            SET location = ?, defect_type = ?, severity = ?, defect_status = ?, observation = ?,
                photo_filename = ?, comment = ?, x = ?, y = ?, blade_number = ?,
                inspection_type = ?, view_side = ?
            WHERE id = ?
            """,
            (
                form["location"].strip(),
                form["defect_type"].strip(),
                defect_status,
                defect_status,
                form.get("observation", "").strip(),
                photo_filename,
                form.get("comment", "").strip(),
                x,
                y,
                blade_number,
                inspection_type,
                view_side,
                defect_id,
            ),
        )
        db.execute(
            "UPDATE engines SET updated_at = ? WHERE id = ?",
            (updated_at, current["engine_id"]),
        )
        db.commit()

        if new_photo and current["photo_filename"]:
            (Path(app.config["UPLOAD_DIR"]) / current["photo_filename"]).unlink(missing_ok=True)

        row = db.execute(
            """
            SELECT d.*, e.serial_number, e.model
            FROM defects d
            JOIN engines e ON e.id = d.engine_id
            WHERE d.id = ?
            """,
            (defect_id,),
        ).fetchone()
        return jsonify(defect_to_dict(row))

    @app.patch("/api/defects/<int:defect_id>/position")
    def update_defect_position(defect_id: int):
        db = get_db()
        current = db.execute("SELECT engine_id FROM defects WHERE id = ?", (defect_id,)).fetchone()
        if not current:
            return jsonify({"error": "Défaut introuvable."}), 404

        try:
            x, y, blade_number = parse_defect_position(request.get_json(silent=True) or {})
        except ValueError:
            return jsonify({"error": "Position du défaut invalide."}), 400

        db.execute(
            "UPDATE defects SET x = ?, y = ?, blade_number = ? WHERE id = ?",
            (x, y, blade_number, defect_id),
        )
        db.execute(
            "UPDATE engines SET updated_at = ? WHERE id = ?",
            (now_iso(), current["engine_id"]),
        )
        db.commit()
        row = db.execute("SELECT * FROM defects WHERE id = ?", (defect_id,)).fetchone()
        return jsonify(defect_to_dict(row))

    @app.delete("/api/defects/<int:defect_id>")
    def delete_defect(defect_id: int):
        db = get_db()
        row = db.execute(
            "SELECT engine_id, photo_filename FROM defects WHERE id = ?",
            (defect_id,),
        ).fetchone()
        if not row:
            return jsonify({"error": "Défaut introuvable."}), 404

        db.execute("DELETE FROM defects WHERE id = ?", (defect_id,))
        db.execute(
            "UPDATE engines SET updated_at = ? WHERE id = ?",
            (now_iso(), row["engine_id"]),
        )
        db.commit()

        if row["photo_filename"]:
            photo_path = Path(app.config["UPLOAD_DIR"]) / row["photo_filename"]
            photo_path.unlink(missing_ok=True)

        return "", 204

    @app.get("/uploads/<path:filename>")
    def uploaded_file(filename: str):
        return send_from_directory(app.config["UPLOAD_DIR"], filename)

    @app.get("/api/settings")
    def get_settings():
        return jsonify(fetch_settings())

    @app.post("/api/settings/items")
    def create_setting_item():
        payload = request.get_json(silent=True) or {}
        category = str(payload.get("category", "")).strip()
        label = str(payload.get("label", "")).strip()
        if category not in SETTING_CATEGORIES:
            return jsonify({"error": "Catégorie de configuration invalide."}), 400
        if not label:
            return jsonify({"error": "Le libellé est obligatoire."}), 400
        if category == "engine_models" and label != "PW1500G":
            return jsonify({"error": "Seul le modèle PW1500G est pris en charge."}), 400

        db = get_db()
        try:
            cursor = db.execute(
                "INSERT INTO setting_items (category, label, created_at) VALUES (?, ?, ?)",
                (category, label, now_iso()),
            )
            db.commit()
        except sqlite3.IntegrityError:
            return jsonify({"error": "Cette valeur existe déjà."}), 409

        row = db.execute("SELECT * FROM setting_items WHERE id = ?", (cursor.lastrowid,)).fetchone()
        return jsonify(dict(row)), 201

    @app.delete("/api/settings/items/<int:item_id>")
    def delete_setting_item(item_id: int):
        db = get_db()
        item = db.execute("SELECT category, label FROM setting_items WHERE id = ?", (item_id,)).fetchone()
        if item and item["category"] == "engine_models" and item["label"] == "PW1500G":
            return jsonify({"error": "Le modèle PW1500G doit rester disponible."}), 400
        cursor = db.execute("DELETE FROM setting_items WHERE id = ?", (item_id,))
        db.commit()
        if not cursor.rowcount:
            return jsonify({"error": "Paramètre introuvable."}), 404
        return "", 204

    @app.put("/api/settings/preferences")
    def update_preferences():
        payload = request.get_json(silent=True) or {}
        db = get_db()
        for key in PREFERENCE_KEYS:
            if key not in payload:
                continue
            value = str(payload[key]).strip()
            if key == "default_priority" and value not in PRIORITIES:
                return jsonify({"error": "Priorité par défaut invalide."}), 400
            db.execute(
                """
                INSERT INTO app_preferences (key, value)
                VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )
        db.commit()
        return jsonify(fetch_settings())

    @app.get("/api/engines/<int:engine_id>/report.pdf")
    def engine_report(engine_id: int):
        engine = fetch_engine(engine_id)
        if not engine:
            return jsonify({"error": "Moteur introuvable."}), 404

        pdf = create_engine_pdf(engine)
        filename = f"rapport-{engine['serial_number']}.pdf"
        return send_file(
            pdf,
            mimetype="application/pdf",
            as_attachment=True,
            download_name=filename,
        )

    @app.errorhandler(413)
    def file_too_large(_error):
        return jsonify({"error": "La photo dépasse la taille maximale de 8 Mo."}), 413

    return app


def get_db() -> sqlite3.Connection:
    from flask import current_app, g

    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
    return g.db


def close_db(_error=None) -> None:
    from flask import g

    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db() -> None:
    from flask import current_app

    db = get_db()
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS engines (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            serial_number TEXT NOT NULL UNIQUE,
            model TEXT NOT NULL,
            work_order TEXT NOT NULL,
            customer TEXT NOT NULL,
            workshop_zone TEXT NOT NULL,
            status TEXT NOT NULL,
            priority TEXT NOT NULL DEFAULT 'normale',
            received_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS defects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            engine_id INTEGER NOT NULL,
            location TEXT NOT NULL,
            defect_type TEXT NOT NULL,
            severity TEXT NOT NULL,
            defect_status TEXT NOT NULL DEFAULT '',
            observation TEXT NOT NULL DEFAULT '',
            photo_filename TEXT,
            comment TEXT NOT NULL DEFAULT '',
            x REAL NOT NULL,
            y REAL NOT NULL,
            blade_number INTEGER NOT NULL,
            inspection_type TEXT NOT NULL DEFAULT 'fan',
            view_side TEXT NOT NULL DEFAULT 'front',
            created_at TEXT NOT NULL,
            FOREIGN KEY (engine_id) REFERENCES engines(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS setting_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT NOT NULL,
            label TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(category, label)
        );

        CREATE TABLE IF NOT EXISTS app_preferences (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """
    )
    ensure_column(db, "engines", "manufacturer", "TEXT NOT NULL DEFAULT 'Pratt & Whitney'")
    ensure_column(db, "engines", "movement_status", "TEXT NOT NULL DEFAULT 'present'")
    ensure_column(db, "engines", "planned_exit_at", "TEXT NOT NULL DEFAULT ''")
    ensure_column(db, "engines", "notes", "TEXT NOT NULL DEFAULT ''")
    ensure_column(db, "defects", "defect_status", "TEXT NOT NULL DEFAULT ''")
    ensure_column(db, "defects", "inspection_type", "TEXT NOT NULL DEFAULT 'fan'")
    ensure_column(db, "defects", "view_side", "TEXT NOT NULL DEFAULT 'front'")
    db.execute(
        """
        UPDATE defects
        SET defect_status = CASE severity
            WHEN 'mineure' THEN 'serviceable'
            WHEN 'moderee' THEN 'repairable'
            WHEN 'majeure' THEN 'repairable'
            WHEN 'critique' THEN 'out_of_tolerance'
            ELSE 'serviceable'
        END
        WHERE defect_status = ''
        """
    )
    db.commit()
    db.execute("UPDATE engines SET model = 'PW1500G' WHERE model <> 'PW1500G'")
    db.execute("DELETE FROM setting_items WHERE category = 'engine_models' AND label <> 'PW1500G'")
    db.execute(
        "INSERT OR IGNORE INTO setting_items (category, label, created_at) VALUES ('engine_models', 'PW1500G', ?)",
        (now_iso(),),
    )
    db.commit()

    count = db.execute("SELECT COUNT(*) AS count FROM engines").fetchone()["count"]
    if count == 0 and not current_app.config.get("SKIP_SEED"):
        timestamp = now_iso()
        db.executemany(
            """
            INSERT INTO engines (
                serial_number, manufacturer, model, work_order, customer, workshop_zone, status,
                priority, received_at, movement_status, planned_exit_at, notes, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    "PW-24-0817",
                    "Pratt & Whitney",
                    "PW1500G",
                    "OT-2026-1842",
                    "Aero Atlantic",
                    "Baie A-03",
                    "Inspection fan",
                    "critique",
                    "2026-05-28",
                    "present",
                    "2026-06-04",
                    "Inspection prioritaire",
                    timestamp,
                ),
                (
                    "PW-24-0749",
                    "Pratt & Whitney",
                    "PW1500G",
                    "OT-2026-1811",
                    "North Horizon",
                    "Baie B-01",
                    "Contrôle visuel",
                    "haute",
                    "2026-05-27",
                    "present",
                    "",
                    "",
                    timestamp,
                ),
                (
                    "PW-24-0692",
                    "Pratt & Whitney",
                    "PW1500G",
                    "OT-2026-1768",
                    "Lumière Air",
                    "Baie A-02",
                    "En attente",
                    "normale",
                    "2026-05-25",
                    "planifie",
                    "",
                    "",
                    timestamp,
                ),
                (
                    "PW-24-0631",
                    "Pratt & Whitney",
                    "PW1500G",
                    "OT-2026-1735",
                    "Skybridge",
                    "Baie C-04",
                    "Contrôle final",
                    "basse",
                    "2026-05-22",
                    "sorti",
                    "2026-05-30",
                    "",
                    timestamp,
                ),
            ],
        )
        db.commit()

    seed_settings(db)


def ensure_column(db: sqlite3.Connection, table: str, column: str, declaration: str) -> None:
    columns = {row["name"] for row in db.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in columns:
        try:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")
        except sqlite3.OperationalError as error:
            if "duplicate column name" not in str(error).lower():
                raise
        db.commit()


def seed_settings(db: sqlite3.Connection) -> None:
    defaults = {
        "defect_types": ("Impact", "Fissure", "Érosion", "Déformation", "Rayure", "Corrosion", "Autre"),
        "engine_models": ("PW1500G",),
        "workshop_zones": ("Baie A-01", "Baie A-02", "Baie A-03", "Baie B-01", "Baie C-04"),
        "workshop_statuses": ("En attente", "Contrôle visuel", "Inspection fan", "Contrôle final"),
    }
    for category, labels in defaults.items():
        db.executemany(
            "INSERT OR IGNORE INTO setting_items (category, label, created_at) VALUES (?, ?, ?)",
            [(category, label, now_iso()) for label in labels],
        )

    db.executemany(
        "INSERT OR IGNORE INTO app_preferences (key, value) VALUES (?, ?)",
        [
            ("workshop_name", "Atelier moteurs Pratt & Whitney"),
            ("default_priority", "normale"),
            ("inspection_note", "Positionnez les défauts au plus près de la zone constatée."),
        ],
    )
    db.commit()


def validate_engine_payload(payload: dict) -> dict:
    required = (
        "serial_number",
        "manufacturer",
        "model",
        "work_order",
        "customer",
        "workshop_zone",
        "status",
        "priority",
        "received_at",
        "movement_status",
    )
    cleaned = {key: str(payload.get(key, "")).strip() for key in required}
    if any(not cleaned[key] for key in required):
        raise ValueError("Veuillez renseigner tous les champs obligatoires.")
    if cleaned["priority"] not in PRIORITIES:
        raise ValueError("Priorité invalide.")
    if cleaned["movement_status"] not in MOVEMENT_STATUSES:
        raise ValueError("État d'entrée / sortie invalide.")
    if cleaned["model"] != "PW1500G":
        raise ValueError("Seul le modèle PW1500G est pris en charge.")
    cleaned["planned_exit_at"] = str(payload.get("planned_exit_at", "")).strip()
    cleaned["notes"] = str(payload.get("notes", "")).strip()
    return cleaned


def fetch_settings() -> dict:
    db = get_db()
    rows = db.execute("SELECT * FROM setting_items ORDER BY category, label COLLATE NOCASE").fetchall()
    items = {category: [] for category in SETTING_CATEGORIES}
    for row in rows:
        items[row["category"]].append(dict(row))
    preferences = {
        row["key"]: row["value"]
        for row in db.execute("SELECT key, value FROM app_preferences ORDER BY key").fetchall()
    }
    return {"items": items, "preferences": preferences}


def fetch_engine(engine_id: int) -> dict | None:
    db = get_db()
    row = db.execute(
        """
        SELECT
            e.*,
            COUNT(d.id) AS defect_count,
            COALESCE(SUM(CASE WHEN d.defect_status = 'out_of_tolerance' THEN 1 ELSE 0 END), 0)
                AS critical_defect_count
        FROM engines e
        LEFT JOIN defects d ON d.engine_id = e.id
        WHERE e.id = ?
        GROUP BY e.id
        """,
        (engine_id,),
    ).fetchone()
    if not row:
        return None

    engine = dict(row)
    defects = db.execute(
        "SELECT * FROM defects WHERE engine_id = ? ORDER BY created_at DESC, id DESC",
        (engine_id,),
    ).fetchall()
    engine["defects"] = [defect_to_dict(defect) for defect in defects]
    return engine


def defect_to_dict(row: sqlite3.Row) -> dict:
    defect = dict(row)
    defect["photo_url"] = (
        f"/uploads/{defect['photo_filename']}" if defect.get("photo_filename") else None
    )
    return defect


def parse_defect_position(values) -> tuple[float, float, int]:
    try:
        x = min(max(float(values["x"]), 0), 1)
        y = min(max(float(values["y"]), 0), 1)
        blade_number = int(values.get("blade_number", 0)) or nearest_blade(x, y)
    except (KeyError, TypeError, ValueError):
        raise ValueError("Position du défaut invalide.") from None
    return x, y, blade_number


def parse_defect_view(values) -> tuple[str, str]:
    inspection_type = str(values.get("inspection_type", "fan")).strip().lower()
    view_side = str(values.get("view_side", "front")).strip().lower()
    if inspection_type not in INSPECTION_TYPES or view_side not in INSPECTION_VIEWS[inspection_type]:
        raise ValueError("Vue d'inspection invalide.")
    return inspection_type, view_side


def save_photo(photo) -> str | None:
    from flask import current_app

    if not photo or not photo.filename:
        return None

    extension = Path(photo.filename).suffix.lower().lstrip(".")
    if extension not in ALLOWED_EXTENSIONS:
        raise ValueError("Format de photo non pris en charge.")

    filename = f"{uuid.uuid4().hex}.{extension}"
    photo.save(Path(current_app.config["UPLOAD_DIR"]) / filename)
    return filename


def nearest_blade(x: float, y: float) -> int:
    angle = math.degrees(math.atan2(y - 0.5, x - 0.5))
    return (round((angle + 90) / 20) % 18) + 1


def now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def create_engine_pdf(engine: dict) -> io.BytesIO:
    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=16 * mm,
        leftMargin=16 * mm,
        topMargin=15 * mm,
        bottomMargin=15 * mm,
    )

    styles = getSampleStyleSheet()
    styles.add(
        ParagraphStyle(
            name="ReportTitle",
            parent=styles["Title"],
            fontName="Helvetica-Bold",
            fontSize=19,
            leading=22,
            textColor=colors.HexColor("#10243E"),
            alignment=TA_LEFT,
            spaceAfter=5 * mm,
        )
    )
    styles.add(
        ParagraphStyle(
            name="SectionTitle",
            parent=styles["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=11,
            leading=14,
            textColor=colors.HexColor("#176A75"),
            spaceBefore=4 * mm,
            spaceAfter=2 * mm,
        )
    )
    styles.add(
        ParagraphStyle(
            name="Small",
            parent=styles["BodyText"],
            fontSize=7.5,
            leading=9,
        )
    )
    styles.add(
        ParagraphStyle(
            name="Cell",
            parent=styles["BodyText"],
            fontSize=7,
            leading=8,
        )
    )
    styles.add(
        ParagraphStyle(
            name="CenterSmall",
            parent=styles["Small"],
            alignment=TA_CENTER,
        )
    )

    info_rows = [
        ["N° de série", engine["serial_number"], "Modèle", engine["model"]],
        ["Ordre de travail", engine["work_order"], "Client", engine["customer"]],
        ["Zone atelier", engine["workshop_zone"], "Statut", engine["status"]],
        [
            "Priorité",
            PRIORITY_LABELS.get(engine["priority"], engine["priority"]),
            "Réception",
            engine["received_at"],
        ],
    ]

    fan_front = defects_for_view(engine["defects"], "fan", "front")
    fan_rear = defects_for_view(engine["defects"], "fan", "rear")
    general_left = defects_for_view(engine["defects"], "general", "left")
    general_right = defects_for_view(engine["defects"], "general", "right")

    story = [
        Paragraph("Rapport de contrôle moteur", styles["ReportTitle"]),
        Paragraph(
            f"Généré le {datetime.now().strftime('%d/%m/%Y à %H:%M')} · "
            "Suivi atelier Pratt &amp; Whitney",
            styles["Small"],
        ),
        Spacer(1, 4 * mm),
        Paragraph("Informations moteur", styles["SectionTitle"]),
        styled_table(info_rows, [32 * mm, 53 * mm, 32 * mm, 53 * mm]),
        Spacer(1, 5 * mm),
        Paragraph("Fan blades · Vues annotées", styles["SectionTitle"]),
        Table(
            [
                [
                    Paragraph("<b>Front view</b>", styles["CenterSmall"]),
                    Paragraph("<b>Rear view</b>", styles["CenterSmall"]),
                ],
                [
                    FanDrawing(fan_front, width=82 * mm, height=72 * mm),
                    FanDrawing(fan_rear, width=82 * mm, height=72 * mm, rear=True),
                ],
            ],
            colWidths=[85 * mm, 85 * mm],
        ),
        Spacer(1, 3 * mm),
        Paragraph(
            f"{len(engine['defects'])} défaut(s) enregistré(s) sur ce moteur.",
            styles["Small"],
        ),
        PageBreak(),
        Paragraph("Inspection générale PW1500G", styles["ReportTitle"]),
        Paragraph("Left side", styles["SectionTitle"]),
        ProfileDrawing(
            general_left,
            width=170 * mm,
            height=87 * mm,
            image_path=BASE_DIR / "static" / "assets" / "pw1500g-left-side.png",
        ),
        Spacer(1, 3 * mm),
        Paragraph("Right side", styles["SectionTitle"]),
        ProfileDrawing(
            general_right,
            width=170 * mm,
            height=87 * mm,
            image_path=BASE_DIR / "static" / "assets" / "pw1500g-right-side.png",
        ),
        PageBreak(),
        Paragraph("Liste des défauts", styles["ReportTitle"]),
    ]

    if not engine["defects"]:
        story.append(Paragraph("Aucun défaut enregistré.", styles["BodyText"]))
    else:
        rows = [
            [
                Paragraph("<b>N°</b>", styles["Cell"]),
                Paragraph("<b>Vue / ailette</b>", styles["Cell"]),
                Paragraph("<b>Localisation</b>", styles["Cell"]),
                Paragraph("<b>Type</b>", styles["Cell"]),
                Paragraph("<b>Statut du défaut</b>", styles["Cell"]),
                Paragraph("<b>Observation / commentaire</b>", styles["Cell"]),
            ]
        ]
        for index, defect in enumerate(engine["defects"], start=1):
            notes = "<br/>".join(
                [
                    escape_pdf_text(defect.get("observation", "")),
                    escape_pdf_text(defect.get("comment", "")),
                ]
            ).strip("<br/>")
            rows.append(
                [
                    Paragraph(str(index), styles["Cell"]),
                    Paragraph(escape_pdf_text(defect_pdf_view_label(defect)), styles["Cell"]),
                    Paragraph(escape_pdf_text(defect["location"]), styles["Cell"]),
                    Paragraph(escape_pdf_text(defect["defect_type"]), styles["Cell"]),
                    Paragraph(
                        escape_pdf_text(
                            DEFECT_STATUS_LABELS.get(defect["defect_status"], defect["defect_status"])
                        ),
                        styles["Cell"],
                    ),
                    Paragraph(notes or "—", styles["Cell"]),
                ]
            )

        table = Table(
            rows,
            colWidths=[10 * mm, 30 * mm, 25 * mm, 23 * mm, 25 * mm, 57 * mm],
            repeatRows=1,
        )
        table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#10243E")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#C9D4DD")),
                    ("BACKGROUND", (0, 1), (-1, -1), colors.HexColor("#F7FAFC")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        story.append(table)

    document.build(story, onFirstPage=draw_page_frame, onLaterPages=draw_page_frame)
    buffer.seek(0)
    return buffer


def styled_table(rows: list[list[str]], widths: list[float]) -> Table:
    table = Table(rows, colWidths=widths)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F5F8FA")),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#D5DFE7")),
                ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8.2),
                ("TEXTCOLOR", (0, 0), (-1, -1), colors.HexColor("#243A53")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    return table


def escape_pdf_text(value: str) -> str:
    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\n", "<br/>")
    )


def defects_for_view(defects: list[dict], inspection_type: str, view_side: str) -> list[dict]:
    return [
        defect
        for defect in defects
        if defect.get("inspection_type", "fan") == inspection_type
        and defect.get("view_side", "front") == view_side
    ]


def defect_pdf_view_label(defect: dict) -> str:
    inspection_type = defect.get("inspection_type", "fan")
    view_side = defect.get("view_side", "front")
    label = INSPECTION_VIEW_LABELS.get((inspection_type, view_side), "Fan blades · Front view")
    if inspection_type == "fan":
        return f"{label} · ailette {defect['blade_number']}"
    return label


def draw_page_frame(canvas, document) -> None:
    canvas.saveState()
    width, height = A4
    canvas.setFillColor(colors.HexColor("#10243E"))
    canvas.rect(0, height - 8 * mm, width, 8 * mm, stroke=0, fill=1)
    canvas.setFont("Helvetica", 7.5)
    canvas.setFillColor(colors.HexColor("#6F7F8F"))
    canvas.drawRightString(width - 16 * mm, 8 * mm, f"Page {document.page}")
    canvas.drawString(16 * mm, 8 * mm, "Document de suivi atelier · Usage interne")
    canvas.restoreState()


from reportlab.graphics.shapes import Circle, Drawing, Image as DrawingImage, Polygon, String


class FanDrawing(Drawing):
    def __init__(self, defects: list[dict], width: float, height: float, rear: bool = False):
        super().__init__(width, height)
        center_x = width / 2
        center_y = height / 2
        radius = min(width, height) * 0.43

        self.add(Circle(center_x, center_y, radius + 8, fillColor=colors.HexColor("#F3F7F9"), strokeColor=colors.HexColor("#A4B7C2"), strokeWidth=1.2))

        for index in range(18):
            direction = -1 if rear else 1
            angle = math.radians(direction * index * 20 - 90)
            next_angle = math.radians(direction * index * 20 - 76)
            inner_radius = radius * 0.32
            outer_radius = radius * 0.94
            blade_points = [
                center_x + math.cos(angle) * inner_radius,
                center_y + math.sin(angle) * inner_radius,
                center_x + math.cos(angle - 0.035) * outer_radius,
                center_y + math.sin(angle - 0.035) * outer_radius,
                center_x + math.cos(next_angle) * outer_radius,
                center_y + math.sin(next_angle) * outer_radius,
                center_x + math.cos(next_angle - 0.08) * inner_radius,
                center_y + math.sin(next_angle - 0.08) * inner_radius,
            ]
            self.add(
                Polygon(
                    blade_points,
                    fillColor=colors.HexColor("#B9CED4"),
                    strokeColor=colors.HexColor("#6E939C"),
                    strokeWidth=0.55,
                )
            )

            label_radius = radius * 1.1
            label_angle = math.radians(direction * index * 20 - 83)
            self.add(
                String(
                    center_x + math.cos(label_angle) * label_radius - 3,
                    center_y + math.sin(label_angle) * label_radius - 2,
                    str(index + 1),
                    fontName="Helvetica",
                    fontSize=5.5,
                    fillColor=colors.HexColor("#49636F"),
                )
            )

        self.add(Circle(center_x, center_y, radius * 0.31, fillColor=colors.HexColor("#294A5C"), strokeColor=colors.HexColor("#10243E"), strokeWidth=1))
        self.add(Circle(center_x, center_y, radius * 0.16, fillColor=colors.HexColor("#D8E5E8"), strokeColor=colors.HexColor("#87A7AF"), strokeWidth=0.8))

        status_colors = {
            "serviceable": "#2F8B68",
            "repairable": "#E37B2E",
            "out_of_tolerance": "#8D1B2C",
        }
        for index, defect in enumerate(defects, start=1):
            x = center_x - radius - 8 + float(defect["x"]) * (2 * radius + 16)
            y = center_y + radius + 8 - float(defect["y"]) * (2 * radius + 16)
            marker_color = colors.HexColor(status_colors.get(defect["defect_status"], "#D74941"))
            self.add(Circle(x, y, 5.2, fillColor=marker_color, strokeColor=colors.white, strokeWidth=1))
            self.add(
                String(
                    x - 2.2,
                    y - 2.3,
                    str(index),
                    fontName="Helvetica-Bold",
                    fontSize=6,
                    fillColor=colors.white,
                )
            )


class ProfileDrawing(Drawing):
    def __init__(self, defects: list[dict], width: float, height: float, image_path: Path):
        super().__init__(width, height)
        self.add(DrawingImage(0, 0, width, height, str(image_path)))
        self.add(
            Polygon(
                [0, 0, width, 0, width, height, 0, height],
                fillColor=None,
                strokeColor=colors.HexColor("#A4B7C2"),
                strokeWidth=0.8,
            )
        )
        status_colors = {
            "serviceable": "#2F8B68",
            "repairable": "#E37B2E",
            "out_of_tolerance": "#8D1B2C",
        }
        for index, defect in enumerate(defects, start=1):
            x = float(defect["x"]) * width
            y = height - float(defect["y"]) * height
            marker_color = colors.HexColor(status_colors.get(defect["defect_status"], "#D74941"))
            self.add(Circle(x, y, 5.2, fillColor=marker_color, strokeColor=colors.white, strokeWidth=1))
            self.add(
                String(
                    x - 2.2,
                    y - 2.3,
                    str(index),
                    fontName="Helvetica-Bold",
                    fontSize=6,
                    fillColor=colors.white,
                )
            )


app = create_app()


if __name__ == "__main__":
    if getattr(sys, "frozen", False) or os.environ.get("ATELIER_OPEN_BROWSER") == "1":
        threading.Timer(1.1, lambda: webbrowser.open("http://127.0.0.1:5000")).start()
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "5000")), debug=False)
