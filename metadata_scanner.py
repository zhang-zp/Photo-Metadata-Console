"""Read-only photo metadata scanner. Never writes to source image files."""

from __future__ import annotations

import os
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable

try:
    import exifread
except ImportError:
    exifread = None  # type: ignore[assignment]

from PIL import Image
from PIL.ExifTags import IFD, TAGS

# ---------------------------------------------------------------------------
# EXIF helpers
# ---------------------------------------------------------------------------

EXPOSURE_PROGRAM_MAP = {
    0: "未定义",
    1: "M",
    2: "P",
    3: "A",
    4: "S",
    5: "创意",
    6: "动作",
    7: "肖像",
    8: "风景",
}

EXPOSURE_MODE_MAP = {
    0: "自动",
    1: "M",
    2: "自动包围",
}

METERING_MODE_MAP = {
    0: "未知",
    1: "平均",
    2: "中央重点",
    3: "点测",
    4: "多点",
    5: "图案",
    6: "局部",
}


def _tag_value(tags: dict, key: str) -> str | None:
    tag = tags.get(key)
    if tag is None:
        return None
    return str(tag.values if hasattr(tag, "values") else tag).strip()


def _tag_ratio(tags: dict, key: str) -> float | None:
    tag = tags.get(key)
    if tag is None:
        return None
    try:
        if hasattr(tag, "values") and len(tag.values) >= 2 and tag.values[1]:
            return float(tag.values[0]) / float(tag.values[1])
        return float(tag.values[0]) if hasattr(tag, "values") else float(tag)
    except (TypeError, ValueError, IndexError, ZeroDivisionError):
        return None


def _tag_int(tags: dict, key: str) -> int | None:
    tag = tags.get(key)
    if tag is None:
        return None
    try:
        if hasattr(tag, "values"):
            return int(tag.values[0])
        return int(tag)
    except (TypeError, ValueError, IndexError):
        return None


def _format_shutter(seconds: float | None) -> str | None:
    if seconds is None:
        return None
    if seconds >= 1:
        return f"{seconds:g}s"
    denom = round(1 / seconds)
    return f"1/{denom}"


def _format_aperture(fnumber: float | None) -> str | None:
    if fnumber is None:
        return None
    return f"f/{fnumber:g}"


def _shooting_mode(tags: dict) -> str | None:
    program = _tag_int(tags, "EXIF ExposureProgram")
    mode = _tag_int(tags, "EXIF ExposureMode")
    if program is not None and program in EXPOSURE_PROGRAM_MAP:
        label = EXPOSURE_PROGRAM_MAP[program]
        if label in {"M", "P", "A", "S"}:
            return label
    if mode == 1:
        return "M"
    return EXPOSURE_PROGRAM_MAP.get(program) if program is not None else None


def _focal_length_mm(tags: dict) -> float | None:
    eq = _tag_int(tags, "EXIF FocalLengthIn35mmFilm")
    if eq:
        return float(eq)
    fl = _tag_ratio(tags, "EXIF FocalLength")
    return fl


_RASTER_EXT = {".jpg", ".jpeg", ".jpe", ".tif", ".tiff", ".heic", ".heif", ".webp"}


def _pillow_ifd_name(ifd_id: int, tag_id: int) -> str:
    if ifd_id == IFD.Exif:
        return f"EXIF {TAGS.get(tag_id, tag_id)}"
    if ifd_id == IFD.GPS:
        return f"GPS {TAGS.get(tag_id, tag_id)}"
    return f"Image {TAGS.get(tag_id, tag_id)}"


