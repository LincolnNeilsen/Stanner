import argparse
import sys

from . import log


def main():
    p = argparse.ArgumentParser(prog="stanner")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("setup")
    r = sub.add_parser("run")
    r.add_argument("sources", nargs="+")
    r.add_argument("--dry-run", action="store_true")
    r.add_argument("--full", action="store_true", help="ignore watermark; re-fetch all the source exposes")
    pg = sub.add_parser("purge", help="delete all events from the given sources")
    pg.add_argument("sources", nargs="+")
    pg.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    sub.add_parser("refresh-youtube", help="refresh stored YouTube data older than 20 days and delete videos that are gone")
    ad = sub.add_parser("admin", help="give an existing account access to /admin")
    ad.add_argument("email")
    ad.add_argument("--remove", action="store_true", help="take the access away")
    s = sub.add_parser("seed")
    s.add_argument("step", choices=["fetch", "load"])
    s.add_argument("--sources", nargs="+", default=["musicbrainz", "youtube", "setlistfm"])
    a = p.parse_args()
    log.setup("ingest")

    if a.cmd == "setup":
        from .db import setup

        setup()
    elif a.cmd == "run":
        from .pipeline import SOURCES, run_source

        unknown = set(a.sources) - set(SOURCES)
        if unknown:
            p.error(f"unknown sources {unknown}; choose from {sorted(SOURCES)}")
        results = [run_source(name, dry_run=a.dry_run, full=a.full) for name in a.sources]
        problems = [name for name, ok in zip(a.sources, results) if not ok]
        if problems:
            print(f"finished with problems in: {', '.join(problems)}", file=sys.stderr)
        sys.exit(1 if problems else 0)
    elif a.cmd == "refresh-youtube":
        from .pipeline import refresh_youtube

        sys.exit(0 if refresh_youtube() else 1)
    elif a.cmd == "purge":
        from .db import purge

        if not a.yes and input(f"Delete ALL events from {a.sources}? [y/N] ").strip().lower() != "y":
            sys.exit("aborted")
        print(f"removed {purge(a.sources)} rows")
    elif a.cmd == "admin":
        from .db import set_admin

        if not set_admin(a.email, not a.remove):
            sys.exit("No account with that email. Register it in the web app first.")
        print("admin access removed" if a.remove else "admin access granted")
    elif a.cmd == "seed":
        from . import seed

        seed.fetch(tuple(a.sources)) if a.step == "fetch" else seed.load()


if __name__ == "__main__":
    main()
