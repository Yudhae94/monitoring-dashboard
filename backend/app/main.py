import asyncio
import json
import os
from datetime import datetime

import psutil
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine


DB_PATH = os.environ.get("DB_PATH", os.path.join(os.path.dirname(__file__), "app.db"))

engine: Engine = create_engine(f"sqlite:///{DB_PATH}", future=True, connect_args={"check_same_thread": False})

app = FastAPI(title="Grafana-like Network Monitoring")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def init_db() -> None:
    with engine.begin() as conn:
        conn.exec_driver_sql(
            """
            CREATE TABLE IF NOT EXISTS devices (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                site TEXT,
                role TEXT,
                ip TEXT,
                mac TEXT,
                vendor TEXT,
                created_at TEXT NOT NULL
            );
            """
        )
        conn.exec_driver_sql(
            """
            CREATE TABLE IF NOT EXISTS metrics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                rx_bytes INTEGER NOT NULL,
                tx_bytes INTEGER NOT NULL,
                iface TEXT NOT NULL
            );
            """
        )
        conn.exec_driver_sql(
            """
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                level TEXT NOT NULL,
                site TEXT,
                device_name TEXT,
                issue TEXT NOT NULL,
                details TEXT
            );
            """
        )
        # indexes
        conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS idx_metrics_ts ON metrics(ts);")
        conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS idx_devices_ip ON devices(ip);")


def seed_devices() -> None:
    # seed only if empty
    with engine.begin() as conn:
        count = conn.exec_driver_sql("SELECT COUNT(*) AS c FROM devices").mappings().first()["c"]
        if count and count > 0:
            return

        # placeholder vendor/mac (unknown)
        now = datetime.utcnow().isoformat()
        rows = [
            # instansi (site=Kedungwaringin/Pebayuran/Kertasari/Kedungwaringin)
            ("gateway kecamatan pebayuran", "pebayuran", "gateway", "192.168.110.1", None, ""),
            ("LHG kecamatan pebayuran", "pebayuran", "LHG", "192.168.110.5", None, ""),
            ("LHG kelurahan kertasari", "kertasari", "LHG", "10.2.72.1", None, ""),

            ("kecamatan kedungwaringin", "kedungwaringin", "router/gateway", "192.168.1.1", None, ""),

            ("Kecamatan Kedungwaringin", "kedungwaringin", "site", None, None, ""),
            ("PUSKESMAS KEDUNGWARINGIN", "kedungwaringin", "PKM", "192.168.0.1", None, ""),
            ("PUSKESMAS KARANGSAMBUNG", "kedungwaringin", "PKM", None, None, ""),

            ("SMPN 1 KEDUNGWARINGIN", "kedungwaringin", "SMPN", None, None, ""),

            ("KECAMATAN PABAYURAN", "pebayuran", "site", None, None, ""),
            ("PKM KARANGHARJA", "pebayuran", "PKM", None, None, ""),
            ("PKM PEBAYURAN", "pebayuran", "PKM", None, None, ""),
            ("SMPN 1 PEBAYURAN", "pebayuran", "SMPN", None, None, ""),
            ("SMPN 2 PEBAYURAN", "pebayuran", "SMPN", None, None, ""),
        ]

        conn.exec_driver_sql(
            """
            INSERT INTO devices(name, site, role, ip, mac, vendor, created_at)
            VALUES (:name,:site,:role,:ip,:mac,:vendor,:created_at)
            """,
            [
                {
                    "name": r[0],
                    "site": r[1],
                    "role": r[2],
                    "ip": r[3],
                    "mac": r[4],
                    "vendor": r[5],
                    "created_at": now,
                }
                for r in rows
            ],
        )


init_db()
seed_devices()


class TroubleshootRequest(BaseModel):
    internet_host: str = "8.8.8.8"
    ping_timeout_sec: int = 2


