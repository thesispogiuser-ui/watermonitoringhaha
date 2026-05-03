/* ═══════════════════════════════════════════════════════════════
   ESP32 CONTROL PANEL — JavaScript  (fully functional rewrite)

   KEY CHANGES vs original:
   1. esp32ManualCapture()  — now POSTs the JPEG to /api/esp32/image-upload
      so it is saved to the DB AND runs Gemini OCR exactly once per click.
   2. "Capture Now" on Camera tab + "Capture Snapshot" on Preview tab
      both call the same function.
   3. Live stream: tries port 80 first (stay-awake firmware), then port 81.
   4. Last captured image loaded from DB on panel open.
   5. All buttons wired and working.
   6. Gemini is ONLY called on manual capture or hourly ESP32 upload.
      No polling. No wasted API calls.
   ═══════════════════════════════════════════════════════════════ */

/* ── State ── */
let _esp32 = {
  ip:        null,
  online:    false,
  tab:       'camera',
  lastBlob:  null,
  capturing: false,
};

/* ════════════════ OPEN / CLOSE ════════════════ */
function openESP32Modal() {
  document.getElementById('esp32Modal').style.display = 'flex';
  esp32ShowTab('camera');
  esp32PanelRefresh();
  esp32BuildSchedule();
  _esp32Log('Panel opened', 'inf');
  _esp32LoadLatestImage();
}
function closeESP32Modal() {
  esp32StopStream();
  document.getElementById('esp32Modal').style.display = 'none';
}

/* ════════════════ TAB SWITCHING ════════════════ */
function esp32ShowTab(tab) {
  ['camera','preview','schedule','log'].forEach(t => {
    const content = document.getElementById('esp32TabContent-' + t);
    const btn     = document.getElementById('esp32Tab' + t.charAt(0).toUpperCase() + t.slice(1));
    if (!content || !btn) return;
    const active = (t === tab);
    content.style.display = active ? 'block' : 'none';
    btn.style.borderBottomColor = active ? 'var(--cyan,#38bdf8)' : 'transparent';
    btn.style.color             = active ? 'var(--cyan,#38bdf8)' : 'var(--text-muted,#64748b)';
  });
  _esp32.tab = tab;
  if (tab === 'preview' && _esp32.online && _esp32.ip) {
    const img = document.getElementById('esp32PreviewImg');
    const isStreaming = img && img.src && img.src.includes('/stream');
    if (!isStreaming) setTimeout(() => esp32StartStream(), 300);
  }
  if (tab !== 'preview') esp32StopStream();
}

/* ════════════════ LOGGING ════════════════ */
function _esp32Log(msg, type = 'inf') {
  const box = document.getElementById('esp32ActivityLog');
  const cam = document.getElementById('esp32CamLog');
  const ts  = new Date().toLocaleTimeString('en-PH', { timeZone: 'Asia/Manila', hour12: false });
  const colors = { ok:'#4ade80', err:'#f87171', inf:'#38bdf8', warn:'#fbbf24' };
  const line = '<span style="color:' + (colors[type]||'#64748b') + '">[' + ts + '] ' + msg + '\n</span>';
  if (box) { box.innerHTML += line; box.scrollTop = box.scrollHeight; }
  if (cam && ['ok','err','warn'].includes(type)) { cam.innerHTML += line; cam.scrollTop = cam.scrollHeight; }
}

/* ════════════════ REFRESH ════════════════ */
async function esp32PanelRefresh() {
  const ipEl = document.getElementById('esp32ModalIp');
  const stEl = document.getElementById('esp32ModalStatus');
  if (ipEl) ipEl.textContent = '…';
  if (stEl) { stEl.textContent = 'Checking…'; stEl.style.color = ''; }

  let ip = (typeof buildingIPs !== 'undefined' && buildingIPs['A']) ? buildingIPs['A'] : '';
  if (!ip) { const inp = document.getElementById('esp32IpInputA'); if (inp && inp.value.trim()) ip = inp.value.trim(); }
  if (!ip) {
    try {
      const res = await apiFetch('/api/esp32/current-ip?submeter_id=1');
      if (res.ok) { const d = await res.json(); if (d.ip) ip = d.ip; }
    } catch (e) {}
  }
  if (!ip) {
    if (ipEl) ipEl.textContent = '—';
    if (stEl) { stEl.textContent = '⚠ No IP — set it in Device Settings'; stEl.style.color = 'var(--gold,#fbbf24)'; }
    _esp32Log('No IP configured. Set the ESP32 IP in Device Settings.', 'warn');
    return;
  }

  _esp32.ip = ip;
  if (typeof buildingIPs !== 'undefined') buildingIPs['A'] = ip;
  if (ipEl) ipEl.textContent = ip;

  try {
    const res2 = await apiFetch('/api/esp32/device-status?submeter_id=1');
    if (res2.ok) {
      const d2 = await res2.json();
      _esp32.online = d2.online;
      if (stEl) { stEl.textContent = d2.online ? '🟢 Online' : '🔴 Offline'; stEl.style.color = d2.online ? 'var(--green,#4ade80)' : 'var(--red,#f87171)'; }
      _esp32Log(d2.online ? 'Device online at ' + ip + ' ✓' : 'Device offline at ' + ip, d2.online ? 'ok' : 'warn');
    }
  } catch (e) {
    _esp32.online = false;
    if (stEl) { stEl.textContent = '🔴 Offline'; stEl.style.color = 'var(--red,#f87171)'; }
    _esp32Log('Status check failed: ' + e.message, 'err');
  }
}

