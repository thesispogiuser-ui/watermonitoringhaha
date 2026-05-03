"""
routes/esp32_capture.py
────────────────────────────────────────────────────────────────────────────
Handles images posted by the ESP32-CAM every hour.

TWO sub-modes the ESP32 can use:

  MODE A  (direct-upload, no AI-on-the-Edge on device)
    POST /api/esp32/image-upload?apikey=<KEY>&submeter_id=1
    multipart/form-data  field: "file" or "image"   (JPEG)
    ──► Server runs Claude Vision OCR and saves the meter reading.

  MODE B  (plain snapshot — AI-on-the-Edge NOT available, manual snap)
    POST /api/esp32/snapshot?apikey=<KEY>&submeter_id=1
    multipart/form-data  field: "file"              (JPEG)
    ──► Server just stores the image on disk, returns URL, NO OCR.
        Use this when you want to archive snapshots without readings.

Image files are written to  static/captures/YYYY/MM/DD/  so the
frontend can display them via  /static/captures/...

OCR uses Claude Vision (claude-opus-4-5 or claude-haiku-4-5).
Set  ANTHROPIC_API_KEY  in Railway environment variables.
The upload key is set in  ESP32_UPLOAD_KEY  env var.
"""

import os
import base64
import json
import hashlib
from pathlib import Path
from flask import Blueprint, request, jsonify, current_app
from datetime import datetime, date, timedelta, timezone
from database import (db, MeterReading, Submeter,
                       DailyConsumption, MonthlyConsumption, SystemLog,
                       ImageCapture)

esp32_bp = Blueprint('esp32', __name__)

OPENAI_API_URL = 'https://api.openai.com/v1/chat/completions'

UPLOAD_KEY = os.environ.get('ESP32_UPLOAD_KEY', 'ESP32_UPLOAD_KEY')

PH_TZ = timezone(timedelta(hours=8))

# ── helpers ───────────────────────────────────────────────────────────────

def _ph_now() -> datetime:
    return datetime.utcnow().replace(tzinfo=timezone.utc).astimezone(PH_TZ)

def _verify_key(req) -> bool:
    provided = (
        req.headers.get('X-Api-Key')
        or req.args.get('apikey')
        or req.args.get('ApiKey')
        or req.form.get('apikey')
        or ''
    )
    return provided == UPLOAD_KEY

def _save_image(jpeg_bytes: bytes, submeter_id: int) -> str | None:
    """
    Save JPEG bytes under  static/captures/YYYY/MM/DD/<ts>_sub<N>.jpg
    Returns the relative URL path  (starts with /static/captures/...)
    or None on failure.
    """
    try:
        ph_now = _ph_now()
        rel_dir = Path('static') / 'captures' / ph_now.strftime('%Y/%m/%d')
        abs_dir = Path(current_app.root_path) / rel_dir
        abs_dir.mkdir(parents=True, exist_ok=True)

        ts_str   = ph_now.strftime('%H%M%S')
        filename = f'{ts_str}_sub{submeter_id}.jpg'
        filepath = abs_dir / filename

        with open(filepath, 'wb') as f:
            f.write(jpeg_bytes)

        return '/' + str(rel_dir / filename).replace('\\', '/')
    except Exception as e:
        print(f'[ESP32] Image save error: {e}')
        return None


