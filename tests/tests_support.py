import unittest

import psycopg

from stanner import config, db

REAL_URL = config.DATABASE_URL
TEST_DB = "stanner_test"


def admin(sql):
    with psycopg.connect(REAL_URL, autocommit=True, connect_timeout=3) as c:
        c.execute(sql)


class TestDatabase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            admin(f"DROP DATABASE IF EXISTS {TEST_DB}")
        except psycopg.OperationalError as e:
            raise unittest.SkipTest(f"no Postgres: {e}")
        admin(f"CREATE DATABASE {TEST_DB}")
        config.DATABASE_URL = REAL_URL.rsplit("/", 1)[0] + "/" + TEST_DB
        db.setup()
        db.setup()

    @classmethod
    def tearDownClass(cls):
        config.DATABASE_URL = REAL_URL
        admin(f"DROP DATABASE {TEST_DB}")

    def setUp(self):
        with db.connect() as c:
            c.execute("TRUNCATE users, events, artists, artist_links, seed_follows, ingest_runs, api_calls, commons_photos, activities CASCADE")
