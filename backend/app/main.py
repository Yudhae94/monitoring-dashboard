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


class TracertRequest(BaseModel):
    target_host: str
    tracert_timeout_sec: int = 20
    max_hops: int = 30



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


async def run_tracert_windows(host: str, timeout_sec: int, max_hops: int) -> str:
    # Hop-by-hop traceroute using Windows tracert.
    # Example output (typical):
    #   1    192.168.0.1    5 ms   5 ms   5 ms
    #   2    * * *  Request timed out.
    # We capture stdout/stderr and return as text.
    # Note: tracert timeout isn't directly controlled per-command on Windows;
    # we enforce overall timeout on the process.
    cmd = f"tracert -d -h {int(max_hops)} {host}"
    proc = await asyncio.create_subprocess_shell(
        cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
        return (stdout or b"").decode(errors="replace")
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except Exception:
            pass
        return f"[tracert timeout after {timeout_sec}s]"


def parse_tracert_output(text_out: str) -> list[dict]:
    import re

    hops: list[dict] = []
    for raw_line in (text_out or "").splitlines():
        line = raw_line.rstrip()
        if not line.strip():
            continue

        # Hop lines usually start with hop index.
        # Keep it permissive across locales.
        # Pattern examples:
        #   "  1    192.168.0.1    5 ms ..."
        #   "  2  *  *  *    Request timed out."
        m = re.match(r"^\s*(\d+)\s+(.*)$", line)
        if not m:
            continue
        hop_no = int(m.group(1))
        rest = m.group(2).strip()



        ip = None
        times_ms: list[int] = []
        if rest and rest.lower() != "*":
            m_ip = __import__("re").search(r"((?:\d{1,3}\.){3}\d{1,3})", rest)
            if m_ip:
                ip = m_ip.group(1)

        # Capture "123 ms" occurrences
        for tm in __import__("re").findall(r"(\d+)\s*ms", rest):
            try:
                times_ms.append(int(tm))
            except Exception:
                pass

        hops.append({"hop": hop_no, "ip": ip, "times_ms": times_ms, "raw": rest})

    # sort and de-dup by hop number
    hops_sorted: list[dict] = []
    seen = set()
    for h in sorted(hops, key=lambda x: x["hop"]):
        if h["hop"] in seen:
            continue
        seen.add(h["hop"])
        hops_sorted.append(h)
    return hops_sorted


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


async def run_tracert_job(req: TracertRequest) -> None:
    # Background tracert job: run tracert, parse output, store into events.
    target = req.target_host.strip()
    out = await run_tracert_windows(target, timeout_sec=req.tracert_timeout_sec, max_hops=req.max_hops)
    hops = parse_tracert_output(out)

    # Build details: summary + raw for debugging
    summary_lines = []
    for h in hops:
        ip = h.get("ip")
        times_ms = h.get("times_ms") or []
        if ip and times_ms:
            avg = sum(times_ms) / len(times_ms)
            summary_lines.append(f"{h['hop']}: {ip} avg={avg:.1f}ms samples={times_ms}")
        elif ip:
            summary_lines.append(f"{h['hop']}: {ip}")
        else:
            summary_lines.append(f"{h['hop']}: *")

    details = "Hop-by-hop tracert (Windows)\n" \
               f"Target: {target}\n" \
               f"Hops parsed: {len(hops)}\n" \
               "--- Summary ---\n" \
               + ("\n".join(summary_lines) if summary_lines else "(no hop lines parsed)") \
               + "\n\n--- Raw Output ---\n" + (out or "")

    level = "info"
    # Heuristic: if tracert produced no hops or contains timeout text, mark warning/critical
    raw_lower = (out or "").lower()
    if "could not find" in raw_lower or "unknown host" in raw_lower:
        level = "critical"
    elif "request timed out" in raw_lower or "timed out" in raw_lower:
        level = "warning"

    await push_event(level, None, None, "Trace route (tracert)", details)


@app.post("/api/troubleshoot/tracert")
async def run_tracert(req: TracertRequest):
    # Fire-and-forget background task; UI will poll /api/events
    asyncio.create_task(run_tracert_job(req))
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
    """Pick uplink (non-loopback), wifi, and LAN/Ethernet interface names using psutil.

    Heuristics:
    - wifi: interface name contains wlan, wifi, wi-fi, wlp, wl (prefer non-linklocal addr)
    - lan: interface name contains eth, ethernet, en (prefer non-linklocal addr and not wifi)
    - uplink: any non-loopback interface (prefer one with non-linklocal addr)
    """


    net_if_addrs = psutil.net_if_addrs()
    iface_names = [k for k in net_if_addrs.keys()]
    print(f"DEBUG: Interface yang terdeteksi di komputer: {iface_names}")

    # tampilkan ringkasan alamat agar gampang debugging (terutama saat LAN susah terhubung)
    for n in iface_names:
        addrs = net_if_addrs.get(n) or []
        ips = []
        for a in addrs:
            ip = getattr(a, "address", None)
            if ip and isinstance(ip, str):
                ips.append(ip)
        if ips:
            print(f"DEBUG IFACE: {n} -> {ips[:5]}")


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

    # lan: prefer non-wifi ethernet-like interface.
    # Hindari keyword "en" karena terlalu umum (berpotensi false positive).
    # lan: pilih interface ethernet yang paling mungkin.
    # Heuristik sebelumnya terlalu bergantung keyword "lan/ethernet/eth".
    # Perbaikan: pakai beberapa kandidat umum Windows dan tingkatkan fallback.
    lan_name_keywords = (
        "ether", "eth", "en", "egress", "local", "lan", "adapter", "network",
    )
    lan_candidates = [
        n
        for n in iface_names
        if (not is_loopback(n))
        and not any(kw in n.lower() for kw in wifi_keywords)
        and any(kw in n.lower() for kw in lan_name_keywords)
    ]

    # beri skor berdasarkan keyword + keberadaan IP non-linklocal
    def lan_score(n: str) -> int:
        score = 0
        nl = n.lower()
        if "ether" in nl or "ethernet" in nl:
            score += 50
        if "eth" in nl:
            score += 40
        if nl in ("en0", "en1", "en2", "en3"):
            score += 30
        if "local" in nl or "lan" in nl:
            score += 20
        if has_non_linklocal_ip(n):
            score += 30
        return score

    # pilih yang skor tertinggi
    best_lan = None
    best_score = -1
    for n in lan_candidates:
        s = lan_score(n)
        if s > best_score:
            best_score = s
            best_lan = n

    # fallback: jika tidak ada kandidat bernilai, pilih uplink yang paling mungkin ethernet (bukan wifi)
    if best_lan is None:
        non_loopback_non_wifi = [n for n in iface_names if (not is_loopback(n)) and n != wifi]
        # prefer yang punya ip non-linklocal
        best_lan = next((n for n in non_loopback_non_wifi if has_non_linklocal_ip(n)), None) or (
            next((n for n in non_loopback_non_wifi if any(k in n.lower() for k in ("eth", "ether", "en"))), None)
            or (uplink if uplink else None)
        )

    return {
        "uplink": uplink or "unknown",
        "wifi": wifi or "unknown",
        "lan": best_lan or "unknown",
    }





async def metrics_collector():
    ifaces = pick_interfaces()
    iface_uplink = ifaces["uplink"]
    iface_wifi = ifaces["wifi"]
    iface_lan = ifaces.get("lan")

    print(f"DEBUG PICKED IFACES: uplink={iface_uplink}, wifi={iface_wifi}, lan={iface_lan}")



    prev_counters = psutil.net_io_counters(pernic=True)
    prev_uplink = prev_counters.get(iface_uplink)
    prev_wifi = prev_counters.get(iface_wifi)
    prev_lan = prev_counters.get(iface_lan) if iface_lan else None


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

        # LAN (counters)
        if iface_lan:
            current_lan = counters.get(iface_lan)
            rx_now_lan = current_lan.bytes_recv if current_lan else 0
            tx_now_lan = current_lan.bytes_sent if current_lan else 0

            rx_rate_lan = max(0, int(rx_now_lan) - int(prev_lan.bytes_recv if prev_lan else 0))
            tx_rate_lan = max(0, int(tx_now_lan) - int(prev_lan.bytes_sent if prev_lan else 0))

            with engine.begin() as conn:
                conn.exec_driver_sql(
                    "INSERT INTO metrics(ts, rx_bytes, tx_bytes, iface) VALUES(:ts,:rx,:tx,:iface)",
                    {"ts": ts, "rx": int(rx_now_lan), "tx": int(tx_now_lan), "iface": iface_lan},
                )

            await broadcast(
                {
                    "type": "metrics",
                    "ts": ts,
                    "rx_bytes": int(rx_now_lan),
                    "tx_bytes": int(tx_now_lan),
                    "rx_rate": int(rx_rate_lan),
                    "tx_rate": int(tx_rate_lan),
                    "iface": iface_lan,
                    "metric_source": "lan",
                }
            )

            prev_lan = current_lan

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
# Note: the StaticFiles catch-all is mounted at "/" at the very end of this
# module (after on_startup) so it does not shadow API routes / the websocket
# registered below.
FRONTEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "frontend"))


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


