# TODO - Fix WiFi SSID & Site Device Name Hilang

## Step 1: Update frontend (index.html)
- Perbaiki `readDeviceForm()` supaya mengambil nilai **site** dari input yang benar: `device-site` (bukan `site-select`).

## Step 2: Update backend WiFi SSID parsing (backend/app/main.py)
- Perkuat parser `netsh wlan show interfaces` agar `connected_ssid` lebih tahan terhadap variasi output.

## Step 3: Jalankan aplikasi normal
- Jalankan `run_app.bat`.
- Verifikasi:
  - Menu **Interface (WiFi)** menampilkan SSID terkoneksi.
  - Update device: kolom **Site** tetap terisi (tidak hilang otomatis).

