"""Shared helpers: errors, token auth, validation, distance, match score, JSON shaping."""
import json
import math
import re
from datetime import date, datetime, time
from functools import wraps

from flask import current_app, g, request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from database import get_db

CATEGORIES = ("Transport", "Restaurant", "Roommate", "Housemate")
HOUSING = ("Roommate", "Housemate")
MATCH_WEIGHTS = {"time": 30, "area": 30, "budget": 20, "habits": 20}  # same weights as the Figma design
GENDERS = ("Male", "Female", "Other")


# --------------------------------------------------------------------------- errors
class ApiError(Exception):
    def __init__(self, message, status=400, details=None):
        super().__init__(message)
        self.message, self.status, self.details = message, status, details


# --------------------------------------------------------------------------- auth
def _serializer():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="mates-mobility-auth")


def make_token(user_id):
    return _serializer().dumps({"uid": user_id})


def require_auth(view):
    """Reads `Authorization: Bearer <token>` and puts the user row in flask.g.user."""

    @wraps(view)
    def wrapper(*args, **kwargs):
        scheme, _, token = request.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise ApiError("Authorization header 'Bearer <token>' is required", 401)
        try:
            data = _serializer().loads(token.strip(), max_age=current_app.config["TOKEN_MAX_AGE_SECONDS"])
        except SignatureExpired:
            raise ApiError("Token expired, please log in again", 401)
        except BadSignature:
            raise ApiError("Invalid token", 401)
        user = get_db().execute("SELECT * FROM users WHERE id = ?", (data["uid"],)).fetchone()
        if user is None:
            raise ApiError("User no longer exists", 401)
        g.user = user
        return view(*args, **kwargs)

    return wrapper


def get_json_body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError("Request body must be a JSON object (send Content-Type: application/json)", 400)
    return data


# --------------------------------------------------------------------------- small parsers
def clean_text(value, field, errors, max_len, required=False):
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            errors[field] = "is required"
        return None
    if not isinstance(value, str):
        errors[field] = "must be a string"
        return None
    value = value.strip()
    if len(value) > max_len:
        errors[field] = f"must be at most {max_len} characters"
        return None
    return value


def clean_number(value, field, errors, lo=None, hi=None, integer=False):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        errors[field] = "must be a number"
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        errors[field] = "must be a number"
        return None
    if math.isnan(number) or math.isinf(number):
        errors[field] = "must be a finite number"
        return None
    if integer:
        if number != int(number):
            errors[field] = "must be a whole number"
            return None
        number = int(number)
    if lo is not None and number < lo:
        errors[field] = f"must be at least {lo}"
        return None
    if hi is not None and number > hi:
        errors[field] = f"must be at most {hi}"
        return None
    return number


def clean_date(value, field, errors):
    if value in (None, ""):
        return None
    try:
        return datetime.strptime(str(value), "%Y-%m-%d").date()
    except ValueError:
        errors[field] = "must be a date in YYYY-MM-DD format"
        return None


def clean_time(value, field, errors):
    if value in (None, ""):
        return None
    try:
        return datetime.strptime(str(value), "%H:%M").time()
    except ValueError:
        errors[field] = "must be a time in 24-hour HH:MM format"
        return None


def clean_coordinates(lat, lng, prefix, errors):
    """Both or neither; returns (lat, lng)."""
    lat_v = clean_number(lat, f"{prefix}_lat", errors, -90, 90)
    lng_v = clean_number(lng, f"{prefix}_lng", errors, -180, 180)
    if (lat_v is None) != (lng_v is None) and f"{prefix}_lat" not in errors and f"{prefix}_lng" not in errors:
        errors[f"{prefix}_lat"] = "latitude and longitude must be sent together"
    return lat_v, lng_v


# --------------------------------------------------------------------------- mate request validation
POST_FIELDS = (
    "category", "status", "title", "reason", "event_date", "event_time",
    "location_name", "location_lat", "location_lng",
    "destination_name", "destination_lat", "destination_lng",
    "area", "mates_needed", "budget", "requirements", "accompany_note",
)