def _pillow_ratio(value: Any) -> float | None:
    try:
        if hasattr(value, "numerator") and hasattr(value, "denominator"):
            if value.denominator == 0:
                return None
            return float(value.numerator) / float(value.denominator)
        if isinstance(value, tuple) and len(value) == 2 and value[1]:
            return float(value[0]) / float(value[1])
        return float(value)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _pillow_tag_value(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8", errors="ignore").strip("\x00").strip()
        except Exception:  # noqa: BLE001
            return None
    if isinstance(value, (tuple, list)):
        parts = [_pillow_tag_value(v) for v in value]
        parts = [p for p in parts if p]
        return " ".join(parts) if parts else None
    return str(value).strip()


def _read_exif_pillow(path: Path) -> dict[str, Any]:
    """Read EXIF via Pillow (JPEG/TIFF/WebP etc.), file opened read-only."""
    tags: dict[str, Any] = {}
    with Image.open(path) as img:
        exif = img.getexif()
        if not exif:
            return tags
        for ifd_id in (IFD.Exif, IFD.GPS, None):
            if ifd_id is None:
                source = exif
            else:
                try:
                    source = exif.get_ifd(ifd_id)
                except KeyError:
                    continue
            for tag_id, value in source.items():
                key = _pillow_ifd_name(ifd_id if ifd_id is not None else 0, tag_id)
                if ifd_id is None:
                    key = f"Image {TAGS.get(tag_id, tag_id)}"
                if key.endswith("ExposureTime") or key.endswith("FNumber"):
                    tags[key] = type("Ratio", (), {"values": (
                        getattr(value, "numerator", value),
                        getattr(value, "denominator", 1),
                    )})()
                elif key.endswith("ISOSpeedRatings"):
                    tags[key] = type("Int", (), {"values": (int(value),)})()
                else:
                    tags[key] = type("Str", (), {"values": (_pillow_tag_value(value),)})()
    return tags


def _read_exif_exifread(path: Path) -> dict[str, Any]:
    with path.open("rb") as fh:
        return exifread.process_file(
            fh,
            details=False,
            strict=True,
            builtin_types=False,
        )


def _read_exif_readonly(path: Path) -> dict[str, Any]:
    """Open file read-only and parse EXIF without modifying the file."""
    ext = path.suffix.lower()
    if exifread is not None:
        try:
            return _read_exif_exifread(path)
        except Exception:
            if ext not in _RASTER_EXT:
                raise
    if ext in _RASTER_EXT:
        return _read_exif_pillow(path)
    if exifread is None:
        raise RuntimeError(
            "RAW 格式需要 exifread，请执行: "
            "pip install exifread -i https://pypi.org/simple"
        )
    return _read_exif_exifread(path)


def extract_metadata(path: Path) -> dict[str, Any]:
    path = path.resolve()
    stat = path.stat()
    ext = path.suffix.lower()
    record: dict[str, Any] = {
        "path": str(path),
        "filename": path.name,
        "extension": ext,
        "file_type": "RAW" if ext not in {".jpg", ".jpeg", ".jpe", ".tif", ".tiff", ".heic", ".heif"} else "JPEG",
        "size_bytes": stat.st_size,
        "mtime": stat.st_mtime,
        "scanned_at": datetime.now().isoformat(timespec="seconds"),
        "error": None,
    }

    try:
        tags = _read_exif_readonly(path)
        shutter_sec = _tag_ratio(tags, "EXIF ExposureTime")
        fnumber = _tag_ratio(tags, "EXIF FNumber")
        focal = _focal_length_mm(tags)

        record.update(
            {
                "make": _tag_value(tags, "Image Make"),
                "model": _tag_value(tags, "Image Model"),
                "lens": _tag_value(tags, "EXIF LensModel")
                or _tag_value(tags, "EXIF LensSpecification"),
                "datetime_original": _tag_value(tags, "EXIF DateTimeOriginal")
                or _tag_value(tags, "Image DateTime"),
                "iso": _tag_int(tags, "EXIF ISOSpeedRatings"),
                "focal_length_mm": focal,
                "aperture": fnumber,
                "aperture_display": _format_aperture(fnumber),
                "shutter_seconds": shutter_sec,
                "shutter_display": _format_shutter(shutter_sec),
                "exposure_compensation": _tag_ratio(tags, "EXIF ExposureBiasValue"),
                "shooting_mode": _shooting_mode(tags),
                "exposure_program": _tag_int(tags, "EXIF ExposureProgram"),
                "exposure_mode": _tag_int(tags, "EXIF ExposureMode"),
                "metering_mode": METERING_MODE_MAP.get(
                    _tag_int(tags, "EXIF MeteringMode") or -1, "未知"
                ),
                "white_balance": _tag_value(tags, "EXIF WhiteBalance"),
                "flash": _tag_value(tags, "EXIF Flash"),
                "orientation": _tag_int(tags, "Image Orientation"),
                "image_width": _tag_int(tags, "EXIF ExifImageWidth")
                or _tag_int(tags, "Image ImageWidth"),
                "image_height": _tag_int(tags, "EXIF ExifImageLength")
                or _tag_int(tags, "Image ImageLength"),
                "software": _tag_value(tags, "Image Software"),
                "color_space": _tag_value(tags, "EXIF ColorSpace"),
            }
        )
    except Exception as exc:  # noqa: BLE001 — per-file failure must not stop batch
        record["error"] = str(exc)

    return record


def _extract_worker(path_str: str) -> dict[str, Any]:
    return extract_metadata(Path(path_str))


# ---------------------------------------------------------------------------
# SQLite cache
# ---------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS photos (
    path TEXT PRIMARY KEY,
    filename TEXT,
    extension TEXT,
    file_type TEXT,
    size_bytes INTEGER,
    mtime REAL,
    scanned_at TEXT,
    error TEXT,
    make TEXT,
    model TEXT,
    lens TEXT,
    datetime_original TEXT,
    iso INTEGER,
    focal_length_mm REAL,
    aperture REAL,
    aperture_display TEXT,
    shutter_seconds REAL,
    shutter_display TEXT,
    exposure_compensation REAL,
    shooting_mode TEXT,
    exposure_program INTEGER,
    exposure_mode INTEGER,
    metering_mode TEXT,
    white_balance TEXT,
    flash TEXT,
    orientation INTEGER,
    image_width INTEGER,
    image_height INTEGER,
    software TEXT,
    color_space TEXT
);