async def run_ping(host: str, timeout_sec: int) -> bool:
    # Uses OS ping (Windows compatible)
    # -n count, -w timeout(ms)
    count = 1
    timeout_ms = int(timeout_sec * 1000)
    cmd = f"ping -n {count} -w {timeout_ms} {host}"
    proc = await asyncio.create_subprocess_shell(
        cmd,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    return (await proc.wait()) == 0


async def push_event(level: str, site: str | None, device_name: str | None, issue: str, details: str | None) -> None:
    ts = datetime.utcnow().isoformat()
    with engine.begin() as conn:
        conn.exec_driver_sql(
            """
            INSERT INTO events(ts, level, site, device_name, issue, details)
            VALUES(:ts,:level,:site,:device_name,:issue,:details)
            """,
            {"ts": ts, "level": level, "site": site, "device_name": device_name, "issue": issue, "details": details},
        )


async def troubleshooter(req: TroubleshootRequest) -> None:
    # Gather candidate gateway ips (from devices with role like gateway/LHG/router/gateway)
    with engine.begin() as conn:
        ips = [
            r["ip"]
            for r in conn.exec_driver_sql(
                "SELECT name, site, role, ip FROM devices WHERE ip IS NOT NULL"
            ).mappings().all()
            if r["ip"]
        ]
        meta = {r["ip"]: r for r in conn.exec_driver_sql("SELECT name, site, role, ip FROM devices WHERE ip IS NOT NULL").mappings().all()}

    ok_internet = await run_ping(req.internet_host, req.ping_timeout_sec)
    if not ok_internet:
        await push_event("critical", None, None, "Internet putus", f"Tidak bisa ping {req.internet_host}")

    # ping each candidate ip and record events
    for ip in ips:
        ok = await run_ping(ip, req.ping_timeout_sec)
        m = meta.get(ip)
        if not ok:
            await push_event(
                "warning",
                m.get("site") if m else None,
                m.get("name") if m else None,
                "Koneksi ke host gagal",
                f"Tidak bisa ping {ip}",
            )


@app.post("/api/troubleshoot/run")
async def run_troubleshoot(req: TroubleshootRequest):
    asyncio.create_task(troubleshooter(req))
    return {"status": "running"}


class DeviceOut(BaseModel):
    id: int
    name: str
    site: str | None = None
    role: str | None = None
    ip: str | None = None
    mac: str | None = None
    vendor: str | None = None


@app.get("/api/devices")
def get_devices():
    with engine.begin() as conn:
        rows = conn.exec_driver_sql(
            "SELECT id,name,site,role,ip,mac,vendor FROM devices ORDER BY site, name"
        ).mappings().all()
    return [dict(r) for r in rows]


@app.get("/api/sites")
def get_sites():
    """Return unique site values from devices table."""
    with engine.begin() as conn:
        rows = conn.exec_driver_sql(
            "SELECT DISTINCT site FROM devices WHERE site IS NOT NULL AND site != '' ORDER BY site"
        ).mappings().all()
    return [r["site"] for r in rows]



class DeviceIn(BaseModel):
    name: str
    site: str | None = None
    role: str | None = None
    ip: str | None = None
    mac: str | None = None
    vendor: str | None = None


@app.post("/api/devices")
def add_device(dev: DeviceIn):
    with engine.begin() as conn:
        result = conn.exec_driver_sql(
            """
            INSERT INTO devices(name, site, role, ip, mac, vendor, created_at)
            VALUES(:name,:site,:role,:ip,:mac,:vendor,:created_at)
            """,
            {
                "name": dev.name,
                "site": dev.site,
                "role": dev.role,
                "ip": dev.ip,
                "mac": dev.mac,
                "vendor": dev.vendor,
                "created_at": datetime.utcnow().isoformat(),
            },
        )
        new_id = result.lastrowid
    return {"status": "ok", "id": new_id}


@app.put("/api/devices/{device_id}")

def update_device(device_id: int, dev: DeviceIn):
    with engine.begin() as conn:
        conn.exec_driver_sql(
            """
            UPDATE devices
            SET name = :name,
                site = :site,
                role = :role,
                ip = :ip,
                mac = :mac,
                vendor = :vendor
            WHERE id = :id
            """,
            {
                "id": device_id,
                "name": dev.name,
                "site": dev.site,
                "role": dev.role,
                "ip": dev.ip,
                "mac": dev.mac,
                "vendor": dev.vendor,
            },
        )
    return {"status": "ok"}


@app.delete("/api/devices/{device_id}")
def delete_device(device_id: int):
    with engine.begin() as conn:
        conn.exec_driver_sql("DELETE FROM devices WHERE id = :id", {"id": device_id})
    return {"status": "ok"}





@app.get("/api/events")
def get_events(limit: int = 200):
    with engine.begin() as conn:
        rows = conn.exec_driver_sql(
            "SELECT ts, level, site, device_name, issue, details FROM events ORDER BY ts DESC LIMIT :limit",
            {"limit": int(limit)},
        ).mappings().all()
    return [dict(r) for r in rows]


class MetricSample(BaseModel):
    ts: str
    rx_bytes: int
    tx_bytes: int
    iface: str


# Websocket clients
ws_clients: set[WebSocket] = set()


async def broadcast(message: dict):
    dead = []
    payload = json.dumps(message)
    for ws in list(ws_clients):
        try:
            await ws.send_text(payload)
        except Exception:
            dead.append(ws)
    for ws in dead:
        ws_clients.discard(ws)


def pick_interfaces() -> dict[str, str]:
    """Pick uplink (non-loopback) and wifi interface names using psutil.

    Heuristics for wifi:
    - interface name contains: wlan, wifi, wi-fi, wlp, wl
    - prefer interface that has a non-linklocal IPv4/IPv6 address
    - fallback to first non-loopback interface if not found.
    """

    net_if_addrs = psutil.net_if_addrs()
    iface_names = [k for k in net_if_addrs.keys()]
    print(f"DEBUG: Interface yang terdeteksi di komputer: {iface_names}")

    def is_loopback(name: str) -> bool:
        n = name.lower()
        return n in ("lo", "loopback")

    def has_non_linklocal_ip(iface: str) -> bool:
        try:
            addrs = net_if_addrs.get(iface) or []
        except Exception:
            return False
        for a in addrs:
            ip = getattr(a, "address", None)
            if not ip:
                continue
            lip = ip.lower()
            if lip.startswith("169.254."):
                continue  # link-local IPv4
            if lip in ("::1",):
                continue
            return True
        return False

    # uplink: any non-loopback interface (prefer one with an IP)
    uplink_candidates = [n for n in iface_names if not is_loopback(n)]
    uplink = next((n for n in uplink_candidates if has_non_linklocal_ip(n)), None) or (uplink_candidates[0] if uplink_candidates else None)

    wifi_keywords = ("wlan", "wifi", "wi-fi", "wlp", "wl")
    wifi_candidates = [
        n
        for n in iface_names
        if (not is_loopback(n)) and any(kw in n.lower() for kw in wifi_keywords)
    ]

    wifi = next((n for n in wifi_candidates if has_non_linklocal_ip(n)), None) or (wifi_candidates[0] if wifi_candidates else None)

    # Windows often exposes Wi-Fi as literal "Wi-Fi"
    if wifi is None:
        wifi = next((n for n in iface_names if n.lower() in ("wi-fi", "wifi")), None)

    if wifi is None:
        wifi = uplink

    return {
        "uplink": uplink or "unknown",
        "wifi": wifi or "unknown",
    }



async def metrics_collector():
    ifaces = pick_interfaces()
    iface_uplink = ifaces["uplink"]
    iface_wifi = ifaces["wifi"]

    prev_counters = psutil.net_io_counters(pernic=True)
    prev_uplink = prev_counters.get(iface_uplink)
    prev_wifi = prev_counters.get(iface_wifi)

    rx_uplink = prev_uplink.bytes_recv if prev_uplink else 0
    tx_uplink = prev_uplink.bytes_sent if prev_uplink else 0
    rx_wifi = prev_wifi.bytes_recv if prev_wifi else 0
    tx_wifi = prev_wifi.bytes_sent if prev_wifi else 0

    while True:
        counters = psutil.net_io_counters(pernic=True)

        ts = datetime.utcnow().isoformat()

        # UPLINK (counters)
        current_uplink = counters.get(iface_uplink)
        rx_now_uplink = current_uplink.bytes_recv if current_uplink else rx_uplink
        tx_now_uplink = current_uplink.bytes_sent if current_uplink else tx_uplink

        # WIFI (counters)
        current_wifi = counters.get(iface_wifi)
        rx_now_wifi = current_wifi.bytes_recv if current_wifi else rx_wifi
        tx_now_wifi = current_wifi.bytes_sent if current_wifi else tx_wifi

        # Convert counters -> rate (bytes/sec). Collector loop runs at ~1s.
        # Guard against counter reset/wrap.
        rx_rate_uplink = max(0, int(rx_now_uplink) - int(rx_uplink))
        tx_rate_uplink = max(0, int(tx_now_uplink) - int(tx_uplink))

        rx_rate_wifi = max(0, int(rx_now_wifi) - int(rx_wifi))
        tx_rate_wifi = max(0, int(tx_now_wifi) - int(tx_wifi))


        with engine.begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO metrics(ts, rx_bytes, tx_bytes, iface) VALUES(:ts,:rx,:tx,:iface)",
                {"ts": ts, "rx": int(rx_now_uplink), "tx": int(tx_now_uplink), "iface": iface_uplink},
            )
            # Optionally store wifi metrics too (same table, iface distinguishes)
            if iface_wifi != iface_uplink:
                conn.exec_driver_sql(
                    "INSERT INTO metrics(ts, rx_bytes, tx_bytes, iface) VALUES(:ts,:rx,:tx,:iface)",
                    {"ts": ts, "rx": int(rx_now_wifi), "tx": int(tx_now_wifi), "iface": iface_wifi},
                )

        await broadcast(
            {
                "type": "metrics",
                "ts": ts,
                "rx_bytes": int(rx_now_uplink),
                "tx_bytes": int(tx_now_uplink),
                "rx_rate": int(rx_rate_uplink),
                "tx_rate": int(tx_rate_uplink),
                "iface": iface_uplink,
                "metric_source": "uplink",
            }
        )
        await broadcast(
            {
                "type": "metrics",
                "ts": ts,
                "rx_bytes": int(rx_now_wifi),
                "tx_bytes": int(tx_now_wifi),
                "rx_rate": int(rx_rate_wifi),
                "tx_rate": int(tx_rate_wifi),
                "iface": iface_wifi,
                "metric_source": "wifi",
            }
        )

        rx_uplink, tx_uplink = rx_now_uplink, tx_now_uplink
        rx_wifi, tx_wifi = rx_now_wifi, tx_now_wifi
        await asyncio.sleep(1)




