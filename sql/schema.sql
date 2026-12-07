CREATE TABLE IF NOT EXISTS seed_follows (
  mbid text NOT NULL,
  note text,
  loaded_at timestamptz
);

CREATE TABLE IF NOT EXISTS artists (
  id text PRIMARY KEY,
  name text,
  mb_name text,
  mbid text,
  kind text,
  youtube_channel_id text,
  updated_at timestamptz
);

CREATE TABLE IF NOT EXISTS artist_links (
  parent_id text NOT NULL,
  child_id text NOT NULL,
  relation text,
  ended boolean
);
CREATE INDEX IF NOT EXISTS artist_links_parent ON artist_links (parent_id);

CREATE TABLE IF NOT EXISTS events (
  source text NOT NULL,
  source_id text NOT NULL,
  artist_id text,
  type text,
  title text,
  url text,
  event_time timestamptz,
  published_at timestamptz,
  ingested_at timestamptz,
  payload jsonb,
  PRIMARY KEY (source, source_id)
);
CREATE INDEX IF NOT EXISTS events_artist_type ON events (artist_id, type);
CREATE INDEX IF NOT EXISTS events_when ON events ((COALESCE(published_at, event_time)));

CREATE TABLE IF NOT EXISTS ingest_runs (
  run_id text,
  source text,
  mode text,
  started_at timestamptz,
  finished_at timestamptz,
  status text,
  rows_fetched bigint,
  rows_new bigint,
  watermark timestamptz,
  error text
);

CREATE TABLE IF NOT EXISTS users (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  email text NOT NULL UNIQUE,
  password_hash text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE users ADD COLUMN IF NOT EXISTS home_lat double precision;
ALTER TABLE users ADD COLUMN IF NOT EXISTS home_lon double precision;
ALTER TABLE users ADD COLUMN IF NOT EXISTS units text NOT NULL DEFAULT 'km' CHECK (units IN ('km', 'mi'));
ALTER TABLE users ADD COLUMN IF NOT EXISTS concert_order text NOT NULL DEFAULT 'date'
  CHECK (concert_order IN ('date', 'best'));
ALTER TABLE users ADD COLUMN IF NOT EXISTS session_version integer NOT NULL DEFAULT 0;
ALTER TABLE users ADD COLUMN IF NOT EXISTS is_admin boolean NOT NULL DEFAULT false;
ALTER TABLE users ADD COLUMN IF NOT EXISTS display_name text;

CREATE TABLE IF NOT EXISTS user_follows (
  user_id bigint NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  mbid text NOT NULL REFERENCES artists (id),
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, mbid)
);

ALTER TABLE artists ADD COLUMN IF NOT EXISTS genres text[];
ALTER TABLE user_follows ADD COLUMN IF NOT EXISTS custom_genres text[];

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_schema = current_schema() AND table_name = 'user_follows' AND column_name = 'name') THEN
    INSERT INTO artists (id, name, mb_name, mbid, kind, genres, updated_at)
    SELECT DISTINCT ON (mbid) mbid, name, name, mbid, kind, genres, now()
    FROM user_follows ORDER BY mbid, created_at
    ON CONFLICT (id) DO UPDATE SET genres = COALESCE(NULLIF(artists.genres, '{}'), EXCLUDED.genres);
    ALTER TABLE user_follows DROP COLUMN name, DROP COLUMN kind, DROP COLUMN genres,
      ADD CONSTRAINT user_follows_mbid_fkey FOREIGN KEY (mbid) REFERENCES artists (id);
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS user_groups (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  user_id bigint NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  name text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (user_id, name),
  UNIQUE (id, user_id)
);

ALTER TABLE user_groups ADD COLUMN IF NOT EXISTS favorite boolean NOT NULL DEFAULT false;
CREATE UNIQUE INDEX IF NOT EXISTS user_groups_one_favorite ON user_groups (user_id) WHERE favorite;
INSERT INTO user_groups (user_id, name, favorite)
SELECT u.id, 'Favorites', true FROM users u
WHERE NOT EXISTS (SELECT 1 FROM user_groups g WHERE g.user_id = u.id AND g.favorite)
ON CONFLICT (user_id, name) DO UPDATE SET favorite = true;

CREATE TABLE IF NOT EXISTS group_members (
  group_id bigint NOT NULL,
  user_id bigint NOT NULL,
  mbid text NOT NULL,
  PRIMARY KEY (group_id, mbid),
  FOREIGN KEY (group_id, user_id) REFERENCES user_groups (id, user_id) ON DELETE CASCADE,
  FOREIGN KEY (user_id, mbid) REFERENCES user_follows (user_id, mbid) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS api_calls (
  source text NOT NULL,
  artist_id text NOT NULL,
  called_at timestamptz NOT NULL DEFAULT now(),
  ok boolean NOT NULL DEFAULT false
);
CREATE INDEX IF NOT EXISTS api_calls_source_when ON api_calls (source, called_at);

CREATE TABLE IF NOT EXISTS channel_pictures (
  channel_id text PRIMARY KEY,
  url text,
  fetched_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS commons_photos (
  artist_id text PRIMARY KEY,
  url text,
  page text,
  author text,
  license text,
  license_url text,
  fetched_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS activities (
  source text NOT NULL,
  source_id text NOT NULL,
  artist_id text NOT NULL,
  kind text NOT NULL,
  title text NOT NULL,
  url text,
  happened_on date,
  fetched_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (source, source_id, artist_id)
);
CREATE INDEX IF NOT EXISTS activities_artist ON activities (artist_id, happened_on DESC);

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
