"""HydraTrack Pro — Flask backend.

Local dev:   python app.py
Production:  gunicorn app:app   (Railway uses the Procfile)
"""
import os
from flask import Flask, send_from_directory
from flask_cors import CORS
from database import db, initialize_db
from routes.auth          import auth_bp
from routes.devices       import devices_bp
from routes.readings      import readings_bp
from routes.consumption   import consumption_bp
from routes.reports       import reports_bp
from routes.proxy         import proxy_bp
from routes.admin         import admin_bp
from routes.ai            import ai_bp
from routes.dashboard     import dashboard_bp
from routes.esp32_capture import esp32_bp
from routes.esp32_device  import esp32_device_bp
from routes.images        import images_bp   # ← NEW: image captures API
from routes.seed          import seed_bp


def create_app():
    app = Flask(__name__, static_folder='static', template_folder='templates')

    app.config['SECRET_KEY'] = os.environ.get(
        'SECRET_KEY', 'hydratrack-local-dev-secret-key-do-not-change'
    )

    db_url = os.environ.get('DATABASE_URL', 'sqlite:///hydratrack.db')
    if db_url.startswith('postgres://'):
        db_url = db_url.replace('postgres://', 'postgresql://', 1)
    app.config['SQLALCHEMY_DATABASE_URI'] = db_url
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

    # Max upload size: 15 MB (ESP32 UXGA JPEG ≈ 100–500 KB, generous headroom)
    app.config['MAX_CONTENT_LENGTH'] = 15 * 1024 * 1024

    CORS(app, resources={r'/api/*': {'origins': '*'}})
    db.init_app(app)

    app.register_blueprint(auth_bp,          url_prefix='/api/auth')
    app.register_blueprint(devices_bp,       url_prefix='/api/devices')
    app.register_blueprint(readings_bp,      url_prefix='/api/readings')
    app.register_blueprint(consumption_bp,   url_prefix='/api/consumption')
    app.register_blueprint(reports_bp,       url_prefix='/api/reports')
    app.register_blueprint(proxy_bp,         url_prefix='/api/proxy')
    app.register_blueprint(admin_bp,         url_prefix='/api/admin')
    app.register_blueprint(ai_bp,            url_prefix='/api/ai')
    app.register_blueprint(dashboard_bp,     url_prefix='')
    app.register_blueprint(esp32_bp,         url_prefix='/api/esp32')
    app.register_blueprint(esp32_device_bp,  url_prefix='/api/esp32')
    app.register_blueprint(images_bp,        url_prefix='/api/images')  # ← NEW
    app.register_blueprint(seed_bp,          url_prefix='/api/seed')

    # Serve uploaded meter images from static/captures/
    @app.route('/static/captures/<path:filename>')
    def serve_capture(filename):
        captures_dir = os.path.join(app.root_path, 'static', 'captures')
        return send_from_directory(captures_dir, filename)

    with app.app_context():
        db.create_all()
        initialize_db()
        # Ensure captures directory exists
        captures_dir = os.path.join(app.root_path, 'static', 'captures')
        os.makedirs(captures_dir, exist_ok=True)
        print('DATABASE PATH:', db.engine.url)
        print('CAPTURES DIR:', captures_dir)
        # Auto-migrate: add image_data column if missing
        try:
            with db.engine.connect() as conn:
                conn.execute(db.text(
                    "ALTER TABLE image_captures ADD COLUMN IF NOT EXISTS image_data TEXT"
                ))
                conn.commit()
            print("Migration: image_data column ready")
        except Exception as _me:
            print(f"Migration note: {_me}")

    return app


app = create_app()

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=False)
