"""FEATURE 2 - Mates & Mobility: Browse, Filter & Map View.

Users browse mate requests, filter them (category, date, area, budget, seats/rooms left),
see them on a Google Maps view and read the distance from their chosen area.
"""
import calendar
from datetime import date, datetime, timedelta

from flask import Blueprint, g, jsonify, request

from database import get_db
from helpers import (CATEGORIES, ApiError, clean_date, clean_number, clean_text, compute_match,
                     distance_to, event_datetime, effective_status, fetch_post, post_card,
                     post_detail, require_auth, resolve_center, seats_left)
from maps_service import geocode

explore_bp = Blueprint("explore", __name__, url_prefix="/api")

SORTS = ("best_match", "nearest", "soonest", "newest", "budget_low")
PERIODS = ("today", "this_week", "this_month")


def parse_filters(args, with_bounds=False):
    """Read and validate the query string shared by the list and the map endpoints."""
    errors = {}
    f = {"category": None}

    cat = (args.get("category") or "").strip()
    if cat and cat.lower() != "all":
        match = [c for c in CATEGORIES if c.lower() == cat.lower()]
        if match:
            f["category"] = match[0]
        else:
            errors["category"] = f"must be one of: all, {', '.join(CATEGORIES)}"

    exact = clean_date(args.get("date"), "date", errors)
    d_from = clean_date(args.get("date_from"), "date_from", errors)
    d_to = clean_date(args.get("date_to"), "date_to", errors)
    if exact:
        d_from = d_to = exact
    period = (args.get("period") or "").strip().lower()
    if period and not (exact or d_from or d_to):
        today = date.today()
        if period == "today":
            d_from, d_to = today, today
        elif period == "this_week":          # today + the next 7 days
            d_from, d_to = today, today + timedelta(days=7)
        elif period == "this_month":
            d_from, d_to = today, today.replace(day=calendar.monthrange(today.year, today.month)[1])
        else:
            errors["period"] = f"must be one of: {', '.join(PERIODS)}"
    if d_from and d_to and d_from > d_to:
        errors["date_from"] = "must not be after date_to"
    f["date_from"] = d_from.isoformat() if d_from else None
    f["date_to"] = d_to.isoformat() if d_to else None

    f["budget_min"] = clean_number(args.get("budget_min"), "budget_min", errors, 0)
    f["budget_max"] = clean_number(args.get("budget_max"), "budget_max", errors, 0)
    if f["budget_min"] is not None and f["budget_max"] is not None and f["budget_min"] > f["budget_max"]:
        errors["budget_min"] = "must not be greater than budget_max"

    seats = clean_number(args.get("min_seats"), "min_seats", errors, 0, 20, integer=True)
    f["min_seats"] = 1 if seats is None else seats      # full posts are hidden unless min_seats=0

    f["lat"] = clean_number(args.get("lat"), "lat", errors, -90, 90)
    f["lng"] = clean_number(args.get("lng"), "lng", errors, -180, 180)
    if (f["lat"] is None) != (f["lng"] is None) and "lat" not in errors and "lng" not in errors:
        errors["lat"] = "lat and lng must be sent together"
    f["radius_km"] = clean_number(args.get("radius_km"), "radius_km", errors, 0.1, 100)
    f["area"] = clean_text(args.get("area"), "area", errors, 80)
    f["q"] = clean_text(args.get("q"), "q", errors, 80)

    sort = (args.get("sort") or "best_match").lower()
    if sort not in SORTS:
        errors["sort"] = f"must be one of: {', '.join(SORTS)}"
    f["sort"] = sort

    f["page"] = clean_number(args.get("page"), "page", errors, 1, integer=True) or 1
    f["limit"] = clean_number(args.get("limit"), "limit", errors, 1, 100, integer=True) or 20

    f["bounds"] = None
    if with_bounds:
        b = {k: clean_number(args.get(k), k, errors, -180, 180) for k in ("north", "south", "east", "west")}
        if any(v is not None for v in b.values()):
            if any(v is None for v in b.values()):
                errors.setdefault("north", "north, south, east and west must all be sent together")
            else:
                f["bounds"] = b
    if errors:
        raise ApiError("Invalid filter values", 400, errors)
    return f


