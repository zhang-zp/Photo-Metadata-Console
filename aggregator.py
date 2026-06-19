"""Aggregate photo metadata into dashboard-friendly statistics."""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any, Iterable

import sqlite3


def _bucket_focal(mm: float | None) -> str | None:
    if mm is None:
        return None
    step = 5
    low = int(mm // step) * step
    high = low + step - 1
    if low < 10:
        low = int(mm)
        return f"{low}mm"
    return f"{low}-{high}mm"


def _bucket_iso(iso: int | None) -> str | None:
    if iso is None:
        return None
    stops = [100, 200, 400, 800, 1600, 3200, 6400, 12800, 25600, 51200]
    for s in stops:
        if iso <= s:
            return str(s)
    return "51200+"


def _bucket_shutter(sec: float | None) -> str | None:
    if sec is None:
        return None
    if sec >= 1:
        return f"{sec:g}s+"
    if sec >= 0.5:
        return "1/2 - 1s"
    if sec >= 0.125:
        return "1/8 - 1/2"
    if sec >= 0.008:
        return "1/125 - 1/8"
    if sec >= 0.001:
        return "1/1000 - 1/125"
    return "<1/1000"


def _bucket_aperture(f: float | None) -> str | None:
    if f is None:
        return None
    standard = [1.4, 1.8, 2, 2.8, 4, 5.6, 8, 11, 16, 22]
    for s in standard:
        if f <= s * 1.05:
            return f"f/{s:g}"
    return f"f/{f:g}"


def _top_n(counter: Counter, n: int = 15) -> list[dict[str, Any]]:
    total = sum(counter.values()) or 1
    return [
        {
            "label": label,
            "count": count,
            "pct": round(100 * count / total, 1),
        }
        for label, count in counter.most_common(n)
    ]


def _sort_focal_key(label: str) -> float:
    digits = "".join(c if c.isdigit() or c == "." else " " for c in label).split()
    return float(digits[0]) if digits else 0.0


def _sort_iso_key(label: str) -> float:
    if label.endswith("+"):
        return float(label[:-1]) + 1
    return float(label)


def _sort_shutter_key(label: str) -> float:
    order = {
        "<1/1000": 0,
        "1/1000 - 1/125": 1,
        "1/125 - 1/8": 2,
        "1/8 - 1/2": 3,
        "1/2 - 1s": 4,
    }
    if label in order:
        return order[label]
    if label.endswith("s+"):
        return 5
    return 3.5


def compute_stats(rows: Iterable[sqlite3.Row]) -> dict[str, Any]:
    total = 0
    with_exif = 0
    errors = 0
    file_types: Counter = Counter()
    makes: Counter = Counter()
    models: Counter = Counter()
    lenses: Counter = Counter()
    modes: Counter = Counter()
    focal: Counter = Counter()
    iso: Counter = Counter()
    shutter: Counter = Counter()
    aperture: Counter = Counter()
    metering: Counter = Counter()
    years: Counter = Counter()
    months: Counter = Counter()
    software: Counter = Counter()
    hours: Counter = Counter()
    weekdays: Counter = Counter()
    weekday_names = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    heatmap: dict[str, int] = {}

    iso_values: list[int] = []
    focal_values: list[float] = []
    shutter_values: list[float] = []
    aperture_values: list[float] = []

    for row in rows:
        total += 1
        if row["error"]:
            errors += 1
            continue
        if row["iso"] is None and row["focal_length_mm"] is None:
            continue
        with_exif += 1
        file_types[row["file_type"] or "未知"] += 1
        if row["make"]:
            makes[str(row["make"]).strip()] += 1
        if row["model"]:
            models[str(row["model"]).strip()] += 1
        if row["lens"]:
            lenses[str(row["lens"]).strip()] += 1
        if row["shooting_mode"]:
            modes[row["shooting_mode"]] += 1
        if row["metering_mode"]:
            metering[row["metering_mode"]] += 1
        if row["software"]:
            software[str(row["software"]).strip()] += 1

        fb = _bucket_focal(row["focal_length_mm"])
        if fb:
            focal[fb] += 1
            focal_values.append(float(row["focal_length_mm"]))

        ib = _bucket_iso(row["iso"])
        if ib:
            iso[ib] += 1
            iso_values.append(int(row["iso"]))

        sb = _bucket_shutter(row["shutter_seconds"])
        if sb:
            shutter[sb] += 1
            shutter_values.append(float(row["shutter_seconds"]))

        ab = _bucket_aperture(row["aperture"])
        if ab:
            aperture[ab] += 1
            aperture_values.append(float(row["aperture"]))

        if row["datetime_original"]:
            try:
                dt = datetime.strptime(
                    str(row["datetime_original"])[:19], "%Y:%m:%d %H:%M:%S"
                )
                years[str(dt.year)] += 1
                months[dt.strftime("%Y-%m")] += 1
                hours[dt.hour] += 1
                weekdays[weekday_names[dt.weekday()]] += 1
                key = f"{dt.weekday()}_{dt.hour}"
                heatmap[key] = heatmap.get(key, 0) + 1
            except ValueError:
                pass

    def avg(vals: list[float]) -> float | None:
        return round(sum(vals) / len(vals), 2) if vals else None

    def median(vals: list[float]) -> float | None:
        if not vals:
            return None
        s = sorted(vals)
        mid = len(s) // 2
        if len(s) % 2:
            return round(s[mid], 2)
        return round((s[mid - 1] + s[mid]) / 2, 2)

    focal_top = _top_n(focal, 20)
    focal_top.sort(key=lambda x: _sort_focal_key(x["label"]))

    iso_top = _top_n(iso, 12)
    iso_top.sort(key=lambda x: _sort_iso_key(x["label"]))

    shutter_top = _top_n(shutter, 10)
    shutter_top.sort(key=lambda x: _sort_shutter_key(x["label"]))

    aperture_top = _top_n(aperture, 12)
    aperture_top.sort(key=lambda x: float(x["label"].replace("f/", "")))

    hour_dist = [
        {"label": f"{h:02d}:00", "hour": h, "count": hours.get(h, 0),
         "pct": round(100 * hours.get(h, 0) / (with_exif or 1), 1)}
        for h in range(24)
    ]
    weekday_dist = [
        {"label": name, "count": weekdays.get(name, 0),
         "pct": round(100 * weekdays.get(name, 0) / (with_exif or 1), 1)}
        for name in weekday_names
    ]
    heatmap_grid = [
        {"weekday": wd, "weekday_label": weekday_names[wd], "hour": h,
         "count": heatmap.get(f"{wd}_{h}", 0)}
        for wd in range(7) for h in range(24)
    ]

    return {
        "summary": {
            "total_files": total,
            "with_exif": with_exif,
            "errors": errors,
            "jpeg_count": file_types.get("JPEG", 0),
            "raw_count": file_types.get("RAW", 0),
            "top_make": makes.most_common(1)[0][0] if makes else None,
            "top_model": models.most_common(1)[0][0] if models else None,
            "avg_iso": avg([float(v) for v in iso_values]),
            "median_iso": median([float(v) for v in iso_values]),
            "avg_focal_mm": avg(focal_values),
            "median_focal_mm": median(focal_values),
            "avg_aperture": avg(aperture_values),
            "median_shutter_sec": median(shutter_values),
            "focal_length_note": "焦段为全画幅等效 (FocalLengthIn35mmFilm)",
        },
        "distributions": {
            "file_type": _top_n(file_types, 5),
            "shooting_mode": _top_n(modes, 8),
            "focal_length": focal_top,
            "iso": iso_top,
            "shutter": shutter_top,
            "aperture": aperture_top,
            "metering_mode": _top_n(metering, 8),
            "camera_make": _top_n(makes, 10),
            "camera_model": _top_n(models, 10),
            "lens": _top_n(lenses, 15),
            "year": sorted(_top_n(years, 20), key=lambda x: x["label"]),
            "month": sorted(_top_n(months, 24), key=lambda x: x["label"])[-24:],
            "software": _top_n(software, 8),
            "hour_of_day": hour_dist,
            "weekday": weekday_dist,
        },
        "heatmap": {
            "weekday_hour": heatmap_grid,
            "max_count": max((c["count"] for c in heatmap_grid), default=0),
        },
    }