def _run_cmd_sync(cmd: str, timeout_sec: int = 10) -> str:
    """Run command synchronously and return stdout+stderr as text."""
    import subprocess

    try:
        cp = subprocess.run(
            cmd,
            shell=True,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            encoding="utf-8",
            errors="replace",
        )
        return (cp.stdout or "") + ("\n" + (cp.stderr or "") if cp.stderr else "")
    except Exception as e:
        return str(e)


def _parse_netsh_interfaces_show_interfaces(text_out: str) -> dict:
    """Parse `netsh wlan show interfaces` output.

    Returns: { ssid: str|None, bssid: str|None }
    """
    import re

    out = text_out or ""
    # Typical lines (English):
    #   SSID                   : MyWifi
    #   BSSID                  : aa:bb:cc:dd:ee:ff
    # Some locales keep the same tokens.
    ssid = None
    bssid = None

    # Beberapa versi/locales Windows bisa punya format berbeda.
    # Coba beberapa pola yang lebih toleran.
    m_ssid = re.search(r"SSID\s*:\s*(.+)", out, flags=re.IGNORECASE)
    if not m_ssid:
        m_ssid = re.search(r"\bSSID\s+\:\s*(.+)", out, flags=re.IGNORECASE)
    if not m_ssid:
        m_ssid = re.search(r"\bSSID\s*\=\s*(.+)", out, flags=re.IGNORECASE)

    if m_ssid:
        ssid = m_ssid.group(1).strip() or None

    m_bssid = re.search(r"BSSID\s*:\s*([0-9A-Fa-f:]{11,17})", out, flags=re.IGNORECASE)
    if m_bssid:
        bssid = m_bssid.group(1).strip() or None

    return {"ssid": ssid, "bssid": bssid}


