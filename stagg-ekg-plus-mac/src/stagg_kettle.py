#!/usr/bin/env python3
"""
Stagg EKG+ desktop controller.

Connects to a Fellow Stagg EKG+ kettle over Bluetooth LE and serves a small
control panel at http://127.0.0.1:8765 (opened automatically in your browser).

Protocol based on the open-source work in github.com/levi/stagg-ekg-plus-ha.
Unofficial: not made or supported by Fellow.
"""
import asyncio
import json
import os
import subprocess
import sys
import time
import uuid
import webbrowser
from datetime import datetime, timedelta
from pathlib import Path

from bleak import BleakClient, BleakScanner

SERVICE_UUID = "00001820-0000-1000-8000-00805f9b34fb"
CHAR_UUID = "00002a80-0000-1000-8000-00805f9b34fb"
INIT_SEQUENCE = bytes.fromhex("efdd0b3031323334353637383930313233349a6d")
HOST, PORT = "127.0.0.1", 8765
SUPPORT = Path.home() / "Library/Application Support/Stagg Kettle"
TIMERS_FILE = SUPPORT / "timers.json"
SETTINGS_FILE = SUPPORT / "settings.json"
CHIME = "/System/Library/Sounds/Glass.aiff"
TIMER_WINDOW = timedelta(minutes=10)   # how long a timer keeps trying if the kettle is away

state = {
    "status": "Starting…",
    "connected": False,
    "power": None,
    "hold": None,
    "target_temp": None,
    "current_temp": None,
    "units": "F",
    "lifted": None,
    "updated": None,
    "ready": False,
    "sound": True,
}


