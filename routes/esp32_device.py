"""
routes/esp32_device.py

Two jobs:
  1. POST /api/esp32/register-ip
        The ESP32 calls this at boot with its current DHCP IP.
        We store it in the esp32_devices table and broadcast it
        to connected websocket clients (if any) so the website
        updates immediately without a page refresh.

  2. POST /api/esp32/camera-control
        The website sends camera parameters (resolution, brightness,
        contrast, saturation, sharpness, gain, etc.).
        We proxy them to the ESP32 at its registered IP via the
        AI-on-the-Edge  /control  endpoint and return the result.

  3. GET  /api/esp32/current-ip[?submeter_id=1]
        Returns the latest known DHCP IP for a submeter's device.
        Used by the frontend to know where to send proxy requests.

  4. GET  /api/esp32/device-status[?submeter_id=1]
        Returns online/offline + last IP + last seen time.
"""

import os
import requests
from datetime import datetime, timezone, timedelta
from flask import Blueprint, request, jsonify
from database import db, ESP32Device, Submeter, SystemLog

esp32_device_bp = Blueprint('esp32_device', __name__)

PH_TZ    = timezone(timedelta(hours=8))
UPLOAD_KEY = os.environ.get('ESP32_UPLOAD_KEY', 'ESP32_UPLOAD_KEY')
ESP32_TIMEOUT = 6   # seconds for camera control requests


def _verify_key(req) -> bool:
    k = (req.headers.get('X-Api-Key')
         or req.args.get('apikey')
         or req.form.get('apikey')
         or '')
    return k == UPLOAD_KEY


def _ph_now() -> datetime:
    return datetime.utcnow().replace(tzinfo=timezone.utc).astimezone(PH_TZ)


# ── 1. IP Registration ────────────────────────────────────────────
@esp32_device_bp.route('/register-ip', methods=['POST'])
def register_ip():
    """
    Called by the ESP32 at boot (via scheduler.lua → on_boot()).
    Body: { "ip": "192.168.1.xxx", "hostname": "watermeter1", "submeter_id": 1 }
    No auth token required — uses the shared ESP32_UPLOAD_KEY header.
    """
    if not _verify_key(request):
        return jsonify({'error': 'Unauthorized'}), 401

    data        = request.get_json(silent=True) or {}
    ip          = data.get('ip', '').strip()
    hostname    = data.get('hostname', 'watermeter1').strip()
    submeter_id = int(data.get('submeter_id', 1))

    if not ip or ip == 'unknown':
        return jsonify({'error': 'Invalid or missing IP address'}), 400

    # Find the device linked to this submeter
    sub    = Submeter.query.get(submeter_id)
    device = None
    if sub and sub.device_id:
        device = ESP32Device.query.get(sub.device_id)

    # Fallback: find by hostname or create
    if not device:
        device = ESP32Device.query.filter_by(device_code=hostname).first()
    if not device:
        device = ESP32Device(device_code=hostname, location='Water Meter 1', status='active')
        db.session.add(device)
        db.session.flush()   # get the id

    old_ip = device.ip_address
    device.ip_address = ip
    device.status     = 'active'

    db.session.add(SystemLog(
        log_type='ip_register',
        message=f'ESP32 {hostname} registered IP {ip} (was {old_ip}) sub={submeter_id}'
    ))
    db.session.commit()

    ph_time = _ph_now().strftime('%Y-%m-%d %H:%M:%S PH')
    return jsonify({
        'message':     'IP registered',
        'device_id':   device.id,
        'ip':          ip,
        'hostname':    hostname,
        'registered_at': ph_time,
    }), 200