/* ════════════════ APPLY CAMERA SETTINGS ════════════════ */
async function esp32ApplyCamera() {
  if (!_esp32.ip) { await esp32PanelRefresh(); if (!_esp32.ip) { _esp32Log('No IP', 'err'); return; } }
  const params = {
    quality:        document.getElementById('camQ').value,
    brightness:     document.getElementById('camBr').value,
    contrast:       document.getElementById('camCo').value,
    saturation:     document.getElementById('camSa').value,
    sharpness:      document.getElementById('camSh').value,
    gainceiling:    document.getElementById('camGain').value,
    wb_mode:        document.getElementById('camWB').value,
    special_effect: document.getElementById('camFX').value,
    framesize:      document.getElementById('camFS').value,
    led_intensity:  document.getElementById('camLed').value,
    aec:            document.getElementById('camAEC').checked  ? 1 : 0,
    agc:            document.getElementById('camAGC').checked  ? 1 : 0,
    hmirror:        document.getElementById('camHM').checked   ? 1 : 0,
    vflip:          document.getElementById('camVF').checked   ? 1 : 0,
    awb:            document.getElementById('camAWB').checked  ? 1 : 0,
    aec2:           document.getElementById('camAEC2').checked ? 1 : 0,
  };
  _esp32Log('Sending ' + Object.keys(params).length + ' camera params to ' + _esp32.ip + '…', 'inf');
  try {
    const res = await apiFetch('/api/proxy/cam/batch', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ip: _esp32.ip, params }),
    });
    const d = await res.json();
    const fails = d.failed ? Object.keys(d.failed).length : 0;
    _esp32Log('Applied: ' + d.ok_count + '/' + d.total + ' params OK' + (fails ? '  ⚠ Failed: ' + Object.keys(d.failed).join(', ') : ''), fails ? 'warn' : 'ok');
  } catch (e) { _esp32Log('Apply error: ' + e.message, 'err'); }
}

/* ════════════════ RESET DEFAULTS ════════════════ */
function esp32ResetCamera() {
  const defs = { camQ:10, camBr:0, camCo:0, camSa:0, camSh:0, camLed:0 };
  Object.entries(defs).forEach(([id, v]) => {
    const el = document.getElementById(id); if (el) el.value = v;
    const vEl = document.getElementById(id + 'V'); if (vEl) vEl.textContent = v;
  });
  document.getElementById('camFS').value   = '6';
  document.getElementById('camGain').value = '2';
  document.getElementById('camWB').value   = '0';
  document.getElementById('camFX').value   = '0';
  document.getElementById('camAEC').checked  = true;
  document.getElementById('camAGC').checked  = true;
  document.getElementById('camHM').checked   = false;
  document.getElementById('camVF').checked   = false;
  document.getElementById('camAWB').checked  = true;
  document.getElementById('camAEC2').checked = true;
  _esp32Log('Camera settings reset to defaults', 'warn');
}

