"""Postgres access."""

import json
from datetime import datetime, timezone

import psycopg
from psycopg.rows import dict_row

from . import config

# Column names, in load order. Types live in sql/schema.sql.
EVENT_FIELDS = ("source", "source_id", "artist_id", "type", "title", "url", "event_time", "published_at",
                "ingested_at", "payload")
ARTIST_FIELDS = ("id", "name", "mb_name", "mbid", "kind", "youtube_channel_id", "updated_at")
LINK_FIELDS = ("parent_id", "child_id", "relation", "ended")
FOLLOW_FIELDS = ("mbid", "note", "loaded_at")
RUN_FIELDS = ("run_id", "source", "mode", "started_at", "finished_at", "status", "rows_fetched", "rows_new",
              "watermark", "error")


def connect() -> psycopg.Connection:
    # ponytail: one connection per call; add psycopg_pool if the web app gets real traffic.
    return psycopg.connect(config.DATABASE_URL, autocommit=True, row_factory=dict_row,
                           options="-c timezone=UTC")


def query(sql: str, params: dict | None = None) -> list[dict]:
    with connect() as c:
        return c.execute(sql, params).fetchall()


def setup():
    """Create tables and views. Safe to re-run."""
    sql = (config.ROOT / "sql" / "schema.sql").read_text(encoding="utf-8")
    with connect() as c, c.transaction():
        c.execute(sql)
    print("schema ready")


def _copy(cur, table: str, rows, fields):
    with cur.copy(f"COPY {table} ({', '.join(fields)}) FROM STDIN") as copy:
        for r in rows:
            copy.write_row([r.get(f) for f in fields])


def load_rows(table: str, rows, fields, *, truncate: bool):
    """Bulk load in one transaction, so readers never see a half-replaced table."""
    with connect() as c, c.transaction(), c.cursor() as cur:
        if truncate:
            cur.execute(f"TRUNCATE {table}")
        _copy(cur, table, rows, fields)


def insert_events(rows) -> int:
    """Add events whose (source, source_id) is new. Returns how many were new.

    Existing rows are left alone, except Ticketmaster's: shows get rescheduled and repriced, so
    those are refreshed (first-seen ingested_at / published_at are kept).
    """
    cols = ", ".join(EVENT_FIELDS)
    with connect() as c, c.transaction(), c.cursor() as cur:
        cur.execute("CREATE TEMP TABLE incoming (LIKE events) ON COMMIT DROP")
        _copy(cur, "incoming", rows, EVENT_FIELDS)
        new = cur.execute("""
            SELECT COUNT(*) AS n FROM (SELECT DISTINCT source, source_id FROM incoming) i
            WHERE NOT EXISTS (SELECT 1 FROM events e
                              WHERE e.source = i.source AND e.source_id = i.source_id)""").fetchone()["n"]
        cur.execute(f"""
            INSERT INTO events ({cols})
            SELECT DISTINCT ON (source, source_id) {cols} FROM incoming
            ORDER BY source, source_id, ingested_at
            ON CONFLICT (source, source_id) DO UPDATE
              SET title = EXCLUDED.title, url = EXCLUDED.url, event_time = EXCLUDED.event_time,
                  payload = EXCLUDED.payload
              WHERE events.source = 'ticketmaster'""")
    return new


def purge(sources: list[str]) -> int:
    """Remove every event from the given sources. Returns rows removed."""
    with connect() as c:
        return c.execute("DELETE FROM events WHERE source = ANY(%s)", [list(sources)]).rowcount


def last_watermark(source: str) -> datetime | None:
    rows = query("SELECT MAX(watermark) AS w FROM ingest_runs WHERE source = %(s)s AND status = 'ok'",
                 {"s": source})
    return rows[0]["w"]


def record_run(**run):
    load_rows("ingest_runs", [run], RUN_FIELDS, truncate=False)


def now() -> datetime:
    return datetime.now(timezone.utc)


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)
