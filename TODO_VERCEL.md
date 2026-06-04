# TODO: Deploy ke Vercel (Pilihan A - Next.js full)

## Informasi yang sudah diketahui
- Repo saat ini: FastAPI backend + frontend static HTML (tanpa Next.js).
- Vercel butuh struktur/framework yang kompatibel.

## Rencana pengerjaan
1. Buat project Next.js di folder baru `vercel_frontend/` atau migrasikan isi `frontend/`.
2. Convert UI dari `frontend/index.html` menjadi komponen Next.js (mis. `app/page.tsx`).
3. Mapping endpoint FastAPI REST:
   - `GET /api/devices`
   - `GET /api/events`
   - `POST /api/troubleshoot/run`
   - `GET /api/health`
   - `GET /api/devices/status`
   - `GET /api/wifi/realtime`
   (dan setup DB akses via SQLite atau switch ke managed DB jika perlu)
4. Rework websocket `/ws`:
   - Tentukan strategi yang kompatibel Vercel (biasanya polling, SSE, atau websocket via external service).
5. Siapkan environment variables untuk DB.
6. Buat `vercel.json` bila diperlukan.
7. Tambahkan `package.json` + lockfile.
8. Test lokal: `npm run dev`.
9. Deploy ke Vercel.

