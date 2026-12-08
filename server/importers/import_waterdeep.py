"""Seed a SQLite campaign from the bundled Tidebell adventure."""
import argparse
from pathlib import Path

from server.campaign import MEDIA_DIR, load_campaign
from server.store import Store


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=MEDIA_DIR.parent / "studio.sqlite3")
    args = parser.parse_args()
    store = Store(args.database, campaign_loader=load_campaign)
    try:
        scene = store.state()["scene"]
        print(f"{scene['location']} · {scene['time']}")
        print(args.database.resolve())
    finally:
        store.close()


if __name__ == "__main__":
    main()