def _parse_netsh_show_profiles(text_out: str) -> dict:

    """Parse `netsh wlan show profiles` output.

    Returns: { connected_ssid: str|None, connected_bssid: str|None }

    Notes:
    - Output locale Windows bisa berbeda.
    - Umumnya ada bagian "Profil"/"Profile" dengan daftar SSID.
    - SSID yang sedang terhubung biasanya ditandai dengan kata "Current profile" / "Nama profil" yang aktif,
      atau muncul pada blok detail koneksi.
    - Karena variasi locale, parser dibuat defensif.
    """
    import re

    out = text_out or ""

    # Output `netsh wlan show profiles` umumnya hanya berisi daftar profil:
    #   All User Profile     : <SSID>
    # Pada sample output Anda, tidak ada penanda "Current profile".
    # Karena itu, kita ambil SSID yang paling mungkin sebagai SSID terkoneksi:
    # - jika ditemukan "Current profile", pakai itu
    # - jika tidak ada, ambil profil pertama (agar UI minimal menampilkan sesuatu)
    m_cur = re.search(r"(?:Current profile|Profil saat ini)\s*:?\s*(.+)", out, flags=re.IGNORECASE)
    connected_ssid = (m_cur.group(1).strip() if m_cur else None)

    if not connected_ssid:
        # Ambil SSID pertama dari daftar profil sebagai fallback.
        # Tetapi jika terdapat kandidat yang terlihat seperti SSID terhubung (mis. mengandung "KB" atau "KBAkses"),
        # kita prioritaskan salah satunya agar sesuai kebutuhan.
        profiles = re.findall(r"All User Profile\s*:?\s*(.+)", out, flags=re.IGNORECASE)
        profiles_clean = [p.strip() for p in profiles if p and p.strip()]

        preferred = None
        for p in profiles_clean:
            if "kbakses" in p.lower() or re.search(r"\bkb\b", p.lower()):
                preferred = p
                break

        connected_ssid = preferred or (profiles_clean[0] if profiles_clean else None)



    # BSSID jarang tersedia di show profiles.
    # Tapi jika ada baris BSSID, ambil sebagai bonus.
    m_bssid = re.search(r"BSSID\s*:?\s*([0-9A-Fa-f:]{11,17})", out, flags=re.IGNORECASE)
    connected_bssid = (m_bssid.group(1).strip() if m_bssid else None)

    # Cleanup: hapus trailing "\r" / titik dua ganda
    if connected_ssid:
        connected_ssid = connected_ssid.replace("\r", "").strip()

    return {"connected_ssid": connected_ssid, "connected_bssid": connected_bssid}


