"""Flask web dashboard — read-only photo metadata statistics."""

from __future__ import annotations

import json
import threading
from pathlib import Path

from flask import Flask, jsonify, render_template, request

from aggregator import compute_stats
from metadata_scanner import Scanner, ScanProgress

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"


def load_config() -> dict:
    with CONFIG_PATH.open(encoding="utf-8") as fh:
        return json.load(fh)


def build_scanner(cfg: dict | None = None) -> Scanner:
    cfg = cfg or load_config()
    return Scanner(
        roots=cfg["photo_roots"],
        extensions={e.lower() for e in cfg["extensions"]},
        db_path=BASE_DIR / cfg["cache_db"],
        workers=cfg.get("workers", 0),
    )


def create_app() -> Flask:
    app = Flask(__name__)
    cfg = load_config()
    scanner = build_scanner(cfg)
    scan_thread: threading.Thread | None = None

    @app.get("/")
    def index():
        return render_template(
            "index.html",
            photo_roots=cfg["photo_roots"],
            extensions=sorted(cfg["extensions"]),
        )

    @app.get("/charts")
    def charts():
        return render_template("charts.html")

    @app.get("/api/config")
    def api_config():
        return jsonify(load_config())

    @app.post("/api/config")
    def api_update_config():
        nonlocal cfg, scanner
        body = request.get_json(force=True)
        new_cfg = load_config()
        if "photo_roots" in body and isinstance(body["photo_roots"], list):
            new_cfg["photo_roots"] = body["photo_roots"]
        CONFIG_PATH.write_text(
            json.dumps(new_cfg, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        cfg = new_cfg
        scanner = build_scanner(cfg)
        return jsonify({"ok": True, "photo_roots": cfg["photo_roots"]})

    @app.get("/api/status")
    def api_status():
        p = scanner.progress
        return jsonify(
            {
                "running": p.running,
                "total": p.total,
                "done": p.done,
                "skipped": p.skipped,
                "errors": p.errors,
                "message": p.message,
                "started_at": p.started_at,
                "finished_at": p.finished_at,
                "pct": round(100 * p.done / p.total, 1) if p.total else 0,
            }
        )

    @app.post("/api/scan")
    def api_scan():
        nonlocal scan_thread
        if scanner.progress.running:
            return jsonify({"ok": False, "message": "扫描进行中"}), 409

        def run():
            scanner.scan()

        scan_thread = threading.Thread(target=run, daemon=True)
        scan_thread.start()
        return jsonify({"ok": True, "message": "已开始扫描"})

    @app.get("/api/stats")
    def api_stats():
        rows = list(scanner.iter_records())
        return jsonify(compute_stats(rows))

    @app.get("/api/photos")
    def api_photos():
        limit = min(int(request.args.get("limit", 100)), 500)
        offset = int(request.args.get("offset", 0))
        sort = request.args.get("sort", "datetime_original")
        allowed = {
            "datetime_original", "iso", "focal_length_mm",
            "shutter_seconds", "aperture", "filename",
        }
        if sort not in allowed:
            sort = "datetime_original"
        order = "DESC" if request.args.get("order", "desc") == "desc" else "ASC"

        with scanner._connect() as conn:  # noqa: SLF001
            total = conn.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
            rows = conn.execute(
                f"""
                SELECT path, filename, file_type, datetime_original, iso,
                       focal_length_mm, aperture_display, shutter_display,
                       shooting_mode, make, model, lens, error
                FROM photos
                ORDER BY {sort} IS NULL, {sort} {order}
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()

        return jsonify(
            {
                "total": total,
                "offset": offset,
                "limit": limit,
                "items": [dict(r) for r in rows],
            }
        )

    @app.get("/api/exposure-matrix")
    def api_exposure_matrix():
        with scanner._connect() as conn:  # noqa: SLF001
            rows = conn.execute(
                """
                SELECT iso, aperture, shutter_seconds, focal_length_mm,
                       shooting_mode, datetime_original
                FROM photos
                WHERE error IS NULL
                  AND iso IS NOT NULL
                  AND aperture IS NOT NULL
                  AND shutter_seconds IS NOT NULL
                """
            ).fetchall()
        return jsonify({"points": [dict(r) for r in rows]})

    return app


if __name__ == "__main__":
    config = load_config()
    app = create_app()
    app.run(
        host=config.get("web_host", "127.0.0.1"),
        port=int(config.get("web_port", 8765)),
        debug=False,
        threaded=True,
    )