@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    ws_clients.add(ws)
    try:
        # keep alive; we don't expect messages
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        ws_clients.discard(ws)
    except Exception:
        ws_clients.discard(ws)


# -------------------------
# Frontend (served by backend)
# -------------------------
FRONTEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "frontend"))

if os.path.isdir(FRONTEND_DIR):
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/health")
def health_root():
    return {"status": "ok"}



@app.get("/api/debug/routes")
def debug_routes():
    """Return all registered FastAPI routes (path + methods)."""
    routes = []
    for r in app.routes:
        path = getattr(r, "path", None)
        methods = sorted(getattr(r, "methods", []) or [])
        if path and methods:
            routes.append({"path": path, "methods": methods})
    routes = sorted(routes, key=lambda x: x["path"])
    return {"routes": routes}


@app.get("/api/debug/ok")
def debug_ok():
    return {"status": "ok", "title": app.title}




@app.get("/api/devices/status")
async def get_devices_status(timeout_sec: int = 2):
    """Returns real-time UP/DOWN status for all devices with IPs using ping"""
    with engine.begin() as conn:
        devices = conn.exec_driver_sql("SELECT id, name, site, ip FROM devices WHERE ip IS NOT NULL").mappings().all()

    # Perform pings in parallel for better performance
    tasks = [run_ping(dev["ip"], timeout_sec) for dev in devices]
    is_up_list = await asyncio.gather(*tasks)

    results = []
    for dev, is_up in zip(devices, is_up_list):
        results.append({
            "id": dev["id"],
            "name": dev["name"],
            "site": dev["site"],
            "ip": dev["ip"],
            "status": "UP" if is_up else "DOWN"
        })

    return results