CREATE INDEX IF NOT EXISTS idx_photos_iso ON photos(iso);
CREATE INDEX IF NOT EXISTS idx_photos_focal ON photos(focal_length_mm);
CREATE INDEX IF NOT EXISTS idx_photos_mode ON photos(shooting_mode);
CREATE INDEX IF NOT EXISTS idx_photos_type ON photos(file_type);
"""


@dataclass
class ScanProgress:
    total: int = 0
    done: int = 0
    skipped: int = 0
    errors: int = 0
    running: bool = False
    message: str = "空闲"
    started_at: str | None = None
    finished_at: str | None = None


@dataclass
class Scanner:
    roots: list[str]
    extensions: set[str]
    db_path: Path
    workers: int = 0
    progress: ScanProgress = field(default_factory=ScanProgress)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def __post_init__(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def discover_files(self) -> list[Path]:
        found: list[Path] = []
        for root in self.roots:
            root_path = Path(root)
            if not root_path.exists():
                continue
            for dirpath, dirnames, filenames in os.walk(root_path):
                dirnames[:] = [d for d in dirnames if not d.startswith(".")]
                for name in filenames:
                    if name.startswith("."):
                        continue
                    p = Path(dirpath) / name
                    if p.suffix.lower() in self.extensions:
                        found.append(p)
        return found

    def _needs_scan(self, path: Path, conn: sqlite3.Connection) -> bool:
        row = conn.execute(
            "SELECT mtime, size_bytes FROM photos WHERE path = ?", (str(path.resolve()),)
        ).fetchone()
        if row is None:
            return True
        stat = path.stat()
        return row["mtime"] != stat.st_mtime or row["size_bytes"] != stat.st_size

    def _upsert(self, conn: sqlite3.Connection, record: dict[str, Any]) -> None:
        cols = [
            "path", "filename", "extension", "file_type", "size_bytes", "mtime",
            "scanned_at", "error", "make", "model", "lens", "datetime_original",
            "iso", "focal_length_mm", "aperture", "aperture_display",
            "shutter_seconds", "shutter_display", "exposure_compensation",
            "shooting_mode", "exposure_program", "exposure_mode", "metering_mode",
            "white_balance", "flash", "orientation", "image_width", "image_height",
            "software", "color_space",
        ]
        placeholders = ", ".join("?" for _ in cols)
        updates = ", ".join(f"{c}=excluded.{c}" for c in cols if c != "path")
        sql = (
            f"INSERT INTO photos ({', '.join(cols)}) VALUES ({placeholders}) "
            f"ON CONFLICT(path) DO UPDATE SET {updates}"
        )
        conn.execute(sql, [record.get(c) for c in cols])

    def scan(
        self,
        on_progress: Callable[[ScanProgress], None] | None = None,
    ) -> ScanProgress:
        with self._lock:
            if self.progress.running:
                return self.progress
            self.progress = ScanProgress(
                running=True,
                message="正在枚举文件…",
                started_at=datetime.now().isoformat(timespec="seconds"),
            )

        files = self.discover_files()
        to_scan: list[Path] = []
        skipped = 0

        with self._connect() as conn:
            for path in files:
                if self._needs_scan(path, conn):
                    to_scan.append(path)
                else:
                    skipped += 1

        with self._lock:
            self.progress.total = len(files)
            self.progress.skipped = skipped
            self.progress.done = skipped
            self.progress.message = f"待扫描 {len(to_scan)}，已缓存 {skipped}"

        if not to_scan:
            with self._lock:
                self.progress.running = False
                self.progress.message = "全部已是最新缓存"
                self.progress.finished_at = datetime.now().isoformat(timespec="seconds")
            if on_progress:
                on_progress(self.progress)
            return self.progress

        worker_count = self.workers or max(1, (os.cpu_count() or 4) - 1)

        with ThreadPoolExecutor(max_workers=worker_count) as pool:
            futures = {
                pool.submit(_extract_worker, str(p)): p for p in to_scan
            }
            with self._connect() as conn:
                for future in as_completed(futures):
                    record = future.result()
                    self._upsert(conn, record)
                    conn.commit()
                    with self._lock:
                        self.progress.done += 1
                        if record.get("error"):
                            self.progress.errors += 1
                        self.progress.message = (
                            f"扫描中 {self.progress.done}/{self.progress.total}"
                        )
                    if on_progress:
                        on_progress(self.progress)

        with self._lock:
            self.progress.running = False
            self.progress.message = "扫描完成"
            self.progress.finished_at = datetime.now().isoformat(timespec="seconds")

        if on_progress:
            on_progress(self.progress)
        return self.progress

    def iter_records(self) -> Iterable[sqlite3.Row]:
        with self._connect() as conn:
            for row in conn.execute("SELECT * FROM photos ORDER BY datetime_original"):
                yield row
