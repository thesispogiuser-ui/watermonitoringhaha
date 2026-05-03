"""
database.py — SQLAlchemy models for BSU-Lipa Water Monitoring System
FIX: Each db.relationship() now has a UNIQUE backref name so SQLAlchemy
     does not raise duplicate backref error on startup.
"""
from flask_sqlalchemy import SQLAlchemy
from datetime import datetime
from werkzeug.security import generate_password_hash

db = SQLAlchemy()


class User(db.Model):
    __tablename__ = 'users'
    id          = db.Column(db.Integer, primary_key=True)
    first_name  = db.Column(db.String(255), nullable=False)
    last_name   = db.Column(db.String(255), nullable=False)
    email       = db.Column(db.String(255), unique=True, nullable=False)
    username    = db.Column(db.String(255), unique=True, nullable=False)
    password    = db.Column(db.Text, nullable=False)
    is_admin    = db.Column(db.Boolean, default=False)
    is_approved = db.Column(db.Boolean, default=False)
    created_at  = db.Column(db.DateTime, default=datetime.utcnow)
    reports     = db.relationship('Report',      backref='author', lazy=True)
    sessions    = db.relationship('UserSession', backref='user',   lazy=True)

    def to_dict(self):
        return {'id':self.id,'first_name':self.first_name,'last_name':self.last_name,
                'email':self.email,'username':self.username,'is_admin':self.is_admin,
                'is_approved':self.is_approved,
                'created_at':self.created_at.isoformat() if self.created_at else None}


class ESP32Device(db.Model):
    __tablename__ = 'esp32_devices'
    id          = db.Column(db.Integer, primary_key=True)
    device_code = db.Column(db.String(50), unique=True, nullable=False)
    location    = db.Column(db.String(255))
    ip_address  = db.Column(db.String(50))
    status      = db.Column(db.String(50), default='active')
    submeters   = db.relationship('Submeter', backref='device', lazy=True)

    def to_dict(self):
        return {'id':self.id,'device_code':self.device_code,'location':self.location,
                'ip_address':self.ip_address,'status':self.status}


class Submeter(db.Model):
    __tablename__ = 'submeters'
    id             = db.Column(db.Integer, primary_key=True)
    submeter_code  = db.Column(db.String(50), unique=True, nullable=False)
    device_id      = db.Column(db.Integer, db.ForeignKey('esp32_devices.id'))
    type           = db.Column(db.String(1))
    baseline       = db.Column(db.Numeric(12, 4), default=0)

    # FIX: unique backref names — was all 'submeter' which caused SQLAlchemy conflict
    readings             = db.relationship('MeterReading',      backref='submeter_ref',      lazy=True)
    daily_consumptions   = db.relationship('DailyConsumption',  backref='submeter_daily',    lazy=True)
    monthly_consumptions = db.relationship('MonthlyConsumption',backref='submeter_monthly',  lazy=True)
    recommendations      = db.relationship('Recommendation',    backref='submeter_reco',     lazy=True)

    def to_dict(self):
        return {'id':self.id,'submeter_code':self.submeter_code,'device_id':self.device_id,
                'type':self.type,'baseline':float(self.baseline) if self.baseline else 0}


class MeterReading(db.Model):
    __tablename__ = 'meter_readings'
    id           = db.Column(db.Integer, primary_key=True)
    submeter_id  = db.Column(db.Integer, db.ForeignKey('submeters.id'))
    ocr_value    = db.Column(db.Numeric(12, 4), nullable=False)
    reading_time = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {'id':self.id,'submeter_id':self.submeter_id,
                'ocr_value':float(self.ocr_value) if self.ocr_value is not None else None,
                'reading_time':self.reading_time.isoformat()+'Z' if self.reading_time else None}