def build_title(p):
    loc, dest = p.get("location_name"), p.get("destination_name")
    if p["category"] == "Transport" and loc and dest:
        return f"Ride: {loc} → {dest}"
    if p["category"] == "Restaurant" and loc:
        return f"Dine out at {loc}"
    if p["category"] in HOUSING and loc:
        return f"{p['category']} wanted near {loc}"
    return f"{p['category']} request"


def validate_post(data, existing=None, check_future=True):
    """Merge `data` over `existing` and validate the result.

    Returns (clean_dict, errors_dict). A draft only needs a category; an active post
    needs every field the Figma "Create Mate Request" screen marks as required.
    """
    merged = dict(existing or {})
    merged.update({k: data[k] for k in POST_FIELDS if k in data})
    errors = {}
    clean = {}

    category = merged.get("category")
    if isinstance(category, str) and category.strip().lower() in [c.lower() for c in CATEGORIES]:
        clean["category"] = next(c for c in CATEGORIES if c.lower() == category.strip().lower())
    else:
        errors["category"] = f"is required and must be one of: {', '.join(CATEGORIES)}"
        clean["category"] = None

    status = merged.get("status") or "active"
    if status not in ("draft", "active", "closed"):
        errors["status"] = "must be 'draft' or 'active' (use PATCH /close to close a post)"
    elif status == "closed" and "status" in data:
        errors["status"] = "use PATCH /api/mate-requests/<id>/close to close a post"
    clean["status"] = status

    clean["title"] = clean_text(merged.get("title"), "title", errors, 120)
    clean["reason"] = clean_text(merged.get("reason"), "reason", errors, 500)
    clean["location_name"] = clean_text(merged.get("location_name"), "location_name", errors, 150)
    clean["destination_name"] = clean_text(merged.get("destination_name"), "destination_name", errors, 150)
    clean["area"] = clean_text(merged.get("area"), "area", errors, 80)
    clean["accompany_note"] = clean_text(merged.get("accompany_note"), "accompany_note", errors, 200)

    event_date = clean_date(merged.get("event_date"), "event_date", errors)
    event_time = clean_time(merged.get("event_time"), "event_time", errors)
    clean["event_date"] = event_date.isoformat() if event_date else None
    clean["event_time"] = event_time.strftime("%H:%M") if event_time else None

    clean["location_lat"], clean["location_lng"] = clean_coordinates(
        merged.get("location_lat"), merged.get("location_lng"), "location", errors)
    clean["destination_lat"], clean["destination_lng"] = clean_coordinates(
        merged.get("destination_lat"), merged.get("destination_lng"), "destination", errors)

    needed = clean_number(merged.get("mates_needed"), "mates_needed", errors, 1, 20, integer=True)
    clean["mates_needed"] = needed if needed is not None else 1
    clean["budget"] = clean_number(merged.get("budget"), "budget", errors, 0, 1_000_000)

    reqs = merged.get("requirements", [])
    clean["requirements"] = []
    if reqs in (None, ""):
        reqs = []
    if not isinstance(reqs, list):
        errors["requirements"] = "must be a list of short strings"
    else:
        seen = set()
        for item in reqs:
            if not isinstance(item, str) or not item.strip() or len(item.strip()) > 40:
                errors["requirements"] = "each requirement must be a non-empty string of at most 40 characters"
                break
            if item.strip().lower() not in seen:
                seen.add(item.strip().lower())
                clean["requirements"].append(item.strip())
        if len(clean["requirements"]) > 10:
            errors["requirements"] = "at most 10 requirements are allowed"

    # Only Transport posts have a destination.
    if clean["category"] != "Transport":
        clean["destination_name"] = clean["destination_lat"] = clean["destination_lng"] = None

    # Rules that apply when the post is published ("Post Request" button).
    if clean["status"] == "active" and clean["category"]:
        for field in ("reason", "event_date", "location_name", "accompany_note"):
            if not clean[field] and field not in errors:
                errors[field] = "is required to post a request"
        if clean["category"] not in HOUSING and not clean["event_time"] and "event_time" not in errors:
            errors["event_time"] = "is required for Transport and Restaurant posts"
        if clean["category"] == "Transport" and not clean["destination_name"] and "destination_name" not in errors:
            errors["destination_name"] = "is required for Transport posts"
        if check_future and event_date and "event_date" not in errors and "event_time" not in errors:
            when = datetime.combine(event_date, event_time or time(23, 59))
            if when < datetime.now():
                errors["event_date"] = "date and time must not be in the past"

    if not clean["title"] and clean["category"]:
        clean["title"] = build_title(clean)
    return clean, errors


