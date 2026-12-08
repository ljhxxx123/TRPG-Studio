"""Load the bundled Waterdeep adventure and its public character library."""
from pathlib import Path

from .character_bonuses import CAMPAIGN_ID

PROJECT_DIR = Path(__file__).resolve().parents[1]
SOURCE_DIR = PROJECT_DIR / "campaigns" / CAMPAIGN_ID
MEDIA_DIR = SOURCE_DIR / "assets"


def load_campaign(*, media_dir=None):
    """Create a fresh state without reading or writing any save or media files."""
    from .library import Library

    return Library(PROJECT_DIR).load_campaign(CAMPAIGN_ID)