class DailyConsumption(db.Model):
    __tablename__ = 'daily_consumption'
    id           = db.Column(db.Integer, primary_key=True)
    submeter_id  = db.Column(db.Integer, db.ForeignKey('submeters.id'))
    reading_date = db.Column(db.Date, nullable=False)
    consumption  = db.Column(db.Numeric(12, 4), default=0)

    def to_dict(self):
        return {'id':self.id,'submeter_id':self.submeter_id,
                'reading_date':self.reading_date.isoformat() if self.reading_date else None,
                'consumption':float(self.consumption) if self.consumption is not None else 0}


class MonthlyConsumption(db.Model):
    __tablename__ = 'monthly_consumption'
    id          = db.Column(db.Integer, primary_key=True)
    submeter_id = db.Column(db.Integer, db.ForeignKey('submeters.id'))
    month       = db.Column(db.Date, nullable=False)
    consumption = db.Column(db.Numeric(12, 4), default=0)

    def to_dict(self):
        return {'id':self.id,'submeter_id':self.submeter_id,
                'month':self.month.isoformat() if self.month else None,
                'consumption':float(self.consumption) if self.consumption is not None else 0}


class Report(db.Model):
    __tablename__ = 'reports'
    id           = db.Column(db.Integer, primary_key=True)
    report_name  = db.Column(db.String(255))
    report_date  = db.Column(db.DateTime, default=datetime.utcnow)
    generated_by = db.Column(db.Integer, db.ForeignKey('users.id'))

    def to_dict(self):
        return {'id':self.id,'report_name':self.report_name,
                'report_date':self.report_date.isoformat() if self.report_date else None}


class SystemLog(db.Model):
    __tablename__ = 'system_logs'
    id         = db.Column(db.Integer, primary_key=True)
    log_type   = db.Column(db.String(50))
    message    = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {'id':self.id,'log_type':self.log_type,'message':self.message,
                'created_at':self.created_at.isoformat() if self.created_at else None}


class UserSession(db.Model):
    __tablename__ = 'user_sessions'
    id            = db.Column(db.Integer, primary_key=True)
    user_id       = db.Column(db.Integer, db.ForeignKey('users.id'))
    session_token = db.Column(db.Text)
    expires_at    = db.Column(db.DateTime)

    def to_dict(self):
        return {'id':self.id,'user_id':self.user_id}


class Recommendation(db.Model):
    __tablename__ = 'recommendations'
    id             = db.Column(db.Integer, primary_key=True)
    submeter_id    = db.Column(db.Integer, db.ForeignKey('submeters.id'))
    recommendation = db.Column(db.Text)
    created_at     = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {'id':self.id,'submeter_id':self.submeter_id,
                'recommendation':self.recommendation,
                'created_at':self.created_at.isoformat() if self.created_at else None}


