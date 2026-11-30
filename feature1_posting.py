"""FEATURE 1 - Mates & Mobility: Mate Request Posting.

A registered student can post a mate request (Transport, Restaurant, Roommate or
Housemate) and edit, close or delete their own posts.
"""
import json
from datetime import datetime

from flask import Blueprint, g, jsonify, request

from database import get_db
from helpers import (ApiError, effective_status, fetch_post, get_json_body, post_card, post_detail,
                     post_row_to_dict, require_auth, validate_post, build_title)
from maps_service import geocode

posts_bp = Blueprint("posts", __name__, url_prefix="/api/mate-requests")


def fill_coordinates(clean, previous=None):
    """Use Google Maps (or the offline gazetteer) to find lat/lng the client did not send."""
    filled = []
    for prefix in ("location", "destination"):
        name, lat = clean.get(f"{prefix}_name"), clean.get(f"{prefix}_lat")
        if not name:
            continue
        # On edit: the place was renamed but the old coordinates were kept -> they are stale.
        stale = (previous is not None and previous.get(f"{prefix}_name") != name
                 and lat == previous.get(f"{prefix}_lat"))
        if lat is not None and not stale:
            continue
        results, _ = geocode(name, limit=1)
        if results:
            clean[f"{prefix}_lat"], clean[f"{prefix}_lng"] = results[0]["lat"], results[0]["lng"]
            area_is_auto = previous is None or clean.get("area") in (None, previous.get("area"))
            if prefix == "location" and area_is_auto and results[0].get("area"):
                clean["area"] = results[0]["area"]
            filled.append(prefix)
        else:
            clean[f"{prefix}_lat"] = clean[f"{prefix}_lng"] = None
    return filled


def get_owned_post(post_id):
    row = fetch_post(get_db(), post_id)
    if row is None:
        raise ApiError("Mate request not found", 404)
    if row["user_id"] != g.user["id"]:
        raise ApiError("You can only change your own posts", 403)
    return row


