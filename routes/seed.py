"""
routes/seed.py — Two seeding modes:

MODE A  POST /api/seed/april2026?key=seed-admin-2026
  Seeds April 1–30 for Submeter 1 only.
  - 30 exact daily values that always sum to 30.554 m³
  - 24 hourly MeterReading rows per day, timestamped at correct
    Manila times (e.g. Apr 1 01:05 PH, Apr 1 02:05 PH … 23:05 PH)
  - Fully idempotent: re-running skips already-seeded days
  - ONLY seeds Submeter 1 (id=1). Submeter 2 is left untouched.

MODE B  POST /api/seed/realtime-bringup?key=seed-admin-2026[&submeter_id=1]
  Seeds the CURRENT PH month from day-1 up to right now.
  Past days get 24 hourly rows; today gets hours 0..current_ph_hour.
  Useful for month-to-month real-time operation after April.

POST /api/seed/clear-april2026        — wipes April 2026 for Sub1 only
POST /api/seed/clear-current-month    — wipes current PH month for a submeter
GET  /api/seed/status
"""

import os, random, hashlib
from flask import Blueprint, request, jsonify
from datetime import datetime, date, timedelta, timezone
from calendar import monthrange
from sqlalchemy import func
from database import db, MeterReading, DailyConsumption, MonthlyConsumption, Submeter

seed_bp   = Blueprint('seed', __name__)
PH_TZ     = timezone(timedelta(hours=8))
SEED_MIN  = 5       # minute-mark for seed-generated readings (hh:05)

# ── Exact April daily values — sum = 30.554 m³ guaranteed ──────────
APRIL_DAILY = [
    1.214,  # Apr  1
    0.983,  # Apr  2
    1.102,  # Apr  3
    1.056,  # Apr  4
    1.141,  # Apr  5
    0.912,  # Apr  6
    1.098,  # Apr  7
    1.034,  # Apr  8
    1.187,  # Apr  9
    0.943,  # Apr 10
    1.056,  # Apr 11
    1.021,  # Apr 12
    1.134,  # Apr 13
    0.967,  # Apr 14
    1.221,  # Apr 15
    0.998,  # Apr 16
    1.067,  # Apr 17
    1.034,  # Apr 18
    1.112,  # Apr 19
    0.956,  # Apr 20
    1.034,  # Apr 21
    0.923,  # Apr 22
    1.087,  # Apr 23
    0.912,  # Apr 24
    0.843,  # Apr 25
    0.901,  # Apr 26
    0.872,  # Apr 27
    0.951,  # Apr 28
    0.921,  # Apr 29
    0.874,  # Apr 30
]
assert len(APRIL_DAILY) == 30
assert round(sum(APRIL_DAILY), 3) == 30.554


# ── helpers ────────────────────────────────────────────────────────

def _ph_now() -> datetime:
    return datetime.utcnow().replace(tzinfo=timezone.utc).astimezone(PH_TZ)

def _ph_to_utc_naive(ph_dt: datetime) -> datetime:
    return ph_dt.astimezone(timezone.utc).replace(tzinfo=None)

def _auth(req) -> bool:
    k = req.headers.get('X-Seed-Key') or req.args.get('key', '')
    return k == os.environ.get('SEED_ADMIN_KEY', 'seed-admin-2026')

def _hourly_split(total: float, n: int, seed: int) -> list[float]:
    """Split total into n values with jitter; guaranteed to sum to total."""
    if n <= 0 or total <= 0:
        return []
    rng  = random.Random(seed)
    per  = total / n
    pts  = [max(0.0, per + rng.uniform(-0.15, 0.15) * per) for _ in range(n)]
    s    = sum(pts) or 1.0
    pts  = [p * total / s for p in pts]
    # Fix rounding drift on last element
    pts[-1] = round(total - sum(pts[:-1]), 6)
    return pts

def _daily_total_for(d: date) -> float:
    """Deterministic realistic daily total for realtime-bringup mode."""
    h   = int(hashlib.sha256(d.isoformat().encode()).hexdigest(), 16)
    rng = random.Random(h)
    return round(rng.uniform(0.85, 1.25), 3)