def _ocr_meter_image(jpeg_bytes: bytes) -> dict:
    """Send the meter JPEG to OpenAI GPT-4o mini Vision."""
    api_key = os.environ.get('OPENAI_API_KEY', '')
    if not api_key:
        return {'value': None, 'error': 'OPENAI_API_KEY not set',
                'raw_digits': '', 'analog_values': [], 'confidence': 'none'}

    import requests as req_lib
    b64 = base64.standard_b64encode(jpeg_bytes).decode('utf-8')

    prompt = (
        "You are reading a 5-digit mechanical water meter that displays cubic meters (m3) "
        "as a WHOLE NUMBER ONLY. There is NO decimal point and NO fractional part.\n\n"
        "WHAT TO READ:\n"
        "Find the rectangular digital window at the top of the meter face. It shows "
        "exactly 5 number rollers — black digits on a white background "
        "(e.g. 00023, 02310, 12345). Read these 5 digits left-to-right.\n\n"
        "STRICT RULES:\n"
        "1. The reading is an INTEGER. Always 5 digits with leading zeros (e.g. '02310', not '2310').\n"
        "2. IGNORE the small red analog dials at the bottom — those are decimal sub-counters that "
        "   are NOT used for billing on this meter. Do NOT include them in the reading.\n"
        "3. Do NOT add a decimal point. Do NOT divide by 1000. Do NOT scale the value.\n"
        "4. If a roller is mid-rotation (between two digits), pick the LOWER digit.\n"
        "5. If you cannot read the digits clearly, set integer_value to null.\n\n"
        "OUTPUT — respond with valid JSON only, no markdown, no commentary:\n"
        '{"digits":"NNNNN","integer_value":NNNNN,"confidence":"high|medium|low","notes":"optional short note"}\n\n'
        "Examples of correct output:\n"
        '  digits visible \"02310\" -> {"digits":"02310","integer_value":2310,"confidence":"high","notes":""}\n'
        '  digits visible \"00007\" -> {"digits":"00007","integer_value":7,"confidence":"high","notes":""}\n'
        '  unreadable           -> {"digits":"","integer_value":null,"confidence":"low","notes":"blurry"}\n'
    )

    text = ''
    try:
        resp = req_lib.post(
            'https://api.openai.com/v1/chat/completions',
            headers={
                'Content-Type': 'application/json',
                'Authorization': f'Bearer {api_key}',
            },
            json={
                'model': 'gpt-4o-mini',
                'max_tokens': 300,
                'messages': [{
                    'role': 'user',
                    'content': [
                        {
                            'type': 'image_url',
                            'image_url': {
                                'url': f'data:image/jpeg;base64,{b64}',
                                'detail': 'high'
                            }
                        },
                        {'type': 'text', 'text': prompt}
                    ]
                }],
            },
            timeout=40,
        )
        resp.raise_for_status()
        text = resp.json()['choices'][0]['message']['content'].strip()
        if text.startswith('```'):
            text = text.split('```')[1]
            if text.startswith('json'):
                text = text[4:]
            text = text.strip()
        result = json.loads(text)

        # Pull integer reading from JSON. Defensive: handle the older 'full_value'
        # key as a fallback so any in-flight responses don't crash.
        raw_int = result.get('integer_value')
        if raw_int is None and result.get('full_value') is not None:
            # If we somehow get the old format, truncate the decimal away.
            try:
                raw_int = int(float(result['full_value']))
            except (TypeError, ValueError):
                raw_int = None

        # Validate: must be a non-negative integer that fits in 5 digits (0 - 99999).
        value = None
        if raw_int is not None:
            try:
                iv = int(raw_int)
                if 0 <= iv <= 99999:
                    value = float(iv)   # store as float in DB, but with no fractional part
            except (TypeError, ValueError):
                value = None

        return {
            'value':         value,
            'analog_values': [],                          # kept for schema compatibility
            'raw_digits':    str(result.get('digits', ''))[:8],
            'confidence':    result.get('confidence', 'unknown'),
            'notes':         result.get('notes', ''),
            'error':         None if value is not None else 'OCR returned no valid integer',
        }
    except json.JSONDecodeError as e:
        return {'value': None, 'error': f'JSON parse error: {e}',
                'raw_digits': text[:120], 'analog_values': [], 'confidence': 'none'}
    except Exception as e:
        return {'value': None, 'error': str(e),
                'raw_digits': '', 'analog_values': [], 'confidence': 'none'}


def _get_submeter_by_device_ip(ip: str):
    from database import ESP32Device
    device = ESP32Device.query.filter_by(ip_address=ip).first()
    if device:
        return Submeter.query.filter_by(device_id=device.id).first()
    return None


def _resolve_submeter(request_obj):
    """Find the submeter_id from the request, falling back to device IP lookup."""
    submeter_id = request_obj.args.get('submeter_id', type=int)
    if not submeter_id:
        sub = _get_submeter_by_device_ip(request_obj.remote_addr)
        submeter_id = sub.id if sub else None
    if not submeter_id:
        first = Submeter.query.first()
        submeter_id = first.id if first else None
    return submeter_id


# ── Mode A: full OCR upload ───────────────────────────────────────────────

