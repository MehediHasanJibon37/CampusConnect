"""Central configuration. Every value can be overridden with an environment variable."""
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Assignment rule: the port is the last four digits of the student id (24301591).
PORT = int(os.environ.get("PORT", 1591))
HOST = os.environ.get("HOST", "0.0.0.0")

DATABASE_PATH = os.environ.get("DATABASE_PATH", os.path.join(BASE_DIR, "mates_mobility.db"))
SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-secret-change-me")
TOKEN_MAX_AGE_SECONDS = 7 * 24 * 3600  # login tokens last 7 days

# Optional Google Maps Platform key (Geocoding API must be enabled for it).
GOOGLE_MAPS_API_KEY = os.environ.get("GOOGLE_MAPS_API_KEY", "")
