"""
routes/consumption.py
All timestamps bucketed in Asia/Manila (UTC+8, no DST).
Adds  GET /api/consumption/history/hours  for the hourly drill-down inside a day.
"""
from flask import Blueprint, request, jsonify
from datetime import datetime, date, timedelta, timezone
from calendar import month_name
from sqlalchemy import func, extract
from database import db, DailyConsumption, MonthlyConsumption, MeterReading, Submeter
from auth_utils import login_required

consumption_bp = Blueprint('consumption', __name__)

PH_TZ = timezone(timedelta(hours=8))


def _ph_now() -> datetime:
    return datetime.utcnow().replace(tzinfo=timezone.utc).astimezone(PH_TZ)

def _ph_today() -> date:
    return _ph_now().date()

def _utc_naive_to_ph(utc_dt) -> datetime | None:
    if utc_dt is None:
        return None
    return utc_dt.replace(tzinfo=timezone.utc).astimezone(PH_TZ)

def _utc_naive_to_ph_date(utc_dt) -> date | None:
    ph = _utc_naive_to_ph(utc_dt)
    return ph.date() if ph else None


# ── /daily ────────────────────────────────────────────────────────
@consumption_bp.route('/daily', methods=['GET'])
@login_required
def daily_consumption(current_user):
    submeter_id = request.args.get('submeter_id', type=int)
    start_str   = request.args.get('start')
    end_str     = request.args.get('end')
    query = DailyConsumption.query
    if submeter_id: query = query.filter_by(submeter_id=submeter_id)
    if start_str:   query = query.filter(DailyConsumption.reading_date >= start_str)
    if end_str:     query = query.filter(DailyConsumption.reading_date <= end_str)
    records = query.order_by(DailyConsumption.reading_date.asc()).all()
    return jsonify([r.to_dict() for r in records]), 200


# ── /monthly ──────────────────────────────────────────────────────
@consumption_bp.route('/monthly', methods=['GET'])
@login_required
def monthly_consumption(current_user):
    submeter_id = request.args.get('submeter_id', type=int)
    query = MonthlyConsumption.query
    if submeter_id: query = query.filter_by(submeter_id=submeter_id)
    records = query.order_by(MonthlyConsumption.month.desc()).all()
    return jsonify([r.to_dict() for r in records]), 200


# ── /summary ──────────────────────────────────────────────────────
@consumption_bp.route('/summary', methods=['GET'])
@login_required
def summary(current_user):
    today = _ph_today()
    submeters = Submeter.query.all()
    result = []
    for sub in submeters:
        today_rec = DailyConsumption.query.filter_by(
            submeter_id=sub.id, reading_date=today).first()
        today_val = float(today_rec.consumption) if today_rec else 0
        month_total = db.session.query(func.sum(DailyConsumption.consumption)).filter(
            DailyConsumption.submeter_id == sub.id,
            func.extract('year',  DailyConsumption.reading_date) == today.year,
            func.extract('month', DailyConsumption.reading_date) == today.month,
        ).scalar() or 0
        result.append({
            'submeter_id':   sub.id,
            'submeter_code': sub.submeter_code,
            'type':          sub.type,
            'today_m3':      round(today_val, 4),
            'month_m3':      round(float(month_total), 4),
            'baseline':      float(sub.baseline) if sub.baseline else 0,
        })
    return jsonify(result), 200


# ── /history/months ───────────────────────────────────────────────
@consumption_bp.route('/history/months', methods=['GET'])
@login_required
def history_months(current_user):
    submeter_id = request.args.get('submeter_id', type=int)
    submeters   = Submeter.query.all()
    result      = []

    for sub in submeters:
        if submeter_id and sub.id != submeter_id:
            continue
        rows = (
            db.session.query(
                extract('year',  DailyConsumption.reading_date).label('yr'),
                extract('month', DailyConsumption.reading_date).label('mo'),
                func.sum(DailyConsumption.consumption).label('total'),
                func.count(DailyConsumption.id).label('days'),
            )
            .filter(DailyConsumption.submeter_id == sub.id)
            .group_by('yr', 'mo')
            .order_by('yr', 'mo')
            .all()
        )
        months = []
        for row in rows:
            yr = int(row.yr); mo = int(row.mo)
            months.append({
                'year':          yr,
                'month':         mo,
                'month_name':    f'{month_name[mo]} {yr}',
                'total_m3':      round(float(row.total or 0), 4),
                'days_with_data': int(row.days),
            })
        result.append({
            'submeter_id':   sub.id,
            'submeter_code': sub.submeter_code,
            'type':          sub.type,
            'baseline':      float(sub.baseline) if sub.baseline else 0,
            'months':        months,
        })
    return jsonify(result), 200


