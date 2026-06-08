# Deploy ke Vercel (Frontend saja)

Repo ini: **FastAPI backend + frontend static**.
Untuk opsi terbaik yang tetap menjaga fitur realtime (`/ws`) dan pembacaan RX/TX via `psutil`, backend harus tetap berjalan di **PC/server Anda**.

## 1) Pastikan backend bisa diakses dari internet
Backend Anda harus punya **URL publik** (HTTPS lebih bagus) seperti:
- `https://monitoring-domain.com`
- atau tunnel: `https://xxxx.ngrok-free.app`

Endpoint yang dipakai frontend:
- HTTP: `GET {BACKEND}/api/*`
- WebSocket: `{BACKEND}/ws`

Contoh yang akan diakses frontend:
- `https://<backend-domain>/ws`
- `https://<backend-domain>/api/health`

## 2) Siapkan backend URL di frontend
Di file `frontend/index.html` ada mekanisme override lewat query param:
- `https://<vercel-site>/?backend=https://your-backend-domain.com`

Jika Anda ingin frontend selalu pakai URL backend produksi (tanpa query param), ganti nilai default `REPLACE_ME_BACKEND_URL` di file tersebut.

## 3) Upload ke GitHub
Push seluruh repo ke GitHub.
Pastikan folder ini ada:
- `frontend/`

## 4) Deploy ke Vercel
Di Vercel:
1. **Add New Project** → pilih repo GitHub
2. Root Directory: `frontend`
3. Framework Preset: **Static** (atau None)
4. Build & Output:
   - Untuk static HTML, biasanya **Build Command: empty**
   - **Output Directory: empty**
5. Deploy

## 5) Test
Buka URL Vercel Anda.
Pastikan:
- Dashboard memuat data
- Chart bergerak (websocket `/ws` berhasil)
- Events muncul

Jika belum jalan, pastikan Anda menggunakan override ini:
- `https://<vercel-site>/?backend=https://your-backend-domain.com`

## Catatan penting
- Vercel hanya hosting **frontend**. Realtime RX/TX tetap berasal dari backend PC Anda.
- Pastikan reverse proxy/tunnel yang Anda pakai mendukung **WebSocket**.