@esp32_bp.route('/image-upload', methods=['POST'])
def image_upload():
    """
    ESP32 posts a JPEG of the meter every hour.
    Server runs Claude Vision OCR → saves reading → returns result.

    POST /api/esp32/image-upload?apikey=<KEY>&submeter_id=1
    Content-Type: multipart/form-data
    Field name:   file  OR  image  OR  raw
    """
    if not _verify_key(request):
        return jsonify({'error': 'Unauthorized — invalid API key'}), 401

    submeter_id = _resolve_submeter(request)
    if not submeter_id:
        return jsonify({'error': 'Cannot determine submeter — pass ?submeter_id='}), 400

    sub = Submeter.query.get(submeter_id)
    if not sub:
        return jsonify({'error': f'Submeter {submeter_id} not found'}), 404

    # Accept multipart file OR raw body
    img_file = (request.files.get('file')
                or request.files.get('image')
                or request.files.get('raw'))
    jpeg_bytes = img_file.read() if img_file else request.data
    if not jpeg_bytes:
        return jsonify({'error': 'No image data received'}), 400

    # Save image to disk
    image_url = _save_image(jpeg_bytes, submeter_id)

    # OCR
    ocr_result = _ocr_meter_image(jpeg_bytes)
    ph_now     = _ph_now()
    now_utc    = datetime.utcnow()
    ph_today   = ph_now.date()

    # Always save image to DB (even if OCR fails) so it shows in dashboard
    import base64 as _b64
    b64_data = _b64.standard_b64encode(jpeg_bytes).decode('utf-8')
    ic_pending = ImageCapture(
        submeter_id = submeter_id,
        image_url   = image_url,
        image_data  = b64_data,
        captured_at = now_utc,
        ocr_value   = ocr_result['value'] if ocr_result['value'] is not None else None,
        confidence  = ocr_result.get('confidence'),
        device_ip   = request.remote_addr,
    )
    db.session.add(ic_pending)
    db.session.commit()

    if ocr_result['value'] is None:
        db.session.add(SystemLog(
            log_type='esp32_ocr_fail',
            message=(f'Submeter {submeter_id} OCR failed from {request.remote_addr}: '
                     f'{ocr_result.get("error")} | notes: {ocr_result.get("notes")} '
                     f'| image: {image_url}'),
        ))
        db.session.commit()
        return jsonify({
            'message':   'Image received but OCR failed',
            'image_url': image_url,
            'error':     ocr_result.get('error'),
            'notes':     ocr_result.get('notes'),
        }), 422

    ocr_value = ocr_result['value']
    baseline  = float(sub.baseline) if sub.baseline else 0

    if ocr_value < baseline:
        db.session.add(SystemLog(
            log_type='esp32_ocr_invalid',
            message=f'Submeter {submeter_id} reading {ocr_value} < baseline {baseline} — skipped',
        ))
        db.session.commit()
        return jsonify({
            'message':   'Reading rejected — below baseline',
            'ocr_value': ocr_value,
            'baseline':  baseline,
            'image_url': image_url,
        }), 422

    prev_reading = (
        MeterReading.query
        .filter_by(submeter_id=submeter_id)
        .order_by(MeterReading.reading_time.desc())
        .first()
    )
    prev_val = float(prev_reading.ocr_value) if prev_reading else baseline
    delta    = max(0.0, ocr_value - prev_val)

    if delta > 10.0:  # Spike guard: >10 m³/h is implausible
        db.session.add(SystemLog(
            log_type='esp32_ocr_spike',
            message=(f'Submeter {submeter_id} delta {delta:.4f} m³/h '
                     f'— likely OCR error, skipped | image: {image_url}'),
        ))
        db.session.commit()
        return jsonify({
            'message':   'Reading rejected — consumption spike',
            'delta':     delta,
            'image_url': image_url,
        }), 422

    # Save reading
    reading = MeterReading(
        submeter_id  = submeter_id,
        ocr_value    = ocr_value,
        reading_time = now_utc,
    )
    db.session.add(reading)

    # DailyConsumption (PH date)
    daily = DailyConsumption.query.filter_by(
        submeter_id=submeter_id, reading_date=ph_today
    ).first()
    if daily:
        daily.consumption = float(daily.consumption) + delta
    else:
        db.session.add(DailyConsumption(
            submeter_id=submeter_id,
            reading_date=ph_today,
            consumption=delta,
        ))

    # MonthlyConsumption (PH month)
    month_start = date(ph_today.year, ph_today.month, 1)
    monthly = MonthlyConsumption.query.filter_by(
        submeter_id=submeter_id, month=month_start
    ).first()
    if monthly:
        monthly.consumption = float(monthly.consumption) + delta
    else:
        db.session.add(MonthlyConsumption(
            submeter_id=submeter_id,
            month=month_start,
            consumption=delta,
        ))

    db.session.add(SystemLog(
        log_type='esp32_upload_ok',
        message=(f'Submeter {submeter_id} | '
                 f'OCR={ocr_value:.4f} m³ | Δ={delta:.4f} m³ | '
                 f'confidence={ocr_result.get("confidence")} | '
                 f'digits={ocr_result.get("raw_digits")} | '
                 f'image={image_url}'),
    ))

    # Link reading → image capture (already saved above)
    db.session.flush()
    ic = ImageCapture.query.filter_by(image_url=image_url).first()
    if ic:
        ic.reading_id = reading.id
        ic.ocr_value  = ocr_value
        ic.confidence = ocr_result.get('confidence')

    db.session.commit()

    return jsonify({
        'message':    'Reading saved',
        'ocr_value':  ocr_value,
        'delta_m3':   round(delta, 4),
        'confidence': ocr_result.get('confidence'),
        'digits':     ocr_result.get('raw_digits'),
        'analog':     ocr_result.get('analog_values'),
        'notes':      ocr_result.get('notes'),
        'reading_id': reading.id,
        'ph_date':    ph_today.isoformat(),
        'image_url':  image_url,
    }), 201