async def device_status_monitor():
    """Background task to periodically broadcast device UP/DOWN status"""
    # Perbaikan: sleep ganda yang bertentangan.
    # Pakai refresh yang lebih singkat agar UI terasa real-time, tapi tidak spam.
    refresh_sec = 10
    while True:
        try:
            status = await get_devices_status(timeout_sec=2)
            await broadcast({
                "type": "device_status",
                "devices": status,
            })
        except Exception:
            # Jangan sampai error di background task mengganggu server/worker
            pass
        await asyncio.sleep(refresh_sec)



@app.get("/api/wifi/realtime")
async def get_wifi_realtime():
    """Returns real-time WiFi RX/TX stats from local computer"""
    ifaces = pick_interfaces()
    iface_wifi = ifaces["wifi"]

    counters = psutil.net_io_counters(pernic=True)
    wifi_stats = counters.get(iface_wifi)

    if wifi_stats:
        return {
            "iface": iface_wifi,
            "rx_bytes": wifi_stats.bytes_recv,
            "tx_bytes": wifi_stats.bytes_sent,
            "rx_rate": 0,  # Rate calculated client-side from diff
            "tx_rate": 0,
            "packets_recv": wifi_stats.packets_recv,
            "packets_sent": wifi_stats.packets_sent,
            "errin": wifi_stats.errin,
            "errout": wifi_stats.errout,
            "dropin": wifi_stats.dropin,
            "dropout": wifi_stats.dropout
        }
    return {"error": "WiFi interface not found"}


@app.on_event("startup")
async def on_startup():
    """Mengecek status saat backend mulai berjalan"""
    print("\n" + "="*60)
    print("NETWORK MONITORING BACKEND SEDANG BERJALAN...")
    print(f"Akses Dashboard di: http://127.0.0.1:8000")
    print(f"Lokasi Folder Frontend: {FRONTEND_DIR}")
    if not os.path.exists(FRONTEND_DIR):
        print(f"PERINGATAN: Folder 'frontend' TIDAK DITEMUKAN di {FRONTEND_DIR}!")
        print("Pastikan folder frontend berada di folder yang benar agar UI muncul.")
    print("="*60 + "\n")
    asyncio.create_task(metrics_collector())
    asyncio.create_task(device_status_monitor())
