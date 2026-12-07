import json
from datetime import datetime, timedelta, timezone

import psycopg
from psycopg.rows import dict_row

from . import config

EVENT_FIELDS = ("source", "source_id", "artist_id", "type", "title", "url", "event_time", "published_at",
                "ingested_at", "payload")
ARTIST_FIELDS = ("id", "name", "mb_name", "mbid", "kind", "youtube_channel_id", "updated_at", "genres")
LINK_FIELDS = ("parent_id", "child_id", "relation", "ended")
FOLLOW_FIELDS = ("mbid", "note", "loaded_at")
RUN_FIELDS = ("run_id", "source", "mode", "started_at", "finished_at", "status", "rows_fetched", "rows_new",
              "watermark", "error")


def connect() -> psycopg.Connection:
    return psycopg.connect(config.DATABASE_URL, autocommit=True, row_factory=dict_row,
                           options="-c timezone=UTC")


def query(sql: str, params: dict | None = None) -> list[dict]:
    with connect() as c:
        return c.execute(sql, params).fetchall()


def setup():
    sql = (config.ROOT / "sql" / "schema.sql").read_text(encoding="utf-8")
    with connect() as c, c.transaction():
        c.execute(sql)
    print("schema ready")


def _copy(cur, table: str, rows, fields):
    with cur.copy(f"COPY {table} ({', '.join(fields)}) FROM STDIN") as copy:
        for r in rows:
            copy.write_row([r.get(f) for f in fields])


def load_rows(table: str, rows, fields, *, truncate: bool):
    with connect() as c, c.transaction(), c.cursor() as cur:
        if truncate:
            cur.execute(f"TRUNCATE {table}")
        _copy(cur, table, rows, fields)


def replace_artists(rows):
    cols = ", ".join(ARTIST_FIELDS)
    updates = ", ".join(f"{f} = EXCLUDED.{f}" for f in ARTIST_FIELDS if f != "id")
    with connect() as c, c.transaction(), c.cursor() as cur:
        cur.execute("LOCK TABLE user_follows IN SHARE MODE")
        cur.execute("CREATE TEMP TABLE incoming (LIKE artists) ON COMMIT DROP")
        _copy(cur, "incoming", rows, ARTIST_FIELDS)
        cur.execute("""DELETE FROM artists a
                       WHERE NOT EXISTS (SELECT 1 FROM incoming i WHERE i.id = a.id)
                         AND NOT EXISTS (SELECT 1 FROM user_follows f WHERE f.mbid = a.id)""")
        cur.execute(f"INSERT INTO artists ({cols}) SELECT {cols} FROM incoming "
                    f"ON CONFLICT (id) DO UPDATE SET {updates}")


def insert_events(rows) -> int:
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
                  payload = EXCLUDED.payload, type = EXCLUDED.type,
                  published_at = CASE WHEN events.source = 'musicbrainz' THEN EXCLUDED.published_at
                                      ELSE events.published_at END
              WHERE events.source IN ('ticketmaster', 'jambase', 'musicbrainz', 'youtube')""")
    return new


def pictures_due(days: int) -> list[str]:
    return [r["id"] for r in query("""SELECT DISTINCT a.youtube_channel_id AS id
                    FROM artists a LEFT JOIN channel_pictures p ON p.channel_id = a.youtube_channel_id
                    WHERE a.youtube_channel_id IS NOT NULL AND (p.fetched_at IS NULL OR p.fetched_at < %(cutoff)s)
                    ORDER BY 1""", {"cutoff": now() - timedelta(days=days)})]


def store_pictures(found: dict[str, str | None]):
    with connect() as c, c.cursor() as cur:
        cur.executemany("""INSERT INTO channel_pictures (channel_id, url, fetched_at) VALUES (%s, %s, %s)
                           ON CONFLICT (channel_id) DO UPDATE SET url = EXCLUDED.url, fetched_at = EXCLUDED.fetched_at""",
                        [(channel, url, now()) for channel, url in found.items()])


def expire_pictures():
    with connect() as c:
        c.execute("DELETE FROM channel_pictures WHERE fetched_at < %s", [now() - timedelta(days=30)])


def photos_due(days: int) -> list[str]:
    return [r["id"] for r in query("""SELECT a.id FROM artists a LEFT JOIN commons_photos p ON p.artist_id = a.id
                    WHERE p.fetched_at IS NULL OR p.fetched_at < %(cutoff)s
                    ORDER BY 1""", {"cutoff": now() - timedelta(days=days)})]


def store_photos(found: dict[str, dict | None]):
    fields = ("url", "page", "author", "license", "license_url")
    updates = ", ".join(f"{f} = EXCLUDED.{f}" for f in (*fields, "fetched_at"))
    with connect() as c, c.cursor() as cur:
        cur.executemany(f"""INSERT INTO commons_photos (artist_id, {", ".join(fields)}, fetched_at)
                            VALUES (%s, %s, %s, %s, %s, %s, %s)
                            ON CONFLICT (artist_id) DO UPDATE SET {updates}""",
                        [(artist, *((photo or {}).get(f) for f in fields), now()) for artist, photo in found.items()])


def store_activities(source: str, rows: list[dict]):
    fields = ("source", "source_id", "artist_id", "kind", "title", "url", "happened_on")
    updates = ", ".join(f"{f} = EXCLUDED.{f}" for f in ("kind", "title", "url", "happened_on", "fetched_at"))
    with connect() as c, c.cursor() as cur:
        cur.executemany(f"""INSERT INTO activities ({", ".join(fields)}, fetched_at)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                            ON CONFLICT (source, source_id, artist_id) DO UPDATE SET {updates}""",
                        [(*(r[f] for f in fields), now()) for r in rows])


def purge(sources: list[str]) -> int:
    with connect() as c:
        if "youtube" in sources:
            c.execute("DELETE FROM channel_pictures")
        if "wikimedia" in sources:
            c.execute("DELETE FROM commons_photos")
        c.execute("DELETE FROM activities WHERE source = ANY(%s)", [list(sources)])
        return c.execute("DELETE FROM events WHERE source = ANY(%s)", [list(sources)]).rowcount


def youtube_due(days: int) -> list[dict]:
    return query("""SELECT source_id, artist_id, published_at, payload->>'channel_id' AS channel_id
                    FROM events
                    WHERE source = 'youtube'
                      AND COALESCE((payload->>'fetched_at')::timestamptz, ingested_at) < %(cutoff)s
                    ORDER BY COALESCE((payload->>'fetched_at')::timestamptz, ingested_at), source_id""",
                 {"cutoff": now() - timedelta(days=days)})


def delete_events(source: str, ids: list[str]) -> int:
    with connect() as c:
        return c.execute("DELETE FROM events WHERE source = %s AND source_id = ANY(%s::text[])",
                         [source, ids]).rowcount


def set_admin(email: str, value: bool) -> bool:
    return bool(query("UPDATE users SET is_admin = %(v)s WHERE email = %(e)s RETURNING id",
                      {"v": value, "e": email.strip().lower()}))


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