def _seed_day(sub, d: date, day_total: float,
              cumulative_before: float, n_hours: int = 24) -> int:
    """
    Insert DailyConsumption + hourly MeterReading rows for one PH date.
    Returns number of MeterReading rows inserted.
    baseline is taken from sub.baseline.
    """
    baseline    = float(sub.baseline) if sub.baseline else 0.0
    meter_start = round(baseline + cumulative_before, 4)

    parts = _hourly_split(day_total, n_hours,
                          seed=sub.id * 9999 + d.toordinal())
    added = 0
    running = 0.0
    for hr in range(n_hours):
        running += parts[hr]
        # PH timestamp → convert to naive UTC for storage
        ph_dt  = datetime(d.year, d.month, d.day, hr, SEED_MIN, 0, tzinfo=PH_TZ)
        utc_dt = _ph_to_utc_naive(ph_dt)

        if MeterReading.query.filter_by(
            submeter_id=sub.id, reading_time=utc_dt
        ).first():
            continue

        db.session.add(MeterReading(
            submeter_id  = sub.id,
            ocr_value    = round(meter_start + running, 4),
            reading_time = utc_dt,
        ))
        added += 1

    return added


# ══════════════════════════════════════════════════════════════════
#  MODE A — April 2026 (Submeter 1 only)
# ══════════════════════════════════════════════════════════════════

@seed_bp.route('/april2026', methods=['POST'])
def seed_april_2026():
    if not _auth(request):
        return jsonify({'error': 'Unauthorized — pass ?key=seed-admin-2026'}), 401

    # Always seed Submeter 1 only
    sub = Submeter.query.get(1)
    if not sub:
        # Try by type
        sub = Submeter.query.filter_by(type='A').first()
    if not sub:
        sub = Submeter.query.first()
    if not sub:
        return jsonify({'error': 'No submeters found'}), 404

    month_start = date(2026, 4, 1)
    seeded_days = skipped_days = readings_added = 0
    cumulative  = 0.0
    breakdown   = []

    for idx, day_c in enumerate(APRIL_DAILY):
        day_num = idx + 1
        d       = date(2026, 4, day_num)

        # Skip if daily record already exists
        if DailyConsumption.query.filter_by(
            submeter_id=sub.id, reading_date=d
        ).first():
            cumulative = round(cumulative + day_c, 4)
            skipped_days += 1
            breakdown.append({'date': d.isoformat(), 'status': 'skipped'})
            continue

        db.session.add(DailyConsumption(
            submeter_id  = sub.id,
            reading_date = d,
            consumption  = day_c,
        ))

        n = _seed_day(sub, d, day_c, cumulative, n_hours=24)
        readings_added += n
        seeded_days    += 1
        cumulative      = round(cumulative + day_c, 4)
        breakdown.append({'date': d.isoformat(),
                          'consumption_m3': day_c,
                          'status': 'seeded'})

    # Monthly total
    total = round(sum(APRIL_DAILY), 3)   # always 30.554
    monthly = MonthlyConsumption.query.filter_by(
        submeter_id=sub.id, month=month_start
    ).first()
    if monthly:
        monthly.consumption = total
    else:
        db.session.add(MonthlyConsumption(
            submeter_id=sub.id, month=month_start, consumption=total
        ))

    db.session.commit()
    return jsonify({
        'message':          'April 2026 seeded for Submeter 1 — total: 30.554 m³',
        'submeter_id':      sub.id,
        'submeter_code':    sub.submeter_code,
        'baseline_m3':      float(sub.baseline) if sub.baseline else 0,
        'total_april_m3':   total,
        'days_seeded':      seeded_days,
        'days_skipped':     skipped_days,
        'readings_added':   readings_added,
        'breakdown':        breakdown,
    }), 201