# --------------------------------------------------------------------------- row helpers
def fetch_post(db, post_id):
    return db.execute(
        """SELECT r.*, u.name AS poster_name, u.department AS poster_department
           FROM mate_requests r JOIN users u ON u.id = r.user_id WHERE r.id = ?""",
        (post_id,),
    ).fetchone()


def post_row_to_dict(row):
    d = {k: row[k] for k in row.keys()}
    d["requirements"] = json.loads(d.get("requirements") or "[]")
    return d


def event_datetime(row):
    if not row["event_date"]:
        return None
    d = datetime.strptime(row["event_date"], "%Y-%m-%d").date()
    t = datetime.strptime(row["event_time"], "%H:%M").time() if row["event_time"] else time(23, 59)
    return datetime.combine(d, t)


def effective_status(row):
    """'expired' is not stored: an active post whose date/time has passed is shown as expired."""
    if row["status"] != "active":
        return row["status"]
    when = event_datetime(row)
    return "expired" if when and when < datetime.now() else "active"


def seats_left(row):
    return max(0, row["mates_needed"] - row["mates_joined"])


def seats_label(row):
    n = seats_left(row)
    unit = "room" if row["category"] in HOUSING else "seat"
    return f"{n} {unit}{'' if n == 1 else 's'} left"


# --------------------------------------------------------------------------- distance + match score
def haversine_km(lat1, lng1, lat2, lng2):
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi, dlmb = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def distance_to(row, center):
    if not center or row["location_lat"] is None or row["location_lng"] is None:
        return None
    return haversine_km(center["lat"], center["lng"], row["location_lat"], row["location_lng"])


def resolve_center(lat, lng, viewer, name=None):
    """The user's chosen area: query lat/lng first, otherwise the area saved on their profile."""
    if lat is not None and lng is not None:
        return {"name": name or "Chosen area", "lat": lat, "lng": lng, "source": "query"}
    if viewer["area_lat"] is not None and viewer["area_lng"] is not None:
        return {"name": viewer["area_name"] or "Your area", "lat": viewer["area_lat"],
                "lng": viewer["area_lng"], "source": "profile"}
    return None


