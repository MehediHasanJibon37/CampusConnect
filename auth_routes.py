"""Supporting APIs: a registered student is needed before posting (Feature 1)."""
import json
import re

from flask import Blueprint, jsonify
from werkzeug.security import check_password_hash, generate_password_hash

from database import get_db
from helpers import (GENDERS, ApiError, clean_number, clean_text, clean_time, clean_coordinates,
                     get_json_body, make_token, public_user)

auth_bp = Blueprint("auth", __name__, url_prefix="/api/auth")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@auth_bp.post("/register")
def register_student():
    data = get_json_body()
    errors = {}
    name = clean_text(data.get("name"), "name", errors, 80, required=True)
    sid_raw = data.get("student_id")
    student_id = clean_text(str(sid_raw) if sid_raw is not None else None, "student_id", errors, 12, required=True)
    if student_id and not student_id.isdigit():
        errors["student_id"] = "must contain digits only"
    email = clean_text(data.get("email"), "email", errors, 120, required=True)
    if email and not EMAIL_RE.match(email):
        errors["email"] = "is not a valid email address"
    password = data.get("password")
    if not isinstance(password, str) or not (8 <= len(password) <= 72):
        errors["password"] = "is required and must be 8 to 72 characters"

    # Optional profile used by the Explore screen (distance + match score).
    gender = clean_text(data.get("gender"), "gender", errors, 10)
    if gender:
        match = [g for g in GENDERS if g.lower() == gender.lower()]
        gender = match[0] if match else None
        if not gender:
            errors["gender"] = f"must be one of: {', '.join(GENDERS)}"
    department = clean_text(data.get("department"), "department", errors, 30)
    habits = data.get("habits", [])
    if not isinstance(habits, list) or not all(isinstance(h, str) and 0 < len(h.strip()) <= 40 for h in habits):
        errors["habits"] = "must be a list of short strings"
        habits = []
    preferred_time = clean_time(data.get("preferred_time"), "preferred_time", errors)
    area_name = clean_text(data.get("area_name"), "area_name", errors, 80)
    area_lat, area_lng = clean_coordinates(data.get("area_lat"), data.get("area_lng"), "area", errors)
    radius = clean_number(data.get("radius_km"), "radius_km", errors, 0.5, 100)
    budget_min = clean_number(data.get("budget_min"), "budget_min", errors, 0)
    budget_max = clean_number(data.get("budget_max"), "budget_max", errors, 0)
    if budget_min is not None and budget_max is not None and budget_min > budget_max:
        errors["budget_min"] = "must not be greater than budget_max"
    if errors:
        raise ApiError("Validation failed", 400, errors)

    db = get_db()
    email = email.lower()
    if db.execute("SELECT 1 FROM users WHERE email = ? OR student_id = ?", (email, student_id)).fetchone():
        raise ApiError("A student with this email or student_id is already registered", 409)

    cur = db.execute(
        """INSERT INTO users (name, student_id, email, password_hash, gender, department, habits,
                              preferred_time, area_name, area_lat, area_lng, radius_km, budget_min, budget_max)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (name, student_id, email, generate_password_hash(password, method="pbkdf2:sha256"), gender, department,
         json.dumps([h.strip() for h in habits]), preferred_time.strftime("%H:%M") if preferred_time else None,
         area_name, area_lat, area_lng, radius if radius is not None else 5, budget_min, budget_max),
    )
    db.commit()
    user = db.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
    return jsonify({"message": "Registered", "token": make_token(user["id"]), "user": public_user(user)}), 201


@auth_bp.post("/login")
def login_student():
    data = get_json_body()
    email, password = data.get("email"), data.get("password")
    if not isinstance(email, str) or not isinstance(password, str) or not email or not password:
        raise ApiError("email and password are required", 400)
    user = get_db().execute("SELECT * FROM users WHERE email = ?", (email.strip().lower(),)).fetchone()
    if user is None or not check_password_hash(user["password_hash"], password):
        raise ApiError("Invalid email or password", 401)
    return jsonify({"message": "Logged in", "token": make_token(user["id"]), "user": public_user(user)}), 200