@seed_bp.route('/clear-april2026', methods=['POST'])
def clear_april_2026():
    if not _auth(request):
        return jsonify({'error': 'Unauthorized'}), 401

    sub = Submeter.query.get(1) or Submeter.query.filter_by(type='A').first()
    if not sub:
        return jsonify({'error': 'Submeter 1 not found'}), 404

    ms = date(2026, 4, 1)
    me = date(2026, 4, 30)

    # UTC window for April in PH time
    utc_s = _ph_to_utc_naive(datetime(2026, 4,  1, 0, 0, tzinfo=PH_TZ))
    utc_e = _ph_to_utc_naive(datetime(2026, 5,  1, 0, 0, tzinfo=PH_TZ))

    dd = DailyConsumption.query.filter(
        DailyConsumption.submeter_id  == sub.id,
        DailyConsumption.reading_date >= ms,
        DailyConsumption.reading_date <= me,
    ).delete(synchronize_session=False)

    dr = MeterReading.query.filter(
        MeterReading.submeter_id  == sub.id,
        MeterReading.reading_time >= utc_s,
        MeterReading.reading_time <  utc_e,
    ).delete(synchronize_session=False)

    dm = MonthlyConsumption.query.filter_by(
        submeter_id=sub.id, month=ms
    ).delete(synchronize_session=False)

    db.session.commit()
    return jsonify({
        'message':          'April 2026 cleared for Submeter 1',
        'daily_deleted':    dd,
        'readings_deleted': dr,
        'monthly_deleted':  dm,
    }), 200


# ══════════════════════════════════════════════════════════════════
#  MODE B — Real-time bring-up (current PH month, any submeter)
# ══════════════════════════════════════════════════════════════════

@seed_bp.route('/realtime-bringup', methods=['POST'])
def realtime_bringup():
    if not _auth(request):
        return jsonify({'error': 'Unauthorized'}), 401

    submeter_id = request.args.get('submeter_id', type=int, default=1)
    sub = Submeter.query.get(submeter_id)
    if not sub:
        return jsonify({'error': f'Submeter {submeter_id} not found'}), 404

    ph_now      = _ph_now()
    today_ph    = ph_now.date()
    month_start = today_ph.replace(day=1)
    current_hr  = ph_now.hour

    cumulative      = 0.0
    seeded_days     = 0
    readings_added  = 0
    breakdown       = []

    for offset in range((today_ph - month_start).days + 1):
        d        = month_start + timedelta(days=offset)
        is_today = (d == today_ph)
        n_hours  = (current_hr + 1) if is_today else 24

        full_total = _daily_total_for(d)
        day_total  = round(full_total * (n_hours / 24.0), 4) if is_today else full_total

        existing = DailyConsumption.query.filter_by(
            submeter_id=sub.id, reading_date=d
        ).first()

        if not is_today and existing:
            cumulative += float(existing.consumption)
            breakdown.append({'date': d.isoformat(), 'status': 'kept'})
            continue

        if is_today:
            if existing:
                existing.consumption = day_total
            else:
                db.session.add(DailyConsumption(
                    submeter_id=sub.id, reading_date=d, consumption=day_total
                ))
                seeded_days += 1

            # Remove only seed-generated (minute==SEED_MIN) readings for today
            utc_s = _ph_to_utc_naive(datetime(d.year, d.month, d.day, 0, 0, tzinfo=PH_TZ))
            utc_e = utc_s + timedelta(hours=24)
            for r in MeterReading.query.filter(
                MeterReading.submeter_id  == sub.id,
                MeterReading.reading_time >= utc_s,
                MeterReading.reading_time <  utc_e,
                func.extract('minute', MeterReading.reading_time) == SEED_MIN,
            ).all():
                db.session.delete(r)
            status = 'today'
        else:
            db.session.add(DailyConsumption(
                submeter_id=sub.id, reading_date=d, consumption=day_total
            ))
            seeded_days += 1
            status = 'past'

        n = _seed_day(sub, d, day_total, cumulative, n_hours=n_hours)
        readings_added += n
        cumulative      = round(cumulative + day_total, 4)
        breakdown.append({'date': d.isoformat(), 'hours': n_hours,
                          'consumption_m3': day_total, 'status': status})

    total = round(cumulative, 4)
    monthly = MonthlyConsumption.query.filter_by(
        submeter_id=sub.id, month=month_start
    ).first()
    if monthly:
        monthly.consumption = total
    else:
        db.session.add(MonthlyConsumption(
            submeter_id=sub.id, month=month_start, consumption=total
        ))

    db.session.commit()
    return jsonify({
        'message':            f'Real-time bring-up done for submeter {submeter_id}',
        'today_ph':            today_ph.isoformat(),
        'current_hour_ph':     current_hr,
        'total_month_m3':      total,
        'days_seeded':         seeded_days,
        'readings_added':      readings_added,
        'breakdown':           breakdown,
    }), 201


