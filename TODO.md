# TODO Grafana Monitoring

## Task: tampilkan realtime uplink di menu dashboard dalam tampilan grafik
- [x] Cek frontend: halaman Dashboard sudah punya panel “Realtime RX/TX (Uplink)” dan canvas chart#chart
- [ ] Pastikan backend websocket mengirim metric_source === "uplink" dan frontend menampilkannya ke chart Uplink
- [ ] Perbaiki masalah bila chart Uplink tidak bergerak / tidak sesuai label (rx_bytes vs rx_rate)
- [ ] Uji dengan menjalankan run_app.bat, buka Dashboard, pastikan chart bergerak saat ada traffic

