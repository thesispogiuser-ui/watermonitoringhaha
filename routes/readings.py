"""
routes/readings.py — Meter reading CRUD + manual ingestion endpoint.

Same single fix as esp32_capture.py: when bumping today's DailyConsumption
we use the **Manila** calendar date instead of UTC, so a reading taken at
e.g. 5 AM PH (= 9 PM UTC the previous day) lands on today's row, not
yesterday's.
"""

from flask import Blueprint, request, jsonify
from datetime import datetime, date, timedelta, timezone
from database import db, MeterReading, Submeter, DailyConsumption, SystemLog
from auth_utils import login_required

readings_bp = Blueprint('readings', __name__)

PH_TZ = timezone(timedelta(hours=8))


def _ph_today() -> date:
    return datetime.utcnow().replace(tzinfo=timezone.utc).astimezone(PH_TZ).date()


# ── POST /api/readings/ingest ─────────────────────────────────────
@readings_bp.route('/ingest', methods=['POST'])
@login_required
def ingest_reading(current_user):
    data = request.get_json() or {}
    submeter_id = data.get('submeter_id')
    ocr_value   = data.get('ocr_value')

    if submeter_id is None or ocr_value is None:
        return jsonify({'error': 'submeter_id and ocr_value are required'}), 400

    sub = Submeter.query.get(submeter_id)
    if not sub:
        return jsonify({'error': f'Submeter {submeter_id} not found'}), 404

    reading = MeterReading(
        submeter_id  = submeter_id,
        ocr_value    = ocr_value,
        reading_time = datetime.utcnow(),
    )
    db.session.add(reading)

    today_ph = _ph_today()
    daily = DailyConsumption.query.filter_by(
        submeter_id  = submeter_id,
        reading_date = today_ph,
    ).first()

    prev = (
        MeterReading.query
        .filter(MeterReading.submeter_id == submeter_id)
        .filter(MeterReading.reading_time < reading.reading_time)
        .order_by(MeterReading.reading_time.desc())
        .first()
    )
    delta = max(0, float(ocr_value) - float(prev.ocr_value)) if prev else 0

    if daily:
        daily.consumption = float(daily.consumption) + delta
    else:
        db.session.add(DailyConsumption(
            submeter_id  = submeter_id,
            reading_date = today_ph,
            consumption  = delta,
        ))

    db.session.add(SystemLog(
        log_type = 'reading',
        message  = f'Submeter {submeter_id} OCR={ocr_value} Δ={delta:.4f}',
    ))

    db.session.commit()
    return jsonify({'message': 'Reading saved', 'reading': reading.to_dict()}), 201


# ── GET /api/readings/ ────────────────────────────────────────────
@readings_bp.route('/', methods=['GET'])
@login_required
def list_readings(current_user):
    submeter_id = request.args.get('submeter_id', type=int)
    limit       = request.args.get('limit', 100, type=int)

    query = MeterReading.query
    if submeter_id:
        query = query.filter_by(submeter_id=submeter_id)
    readings = query.order_by(MeterReading.reading_time.desc()).limit(limit).all()
    return jsonify([r.to_dict() for r in readings]), 200


# ── GET /api/readings/latest ──────────────────────────────────────
@readings_bp.route('/latest', methods=['GET'])
@login_required
def latest_reading(current_user):
    submeter_id = request.args.get('submeter_id', type=int)
    query = MeterReading.query
    if submeter_id:
        query = query.filter_by(submeter_id=submeter_id)
    reading = query.order_by(MeterReading.reading_time.desc()).first()
    if not reading:
        return jsonify({'error': 'No readings found'}), 404
    return jsonify(reading.to_dict()), 200


# ── GET /api/readings/<id> ────────────────────────────────────────
@readings_bp.route('/<int:reading_id>', methods=['GET'])
@login_required
def get_reading(reading_id, current_user):
    reading = MeterReading.query.get_or_404(reading_id)
    return jsonify(reading.to_dict()), 200


# ── DELETE /api/readings/<id> (admin) ─────────────────────────────
@readings_bp.route('/<int:reading_id>', methods=['DELETE'])
@login_required
def delete_reading(reading_id, current_user):
    if not current_user.is_admin:
        return jsonify({'error': 'Admin required'}), 403
    reading = MeterReading.query.get_or_404(reading_id)
    db.session.delete(reading)
    db.session.commit()
    return jsonify({'message': 'Reading deleted'}), 200