def _minutes(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def _norm_req(text):
    text = text.strip().lower()
    return text[len("habits:"):].strip() if text.startswith("habits:") else text


def viewer_tokens(viewer):
    tokens = {_norm_req(h) for h in json.loads(viewer["habits"] or "[]")}
    if viewer["department"]:
        tokens.add(f"dept: {viewer['department'].lower()}")
    if viewer["gender"]:
        tokens.add(f"gender: {viewer['gender'].lower()}")
    return tokens


def compute_match(viewer, row, dist_km, radius_km):
    """Rule-based match score: Time 30% + Area 30% + Budget 20% + Habits 20%.

    A factor with no data (e.g. the viewer saved no preferred time) is skipped and
    the remaining weights are re-normalised. Returns None if nothing can be scored.
    """
    parts = {}
    if viewer["preferred_time"] and row["event_time"]:
        diff = abs(_minutes(viewer["preferred_time"]) - _minutes(row["event_time"]))
        diff = min(diff, 1440 - diff)
        parts["time"] = max(0.0, 1 - diff / 240)
    if dist_km is not None:
        parts["area"] = max(0.0, 1 - dist_km / (2 * max(radius_km or 5, 0.5)))
    lo, hi, b = viewer["budget_min"], viewer["budget_max"], row["budget"]
    if b is not None and (lo is not None or hi is not None):
        if (lo is None or b >= lo) and (hi is None or b <= hi):
            parts["budget"] = 1.0
        else:
            bound = lo if (lo is not None and b < lo) else hi
            parts["budget"] = max(0.0, 1 - abs(b - bound) / max(bound, 1))
    tokens = viewer_tokens(viewer)
    if tokens:
        reqs = json.loads(row["requirements"] or "[]")
        if reqs:
            met = sum(1 for r in reqs if _norm_req(r) in tokens or _norm_req(r) == "gender: any")
            parts["habits"] = met / len(reqs)
        else:
            parts["habits"] = 1.0
    if not parts:
        return None
    total_weight = sum(MATCH_WEIGHTS[k] for k in parts)
    percent = round(sum(parts[k] * MATCH_WEIGHTS[k] for k in parts) / total_weight * 100)
    return {
        "percent": percent,
        "breakdown": [
            {"factor": k.capitalize(), "weight_percent": MATCH_WEIGHTS[k],
             "score_percent": round(parts[k] * 100) if k in parts else None}
            for k in MATCH_WEIGHTS
        ],
        "formula": "Time 30% + Area 30% + Budget 20% + Habits 20%; factors without data are skipped "
                   "and the remaining weights are re-normalised",
    }


# --------------------------------------------------------------------------- JSON shaping
def _place(name, lat, lng):
    if name is None and lat is None:
        return None
    return {"name": name, "lat": lat, "lng": lng}


def post_card(row, viewer_id, dist_km=None, match_percent=None):
    """The compact shape used by My Posts, Explore cards and map pins."""
    return {
        "id": row["id"],
        "category": row["category"],
        "title": row["title"],
        "status": effective_status(row),
        "location": _place(row["location_name"], row["location_lat"], row["location_lng"]),
        "destination": _place(row["destination_name"], row["destination_lat"], row["destination_lng"]),
        "area": row["area"],
        "event_date": row["event_date"],
        "event_time": row["event_time"],
        "mates_needed": row["mates_needed"],
        "mates_joined": row["mates_joined"],
        "seats_left": seats_left(row),
        "seats_label": seats_label(row),
        "budget": row["budget"],
        "currency": "BDT",
        "distance_km": round(dist_km, 1) if dist_km is not None else None,
        "match_percent": match_percent,
        "requirements": json.loads(row["requirements"] or "[]"),
        "poster": {"id": row["user_id"], "name": row["poster_name"]},
        "is_mine": row["user_id"] == viewer_id,
    }


def post_detail(row, viewer_id, dist_km=None, match=None):
    card = post_card(row, viewer_id, dist_km, match["percent"] if match else None)
    card.update({
        "reason": row["reason"],
        "accompany_note": row["accompany_note"],
        "poster": {"id": row["user_id"], "name": row["poster_name"], "department": row["poster_department"]},
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "closed_at": row["closed_at"],
    })
    return card


def public_user(user):
    return {
        "id": user["id"], "name": user["name"], "student_id": user["student_id"], "email": user["email"],
        "gender": user["gender"], "department": user["department"],
        "habits": json.loads(user["habits"] or "[]"), "preferred_time": user["preferred_time"],
        "area": {"name": user["area_name"], "lat": user["area_lat"], "lng": user["area_lng"],
                 "radius_km": user["radius_km"]} if user["area_lat"] is not None else None,
        "budget_min": user["budget_min"], "budget_max": user["budget_max"],
    }
