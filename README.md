# HydraTrack Pro — Water Monitoring System
## Merged: Flask Backend + ESP32-CAM Direct Upload

```
ESP32-CAM
  ├─► POST /api/esp32/register-ip   (at boot — registers DHCP IP)
  └─► POST /api/esp32/image-upload  (every hour — JPEG → Claude Vision OCR)
           │
           ▼
   Railway Backend  (Flask + SQLAlchemy + PostgreSQL)
     • Runs Claude Vision OCR server-side → reads meter value
     • Saves MeterReading + DailyConsumption + MonthlyConsumption
     • Stores JPEG at static/captures/YYYY/MM/DD/<time>_sub<N>.jpg
     • Records ImageCapture row (image_url + ocr_value + confidence)
           │
           ▼
   HydraTrack Web Dashboard  (served by Flask at /)
     • Shows latest meter image from /api/images/latest
     • Live consumption chart (date-based bar chart)
     • Reports, history, ESP32 control panel
     • Polls /api/images/latest every 5 min — no manual refresh needed
```

---

## Quick Start

### 1. Deploy Backend to Railway

1. Push this folder to a GitHub repo
2. Create Railway project → connect repo
3. Add PostgreSQL plugin (sets DATABASE_URL automatically)
4. Set environment variables:

   | Variable | Value |
   |----------|-------|
   | SECRET_KEY | any long random string |
   | ESP32_UPLOAD_KEY | secret key matching Arduino sketch |
   | ANTHROPIC_API_KEY | your Claude API key (for meter OCR) |
   | ANTHROPIC_MODEL | claude-haiku-4-5-20251001 |

5. Deploy — first boot creates all tables + boss/boss user

### 2. Flash the ESP32-CAM

Edit esp32cam_watermonitor.ino:

```cpp
const char* WIFI_SSID    = "YOUR_WIFI_SSID";
const char* WIFI_PASSWORD = "YOUR_WIFI_PASSWORD";
const char* API_BASE_URL  = "https://your-app.up.railway.app";
const char* API_KEY       = "ESP32_UPLOAD_KEY";
const int   SUBMETER_ID   = 1;
```

Flash to AI-Thinker ESP32-CAM (partition: Huge APP, no OTA).

### 3. Open Dashboard

Go to https://your-app.up.railway.app
Login: boss / boss

---

## How it Works

ESP32 captures JPEG every hour (12 AM-12 PM PH) → POSTs to Railway →
Flask receives image → sends to Claude Vision API → OCR reads meter →
saves MeterReading + DailyConsumption + ImageCapture to PostgreSQL →
Dashboard polls /api/images/latest every 5 min → shows latest image + reading.

---

## Default Credentials

| Account | Username | Password |
|---------|----------|----------|
| Primary | boss | boss |
| Admin | admin | admin123 |

Change both after first login!

---

## Key Files Changed / Added

- routes/esp32_capture.py  — saves images to disk + Claude Vision OCR
- routes/images.py         — NEW: /api/images/ list + latest endpoint  
- database.py              — added ImageCapture model
- app.py                   — registers images_bp + serves static/captures/
- static/js/hydratrack.js  — added fetchLatestServerImage() polling