/* ════════════════════════════════════════════════════
   MANUAL CAPTURE  ← the core fix

   What happens:
   1. Fetch raw JPEG from ESP32 via /api/proxy/capture
   2. Show it immediately in the preview
   3. POST it to /api/esp32/image-upload → server does:
        - saves the JPEG file
        - runs Gemini OCR ONCE
        - inserts meter_reading + image_capture rows in DB
   4. Show OCR result in the UI

   Gemini is NEVER called except here + the ESP32's own hourly upload.
════════════════════════════════════════════════════ */
async function esp32ManualCapture() {
  if (_esp32.capturing) { _esp32Log('Capture already in progress…', 'warn'); return; }
  if (!_esp32.ip) { await esp32PanelRefresh(); if (!_esp32.ip) { _esp32Log('No ESP32 IP', 'err'); return; } }
  if (!_esp32.online) {
    _esp32Log('ESP32 is offline — flash the stay-awake firmware first', 'err');
    return;
  }

  _esp32.capturing = true;
  _esp32SetCaptureButtons(false);
  _esp32Log('📷 Fetching image from ESP32 at ' + _esp32.ip + '…', 'inf');

  try {
    /* Step 1 — get JPEG from the camera */
    const imgRes = await fetch('/api/proxy/capture?ip=' + _esp32.ip + '&t=' + Date.now(),
                               { signal: AbortSignal.timeout(15000) });
    if (!imgRes.ok) throw new Error('ESP32 returned HTTP ' + imgRes.status);
    const jpegBlob = await imgRes.blob();
    if (!jpegBlob.size) throw new Error('Empty image — is the camera initialised?');
    _esp32Log('Frame: ' + (jpegBlob.size / 1024).toFixed(1) + ' KB', 'inf');

    /* Show image locally right away */
    _esp32ShowPreviewBlob(jpegBlob);

    /* Step 2 — upload to server for OCR + DB save */
    _esp32Log('🤖 Uploading to server (Gemini OCR)…', 'inf');
    const uploadRes = await fetch('/api/esp32/image-upload', {
      method:  'POST',
      headers: { 'Content-Type': 'image/jpeg', 'X-Api-Key': 'mysecret123', 'X-Submeter-ID': '1' },
      body:    jpegBlob,
      signal:  AbortSignal.timeout(50000),
    });
    const result = await uploadRes.json();

    if (uploadRes.status === 201) {
      const ocr  = result.ocr_value !== undefined ? parseFloat(result.ocr_value).toFixed(3) + ' m³' : '—';
      const conf = result.confidence || '?';
      const delt = result.delta_m3   !== undefined ? '  Δ ' + result.delta_m3 + ' m³' : '';
      _esp32Log('✓ Saved: ' + ocr + '  conf=' + conf + delt, 'ok');
      const ocrBadge = document.getElementById('captureOcrBadge');
      if (ocrBadge) { ocrBadge.textContent = '🤖 ' + ocr + '  (' + conf + ')'; ocrBadge.style.display = 'inline-flex'; }
      setTimeout(_esp32LoadLatestImage, 2000);

    } else if (uploadRes.status === 422) {
      _esp32Log('⚠ Image saved but OCR failed: ' + (result.error || result.notes || 'unclear image'), 'warn');
      _esp32Log('Tip: better lighting or closer framing helps Gemini read the meter', 'warn');

    } else if (uploadRes.status === 401) {
      _esp32Log('✗ Unauthorized — check ESP32_UPLOAD_KEY on Railway = "mysecret123"', 'err');

    } else {
      _esp32Log('✗ Upload failed HTTP ' + uploadRes.status + ': ' + (result.error || ''), 'err');
    }

  } catch (e) {
    _esp32Log('✗ ' + (e.name === 'TimeoutError' ? 'Timeout — device offline or Gemini slow' : e.message), 'err');
  } finally {
    _esp32.capturing = false;
    _esp32SetCaptureButtons(true);
  }
}

function _esp32ShowPreviewBlob(blob) {
  _esp32.lastBlob = blob;
  const burl = URL.createObjectURL(blob);
  const img = document.getElementById('esp32PreviewImg');
  const ph  = document.getElementById('esp32PreviewPh');
  const ts  = document.getElementById('esp32PreviewTs');
  if (img) { img.src = burl; img.style.display = 'block'; }
  if (ph)  { ph.style.display = 'none'; }
  if (ts)  { ts.textContent = new Date().toLocaleTimeString('en-PH', { timeZone: 'Asia/Manila' }); }
  const mainImg = document.getElementById('captureImg');
  const mainPh  = document.getElementById('capturePlaceholder');
  if (mainImg) { mainImg.src = burl; mainImg.style.display = 'block'; }
  if (mainPh)  { mainPh.style.display = 'none'; }
  setTimeout(() => URL.revokeObjectURL(burl), 120000);
  esp32ShowTab('preview');
}