# ── Mode B: snapshot only (no OCR) ───────────────────────────────────────

@esp32_bp.route('/snapshot', methods=['POST'])
def snapshot_upload():
    """
    Store a JPEG snapshot without OCR. Useful for debug / SD-archive.
    POST /api/esp32/snapshot?apikey=<KEY>&submeter_id=1
    """
    if not _verify_key(request):
        return jsonify({'error': 'Unauthorized'}), 401

    submeter_id = _resolve_submeter(request)
    img_file    = (request.files.get('file')
                   or request.files.get('image')
                   or request.files.get('raw'))
    jpeg_bytes  = img_file.read() if img_file else request.data
    if not jpeg_bytes:
        return jsonify({'error': 'No image data'}), 400

    image_url = _save_image(jpeg_bytes, submeter_id or 0)
    db.session.add(SystemLog(
        log_type='esp32_snapshot',
        message=f'Snapshot saved sub={submeter_id} | {image_url}',
    ))
    db.session.commit()
    return jsonify({'message': 'Snapshot saved', 'image_url': image_url}), 201


# ── Status / latest-reading (unchanged) ──────────────────────────────────

@esp32_bp.route('/status', methods=['GET'])
def esp32_status():
    if not _verify_key(request):
        return jsonify({'error': 'Unauthorized'}), 401
    return jsonify({
        'status': 'ok',
        'ph_now': _ph_now().isoformat(),
        'model':  'gemini-2.0-flash-lite',
    }), 200



@esp32_bp.route('/public-status', methods=['GET'])
def esp32_public_status():
    """Public endpoint — checks if ESP32 uploaded recently (within 2 hours)."""
    from database import ImageCapture, MeterReading
    last_capture = ImageCapture.query.order_by(ImageCapture.captured_at.desc()).first()
    last_reading = MeterReading.query.order_by(MeterReading.reading_time.desc()).first()
    now = _ph_now()
    online = False
    last_seen = None
    if last_capture:
        diff = (now - last_capture.captured_at.replace(tzinfo=timezone(timedelta(hours=8))) 
                if last_capture.captured_at.tzinfo is None 
                else now - last_capture.captured_at)
        online = diff.total_seconds() < 7200  # online if captured within 2 hours
        last_seen = last_capture.captured_at.strftime('%Y-%m-%d %H:%M PH')
    return jsonify({
        'online': online,
        'last_seen': last_seen,
        'last_reading': last_reading.ocr_value if last_reading else None,
        'last_reading_time': last_reading.reading_time.strftime('%Y-%m-%d %H:%M PH') if last_reading else None,
        'confidence': last_reading.confidence if last_reading else None,
    }), 200

@esp32_bp.route('/latest-reading', methods=['GET'])
def latest_reading_for_esp():
    """Latest OCR reading per submeter — useful for ESP32 prevalue sync."""
    if not _verify_key(request):
        return jsonify({'error': 'Unauthorized'}), 401
    submeter_id = request.args.get('submeter_id', type=int)
    query = MeterReading.query
    if submeter_id:
        query = query.filter_by(submeter_id=submeter_id)
    reading = query.order_by(MeterReading.reading_time.desc()).first()
    if not reading:
        return jsonify({'error': 'No readings'}), 404
    return jsonify(reading.to_dict()), 200
