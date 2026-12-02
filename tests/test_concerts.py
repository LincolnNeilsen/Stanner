import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from stanner import concerts
from stanner.sources import jambase, ticketmaster

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


def show(source, sid, days=10, artist="a", url="https://tickets.test/1", **payload):
    return {"source": source, "source_id": sid, "artist_id": artist, "title": f"Show {sid}", "url": url,
            "event_time": NOW + timedelta(days=days, hours=19), "published_at": NOW, "payload": payload}


class Concerts(unittest.TestCase):
    def test_same_show_from_two_sources_appears_once(self):
        rows = concerts.merge([
            show("jambase", "j", venue="Delta Center", city="Salt Lake City", lat=40.8),
            show("ticketmaster", "t", venue="The Delta Center", city="Salt Lake City", price_min=40.0),
        ])
        self.assertEqual([r["source"] for r in rows], ["ticketmaster"])
        self.assertEqual([a["source"] for a in rows[0]["also"]], ["jambase"])
        self.assertEqual((rows[0]["payload"]["lat"], rows[0]["payload"]["price_min"]), (40.8, 40.0))

    def test_different_shows_are_kept(self):
        rows = concerts.merge([
            show("jambase", "early", venue="Hall", city="Provo"),
            show("jambase", "late", venue="Hall", city="Provo"),
            show("ticketmaster", "next-day", days=11, venue="Hall", city="Provo"),
            show("ticketmaster", "other-artist", artist="b", venue="Hall", city="Provo"),
            show("ticketmaster", "elsewhere", venue="Arena", city="Boise"),
        ])
        self.assertEqual(len(rows), 5)

    def test_best_prefers_near_soon_and_cheap_without_punishing_missing_price(self):
        home = (40.2, -111.7)
        near = {"lat": 40.2, "lon": -111.7}
        rows = concerts.rank([
            show("jambase", "far", lat=51.5, lon=-0.1),
            show("jambase", "near-late", days=200, **near),
            show("jambase", "near-pricey", price_min=300.0, currency="USD", **near),
            show("jambase", "near-cheap", price_min=20.0, currency="USD", **near),
            show("jambase", "near-unpriced", **near),
            show("jambase", "gone", days=1, status="cancelled", **near),
        ], home, NOW)
        order = [r["source_id"] for r in sorted(rows, key=lambda r: r["best"])]
        self.assertEqual(order[:4], ["near-cheap", "near-unpriced", "near-late", "near-pricey"])
        self.assertEqual(order[-2:], ["far", "gone"])
        self.assertEqual(rows[3]["km"], 0)
        self.assertIsNone(concerts.rank([show("jambase", "x")], None, NOW)[0]["km"])

    def test_distance_outweighs_date_and_price(self):
        provo = (40.2, -111.7)
        rows = concerts.rank([
            show("jambase", "tokyo-this-week", days=3, lat=35.7, lon=139.8, price_min=40.0, currency="USD"),
            show("jambase", "inglewood-later", days=100, lat=33.95, lon=-118.34, price_min=400.0, currency="USD"),
            show("jambase", "denver-next-year", days=365, lat=39.7, lon=-105.0, price_min=400.0, currency="USD"),
        ], provo, NOW)
        self.assertEqual([r["source_id"] for r in sorted(rows, key=lambda r: r["best"])],
                         ["denver-next-year", "inglewood-later", "tokyo-this-week"])

    def test_calendar_file(self):
        timed = show("jambase", "t", venue="Hall, East", city="Provo", status="scheduled")
        timed["title"] = "Line one\nEND:VEVENT; " + "long " * 30
        dated = {**show("ticketmaster", "d", url=None), "event_time": NOW + timedelta(days=3)}
        text = concerts.ics([timed, dated], {"a": "Artist"}, NOW)
        self.assertEqual(text.count("\r\nEND:VEVENT\r\n"), 2)
        self.assertTrue(all(len(line.encode()) <= 75 for line in text.split("\r\n")))
        unfolded = text.replace("\r\n ", "")
        self.assertIn("SUMMARY:Artist: Line one\\nEND:VEVENT\\; long", unfolded)
        self.assertIn("DTSTART:20261211T190000Z", unfolded)
        self.assertIn("DTSTART;VALUE=DATE:20261204", unfolded)
        self.assertIn("LOCATION:Hall\\, East\\, Provo", unfolded)
        self.assertIn("Concert data by JamBase", unfolded)

    def test_sources_read_price_and_place(self):
        found = jambase.to_event({
            "identifier": "jambase:1", "name": "Show", "startDate": "2026-12-03T19:00:00",
            "location": {"geo": {"latitude": 13.7, "longitude": 100.6}},
            "offers": [{"url": "u", "priceSpecification": {}},
                       {"priceSpecification": {"minPrice": "35", "maxPrice": "90", "priceCurrency": "USD"}}]}, "a")
        for text in ('"price_min": 35.0', '"price_max": 90.0', '"lat": 13.7', '"local_date": "2026-12-03"'):
            self.assertIn(text, found["payload"])
        found = ticketmaster.to_event({
            "id": "1", "name": "Show", "dates": {"start": {"localDate": "2026-12-03"}},
            "priceRanges": [{"min": 25, "max": 80, "currency": "USD"}],
            "_embedded": {"venues": [{"location": {"latitude": "40.2", "longitude": "-111.7"}}]}}, "a")
        for text in ('"price_min": 25.0', '"currency": "USD"', '"lon": -111.7'):
            self.assertIn(text, found["payload"])


if __name__ == "__main__":
    unittest.main()