function _esp32SetCaptureButtons(enabled) {
  ['esp32BtnCaptureCamera','esp32BtnCapturePreview'].forEach(id => {
    const btn = document.getElementById(id);
    if (!btn) return;
    btn.disabled      = !enabled;
    btn.style.opacity = enabled ? '1' : '0.5';
    btn.style.cursor  = enabled ? 'pointer' : 'not-allowed';
    if (!enabled) btn.textContent = '⏳ Capturing…';
    else btn.textContent = id.includes('Preview') ? '📷 Capture Snapshot' : '📷 Capture Now';
  });
}

/* ════════════════ LOAD LATEST IMAGE FROM DB ════════════════ */
async function _esp32LoadLatestImage() {
  try {
    const res = await apiFetch('/api/images/latest?submeter_id=1');
    if (!res.ok) return;
    const data = await res.json();
    if (!data.image_url) return;

    const fullUrl = data.image_url.startsWith('http') ? data.image_url : window.location.origin + data.image_url;
    const img = document.getElementById('esp32PreviewImg');
    const ph  = document.getElementById('esp32PreviewPh');
    const ts  = document.getElementById('esp32PreviewTs');
    if (img) {
      img.src = fullUrl;
      img.style.display = 'block';
      img.onerror = () => {
        img.style.display = 'none';
        if (ph) {
          ph.style.display = 'flex';
          const phTxt = document.getElementById('esp32PreviewPhText');
          if (phTxt) phTxt.innerHTML = '⚠ Last image expired — press <strong style="color:var(--cyan)">Capture Now</strong>';
        }
      };
    }
    if (ph) ph.style.display = 'none';
    if (ts && data.captured_at) ts.textContent = new Date(data.captured_at).toLocaleTimeString('en-PH', { timeZone: 'Asia/Manila' });
    if (data.ocr_value !== null && data.ocr_value !== undefined) {
      const ocrBadge = document.getElementById('captureOcrBadge');
      if (ocrBadge) { ocrBadge.textContent = '🤖 ' + parseFloat(data.ocr_value).toFixed(3) + ' m³  (' + (data.confidence || '?') + ')'; ocrBadge.style.display = 'inline-flex'; }
    }
  } catch (e) {}
}

/* ════════════════ LIVE STREAM ════════════════ */
function _esp32SetStreamStatus(state) {
  const dot   = document.getElementById('esp32StreamDot');
  const txt   = document.getElementById('esp32StreamStatusTxt');
  const badge = document.getElementById('esp32LiveBadge');
  const btn   = document.getElementById('esp32BtnStream');
  const cfgs  = {
    idle:       { color:'#64748b', label:'Idle — press Live Stream to start',          badge:false },
    connecting: { color:'#fbbf24', label:'Connecting to ESP32…',                       badge:false },
    live:       { color:'#4ade80', label:'🟢 Live stream active',                      badge:true  },
    error:      { color:'#f87171', label:'⚠ Stream unavailable — flash new firmware?', badge:false },
  };
  const cfg = cfgs[state] || cfgs.idle;
  if (dot)   dot.style.background = cfg.color;
  if (txt)   { txt.textContent = cfg.label; txt.style.color = cfg.color; }
  if (badge) badge.style.display = cfg.badge ? 'block' : 'none';
  if (btn)   btn.style.opacity   = (state === 'live') ? '0.5' : '1';
}

function esp32StartStream() {
  if (!_esp32.ip) { _esp32Log('No IP', 'err'); return; }
  const img = document.getElementById('esp32PreviewImg');
  const ph  = document.getElementById('esp32PreviewPh');
  _esp32SetStreamStatus('connecting');

  const tryStream = (port, fallbackFn) => {
    const url = '/api/proxy/stream?ip=' + _esp32.ip + '&port=' + port + '&t=' + Date.now();
    img.onload  = () => { _esp32SetStreamStatus('live'); _esp32Log('Stream live on port ' + port + ' ✓', 'ok'); if (ph) ph.style.display = 'none'; };
    img.onerror = fallbackFn || (() => {
      _esp32SetStreamStatus('error');
      img.style.display = 'none';
      if (ph) {
        ph.style.display = 'flex';
        const phTxt = document.getElementById('esp32PreviewPhText');
        if (phTxt) phTxt.innerHTML = '⚠ Stream unavailable<br><span style="font-size:10px;opacity:.7;">Flash the stay-awake firmware first</span>';
      }
      _esp32Log('Stream failed on all ports — device needs stay-awake firmware', 'err');
    });
    img.src = url;
    img.style.display = 'block';
    _esp32Log('Trying stream port ' + port + '…', 'inf');
  };

  // Try port 80 (stay-awake), then 81 (AI-on-the-Edge legacy)
  tryStream(80, () => tryStream(81, null));
  if (ph) ph.style.display = 'none';
}

