# TODO - LAN terdeteksi di Dashboard

## Step 1 — Rancang perubahan
- Tambahkan deteksi interface LAN/Ethernet dari `pick_interfaces()` di `backend/app/main.py`.
- Tambahkan websocket broadcast untuk metrik LAN (RX/TX) dan status link (UP/DOWN).
- Tambahkan panel/graph di `frontend/index.html` untuk menampilkan LAN.

## Step 2 — Edit backend
- Update `pick_interfaces()` untuk mengembalikan field `lan` (interface Ethernet).
- Tambahkan helper: `pick_lan_interface()`.
- Perbarui `metrics_collector()` agar juga mengukur `lan` (RX/TX) dan broadcast `metric_source: "lan"`.
- Tambahkan `device_status` minimal tidak diubah (ping ke device tetap).

## Step 3 — Edit frontend
- Tambahkan chart kedua untuk LAN (mirip uplink/wifi).
- Tambahkan status label: iface LAN, RX/TX last.
- Update `ws.onmessage` agar menerima payload `metric_source === "lan"`.

## Step 4 — Testing
- Jalankan `run_app.bat`.
- Colok LAN cable.
- Pastikan menu Dashboard menampilkan LAN iface dan grafik bergerak.