# ── /history/days ─────────────────────────────────────────────────
@consumption_bp.route('/history/days', methods=['GET'])
@login_required
def history_days(current_user):
    """
    Day-by-day breakdown for a submeter + month.
    meter_reading_time is returned as an ISO string that encodes the
    REAL Manila time (e.g. '2026-04-01T23:05:00+08:00') so the
    browser can display it correctly with Asia/Manila timezone.
    """
    submeter_id = request.args.get('submeter_id', type=int)
    year        = request.args.get('year',  type=int)
    month_num   = request.args.get('month', type=int)

    if not all([submeter_id, year, month_num]):
        return jsonify({'error': 'submeter_id, year, and month are required'}), 400

    sub = Submeter.query.get(submeter_id)
    if not sub:
        return jsonify({'error': 'Submeter not found'}), 404

    import calendar as _cal
    _, days_in_month = _cal.monthrange(year, month_num)
    month_start_d = date(year, month_num, 1)
    month_end_d   = date(year, month_num, days_in_month)

    today_ph = _ph_today()
    if   (year, month_num) > (today_ph.year, today_ph.month): last_day = 0
    elif (year, month_num) == (today_ph.year, today_ph.month): last_day = today_ph.day
    else: last_day = days_in_month

    daily_records = (
        DailyConsumption.query
        .filter(
            DailyConsumption.submeter_id  == submeter_id,
            DailyConsumption.reading_date >= month_start_d,
            DailyConsumption.reading_date <= month_end_d,
        )
        .order_by(DailyConsumption.reading_date.asc())
        .all()
    )
    daily_map = {r.reading_date: r for r in daily_records}

    # Fetch all readings in a UTC window that covers the full PH month
    utc_start = datetime.combine(month_start_d, datetime.min.time()) - timedelta(hours=8)
    utc_end   = datetime.combine(month_end_d,   datetime.min.time()) + timedelta(days=1, hours=16)

    meter_readings = (
        MeterReading.query
        .filter(
            MeterReading.submeter_id  == submeter_id,
            MeterReading.reading_time >= utc_start,
            MeterReading.reading_time <  utc_end,
        )
        .order_by(MeterReading.reading_time.asc())
        .all()
    )

    # Map: PH calendar date → LAST reading that day
    reading_map: dict[date, MeterReading] = {}
    for r in meter_readings:
        ph_d = _utc_naive_to_ph_date(r.reading_time)
        if ph_d:
            reading_map[ph_d] = r  # ascending → last wins

    baseline = float(sub.baseline) if sub.baseline else 0.0
    total_m3 = 0.0
    days = []

    for day_num in range(1, days_in_month + 1):
        if day_num > last_day:
            continue
        d       = date(year, month_num, day_num)
        daily   = daily_map.get(d)
        reading = reading_map.get(d)

        consumption = float(daily.consumption) if daily else 0.0
        total_m3   += consumption
        meter_val   = float(reading.ocr_value) if reading else None

        # Return the PH-aware ISO string so JS displays the correct local time
        if reading and reading.reading_time:
            ph_dt = _utc_naive_to_ph(reading.reading_time)
            reading_time_iso = ph_dt.isoformat()   # e.g. '2026-04-01T23:05:00+08:00'
        else:
            reading_time_iso = None

        days.append({
            'day':                day_num,
            'date':               d.isoformat(),
            'consumption_m3':     round(consumption, 4),
            'consumption_liters': round(consumption * 1000, 1),
            'meter_reading':      round(meter_val, 3) if meter_val is not None else None,
            'meter_reading_time': reading_time_iso,
        })

    return jsonify({
        'submeter_id':   sub.id,
        'submeter_code': sub.submeter_code,
        'year':          year,
        'month':         month_num,
        'month_name':    f'{month_name[month_num]} {year}',
        'baseline':      baseline,
        'total_m3':      round(total_m3, 4),
        'days_in_month': days_in_month,
        'days_shown':    last_day,
        'days':          days,
    }), 200


