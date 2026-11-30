"""Google Maps Geocoding with an offline fallback.

* With GOOGLE_MAPS_API_KEY set, addresses are resolved by the Google Maps Geocoding API.
* Without a key (or if Google is unreachable) a small built-in gazetteer of Dhaka places
  is used, so the project still works offline during a demo. Coordinates in the
  gazetteer are approximate.
"""
import json
import re
import urllib.parse
import urllib.request

from flask import current_app

GEOCODE_URL = "https://maps.googleapis.com/maps/api/geocode/json"

# name -> (area, lat, lng)
GAZETTEER = {
    "Dhanmondi 27": ("Dhanmondi", 23.7561, 90.3742),
    "Dhanmondi 8": ("Dhanmondi", 23.7465, 90.3760),
    "Dhanmondi": ("Dhanmondi", 23.7461, 90.3742),
    "Dhaka University": ("Shahbag", 23.7337, 90.3929),
    "Shahbag": ("Shahbag", 23.7380, 90.3956),
    "BUET": ("Palashi", 23.7266, 90.3926),
    "New Market": ("New Market", 23.7335, 90.3850),
    "Mohammadpur Ring Road": ("Mohammadpur", 23.7616, 90.3580),
    "Mohammadpur": ("Mohammadpur", 23.7662, 90.3586),
    "Lalmatia": ("Lalmatia", 23.7550, 90.3680),
    "Kalabagan": ("Kalabagan", 23.7485, 90.3818),
    "Panthapath": ("Panthapath", 23.7520, 90.3890),
    "Farmgate": ("Farmgate", 23.7561, 90.3872),
    "Kawran Bazar": ("Kawran Bazar", 23.7515, 90.3935),
    "Tejgaon": ("Tejgaon", 23.7640, 90.3935),
    "Agargaon": ("Agargaon", 23.7775, 90.3795),
    "Mirpur 10": ("Mirpur", 23.8069, 90.3687),
    "Mirpur": ("Mirpur", 23.8042, 90.3667),
    "Gabtoli": ("Gabtoli", 23.7786, 90.3433),
    "Mohakhali": ("Mohakhali", 23.7782, 90.4000),
    "BRAC University": ("Merul Badda", 23.7807, 90.4070),
    "Banani": ("Banani", 23.7937, 90.4066),
    "Gulshan 2": ("Gulshan", 23.7925, 90.4141),
    "Gulshan": ("Gulshan", 23.7925, 90.4150),
    "Badda": ("Badda", 23.7806, 90.4258),
    "Rampura": ("Rampura", 23.7640, 90.4210),
    "Bashundhara R/A": ("Bashundhara", 23.8193, 90.4526),
    "Uttara Sector 7": ("Uttara", 23.8759, 90.3795),
    "Uttara": ("Uttara", 23.8759, 90.3795),
    "Airport": ("Airport", 23.8433, 90.3978),
    "Motijheel": ("Motijheel", 23.7330, 90.4172),
    "Jatrabari": ("Jatrabari", 23.7100, 90.4350),
}


def _norm(text):
    text = re.sub(r"\b(dhaka|bangladesh|bd)\b", " ", text.lower())
    return re.sub(r"[^a-z0-9/ ]+", " ", text).split()


def _offline_geocode(address, limit):
    query = _norm(address)
    if not query:
        return []
    scored = []
    for name, (area, lat, lng) in GAZETTEER.items():
        words = _norm(name)
        joined_name, joined_query = " ".join(words), " ".join(query)
        if joined_name == joined_query:
            score = 3
        elif joined_name.startswith(joined_query) or joined_query.startswith(joined_name):
            score = 2
        elif all(w in words for w in query) or all(w in query for w in words):
            score = 1
        else:
            continue
        scored.append((score, name, area, lat, lng))
    scored.sort(key=lambda s: (-s[0], len(s[1])))
    return [
        {"name": f"{name}, Dhaka", "area": area, "lat": lat, "lng": lng, "source": "offline-gazetteer"}
        for _, name, area, lat, lng in scored[:limit]
    ]


def _google_geocode(address, limit, key):
    params = urllib.parse.urlencode({"address": address, "region": "bd", "key": key})
    with urllib.request.urlopen(f"{GEOCODE_URL}?{params}", timeout=6) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    status = payload.get("status")
    if status == "ZERO_RESULTS":
        return [], None
    if status != "OK":
        return None, f"Google Maps returned {status}: {payload.get('error_message', '')}".strip()
    results = []
    for item in payload["results"][:limit]:
        area = None
        for comp in item.get("address_components", []):
            if {"sublocality", "sublocality_level_1", "neighborhood"} & set(comp.get("types", [])):
                area = comp["long_name"]
                break
        loc = item["geometry"]["location"]
        results.append({
            "name": item["formatted_address"], "area": area,
            "lat": loc["lat"], "lng": loc["lng"], "source": "google-maps",
        })
    return results, None


def geocode(address, limit=5):
    """Return (results, warning). `results` is a list of {name, area, lat, lng, source}."""
    address = (address or "").strip()
    if not address:
        return [], None
    key = current_app.config.get("GOOGLE_MAPS_API_KEY")
    warning = None
    if key:
        try:
            results, warning = _google_geocode(address, limit, key)
            if results is not None:
                return results, None
        except Exception as exc:  # network down, timeout, bad JSON ...
            warning = f"Google Maps request failed ({exc.__class__.__name__}); used offline gazetteer"
    return _offline_geocode(address, limit), warning