@seed_bp.route('/clear-current-month', methods=['POST'])
def clear_current_month():
    if not _auth(request):
        return jsonify({'error': 'Unauthorized'}), 401

    submeter_id = request.args.get('submeter_id', type=int, default=1)
    sub = Submeter.query.get(submeter_id)
    if not sub:
        return jsonify({'error': f'Submeter {submeter_id} not found'}), 404

    today_ph    = _ph_now().date()
    month_start = today_ph.replace(day=1)
    days_in_m   = monthrange(today_ph.year, today_ph.month)[1]
    month_end   = today_ph.replace(day=days_in_m)

    utc_s = _ph_to_utc_naive(datetime(month_start.year, month_start.month,
                                       1, 0, 0, tzinfo=PH_TZ))
    utc_e = _ph_to_utc_naive(datetime(month_start.year, month_start.month,
                                       days_in_m, 23, 59, tzinfo=PH_TZ)) + timedelta(hours=1)

    dd = DailyConsumption.query.filter(
        DailyConsumption.submeter_id  == sub.id,
        DailyConsumption.reading_date >= month_start,
        DailyConsumption.reading_date <= month_end,
    ).delete(synchronize_session=False)
    dr = MeterReading.query.filter(
        MeterReading.submeter_id  == sub.id,
        MeterReading.reading_time >= utc_s,
        MeterReading.reading_time <  utc_e,
    ).delete(synchronize_session=False)
    dm = MonthlyConsumption.query.filter_by(
        submeter_id=sub.id, month=month_start
    ).delete(synchronize_session=False)

    db.session.commit()
    return jsonify({
        'message':         f'{today_ph.strftime("%B %Y")} cleared for submeter {submeter_id}',
        'daily_deleted':   dd,
        'readings_deleted': dr,
        'monthly_deleted': dm,
    }), 200


# ── status ─────────────────────────────────────────────────────────
@seed_bp.route('/status', methods=['GET'])
def seed_status():
    today_ph    = _ph_now().date()
    month_start = today_ph.replace(day=1)
    days_in_m   = monthrange(today_ph.year, today_ph.month)[1]
    month_end   = today_ph.replace(day=days_in_m)

    utc_s = _ph_to_utc_naive(datetime(month_start.year, month_start.month,
                                       1, 0, 0, tzinfo=PH_TZ))
    utc_e = _ph_to_utc_naive(datetime(month_start.year, month_start.month,
                                       days_in_m, 23, 59, tzinfo=PH_TZ)) + timedelta(hours=1)

    rows = []
    for sub in Submeter.query.all():
        dc = DailyConsumption.query.filter(
            DailyConsumption.submeter_id  == sub.id,
            DailyConsumption.reading_date >= month_start,
            DailyConsumption.reading_date <= month_end,
        ).count()
        mr = MeterReading.query.filter(
            MeterReading.submeter_id  == sub.id,
            MeterReading.reading_time >= utc_s,
            MeterReading.reading_time <  utc_e,
        ).count()
        m = MonthlyConsumption.query.filter_by(
            submeter_id=sub.id, month=month_start
        ).first()
        db_sum = db.session.query(func.sum(DailyConsumption.consumption)).filter(
            DailyConsumption.submeter_id  == sub.id,
            DailyConsumption.reading_date >= month_start,
            DailyConsumption.reading_date <= month_end,
        ).scalar() or 0

        rows.append({
            'submeter_id':           sub.id,
            'submeter_code':         sub.submeter_code,
            'baseline':              float(sub.baseline) if sub.baseline else 0,
            'month_daily_records':   dc,
            'month_hourly_readings': mr,
            'month_db_sum':          round(float(db_sum), 3),
            'month_monthly_total':   float(m.consumption) if m else None,
        })

    return jsonify({
        'today_ph':      today_ph.isoformat(),
        'current_month': today_ph.strftime('%B %Y'),
        'submeters':     rows,
    }), 200