def initialize_db():
    if not User.query.filter_by(username='admin').first():
        db.session.add(User(
            first_name='Admin', last_name='User',
            email='admin@watermonitoring.local',
            username='admin',
            password=generate_password_hash('admin123'),
            is_admin=True, is_approved=True,
        ))
        db.session.commit()
        print('[Water Monitor] Default admin → admin / admin123')

    # ── Test account: boss / boss (change before production!) ──
    if not User.query.filter_by(username='boss').first():
        db.session.add(User(
            first_name='Boss', last_name='User',
            email='boss@watermonitoring.local',
            username='boss',
            password=generate_password_hash('boss'),
            is_admin=True, is_approved=True,
        ))
        db.session.commit()
        print('[Water Monitor] Test account created → boss / boss  ⚠ CHANGE BEFORE PRODUCTION')

    if not ESP32Device.query.first():
        dev = ESP32Device(device_code='ESP32-CAM-01', location='Water Meter 1',
                          ip_address='', status='active')
        db.session.add(dev)
        db.session.flush()
        db.session.add(Submeter(submeter_code='SUB-A', device_id=dev.id, type='A', baseline=0))
        db.session.commit()
        print('[Water Monitor] Default device + Submeter 1 seeded')

    # ── Cleanup: remove legacy Submeter 2 (type='B') if present ──
    # The system is single-submeter only. Remove any 'B' submeters and their
    # cascading data so the dashboard never sees them.
    #
    # Deletion ORDER matters because of FK constraints in PostgreSQL:
    #   image_captures.reading_id  → meter_readings.id      (must clear children first)
    #   image_captures.submeter_id → submeters.id
    #   meter_readings.submeter_id → submeters.id
    #   daily_consumption.submeter_id, monthly_consumption.submeter_id,
    #   recommendations.submeter_id → submeters.id
    #
    # Order: image_captures → recommendations → daily/monthly → meter_readings → submeter
    # Wrapped in try/except: a cleanup failure must never crash the app boot.
    try:
        legacy = Submeter.query.filter_by(type='B').all()
        if legacy:
            for sub in legacy:
                # Collect every reading id that belongs to this submeter — any
                # ImageCapture pointing at one of these readings has to go first.
                reading_ids = [
                    r.id for r in MeterReading.query
                    .with_entities(MeterReading.id)
                    .filter_by(submeter_id=sub.id).all()
                ]

                # 1. Delete image_captures (they FK to both submeter AND meter_readings)
                if reading_ids:
                    ImageCapture.query.filter(
                        db.or_(
                            ImageCapture.submeter_id == sub.id,
                            ImageCapture.reading_id.in_(reading_ids),
                        )
                    ).delete(synchronize_session=False)
                else:
                    ImageCapture.query.filter_by(submeter_id=sub.id).delete(synchronize_session=False)

                # 2. Other dependents (no FK between each other, only FK to submeter)
                Recommendation.query.filter_by(submeter_id=sub.id).delete(synchronize_session=False)
                DailyConsumption.query.filter_by(submeter_id=sub.id).delete(synchronize_session=False)
                MonthlyConsumption.query.filter_by(submeter_id=sub.id).delete(synchronize_session=False)

                # 3. Now safe to delete the readings themselves
                MeterReading.query.filter_by(submeter_id=sub.id).delete(synchronize_session=False)

                # 4. Finally the submeter row
                db.session.delete(sub)

            db.session.commit()
            print(f'[Water Monitor] Removed {len(legacy)} legacy Submeter 2 record(s) and related data')
    except Exception as cleanup_err:
        # Don't let cleanup errors take the whole app down. Roll the session
        # back so subsequent queries on this session don't fail.
        db.session.rollback()
        print(f'[Water Monitor] Submeter 2 cleanup skipped — {cleanup_err}')


class ImageCapture(db.Model):
    """Stores the URL/path and base64 data of each meter image uploaded by the ESP32."""
    __tablename__ = 'image_captures'
    id           = db.Column(db.Integer, primary_key=True)
    submeter_id  = db.Column(db.Integer, db.ForeignKey('submeters.id'))
    reading_id   = db.Column(db.Integer, db.ForeignKey('meter_readings.id'), nullable=True)
    image_url    = db.Column(db.Text, nullable=False)   # relative URL e.g. /static/captures/...
    image_data   = db.Column(db.Text, nullable=True)    # base64 JPEG — survives redeploys
    captured_at  = db.Column(db.DateTime, default=datetime.utcnow)
    ocr_value    = db.Column(db.Numeric(12, 4), nullable=True)
    confidence   = db.Column(db.String(20), nullable=True)
    device_ip    = db.Column(db.String(50), nullable=True)

    def to_dict(self):
        # Serve base64 data URI if file may be gone after redeploy
        img_src = self.image_url
        if self.image_data:
            img_src = 'data:image/jpeg;base64,' + self.image_data
        return {
            'id':          self.id,
            'submeter_id': self.submeter_id,
            'reading_id':  self.reading_id,
            'image_url':   img_src,
            'captured_at': self.captured_at.isoformat() + 'Z' if self.captured_at else None,
            'ocr_value':   float(self.ocr_value) if self.ocr_value is not None else None,
            'confidence':  self.confidence,
            'device_ip':   self.device_ip,
        }
