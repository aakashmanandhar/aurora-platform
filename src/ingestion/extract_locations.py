"""Geocode the city list and land the raw results in the bronze landing volume."""
from __future__ import annotations

import argparse
import csv
import glob
import json
import os
import time
from datetime import UTC, datetime

import requests

GEOCODER = "https://geocoding-api.open-meteo.com/v1/search"


def first_ids(landing: str) -> dict[tuple[str, str], int]:
    """The location ID each requested city was first given, across every earlier run.

    That first ID is the one its weather history was loaded under.
    """
    first: dict[tuple[str, str], int] = {}
    for path in sorted(glob.glob(os.path.join(landing, "locations", "locations_*.json"))):
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    r = json.loads(line)
                    first.setdefault((r["requested_city"], r["requested_country_code"]), int(r["id"]))
    return first


def geocode(city: str, country_code: str, known_id: int | None = None) -> dict | None:
    """Return the match for a city within the given country.

    A city keeps the ID it was first given, as long as the geocoder still returns it,
    because the geocoder can reorder near-identical matches (Singapore has two) and a
    new ID would orphan the city's history. Otherwise the most populous match wins.
    """
    r = requests.get(
        GEOCODER,
        params={"name": city, "count": 10, "language": "en", "format": "json"},
        timeout=30,
    )
    r.raise_for_status()
    hits = [h for h in r.json().get("results", []) if h.get("country_code") == country_code]
    if not hits:
        return None
    same = [h for h in hits if h.get("id") == known_id]
    if same:
        return same[0]
    return max(hits, key=lambda h: (h.get("population") or 0, -int(h.get("id") or 0)))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--locations", required=True)
    parser.add_argument("--landing", required=True)
    args = parser.parse_args()

    with open(args.locations, encoding="utf-8") as f:
        cities = list(csv.DictReader(f))

    known = first_ids(args.landing)
    records, missing = [], []
    for row in cities:
        match = geocode(row["city"], row["country_code"], known.get((row["city"], row["country_code"])))
        if match is None:
            missing.append(row)
            continue
        records.append({
            "requested_city": row["city"],
            "requested_country_code": row["country_code"],
            **match,
        })
        time.sleep(0.5)

    if missing:
        raise ValueError(f"Could not geocode: {missing}")

    run_ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_dir = os.path.join(args.landing, "locations")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"locations_{run_ts}.json")
    with open(out_path, "w", encoding="utf-8") as f:
        f.writelines(json.dumps(rec, ensure_ascii=False) + "\n" for rec in records)
    print(f"Wrote {len(records)} locations to {out_path}")


if __name__ == "__main__":
    main()
