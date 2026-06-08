# TODO - Tambah Status SSID (terkoneksi & sekitar)

## Rencana Implementasi
- [x] Backend: tambah endpoint `GET /api/wifi/ssids` (Windows netsh)
- [x] Backend: parsing output `netsh wlan show interfaces` dan `netsh wlan show networks`
- [x] Frontend: tambahkan UI di halaman WiFi (table/list SSID)
- [x] Frontend: polling/refresh berkala data SSID (mis. tiap 15 detik) + load saat tab WiFi dibuka
- [x] Pastikan tampilan membedakan **SSID terhubung** vs **SSID sekitar (tidak terhubung)**
- [ ] Uji cepat: jalankan backend, buka menu Interface (WiFi), verifikasi SSID (termasuk yang terhubung dari komputer Anda) tampil

## Catatan penting (sesuai permintaan)
- Nama SSID yang dipakai berasal dari komputer Windows Anda melalui `netsh`:
  - `connected.ssid` dari output `netsh wlan show interfaces`
  - daftar SSID sekitar dari output `netsh wlan show networks mode=bssid`