# ── /history/hours  ← NEW ─────────────────────────────────────────
@consumption_bp.route('/history/hours', methods=['GET'])
@login_required
def history_hours(current_user):
    """
    Returns all hourly MeterReading rows for a specific submeter + PH date.
    Used by the Reports modal when user clicks a day row to expand hourly view.

    Query params: submeter_id, date (YYYY-MM-DD, PH calendar date)

    Response:
    {
      submeter_id, date, date_label, baseline,
      total_day_m3, total_day_liters,
      readings: [
        { hour_label, reading_time_iso, ocr_value, delta_m3, delta_liters }
      ]
    }
    """
    submeter_id = request.args.get('submeter_id', type=int)
    date_str    = request.args.get('date')          # 'YYYY-MM-DD'  PH date

    if not submeter_id or not date_str:
        return jsonify({'error': 'submeter_id and date are required'}), 400

    sub = Submeter.query.get(submeter_id)
    if not sub:
        return jsonify({'error': 'Submeter not found'}), 404

    try:
        ph_date = date.fromisoformat(date_str)
    except ValueError:
        return jsonify({'error': 'Invalid date format — use YYYY-MM-DD'}), 400

    # UTC window covering the full PH calendar day
    # PH 00:00 = UTC 16:00 previous day
    utc_start = datetime(ph_date.year, ph_date.month, ph_date.day,
                         0, 0, 0) - timedelta(hours=8)
    utc_end   = utc_start + timedelta(hours=24)

    readings = (
        MeterReading.query
        .filter(
            MeterReading.submeter_id  == submeter_id,
            MeterReading.reading_time >= utc_start,
            MeterReading.reading_time <  utc_end,
        )
        .order_by(MeterReading.reading_time.asc())
        .all()
    )

    # Also include the last reading from the PREVIOUS UTC day that falls
    # inside PH midnight–first reading gap (edge case for early PH hours)
    if readings:
        prev = (
            MeterReading.query
            .filter(
                MeterReading.submeter_id  == submeter_id,
                MeterReading.reading_time <  readings[0].reading_time,
            )
            .order_by(MeterReading.reading_time.desc())
            .first()
        )
    else:
        prev = (
            MeterReading.query
            .filter(MeterReading.submeter_id == submeter_id)
            .order_by(MeterReading.reading_time.desc())
            .first()
        )

    result_rows = []
    total_delta = 0.0
    prev_val = float(prev.ocr_value) if prev else None

    MONTHS = ['','Jan','Feb','Mar','Apr','May','Jun',
              'Jul','Aug','Sep','Oct','Nov','Dec']

    for r in readings:
        ph_dt     = _utc_naive_to_ph(r.reading_time)
        ocr       = float(r.ocr_value)
        delta     = max(0.0, ocr - prev_val) if prev_val is not None else 0.0
        total_delta += delta
        prev_val  = ocr

        # Hour label in 12-hour PH time: "1:05 AM", "11:05 PM"
        hour_label = ph_dt.strftime('%I:%M %p').lstrip('0') if ph_dt else '—'

        result_rows.append({
            'hour_label':      hour_label,
            'reading_time_iso': ph_dt.isoformat() if ph_dt else None,
            'ocr_value':       round(ocr, 4),
            'delta_m3':        round(delta, 4),
            'delta_liters':    round(delta * 1000, 1),
        })

    # Month name for the date label
    mn = MONTHS[ph_date.month]
    date_label = f'{mn} {ph_date.day}, {ph_date.year}'

    return jsonify({
        'submeter_id':     sub.id,
        'submeter_code':   sub.submeter_code,
        'date':            date_str,
        'date_label':      date_label,
        'baseline':        float(sub.baseline) if sub.baseline else 0,
        'total_day_m3':    round(total_delta, 4),
        'total_day_liters': round(total_delta * 1000, 1),
        'reading_count':   len(result_rows),
        'readings':        result_rows,
    }), 200


# ── /baseline ─────────────────────────────────────────────────────
@consumption_bp.route('/baseline', methods=['GET'])
@login_required
def get_baselines(current_user):
    subs = Submeter.query.all()
    return jsonify([{
        'submeter_id': s.id, 'type': s.type,
        'baseline': float(s.baseline) if s.baseline else 0
    } for s in subs]), 200


@consumption_bp.route('/baseline', methods=['PUT'])
@login_required
def set_baseline(current_user):
    data = request.get_json() or {}
    submeter_id = data.get('submeter_id')
    baseline    = data.get('baseline')
    if submeter_id is None or baseline is None:
        return jsonify({'error': 'submeter_id and baseline required'}), 400
    sub = Submeter.query.get(submeter_id)
    if not sub:
        return jsonify({'error': 'Submeter not found'}), 404
    sub.baseline = baseline
    db.session.commit()
    return jsonify({'message': 'Baseline updated',
                    'submeter_id': sub.id,
                    'baseline': float(sub.baseline)}), 200