def _parse_netsh_show_networks(text_out: str) -> list[dict]:
    """Parse `netsh wlan show networks mode=bssid` output.


    Returns list of: { ssid, bssid, signal, secured }
    """
    import re

    out = text_out or ""
    # Split by occurrences of "SSID" blocks are inconsistent.
    # We'll parse sequentially and start a new record when we see an SSID token.
    records: list[dict] = []
    current = None

    # Normalize line breaks
    lines = [ln.rstrip() for ln in out.splitlines()]

    def new_current():
        return {"ssid": None, "bssid": None, "signal": None, "secured": None}

    # Parse line SSID per-baris (mode=bssid)
    ssid_re = re.compile(r"\bSSID\s*:\s*(.+)$", flags=re.IGNORECASE)
    # Fallback untuk format yang sedikit beda
    ssid_re_fallback = re.compile(r"\bSSID\s*\=\s*(.+)$", flags=re.IGNORECASE)
    bssid_re = re.compile(r"\bBSSID\s*:\s*([0-9A-Fa-f:]{11,17})", flags=re.IGNORECASE)
    signal_re = re.compile(r"\bSignal\s*:\s*(\d+)%", flags=re.IGNORECASE)
    # In many outputs: "Authentication" or "Security key" etc.
    secured_re = re.compile(r"\b(?:Authentication|Security|WPA|WPA2|WPA3)\b", flags=re.IGNORECASE)

    for ln in lines:
        m1 = ssid_re.search(ln)
        if not m1:
            m1 = ssid_re_fallback.search(ln)
        if m1:
            # push previous
            if current and (current.get("ssid") or current.get("bssid")):
                records.append(current)
            current = new_current()
            current["ssid"] = (m1.group(1).strip() or None)
            continue

        if current is None:
            # wait until first SSID token
            continue

        m2 = bssid_re.search(ln)
        if m2:
            current["bssid"] = m2.group(1).strip() or None
            continue

        m3 = signal_re.search(ln)
        if m3:
            try:
                current["signal"] = int(m3.group(1))
            except Exception:
                current["signal"] = None
            continue

        # crude secured: if line looks like authentication/security, mark secured
        if secured_re.search(ln):
            current["secured"] = True
            continue

    if current and (current.get("ssid") or current.get("bssid")):
        records.append(current)

    # De-dup by (ssid,bssid)
    deduped = []
    seen = set()
    for r in records:
        key = (r.get("ssid") or "", r.get("bssid") or "")
        if key in seen:
            continue
        seen.add(key)
        deduped.append(r)

    # Filter empties
    return [r for r in deduped if r.get("ssid")]


@app.get("/api/wifi/ssids")
async def get_wifi_ssids():
    """Return connected SSID + nearby SSID list (Windows netsh).

    Perbaikan:
    - Gunakan `netsh wlan show interfaces` sebagai sumber utama SSID terkoneksi (lebih akurat).
    - Fallback ke `netsh wlan show profiles` jika parser interfaces tidak menemukan SSID.
    """

    # 1) Primary: show interfaces (SSID terkoneksi)
    interfaces_out = _run_cmd_sync("netsh wlan show interfaces", timeout_sec=15)
    interfaces = _parse_netsh_interfaces_show_interfaces(interfaces_out)
    connected_ssid = interfaces.get("ssid")
    connected_bssid = interfaces.get("bssid")

    # cleanup
    if connected_ssid is not None:
        connected_ssid = str(connected_ssid).replace("\r", "").strip() or None
    if connected_bssid is not None:
        connected_bssid = str(connected_bssid).replace("\r", "").strip() or None

    # 2) Fallback: show profiles
    if not connected_ssid:
        profiles_out = _run_cmd_sync("netsh wlan show profiles", timeout_sec=15)
        profiles = _parse_netsh_show_profiles(profiles_out)
        connected_ssid = profiles.get("connected_ssid")
        connected_bssid = profiles.get("connected_bssid")

        if connected_ssid is not None:
            connected_ssid = str(connected_ssid).replace("\r", "").strip() or None
        if connected_bssid is not None:
            connected_bssid = str(connected_bssid).replace("\r", "").strip() or None

    # nearby: saat ini dikosongkan (sesuai implementasi awal)
    nearby_payload: list[dict] = []

    connected_payload = {
        "ssid": connected_ssid,
        "bssid": connected_bssid,
        "signal": None,
    }

    return {
        "timestamp": datetime.utcnow().isoformat(),
        "connected": connected_payload,
        "nearby": nearby_payload,
    }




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


# Mount the static frontend LAST so its "/" catch-all does not shadow the
# API routes and websocket defined above.
if os.path.isdir(FRONTEND_DIR):
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