class Kettle:
    def __init__(self):
        self.client = None
        self.seq = 0
        self.pending_type = None
        self.lock = asyncio.Lock()
        self.last_write = 0.0
        self.announced = False
        self.connected_at = 0.0

    # ---------- connection ----------
    known_address = None   # remembered once the real EKG+ is found
    not_kettle = set()     # devices checked and ruled out (e.g. a Stagg EKG Pro)

    async def candidates(self):
        """Likely EKG+ devices, best first: known kettle, 1820 service, name match, unnamed."""
        state["status"] = "Searching for your EKG+…"
        found = await BleakScanner.discover(timeout=10.0, return_adv=True)
        ranked = []
        for dev, adv in found.values():
            if dev.address in self.not_kettle:
                continue
            uuids = [u.lower() for u in (adv.service_uuids or [])]
            name = (adv.local_name or dev.name or "").lower()
            if dev.address == self.known_address:
                score = 0
            elif SERVICE_UUID in uuids:
                score = 1
            elif any(k in name for k in ("stagg", "ekg", "fellow")):
                score = 2
            elif not name:
                score = 3
            else:
                continue
            ranked.append((score, -(adv.rssi or -999), dev))
        ranked.sort(key=lambda r: (r[0], r[1]))
        return [d for _, _, d in ranked[:8]]

    async def try_connect(self, dev):
        """Connect and confirm this device has the EKG+ control channel."""
        client = BleakClient(dev, disconnected_callback=self._on_disconnect)
        try:
            await client.connect(timeout=10.0)
        except Exception:  # noqa: BLE001
            return None
        if client.services.get_characteristic(CHAR_UUID) is None:
            self.not_kettle.add(dev.address)
            await client.disconnect()
            return None
        return client

    async def connect_forever(self):
        while True:
            try:
                client = None
                for dev in await self.candidates():
                    state["status"] = f"Checking {dev.name or 'unnamed device'}…"
                    client = await self.try_connect(dev)
                    if client:
                        self.known_address = dev.address
                        break
                if client is None:
                    state["status"] = ("EKG+ not found. Check it's on its base with Bluetooth "
                                       "enabled and your phone's Fellow app closed. Retrying…")
                    await asyncio.sleep(5)
                    continue
                self.client = client
                await self._write(INIT_SEQUENCE)
                await self.client.start_notify(CHAR_UUID, self._on_notify)
                state["connected"] = True
                self.connected_at = time.monotonic()
                state["status"] = "Connected"
                while self.client.is_connected:
                    await asyncio.sleep(1)
            except Exception as e:  # noqa: BLE001
                state["status"] = f"Connection problem ({e}). Retrying…"
            state["connected"] = False
            self.client = None
            await asyncio.sleep(3)

    def _on_disconnect(self, _client):
        state["connected"] = False
        state["status"] = "Disconnected. Reconnecting…"

    # ---------- incoming data ----------
    def _on_notify(self, _sender, data: bytearray):
        # Messages look like EF DD <type> <payload...>. The payload may arrive in the
        # next notification, and several messages may be packed into one notification.
        parts = bytes(data).split(b"\xef\xdd")
        if parts[0] and self.pending_type is not None:
            t, self.pending_type = self.pending_type, None
            self._apply(t, parts[0])
        for part in parts[1:]:
            if not part:
                continue
            if len(part) == 1:
                self.pending_type = part[0]  # payload comes next
            else:
                self.pending_type = None
                self._apply(part[0], part[1:])

    def _apply(self, t, p):
        if not p:
            return
        if t == 0:
            state["power"] = p[0] == 1
        elif t == 1:
            state["hold"] = p[0] == 1
        elif t == 2 and len(p) >= 2:
            state["target_temp"] = p[0]
            state["units"] = "F" if p[1] == 1 else "C"
        elif t == 3 and len(p) >= 2:
            state["current_temp"] = p[0]
            state["units"] = "F" if p[1] == 1 else "C"
        elif t == 8:
            state["lifted"] = p[0] == 0
        state["updated"] = time.time()
        self._check_ready()

    def _check_ready(self):
        """Chime once when a heating kettle reaches its target temperature."""
        cur, tgt = state["current_temp"], state["target_temp"]
        if not state["power"] or cur is None or tgt is None or state["lifted"]:
            state["ready"] = False
            if cur is None or tgt is None or cur <= (tgt or 0) - 3:
                self.announced = False
            return
        if cur >= tgt:
            state["ready"] = True
            if not self.announced:
                self.announced = True
                # Don't chime for a kettle that was already hot when the app connected.
                if time.monotonic() - self.connected_at > 10:
                    announce(f"Water is ready at {tgt}°{state['units']}.")
        elif cur <= tgt - 3:
            state["ready"] = False
            self.announced = False

    # ---------- commands ----------
    async def _write(self, data: bytes):
        async with self.lock:
            wait = 0.25 - (time.monotonic() - self.last_write)
            if wait > 0:
                await asyncio.sleep(wait)
            await self.client.write_gatt_char(CHAR_UUID, data, response=False)
            self.last_write = time.monotonic()

    def _command(self, ctype: int, value: int) -> bytes:
        cmd = bytes([0xEF, 0xDD, 0x0A, self.seq, ctype, value,
                     (self.seq + value) & 0xFF, ctype])
        self.seq = (self.seq + 1) & 0xFF
        return cmd

    async def set_power(self, on: bool):
        self._require()
        await self._write(self._command(0, 1 if on else 0))
        state["power"] = on

    async def set_temp(self, temp: int):
        self._require()
        lo, hi = (104, 212) if state["units"] == "F" else (40, 100)
        temp = max(lo, min(hi, int(temp)))
        await self._write(self._command(1, temp))
        state["target_temp"] = temp

    def _require(self):
        if not (self.client and self.client.is_connected):
            raise RuntimeError("Kettle isn't connected yet")


kettle = Kettle()


# ---------- timers ----------
def load_timers():
    try:
        return json.loads(TIMERS_FILE.read_text())
    except (OSError, ValueError):
        return []


def save_timers():
    try:
        SUPPORT.mkdir(parents=True, exist_ok=True)
        TIMERS_FILE.write_text(json.dumps(timers))
    except OSError as e:
        print(f"Couldn't save timers: {e}")


timers = load_timers()


def load_settings():
    try:
        state["sound"] = bool(json.loads(SETTINGS_FILE.read_text()).get("sound", True))
    except (OSError, ValueError):
        pass


def save_settings():
    try:
        SUPPORT.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(json.dumps({"sound": state["sound"]}))
    except OSError as e:
        print(f"Couldn't save settings: {e}")


