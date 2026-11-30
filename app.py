"""Mates & Mobility API - application factory and entry point.

Run:  python app.py        (listens on port 1591 = last four digits of student id 24301591)
"""
import config
from flask import Flask, jsonify
from werkzeug.exceptions import HTTPException
from flask import Flask, render_template


from auth_routes import auth_bp
from database import close_db, init_db
from feature1_posting import posts_bp
from feature2_explore import explore_bp
from helpers import ApiError



def create_app(overrides=None):
    app = Flask(__name__)
    app.config.from_object(config)
    if overrides:
        app.config.update(overrides)
    app.json.sort_keys = False          # keep the key order used in the code
    init_db(app.config["DATABASE_PATH"])
    app.teardown_appcontext(close_db)

    app.register_blueprint(auth_bp)
    app.register_blueprint(posts_bp)
    app.register_blueprint(explore_bp)

    @app.get("/")
    @app.get("/api/health")
    @app.route("/mates")
    def mates_ui():
        return render_template("mates.html")



    def health():
        return jsonify({"service": "Mates & Mobility API", "status": "ok", "port": app.config["PORT"]})

    @app.errorhandler(ApiError)
    def handle_api_error(err):
        body = {"error": err.message}
        if err.details:
            body["details"] = err.details
        return jsonify(body), err.status

    @app.errorhandler(HTTPException)
    def handle_http_error(err):
        return jsonify({"error": err.description}), err.code

    @app.errorhandler(Exception)
    def handle_unexpected(err):
        app.logger.exception(err)
        return jsonify({"error": "Internal server error"}), 500

    return app


if __name__ == "__main__":
    application = create_app()
    print(f"Mates & Mobility API running on http://127.0.0.1:{config.PORT}")
    application.run(host=config.HOST, port=config.PORT, debug=False)