# ── 2. Camera Control Proxy ───────────────────────────────────────
@esp32_device_bp.route('/camera-control', methods=['POST'])
def camera_control():
    """
    Website → Railway → ESP32  (camera parameter relay).

    The website POSTs:
      {
        "submeter_id": 1,
        "params": {
          "quality":     10,
          "brightness":  0,
          "contrast":    0,
          "saturation":  0,
          "sharpness":   0,
          "gainceiling": 2,
          "wb_mode":     0,
          "special_effect": 0,
          "aec":         1,
          "agc":         1,
          "hmirror":     0,
          "vflip":       0,
          "led_intensity": 0,
          "framesize":   "VGA"
        }
      }

    We look up the ESP32's current IP, then forward each parameter
    to  http://<ip>/control?var=<name>&val=<value>  (the AI-on-the-Edge
    web server accepts one parameter per request on this endpoint).

    Returns a summary of which parameters succeeded / failed.
    """
    data        = request.get_json(silent=True) or {}
    submeter_id = int(data.get('submeter_id', 1))
    params      = data.get('params', {})

    if not params:
        return jsonify({'error': 'No camera parameters provided'}), 400

    # Find the ESP32 IP
    sub    = Submeter.query.get(submeter_id)
    device = None
    if sub and sub.device_id:
        device = ESP32Device.query.get(sub.device_id)
    if not device:
        device = ESP32Device.query.filter(
            ESP32Device.ip_address != None,
            ESP32Device.ip_address != ''
        ).first()

    if not device or not device.ip_address:
        return jsonify({'error': 'No ESP32 IP registered yet — device has not called register-ip'}), 404

    ip = device.ip_address
    results = {}
    errors  = {}

    for var, val in params.items():
        url = f'http://{ip}/control?var={var}&val={val}'
        try:
            r = requests.get(url, timeout=ESP32_TIMEOUT)
            results[var] = {'val': val, 'status': r.status_code, 'ok': r.ok}
        except requests.exceptions.Timeout:
            errors[var]  = 'timeout'
        except requests.exceptions.RequestException as e:
            errors[var]  = str(e)

    db.session.add(SystemLog(
        log_type='camera_control',
        message=f'Camera settings sent to {ip}: {list(params.keys())} ok={list(results.keys())}'
    ))
    db.session.commit()

    return jsonify({
        'ip':       ip,
        'sent':     len(results),
        'failed':   len(errors),
        'results':  results,
        'errors':   errors,
    }), 200 if not errors else 207


# ── 3. Current IP lookup ──────────────────────────────────────────
@esp32_device_bp.route('/current-ip', methods=['GET'])
def current_ip():
    submeter_id = request.args.get('submeter_id', type=int, default=1)
    sub    = Submeter.query.get(submeter_id)
    device = None
    if sub and sub.device_id:
        device = ESP32Device.query.get(sub.device_id)
    if not device:
        device = ESP32Device.query.filter(
            ESP32Device.ip_address != None,
            ESP32Device.ip_address != ''
        ).order_by(ESP32Device.id.desc()).first()

    if not device:
        return jsonify({'ip': None, 'error': 'No device registered'}), 404

    return jsonify({
        'ip':          device.ip_address,
        'hostname':    device.device_code,
        'status':      device.status,
        'submeter_id': submeter_id,
    }), 200


# ── 4. Device status ─────────────────────────────────────────────
@esp32_device_bp.route('/device-status', methods=['GET'])
def device_status():
    """
    Pings the ESP32 to check if it's online right now.
    Also returns the current IP and last registration info.
    """
    submeter_id = request.args.get('submeter_id', type=int, default=1)
    sub    = Submeter.query.get(submeter_id)
    device = None
    if sub and sub.device_id:
        device = ESP32Device.query.get(sub.device_id)
    if not device:
        device = ESP32Device.query.filter(
            ESP32Device.ip_address != None,
            ESP32Device.ip_address != ''
        ).order_by(ESP32Device.id.desc()).first()

    if not device or not device.ip_address:
        return jsonify({'online': False, 'ip': None, 'error': 'No device found'}), 200

    ip = device.ip_address
    online = False
    meter_value = None

    try:
        r = requests.get(f'http://{ip}/json', timeout=4)
        if r.ok:
            online = True
            j = r.json()
            meter_value = j.get('value')
    except Exception:
        pass

    return jsonify({
        'online':       online,
        'ip':           ip,
        'hostname':     device.device_code,
        'meter_value':  meter_value,
        'submeter_id':  submeter_id,
        'checked_at':   _ph_now().strftime('%Y-%m-%d %H:%M:%S PH'),
    }), 200