def search_posts(f, viewer):
    """Apply the filters, then compute distance + match score and sort."""
    center = resolve_center(f["lat"], f["lng"], viewer)
    if f["radius_km"] is not None and center is None:
        raise ApiError("radius_km needs lat and lng (or an area saved on your profile)", 400)

    sql = ["""SELECT r.*, u.name AS poster_name, u.department AS poster_department
              FROM mate_requests r JOIN users u ON u.id = r.user_id WHERE r.status = 'active'"""]
    params = []
    if f["category"]:
        sql.append("AND r.category = ?"); params.append(f["category"])
    if f["date_from"]:
        sql.append("AND r.event_date >= ?"); params.append(f["date_from"])
    if f["date_to"]:
        sql.append("AND r.event_date <= ?"); params.append(f["date_to"])
    if f["budget_min"] is not None:
        sql.append("AND COALESCE(r.budget, 0) >= ?"); params.append(f["budget_min"])
    if f["budget_max"] is not None:
        sql.append("AND COALESCE(r.budget, 0) <= ?"); params.append(f["budget_max"])
    if f["area"]:
        like = f"%{f['area'].lower()}%"
        sql.append("AND (LOWER(COALESCE(r.area,'')) LIKE ? OR LOWER(r.location_name) LIKE ? "
                   "OR LOWER(COALESCE(r.destination_name,'')) LIKE ?)")
        params += [like, like, like]
    if f["q"]:
        like = f"%{f['q'].lower()}%"
        sql.append("AND (LOWER(r.title) LIKE ? OR LOWER(COALESCE(r.reason,'')) LIKE ? "
                   "OR LOWER(r.location_name) LIKE ?)")
        params += [like, like, like]
    if f["bounds"]:
        b = f["bounds"]
        sql.append("AND r.location_lat BETWEEN ? AND ? AND r.location_lng BETWEEN ? AND ?")
        params += [b["south"], b["north"], b["west"], b["east"]]

    score_radius = f["radius_km"] or viewer["radius_km"] or 5
    results = []
    for row in get_db().execute(" ".join(sql), params).fetchall():
        if effective_status(row) != "active" or seats_left(row) < f["min_seats"]:
            continue
        dist = distance_to(row, center)
        if f["radius_km"] is not None and (dist is None or dist > f["radius_km"]):
            continue
        results.append((row, dist, compute_match(viewer, row, dist, score_radius)))

    when = lambda t: event_datetime(t[0]) or datetime.max
    sort = f["sort"]
    if sort == "best_match":
        results.sort(key=lambda t: (-(t[2]["percent"] if t[2] else -1), when(t)))
    elif sort == "nearest":
        results.sort(key=lambda t: (t[1] is None, t[1] or 0, when(t)))
    elif sort == "soonest":
        results.sort(key=when)
    elif sort == "newest":
        results.sort(key=lambda t: t[0]["id"], reverse=True)
    elif sort == "budget_low":
        results.sort(key=lambda t: ((t[0]["budget"] or 0), when(t)))
    return center, results


def applied(f):
    keys = ("category", "date_from", "date_to", "area", "q", "budget_min", "budget_max", "min_seats", "radius_km")
    return {k: f[k] for k in keys if f[k] is not None}


# 2.1 -----------------------------------------------------------------------------------
@explore_bp.get("/explore")
@require_auth
def browse_mate_requests():
    """GET /api/explore : browse + filter (category, date, area, budget, seats/rooms left)."""
    f = parse_filters(request.args)
    center, results = search_posts(f, g.user)
    total = len(results)
    start = (f["page"] - 1) * f["limit"]
    page_items = results[start:start + f["limit"]]
    return jsonify({
        "meta": {"total": total, "page": f["page"], "limit": f["limit"],
                 "pages": max(1, -(-total // f["limit"])), "sort": f["sort"],
                 "center": center, "filters": applied(f)},
        "data": [post_card(row, g.user["id"], dist, match["percent"] if match else None)
                 for row, dist, match in page_items],
    }), 200


# 2.2 -----------------------------------------------------------------------------------
@explore_bp.get("/explore/map")
@require_auth
def map_view_pins():
    """GET /api/explore/map : the same filters, returned as numbered map pins for Google Maps."""
    f = parse_filters(request.args, with_bounds=True)
    center, results = search_posts(f, g.user)
    pins = []
    for row, dist, match in results[:f["limit"]]:
        if row["location_lat"] is None:
            continue
        card = post_card(row, g.user["id"], dist, match["percent"] if match else None)
        pins.append({
            "pin_number": len(pins) + 1, "id": row["id"], "category": row["category"],
            "lat": row["location_lat"], "lng": row["location_lng"],
            "destination": card["destination"], "distance_km": card["distance_km"],
            "seats_left": card["seats_left"],
            "popup": {"title": row["title"],
                      "meta": " · ".join(p for p in (
                          f"{card['distance_km']} km" if card["distance_km"] is not None else None,
                          card["seats_label"]) if p)},
        })
    return jsonify({"center": center, "radius_km": f["radius_km"], "total": len(pins),
                    "filters": applied(f), "pins": pins}), 200


# 2.3 -----------------------------------------------------------------------------------
@explore_bp.get("/mate-requests/<int:post_id>")
@require_auth
def mate_request_details(post_id):
    """GET /api/mate-requests/<id> : post details, distance from your area and the match score."""
    db = get_db()
    row = fetch_post(db, post_id)
    if row is None or (row["status"] == "draft" and row["user_id"] != g.user["id"]):
        raise ApiError("Mate request not found", 404)
    errors = {}
    lat = clean_number(request.args.get("lat"), "lat", errors, -90, 90)
    lng = clean_number(request.args.get("lng"), "lng", errors, -180, 180)
    if errors or (lat is None) != (lng is None):
        raise ApiError("lat and lng must be valid numbers sent together", 400, errors or None)
    center = resolve_center(lat, lng, g.user)
    dist = distance_to(row, center)
    match = compute_match(g.user, row, dist, g.user["radius_km"])
    detail = post_detail(row, g.user["id"], dist, match)
    return jsonify({
        "data": detail,
        "match": match,
        "mini_map": {"center": center, "pin": detail["location"], "destination": detail["destination"],
                     "distance_km": detail["distance_km"]},
    }), 200


# 2.4 -----------------------------------------------------------------------------------
@explore_bp.get("/maps/geocode")
@require_auth
def geocode_address():
    """GET /api/maps/geocode?address=... : turn a typed place into coordinates (Google Maps Geocoding)."""
    address = (request.args.get("address") or "").strip()
    if not address:
        raise ApiError("address query parameter is required", 400)
    errors = {}
    limit = clean_number(request.args.get("limit"), "limit", errors, 1, 10, integer=True) or 5
    if errors:
        raise ApiError("Invalid limit", 400, errors)
    results, warning = geocode(address, limit)
    body = {"query": address, "count": len(results), "results": results}
    if warning:
        body["warning"] = warning
    return jsonify(body), 200
