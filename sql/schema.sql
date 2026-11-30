-- Stanner schema (Postgres). Apply with: python -m stanner setup   (safe to re-run)

-- ===== Tables =====
CREATE TABLE IF NOT EXISTS seed_follows (
  mbid text NOT NULL,
  note text,
  loaded_at timestamptz
);

CREATE TABLE IF NOT EXISTS artists (
  id text PRIMARY KEY,          -- = MusicBrainz MBID
  name text,                    -- English display name when MusicBrainz has one
  mb_name text,                 -- name as stored in MusicBrainz
  mbid text,
  kind text,                    -- group | person | other
  youtube_channel_id text,
  updated_at timestamptz
);

CREATE TABLE IF NOT EXISTS artist_links (
  parent_id text NOT NULL,
  child_id text NOT NULL,
  relation text,                -- member | subgroup | alias
  ended boolean
);
CREATE INDEX IF NOT EXISTS artist_links_parent ON artist_links (parent_id);

CREATE TABLE IF NOT EXISTS events (
  source text NOT NULL,
  source_id text NOT NULL,
  artist_id text,
  type text,                    -- release | announcement | video | concert
  title text,
  url text,
  event_time timestamptz,       -- when the thing happens (concert date, release date)
  published_at timestamptz,     -- when the source published it
  ingested_at timestamptz,      -- when this pipeline first stored it
  payload jsonb,
  PRIMARY KEY (source, source_id)
);
CREATE INDEX IF NOT EXISTS events_artist_type ON events (artist_id, type);
CREATE INDEX IF NOT EXISTS events_when ON events ((COALESCE(published_at, event_time)));

CREATE TABLE IF NOT EXISTS ingest_runs (
  run_id text,
  source text,
  mode text,                    -- live | seed
  started_at timestamptz,
  finished_at timestamptz,
  status text,                  -- ok | error
  rows_fetched bigint,
  rows_new bigint,
  watermark timestamptz,        -- items published before this are known to be ingested
  error text
);

-- ===== Views =====
-- Full followed tree: seed follows -> members / sub-units -> their members ... any depth.
CREATE OR REPLACE VIEW followed_artists AS
WITH RECURSIVE tree AS (
  SELECT mbid AS id, NULL::text AS parent_id, mbid AS root_id, 0 AS depth
  FROM seed_follows
  UNION
  SELECT l.child_id, l.parent_id, t.root_id, t.depth + 1
  FROM tree t
  JOIN artist_links l ON l.parent_id = t.id
  WHERE t.depth < 6
)
SELECT
  id,
  (array_agg(parent_id ORDER BY depth) FILTER (WHERE parent_id IS NOT NULL))[1] AS parent_id,
  array_agg(DISTINCT root_id) AS root_ids,
  MIN(depth) AS depth
FROM tree
GROUP BY id;

CREATE OR REPLACE VIEW events_enriched AS
SELECT e.*, a.name AS artist_name, a.kind AS artist_kind
FROM events e
LEFT JOIN artists a ON a.id = e.artist_id;

CREATE OR REPLACE VIEW upcoming_concerts AS
SELECT artist_name, title, event_time, url, source,
       payload->>'venue' AS venue, payload->>'city' AS city, payload->>'country' AS country
FROM events_enriched
WHERE type = 'concert' AND event_time >= now()
ORDER BY event_time;

CREATE OR REPLACE VIEW feed_last_7d AS
SELECT artist_name, type, title, url, source, published_at, event_time
FROM events_enriched
WHERE published_at >= now() - interval '7 days'
ORDER BY published_at DESC;

CREATE OR REPLACE VIEW monthly_release_counts AS
SELECT date_trunc('month', COALESCE(event_time, published_at) AT TIME ZONE 'UTC')::date AS month,
       artist_name, COUNT(*) AS releases
FROM events_enriched
WHERE type = 'release'
GROUP BY 1, 2;

-- This year's monthly activity vs. the trailing 10-year average for the same calendar month.
CREATE OR REPLACE VIEW monthly_vs_10yr AS
WITH m AS (
  SELECT EXTRACT(YEAR FROM published_at AT TIME ZONE 'UTC')::int AS yr,
         EXTRACT(MONTH FROM published_at AT TIME ZONE 'UTC')::int AS mo, type, COUNT(*) AS n
  FROM events
  WHERE published_at IS NOT NULL
  GROUP BY 1, 2, 3
)
SELECT cur.mo AS month, cur.type, cur.n AS this_year, COALESCE(SUM(h.n), 0) / 10.0 AS avg_prev_10yr
FROM m cur
LEFT JOIN m h ON h.mo = cur.mo AND h.type = cur.type AND h.yr BETWEEN cur.yr - 10 AND cur.yr - 1
WHERE cur.yr = EXTRACT(YEAR FROM CURRENT_DATE)
GROUP BY cur.mo, cur.type, cur.n;

-- Pipeline health: last run per source.
-- rows_stored = rows currently in events (total_rows_new also counts rows later purged/reloaded).
CREATE OR REPLACE VIEW ingest_status AS
WITH agg AS (
  SELECT source,
         MAX(finished_at) FILTER (WHERE status = 'ok') AS last_ok,
         COUNT(*) FILTER (WHERE status = 'error' AND finished_at >= now() - interval '1 day') AS errors_24h,
         SUM(rows_new)::bigint AS total_rows_new
  FROM ingest_runs
  GROUP BY source
), latest AS (
  SELECT DISTINCT ON (source) source, status, finished_at, rows_new, error
  FROM ingest_runs
  ORDER BY source, finished_at DESC NULLS LAST
)
SELECT agg.source, agg.last_ok, latest.status AS last_status, latest.finished_at AS last_finished,
       latest.rows_new AS last_new, latest.error AS last_note, agg.errors_24h, agg.total_rows_new,
       COALESCE(e.n, 0) AS rows_stored
FROM agg
JOIN latest USING (source)
LEFT JOIN (SELECT source, COUNT(*) AS n FROM events GROUP BY source) e USING (source);

CREATE OR REPLACE VIEW daily_growth AS
SELECT (ingested_at AT TIME ZONE 'UTC')::date AS day, source, COUNT(*) AS rows_ingested
FROM events
GROUP BY 1, 2;
