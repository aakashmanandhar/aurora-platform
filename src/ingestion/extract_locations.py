"""Geocode the city list and land the raw results in the bronze landing volume."""
from __future__ import annotations

import argparse
import csv
import json
import os
import time
from datetime import UTC, datetime

import requests

GEOCODER = "https://geocoding-api.open-meteo.com/v1/search"


def geocode(city: str, country_code: str, pinned_id: int | None = None) -> dict | None:
    """Return the match for a city within the given country.

    The city list can pin a location_id for a city the geocoder is unsure about
    (Singapore has two near-identical entries whose order changes), so the city never
    moves to a new ID and loses its history. Otherwise the most populous match wins.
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
    if pinned_id is not None:
        pinned = [h for h in hits if h.get("id") == pinned_id]
        if pinned:
            return pinned[0]
        print(f"Pinned ID {pinned_id} for {city} was not returned; using the top match instead.")
    return max(hits, key=lambda h: (h.get("population") or 0, -int(h.get("id") or 0)))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--locations", required=True)
    parser.add_argument("--landing", required=True)
    args = parser.parse_args()

    with open(args.locations, encoding="utf-8") as f:
        cities = list(csv.DictReader(f))

    records, missing = [], []
    for row in cities:
        pinned = int(row["location_id"]) if (row.get("location_id") or "").strip() else None
        match = geocode(row["city"], row["country_code"], pinned)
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