function esp32StopStream() {
  const img = document.getElementById('esp32PreviewImg');
  if (img) {
    img.onload = null; img.onerror = null;
    if (img.src && img.src.includes('/stream')) {
      img.src = ''; img.style.display = 'none';
      const ph = document.getElementById('esp32PreviewPh');
      if (ph) { ph.style.display = 'flex'; const phTxt = document.getElementById('esp32PreviewPhText'); if (phTxt) phTxt.innerHTML = 'Press <strong style="color:var(--cyan,#38bdf8);">Live Stream</strong> to start viewing'; }
      _esp32Log('Stream stopped', 'warn');
    }
  }
  _esp32SetStreamStatus('idle');
}

/* ════════════════ REBOOT ════════════════ */
async function esp32Reboot() {
  if (!_esp32.ip) { _esp32Log('No IP', 'err'); return; }
  if (!confirm('Reboot the ESP32? It will be offline for ~30 seconds.')) return;
  try { await fetch('/api/proxy/edge/reboot?ip=' + _esp32.ip, { signal: AbortSignal.timeout(5000) }); } catch (e) {}
  _esp32Log('Reboot command sent — reconnecting in ~30 s', 'warn');
  const stEl = document.getElementById('esp32ModalStatus');
  if (stEl) { stEl.textContent = '🟡 Rebooting…'; stEl.style.color = 'var(--gold,#fbbf24)'; }
  setTimeout(esp32PanelRefresh, 35000);
}

/* ════════════════ SCHEDULE ════════════════ */
function esp32BuildSchedule() {
  const list = document.getElementById('esp32ScheduleList');
  if (!list) return;
  list.innerHTML = '';
  const phNow  = new Date(new Date().toLocaleString('en-US', { timeZone: 'Asia/Manila' }));
  const phHour = phNow.getHours();
  for (let h = 12; h <= 23; h++) {
    const isPast = h < phHour, isCurrent = h === phHour, isNext = !isPast && !isCurrent && h === phHour + 1;
    const capDate = new Date(phNow); capDate.setHours(h, 0, 0, 0);
    const timeStr = capDate.toLocaleTimeString('en-PH', { timeZone:'Asia/Manila', hour:'2-digit', minute:'2-digit', hour12:true });
    const card = document.createElement('div');
    card.style.cssText = 'padding:8px 10px;border-radius:8px;font-family:var(--font-mono,monospace);border:1px solid ' + (isCurrent?'rgba(56,189,248,0.4)':isPast?'rgba(74,222,128,0.2)':'rgba(255,255,255,0.06)') + ';background:' + (isCurrent?'rgba(56,189,248,0.08)':isPast?'rgba(74,222,128,0.05)':'rgba(255,255,255,0.02)');
    card.innerHTML = '<div style="font-size:9px;color:var(--text-muted,#64748b);margin-bottom:2px;">#' + (h-11) + ' of 12</div><div style="font-size:11px;font-weight:700;color:' + (isCurrent?'var(--cyan,#38bdf8)':isPast?'var(--green,#4ade80)':'var(--text,#e2e8f0)') + ';">' + timeStr + '</div><div style="font-size:9px;margin-top:2px;color:' + (isCurrent?'var(--cyan,#38bdf8)':isPast?'var(--green,#4ade80)':'var(--text-muted,#64748b)') + ';">' + (isCurrent?'⬤ Now':isPast?'✓ Done':isNext?'→ Next':'—') + '</div>';
    list.appendChild(card);
  }
}

/* ════════════════ AUTO-LOAD IP ════════════════ */
(async function _autoLoadESP32IP() {
  try {
    const inpA = document.getElementById('esp32IpInputA');
    const existing = inpA ? inpA.value.trim() : '';
    if (!existing) {
      const res = await apiFetch('/api/esp32/current-ip?submeter_id=1');
      if (res.ok) { const d = await res.json(); if (d.ip) { if (typeof buildingIPs !== 'undefined') buildingIPs['A'] = d.ip; _esp32.ip = d.ip; if (inpA) inpA.value = d.ip; } }
    } else {
      if (typeof buildingIPs !== 'undefined') buildingIPs['A'] = existing;
      _esp32.ip = existing;
    }
  } catch (e) {}
})();