def announce(message, force=False):
    """Play a chime and show a Mac notification (without blocking the app)."""
    try:
        if state["sound"] or force:
            subprocess.Popen(["/bin/sh", "-c", f'afplay "{CHIME}"; afplay "{CHIME}"'],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.Popen(["osascript", "-e",
                          f'display notification "{message}" with title "Stagg Kettle"'],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        print(f"Couldn't play the chime: {e}")


load_settings()


def convert(temp, frm, to):
    if frm == to:
        return temp
    return round((temp - 32) * 5 / 9) if to == "C" else round(temp * 9 / 5 + 32)


def add_timer(body):
    hh, mm = (int(x) for x in str(body["time"]).split(":"))
    if not (0 <= hh < 24 and 0 <= mm < 60):
        raise ValueError("Pick a valid time.")
    units = state["units"] or "F"
    temp = int(body["temp"])
    lo, hi = (104, 212) if units == "F" else (40, 100)
    if not lo <= temp <= hi:
        raise ValueError(f"Temperature must be between {lo}° and {hi}°{units}.")
    days = sorted({int(d) for d in body.get("days") or [] if 0 <= int(d) <= 6})
    timers.append({"id": uuid.uuid4().hex[:8], "time": f"{hh:02d}:{mm:02d}", "temp": temp,
                   "units": units, "days": days, "enabled": True, "last_run": None,
                   "result": None, "created": time.time()})
    timers.sort(key=lambda t: t["time"])
    save_timers()


def find_timer(tid):
    for t in timers:
        if t["id"] == tid:
            return t
    raise ValueError("That timer no longer exists.")


async def fire(t):
    await kettle.set_temp(convert(t["temp"], t["units"], state["units"]))
    await asyncio.sleep(0.6)
    await kettle.set_power(True)


async def timer_loop():
    while True:
        await asyncio.sleep(15)
        now = datetime.now()
        today = now.date().isoformat()
        changed = False
        for t in timers:
            if not t["enabled"] or t["last_run"] == today:
                continue
            if t["days"] and now.weekday() not in t["days"]:
                continue
            hh, mm = (int(x) for x in t["time"].split(":"))
            due = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if due.timestamp() < t.get("created", 0) - 60 or now < due:
                continue  # not due yet, or set after today's time had passed
            if now - due > TIMER_WINDOW:
                t["last_run"], changed = today, True
                t["result"] = f"Missed {now:%b %-d}: the app or kettle wasn't available"
            elif state["connected"]:
                try:
                    await fire(t)
                    t["result"] = f"Started {now:%b %-d at %-I:%M %p}"
                except Exception as e:  # noqa: BLE001
                    t["result"] = f"Failed {now:%b %-d}: {e}"
                t["last_run"], changed = today, True
            else:
                t["result"] = "Waiting for the kettle to connect…"
                continue
            if not t["days"]:
                t["enabled"] = False  # one-time timer
        if changed:
            save_timers()

# ---------- tiny web server ----------
PAGE = r"""<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Stagg EKG+</title>
<style>
:root{color-scheme:light dark;--bg:#000;--card:#fff;--ink:#1c1c1c;--mut:#777;--acc:#c8553d}
@media(prefers-color-scheme:dark){:root{--bg:#000;--card:#1f1f1f;--ink:#eee;--mut:#999}}
body{margin:0;font:16px -apple-system,BlinkMacSystemFont,sans-serif;background:var(--bg);color:var(--ink);
display:flex;flex-direction:column;min-height:100vh;align-items:center;justify-content:center}
.clock{color:#fff;text-align:center;margin-top:32px}
.clock .tm{font-size:56px;font-weight:200;letter-spacing:.02em;line-height:1;font-variant-numeric:tabular-nums}
.clock .dt{font-size:15px;color:#ffffffa6;margin-top:8px;letter-spacing:.03em}
.card{background:var(--card);border-radius:20px;padding:32px 36px;width:340px;margin:24px 0;box-shadow:0 8px 30px #0002;text-align:center}
h1{font-size:15px;letter-spacing:.12em;text-transform:uppercase;color:var(--mut);margin:0 0 20px}
.now{font-size:64px;font-weight:300;line-height:1}
.lbl{font-size:12px;color:var(--mut);margin-top:6px}
.tgt{display:flex;align-items:center;justify-content:center;gap:18px;margin:28px 0}
.tgt button{width:44px;height:44px;border-radius:50%;border:1px solid #8884;background:none;color:var(--ink);font-size:22px;cursor:pointer}
.tv{font-size:32px;min-width:90px}
.power{width:100%;padding:14px;border:0;border-radius:12px;font-size:16px;font-weight:600;cursor:pointer;background:var(--acc);color:#fff}
.power.off{background:#8883;color:var(--ink)}
.presets{display:flex;gap:6px;justify-content:center;margin:-10px 0 24px;flex-wrap:wrap}
.presets button{border:1px solid #8884;background:none;color:var(--ink);border-radius:999px;padding:4px 10px;font-size:13px;cursor:pointer}
.status{margin-top:18px;font-size:12px;color:var(--mut);min-height:1.4em}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:#aaa;margin-right:6px}
.dot.on{background:#3a9d5d}
.lbl.ready{color:#3a9d5d;font-weight:600}
.snd{display:flex;align-items:center;justify-content:center;gap:8px;margin-top:10px;font-size:13px;color:var(--mut)}
.snd button{background:none;border:0;color:var(--mut);text-decoration:underline;font-size:12px;cursor:pointer;padding:0}
.timers{margin-top:26px;padding-top:20px;border-top:1px solid #8883;text-align:left}
.timers h2{font-size:12px;letter-spacing:.1em;text-transform:uppercase;color:var(--mut);margin:0 0 10px}
.trow{display:flex;align-items:center;gap:8px;padding:7px 0;border-bottom:1px solid #8882;font-size:14px}
.trow .tm{font-weight:600;min-width:72px}.trow .td{flex:1;color:var(--mut);font-size:13px}
.trow .x{border:0;background:none;color:var(--mut);cursor:pointer;font-size:14px}
.tres{font-size:11px;color:var(--mut);margin:-3px 0 4px 0}
.tempty{font-size:13px;color:var(--mut);padding:4px 0 8px}
.tadd{display:flex;gap:6px;margin-top:12px}
.tadd input,.tadd select{font:inherit;font-size:14px;color:var(--ink);background:none;border:1px solid #8884;border-radius:8px;padding:5px 6px}
.tadd input{flex:1}
.tdays{display:flex;gap:4px;margin:8px 0}
.tdays button{flex:1;border:1px solid #8884;background:none;color:var(--ink);border-radius:7px;padding:4px 0;font-size:12px;cursor:pointer}
.tdays button.on{background:var(--ink);color:var(--card);border-color:var(--ink)}
.tbtn{width:100%;padding:9px;border:1px solid #8884;background:none;color:var(--ink);border-radius:10px;font-size:14px;font-weight:600;cursor:pointer}
.thint{font-size:11px;color:var(--mut);margin-top:8px}
.quit{margin-top:14px;background:none;border:0;color:var(--mut);font-size:12px;text-decoration:underline;cursor:pointer}
</style></head><body><div class="clock"><div class="tm" id="clk"></div><div class="dt" id="cdt"></div></div><div class="card">
<h1>Stagg EKG+</h1>
<div class="now" id="now">--</div><div class="lbl" id="nowlbl">current</div>
<div class="tgt"><button onclick="bump(-1)">−</button><div class="tv" id="tgt">--</div><button onclick="bump(1)">+</button></div>
<div class="presets" id="presets"></div>
<button class="power off" id="pw" onclick="toggle()">Turn on</button>
<div class="status"><span class="dot" id="dot"></span><span id="st"></span></div>
<div class="snd"><label><input type="checkbox" id="sound" onchange="setSound(this.checked)"> 🔔 Chime when ready</label><button onclick="testSound()">Test</button></div>
<div class="timers">
  <h2>Timers</h2>
  <div id="tlist"></div>
  <div class="tadd"><input type="time" id="ttime" value="07:00"><select id="ttemp"></select></div>
  <div class="tdays" id="tdays"></div>
  <button class="tbtn" onclick="addTimer()">Add timer</button>
  <div class="thint">Leave the days blank for a one-time timer. Timers only run while this app is open and the kettle is in range, so keep water in it.</div>
</div>
<button class="quit" onclick="quitApp()">Quit Stagg Kettle</button>
</div><script>
let S={}, pending=null, timer=null;
const P={F:[175,195,200,205,212],C:[80,90,93,96,100]};
async function api(path,body){const r=await fetch(path,{method:body?'POST':'GET',headers:{'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined});return r.json()}
function render(){
  const u='°'+(S.units||'F');
  document.getElementById('now').textContent=S.current_temp!=null?S.current_temp+u:'--';
  const nl=document.getElementById('nowlbl'); nl.textContent=S.lifted?'kettle lifted off base':S.ready?'ready ✓':'current'; nl.classList.toggle('ready',!!S.ready&&!S.lifted);
  const sd=document.getElementById('sound'); if(document.activeElement!==sd) sd.checked=S.sound!==false;
  const t=pending??S.target_temp; document.getElementById('tgt').textContent=t!=null?t+u:'--';
  const pw=document.getElementById('pw'); pw.textContent=S.power?'Turn off':'Turn on'; pw.classList.toggle('off',!S.power);
  document.getElementById('dot').classList.toggle('on',!!S.connected);
  document.getElementById('st').textContent=S.status||'';
  const pr=document.getElementById('presets'); const list=P[S.units||'F'];
  if(pr.dataset.u!==S.units){pr.dataset.u=S.units;pr.innerHTML=list.map(v=>`<button onclick="setT(${v})">${v}°</button>`).join('')}
}
async function poll(){try{S=await api('/state')}catch(e){S.status='App stopped — reopen Stagg Kettle';S.connected=false}render()}
async function toggle(){const r=await api('/power',{on:!S.power});if(r.error)alert(r.error);poll()}
function bump(d){const base=pending??S.target_temp??(S.units==='C'?93:200);pending=base+d;render();clearTimeout(timer);timer=setTimeout(()=>setT(pending),600)}
async function setT(v){pending=null;const r=await api('/temp',{temp:v});if(r.error)alert(r.error);poll()}
async function quitApp(){if(!confirm('Quit Stagg Kettle? The panel will stop working until you open the app again.'))return;try{await api('/quit',{})}catch(e){}document.body.innerHTML='<div class="card"><h1>Stagg EKG+</h1><p>Stopped. Open the Stagg Kettle app to start again.</p></div>'}
const DN=['Mon','Tue','Wed','Thu','Fri','Sat','Sun']; let tdays=[], tsig='', tunits='';
function fmt12(hm){const [h,m]=hm.split(':').map(Number);const d=new Date();d.setHours(h,m,0);return d.toLocaleTimeString([],{hour:'numeric',minute:'2-digit'})}
function dayText(d){if(!d.length)return 'Once';if(d.length===7)return 'Every day';if(d.join()==='0,1,2,3,4')return 'Weekdays';if(d.join()==='5,6')return 'Weekends';return d.map(i=>DN[i]).join(', ')}
function drawDays(){document.getElementById('tdays').innerHTML=DN.map((n,i)=>`<button class="${tdays.includes(i)?'on':''}" onclick="tday(${i})">${n[0]}</button>`).join('')}
function tday(i){tdays=tdays.includes(i)?tdays.filter(x=>x!==i):[...tdays,i].sort();drawDays()}
function renderTimers(){
  const u=S.units||'F';
  if(tunits!==u){tunits=u;const def=u==='F'?200:93;document.getElementById('ttemp').innerHTML=P[u].map(v=>`<option value="${v}" ${v===def?'selected':''}>${v}°${u}</option>`).join('')}
  const T=S.timers||[]; const sig=JSON.stringify(T); if(sig===tsig)return; tsig=sig;
  document.getElementById('tlist').innerHTML=T.length?T.map(t=>`
    <div class="trow"><span class="tm">${fmt12(t.time)}</span><span class="td">${t.temp}°${t.units} · ${dayText(t.days)}</span>
    <input type="checkbox" title="On/off" ${t.enabled?'checked':''} onchange="tToggle('${t.id}',this.checked)">
    <button class="x" title="Delete" onclick="tDel('${t.id}')">✕</button></div>
    ${t.result?`<div class="tres">${t.result}</div>`:''}`).join(''):'<div class="tempty">No timers yet.</div>';
}
async function tpost(path,body){const r=await api(path,body);if(r.error)alert(r.error);tsig='';poll()}
const addTimer=()=>tpost('/timers/add',{time:document.getElementById('ttime').value,temp:+document.getElementById('ttemp').value,days:tdays});
const tToggle=(id,enabled)=>tpost('/timers/toggle',{id,enabled});
const tDel=id=>tpost('/timers/delete',{id});
const _render=render; render=function(){_render();renderTimers()};
function tick(){const d=new Date();document.getElementById('clk').textContent=d.toLocaleTimeString([],{hour:'numeric',minute:'2-digit'});document.getElementById('cdt').textContent=d.toLocaleDateString([],{weekday:'long',month:'long',day:'numeric',year:'numeric'})}
tick();setInterval(tick,1000);
async function setSound(on){await api('/settings',{sound:on});poll()}
async function testSound(){const r=await api('/test-sound',{});if(r.error)alert(r.error)}
drawDays();
poll();setInterval(poll,1500);
</script></body></html>"""


async def handle(reader, writer):
    try:
        head = await reader.readuntil(b"\r\n\r\n")
        lines = head.decode(errors="ignore").split("\r\n")
        method, path, _ = lines[0].split(" ", 2)
        length = 0
        for ln in lines[1:]:
            if ln.lower().startswith("content-length:"):
                length = int(ln.split(":", 1)[1])
        body = await reader.readexactly(length) if length else b""
        ctype, out = "application/json", None
        try:
            if path == "/" and method == "GET":
                ctype, out = "text/html; charset=utf-8", PAGE
            elif path == "/state":
                out = json.dumps({**state, "timers": timers})
            elif path == "/settings" and method == "POST":
                state["sound"] = bool(json.loads(body)["sound"])
                save_settings()
                out = json.dumps({"ok": True})
            elif path == "/test-sound" and method == "POST":
                announce("This is how you'll know the water is ready.", force=True)
                out = json.dumps({"ok": True})
            elif path == "/timers/add" and method == "POST":
                add_timer(json.loads(body))
                out = json.dumps({"ok": True})
            elif path == "/timers/toggle" and method == "POST":
                b = json.loads(body)
                t = find_timer(b["id"])
                t["enabled"] = bool(b["enabled"])
                if t["enabled"]:
                    t["last_run"], t["result"], t["created"] = None, None, time.time()
                save_timers()
                out = json.dumps({"ok": True})
            elif path == "/timers/delete" and method == "POST":
                tid = json.loads(body)["id"]
                timers[:] = [t for t in timers if t["id"] != tid]
                save_timers()
                out = json.dumps({"ok": True})
            elif path == "/power" and method == "POST":
                await kettle.set_power(bool(json.loads(body)["on"]))
                out = json.dumps({"ok": True})
            elif path == "/quit" and method == "POST":
                asyncio.get_running_loop().call_later(0.3, lambda: os._exit(0))
                out = json.dumps({"ok": True})
            elif path == "/temp" and method == "POST":
                await kettle.set_temp(int(json.loads(body)["temp"]))
                out = json.dumps({"ok": True})
        except Exception as e:  # noqa: BLE001
            out = json.dumps({"error": str(e)})
        status = "200 OK" if out is not None else "404 Not Found"
        data = (out or "not found").encode()
        writer.write(f"HTTP/1.1 {status}\r\nContent-Type: {ctype}\r\nContent-Length: {len(data)}\r\n"
                     f"Cache-Control: no-store\r\nConnection: close\r\n\r\n".encode() + data)
        await writer.drain()
    except Exception:  # noqa: BLE001
        pass
    finally:
        writer.close()


async def main():
    try:
        server = await asyncio.start_server(handle, HOST, PORT)
    except OSError:
        print(f"Already running — opening http://{HOST}:{PORT}")
        webbrowser.open(f"http://{HOST}:{PORT}")
        return
    url = f"http://{HOST}:{PORT}"
    print(f"Stagg Kettle control panel: {url}\nLeave this window open while you use it. Ctrl+C to quit.")
    webbrowser.open(url)
    async with server:
        await asyncio.gather(server.serve_forever(), kettle.connect_forever(), timer_loop())


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(0)
