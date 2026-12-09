"""Pull daily weather per location from Open-Meteo and land the raw replies.

Locations that already have history get a cheap recent-days update. Locations
without history get a full backfill, limited per run because one full-history
request counts as roughly 1,100 calls against the free API allowance.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import time
from datetime import UTC, date, datetime, timedelta

import requests
from pyspark.errors import AnalysisException
from pyspark.sql import SparkSession

ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
DAILY_VARS = [
    "temperature_2m_max",
    "temperature_2m_min",
    "temperature_2m_mean",
    "precipitation_sum",
    "wind_gusts_10m_max",
]
ARCHIVE_LAG_DAYS = 6


class FetchError(RuntimeError):
    """A location could not be fetched after several attempts."""


class RateLimitError(FetchError):
    """The API refused a request because an hourly or daily call limit was reached."""


def latest_locations(landing: str) -> list[dict]:
    """Read the most recent locations file from the landing volume."""
    files = sorted(glob.glob(os.path.join(landing, "locations", "locations_*.json")))
    if not files:
        raise FileNotFoundError("No locations file found. Run extract_locations first.")
    with open(files[-1], encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def rate_limit_reason(response: requests.Response) -> str:
    """Return the API's own explanation for a refused request, if it gave one."""
    try:
        return str(response.json().get("reason", response.text[:200]))
    except ValueError:
        return response.text[:200]


def fetch(loc: dict, start: str, end: str) -> dict:
    """Request daily weather for one location.

    Per-minute limits, server errors and network faults are retried with a pause.
    Hourly and daily limits will not clear during a run, so they stop at once.
    """
    params = {
        "latitude": loc["latitude"],
        "longitude": loc["longitude"],
        "start_date": start,
        "end_date": end,
        "daily": ",".join(DAILY_VARS),
        "timezone": "auto",
    }
    reason = "unknown"
    for attempt in range(1, 5):
        try:
            r = requests.get(ARCHIVE, params=params, timeout=120)
        except requests.RequestException as exc:
            reason = f"network error: {exc}"
            print(f"Location {loc['id']}, attempt {attempt}: {reason}")
            time.sleep(15 * attempt)
            continue
        if r.status_code == 429:
            reason = rate_limit_reason(r)
            print(f"Rate limited for location {loc['id']} (attempt {attempt}): {reason}")
            if "minutely" not in reason.lower():
                raise RateLimitError(f"location {loc['id']}: {reason}")
            time.sleep(60)
            continue
        if r.status_code >= 500:
            reason = f"HTTP {r.status_code}"
            print(f"Location {loc['id']}, attempt {attempt}: server error {r.status_code}")
            time.sleep(15 * attempt)
            continue
        r.raise_for_status()
        return r.json()
    raise FetchError(f"location {loc['id']}: {reason}")


def locations_with_history(
    spark: SparkSession, catalog: str, history_start: str, max_gap_days: int
) -> dict[int, date]:
    """Return each location with full history, mapped to the first day it is missing.

    That is the earliest hole in the last `max_gap_days`, or the day after its newest
    stored day when there is no hole, so missed runs are filled wherever they fall.
    """
    try:
        rows = spark.sql(
            f"""
            WITH full_history AS (
                SELECT location_id
                FROM {catalog}.silver.weather_daily
                GROUP BY location_id
                HAVING min(weather_date) <= date_add(DATE'{history_start}', 31)
            ),
            recent AS (
                SELECT
                    location_id,
                    weather_date,
                    lead(weather_date) OVER (PARTITION BY location_id ORDER BY weather_date) AS next_date
                FROM {catalog}.silver.weather_daily
                WHERE weather_date >= date_sub(current_date(), {max_gap_days})
            )
            SELECT h.location_id, date_add(min(r.weather_date), 1) AS first_missing
            FROM full_history h
            JOIN recent r ON r.location_id = h.location_id
            WHERE r.next_date IS NULL OR datediff(r.next_date, r.weather_date) > 1
            GROUP BY h.location_id
            """
        ).collect()
    except AnalysisException:
        print("Silver table not found: treating every location as new.")
        return {}
    return {int(r["location_id"]): r["first_missing"] for r in rows}


def refresh_start(first_missing: date, end_date: date, lookback_days: int, max_gap_days: int) -> date:
    """First day to request for a location that already has history.

    Normally the last `lookback_days`, so late corrections in the archive are picked up.
    If a day is missing further back, it starts there, so a gap of any length fills
    itself; `max_gap_days` only bounds the size of one request.
    """
    usual = end_date - timedelta(days=lookback_days)
    return max(min(usual, first_missing), end_date - timedelta(days=max_gap_days))


def land(out_dir: str, loc: dict, start: str, end: str, run_ts: str, payload: dict) -> None:
    """Write one raw API reply, wrapped with what was asked for and when."""
    record = {
        "location_id": loc["id"],
        "requested_start": start,
        "requested_end": end,
        "extracted_at": run_ts,
        "payload": payload,
    }
    out_path = os.path.join(out_dir, f"weather_{loc['id']}_{run_ts}.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(record, f)
    print(f"{loc['name']}: {len(payload['daily']['time'])} days -> {out_path}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--landing", required=True)
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--history-start", default="1940-01-01")
    parser.add_argument("--lookback-days", type=int, default=14)
    parser.add_argument("--max-gap-days", type=int, default=366)
    parser.add_argument("--max-backfills", type=int, default=4)
    args = parser.parse_args()

    end_date = datetime.now(UTC).date() - timedelta(days=ARCHIVE_LAG_DAYS)
    end = end_date.isoformat()
    date.fromisoformat(args.history_start)  # fail early on a malformed date

    run_ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_dir = os.path.join(args.landing, "openmeteo_daily")
    os.makedirs(out_dir, exist_ok=True)

    spark = SparkSession.builder.getOrCreate()
    locations = latest_locations(args.landing)
    known = locations_with_history(spark, args.catalog, args.history_start, args.max_gap_days)
    current = [loc for loc in locations if loc["id"] in known]
    new = [loc for loc in locations if loc["id"] not in known]
    print(f"{len(current)} locations have history, {len(new)} need a backfill")

    # Cheap updates first, so a backfill hitting a limit cannot block the daily refresh.
    # One city that cannot be reached must not hold back the other cities.
    updated, failed = 0, []
    for i, loc in enumerate(current):
        start = refresh_start(known[loc["id"]], end_date, args.lookback_days, args.max_gap_days).isoformat()
        try:
            payload = fetch(loc, start, end)
        except RateLimitError as exc:
            print(f"Daily refresh stopped by an API limit: {exc}")
            failed.extend(x["id"] for x in current[i:])
            break
        except FetchError as exc:
            print(f"Skipping this city today: {exc}")
            failed.append(loc["id"])
            continue
        land(out_dir, loc, start, end, run_ts, payload)
        updated += 1
        time.sleep(1)
    if current and updated == 0:
        # Nothing new arrived, so fail loudly instead of publishing yesterday's data as today's.
        raise RuntimeError(f"No city could be refreshed. Failed: {failed}")
    if failed:
        print(f"Refreshed {updated} of {len(current)} cities. Retried tomorrow: {failed}")

    done = 0
    for loc in new[: args.max_backfills]:
        try:
            payload = fetch(loc, args.history_start, end)
        except FetchError as exc:
            print(f"Backfill paused: {exc}")
            break
        land(out_dir, loc, args.history_start, end, run_ts, payload)
        done += 1
        time.sleep(1)

    print(f"Done: {updated} updated, {done} backfilled, {len(new) - done} still waiting")


if __name__ == "__main__":
    main()