# 1.3 -----------------------------------------------------------------------------------
@posts_bp.post("")
@require_auth
def create_mate_request():
    """POST /api/mate-requests : 'Post Request' (status=active) or 'Save draft' (status=draft)."""
    data = get_json_body()
    clean, errors = validate_post(data)
    if errors:
        raise ApiError("Validation failed", 400, errors)
    geocoded = fill_coordinates(clean)

    db = get_db()
    cur = db.execute(
        """INSERT INTO mate_requests
             (user_id, category, title, reason, event_date, event_time, location_name, location_lat,
              location_lng, destination_name, destination_lat, destination_lng, area, mates_needed,
              budget, requirements, accompany_note, status)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (g.user["id"], clean["category"], clean["title"], clean["reason"], clean["event_date"],
         clean["event_time"], clean["location_name"], clean["location_lat"], clean["location_lng"],
         clean["destination_name"], clean["destination_lat"], clean["destination_lng"], clean["area"],
         clean["mates_needed"], clean["budget"], json.dumps(clean["requirements"]),
         clean["accompany_note"], clean["status"]),
    )
    db.commit()
    row = fetch_post(db, cur.lastrowid)
    message = "Draft saved" if clean["status"] == "draft" else "Mate request posted"
    return jsonify({"message": message, "geocoded_by_server": geocoded,
                    "data": post_detail(row, g.user["id"])}), 201


# 1.4 -----------------------------------------------------------------------------------
@posts_bp.get("/mine")
@require_auth
def list_my_mate_requests():
    """GET /api/mate-requests/mine?status=active|closed|expired|draft|all : the 'My Posts' tabs."""
    wanted = request.args.get("status", "active").lower()
    if wanted not in ("active", "closed", "expired", "draft", "all"):
        raise ApiError("status must be one of: active, closed, expired, draft, all", 400)
    rows = get_db().execute(
        """SELECT r.*, u.name AS poster_name, u.department AS poster_department
           FROM mate_requests r JOIN users u ON u.id = r.user_id
           WHERE r.user_id = ? ORDER BY r.created_at DESC, r.id DESC""",
        (g.user["id"],),
    ).fetchall()
    counts = {"active": 0, "closed": 0, "expired": 0, "draft": 0}
    items = []
    for row in rows:
        state = effective_status(row)
        counts[state] += 1
        if wanted in ("all", state):
            card = post_card(row, g.user["id"])
            card["actions"] = {"active": ["edit", "close", "delete"], "expired": ["edit", "delete"],
                               "draft": ["edit", "delete"], "closed": ["delete"]}[state]
            items.append(card)
    return jsonify({"status": wanted, "counts": counts, "total": len(items), "data": items}), 200


# 1.5 -----------------------------------------------------------------------------------
@posts_bp.put("/<int:post_id>")
@require_auth
def edit_mate_request(post_id):
    """PUT /api/mate-requests/<id> : edit your own post. Send only the fields you want to change."""
    row = get_owned_post(post_id)
    if row["status"] == "closed":
        raise ApiError("A closed post cannot be edited", 409)
    data = get_json_body()
    existing = post_row_to_dict(row)
    if row["status"] == "active" and data.get("status") == "draft":
        raise ApiError("An active post cannot be moved back to draft", 409)

    publishing = row["status"] == "draft" and data.get("status") == "active"
    clean, errors = validate_post(
        data, existing=existing,
        check_future=("event_date" in data or "event_time" in data or publishing))
    if clean["mates_needed"] < row["mates_joined"]:
        errors["mates_needed"] = f"cannot be lower than the {row['mates_joined']} mate(s) who already joined"
    if errors:
        raise ApiError("Validation failed", 400, errors)

    # Keep an auto-generated title in sync with the edited places.
    if "title" not in data and existing["title"] == build_title(existing):
        clean["title"] = build_title(clean)
    geocoded = fill_coordinates(clean, previous=existing)

    db = get_db()
    db.execute(
        """UPDATE mate_requests SET category=?, title=?, reason=?, event_date=?, event_time=?,
               location_name=?, location_lat=?, location_lng=?, destination_name=?, destination_lat=?,
               destination_lng=?, area=?, mates_needed=?, budget=?, requirements=?, accompany_note=?,
               status=?, updated_at=datetime('now')
           WHERE id = ?""",
        (clean["category"], clean["title"], clean["reason"], clean["event_date"], clean["event_time"],
         clean["location_name"], clean["location_lat"], clean["location_lng"], clean["destination_name"],
         clean["destination_lat"], clean["destination_lng"], clean["area"], clean["mates_needed"],
         clean["budget"], json.dumps(clean["requirements"]), clean["accompany_note"], clean["status"], post_id),
    )
    db.commit()
    return jsonify({"message": "Mate request updated", "geocoded_by_server": geocoded,
                    "data": post_detail(fetch_post(db, post_id), g.user["id"])}), 200


# 1.6 -----------------------------------------------------------------------------------
@posts_bp.patch("/<int:post_id>/close")
@require_auth
def close_mate_request(post_id):
    """PATCH /api/mate-requests/<id>/close : the post stops appearing in Explore."""
    row = get_owned_post(post_id)
    if row["status"] == "closed":
        raise ApiError("This post is already closed", 409)
    if row["status"] == "draft":
        raise ApiError("A draft cannot be closed: post it or delete it", 409)
    db = get_db()
    db.execute("UPDATE mate_requests SET status='closed', closed_at=datetime('now'), "
               "updated_at=datetime('now') WHERE id = ?", (post_id,))
    db.commit()
    return jsonify({"message": "Mate request closed",
                    "data": post_detail(fetch_post(db, post_id), g.user["id"])}), 200


# 1.7 -----------------------------------------------------------------------------------
@posts_bp.delete("/<int:post_id>")
@require_auth
def delete_mate_request(post_id):
    """DELETE /api/mate-requests/<id> : permanently remove your own post."""
    get_owned_post(post_id)
    db = get_db()
    db.execute("DELETE FROM mate_requests WHERE id = ?", (post_id,))
    db.commit()
    return jsonify({"message": "Mate request deleted", "id": post_id}), 200
