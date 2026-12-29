from __future__ import annotations
import logging
import os
import click
from flask import Flask, render_template, request
from werkzeug.security import generate_password_hash
from config import BASE_DIR, Config
from database import close_db, get_db, init_db, now_iso
from routes.admin import admin_bp
from routes.public import public_bp
from security import apply_security_headers, get_csrf_token, validate_csrf
from services.sheets_sync import hydrate_if_serverless_empty

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)


# Explicit template manifest so serverless file tracers bundle every template
TEMPLATE_MANIFEST = (
    "base_public.html",
    "base_admin.html",
    "public_home.html",
    "public_track.html",
    "public_login.html",
    "admin_dashboard.html",
    "admin_tickets.html",
    "admin_maintenance.html",
    "admin_assets.html",
    "admin_asset_detail.html",
    "admin_reports.html",
    "admin_users.html",
    "admin_account.html",
    "error_403.html",
    "error_404.html",
    "error_500.html",
)


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(
        __name__,
        template_folder=str(BASE_DIR / "templates"),
        static_folder=str(BASE_DIR / "static"),
    )
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    init_db(app)
    app.teardown_appcontext(close_db)

    @app.before_request
    def _before_request_hooks():
        validate_csrf()
        if app.config.get("IS_VERCEL") and not request.path.startswith("/static/"):
            hydrate_if_serverless_empty(app)

    app.after_request(apply_security_headers)

    @app.context_processor
    def inject_security_helpers():
        return {"csrf_token": get_csrf_token}

    app.register_blueprint(public_bp)
    app.register_blueprint(admin_bp)

    @app.errorhandler(403)
    def forbidden(err):
        return render_template("error_403.html", message=getattr(err, "description", "")), 403

    @app.errorhandler(404)
    def not_found(_err):
        return render_template("error_404.html"), 404

    @app.errorhandler(500)
    def server_error(err):
        app.logger.exception("Unhandled 500 error on %s: %s", request.path, err)
        return render_template("error_500.html"), 500

    @app.cli.command("reset-admin")
    @click.option("--password", default=None, help="New admin password (defaults to ADMIN_PASSWORD in .env)")
    def reset_admin_cmd(password):
        """Reset the admin account password and ensure it is active."""
        target_pw = (password or app.config.get("ADMIN_PASSWORD") or "").strip()
        if len(target_pw) < 8:
            click.echo("Error: Password must be at least 8 characters.")
            raise SystemExit(1)
        username = app.config.get("ADMIN_USERNAME", "admin")
        db = get_db()
        row = db.execute("SELECT id FROM users WHERE username = ? COLLATE NOCASE", (username,)).fetchone()
        if row:
            db.execute(
                "UPDATE users SET password_hash = ?, is_active = 1, role = 'admin', must_change_password = 0 WHERE id = ?",
                (generate_password_hash(target_pw), row["id"]),
            )
        else:
            db.execute(
                "INSERT INTO users (username, display_name, password_hash, role, is_active, must_change_password, created_at) "
                "VALUES (?, ?, ?, 'admin', 1, 0, ?)",
                (username, app.config.get("ADMIN_DISPLAY_NAME", "ผู้ดูแลระบบ"), generate_password_hash(target_pw), now_iso()),
            )
        db.commit()
        click.echo(f"Admin account '{username}' password reset successfully.")

    return app


app = create_app()

if __name__ == "__main__":
    host = os.getenv("FLASK_HOST", "127.0.0.1")
    port = int(os.getenv("FLASK_PORT", "5000"))
    app.run(host=host, port=port, debug=app.config["DEBUG"])
