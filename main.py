#!/usr/bin/env python3
"""CLI entry: scan photos and optionally launch the web dashboard."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from aggregator import compute_stats
from metadata_scanner import Scanner

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"


def load_config() -> dict:
    with CONFIG_PATH.open(encoding="utf-8") as fh:
        return json.load(fh)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="只读扫描照片 EXIF/元数据并生成统计（不修改原始文件）",
    )
    parser.add_argument(
        "--config", type=Path, default=CONFIG_PATH, help="配置文件路径",
    )
    parser.add_argument(
        "--scan", action="store_true", help="执行扫描并写入本地 SQLite 缓存",
    )
    parser.add_argument(
        "--stats", action="store_true", help="输出 JSON 统计到 stdout",
    )
    parser.add_argument(
        "--serve", action="store_true", help="启动 Web 仪表盘",
    )
    parser.add_argument(
        "--path", action="append", dest="paths", help="临时覆盖 photo_roots（可多次指定）",
    )
    args = parser.parse_args()

    # PyCharm 直接运行无参数时，默认：扫描 + 启动 Web
    if not (args.scan or args.stats or args.serve):
        args.scan = True
        args.serve = True
        print("未指定参数，默认执行: --scan --serve", file=sys.stderr)
        print("浏览器打开 http://127.0.0.1:8765", file=sys.stderr)

    with args.config.open(encoding="utf-8") as fh:
        cfg = json.load(fh)

    if args.paths:
        cfg["photo_roots"] = args.paths

    scanner = Scanner(
        roots=cfg["photo_roots"],
        extensions={e.lower() for e in cfg["extensions"]},
        db_path=BASE_DIR / cfg["cache_db"],
        workers=cfg.get("workers", 0),
    )

    if args.scan:
        def on_progress(p):
            print(
                f"\r{p.message}  {p.done}/{p.total}",
                end="",
                file=sys.stderr,
            )

        result = scanner.scan(on_progress=on_progress)
        print(file=sys.stderr)
        print(
            f"完成: 共 {result.total} 张, 跳过缓存 {result.skipped}, "
            f"解析错误 {result.errors}",
            file=sys.stderr,
        )

    if args.stats:
        stats = compute_stats(scanner.iter_records())
        print(json.dumps(stats, ensure_ascii=False, indent=2))

    if args.serve:
        from web_app import create_app

        app = create_app()
        app.run(
            host=cfg.get("web_host", "127.0.0.1"),
            port=int(cfg.get("web_port", 8765)),
            debug=False,
            threaded=True,
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
