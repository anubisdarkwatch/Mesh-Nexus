"""Opt-in PIN authentication and host validation for Mesh Nexus LAN dashboard mode."""
import ipaddress
import re
import secrets
import socket
import threading
import time
from http.cookies import SimpleCookie

SESSION_COOKIE = "nexus_session"

LAN_LOGIN_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Mesh Nexus · LAN Sign In</title>
<link rel="icon" href="/nexus.ico">
<style>
@font-face{font-family:Orbitron;src:url('/Orbitron.ttf') format('truetype');font-weight:400 900;font-display:swap}
@font-face{font-family:Jakarta;src:url('/PlusJakartaSans.ttf') format('truetype');font-weight:200 800;font-display:swap}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:grid;place-items:center;padding:20px;background:radial-gradient(ellipse at 80% 0%,#270b12,#08080a 58%);color:#eee;font:600 15px/1.5 Jakarta,'Segoe UI',sans-serif}
.card{width:100%;max-width:410px;background:linear-gradient(145deg,#1d1117,#101014 68%);border:1px solid #6b2b36;border-radius:16px;padding:28px 24px;box-shadow:0 12px 40px #0008,0 0 24px #d91e3924;text-align:center}
.card img{width:88px;border-radius:20px;border:1px solid #83232d;box-shadow:0 0 24px #d91e394d;margin-bottom:12px}
.eyebrow{display:block;font:700 11px Orbitron,'Segoe UI',sans-serif;letter-spacing:1.6px;color:#e0c9cc}
h1{margin:6px 0 4px;font:800 26px Orbitron,'Segoe UI',sans-serif;letter-spacing:2px;color:#ff6b77}
.sub{color:#c9b8bd;margin:0 0 20px;font-size:13px}
form{display:grid;gap:12px;text-align:left}
label{font-size:13px;color:#e4d3d6}
input[type=password],input[type=text]{width:100%;padding:13px 14px;border-radius:11px;border:1px solid #714047;background:#161015;color:#fff;font:700 20px Consolas,monospace;letter-spacing:3px;text-align:center}
input:focus{outline:none;border-color:#ff5261;box-shadow:0 0 0 3px #ff526133}
.row{display:flex;align-items:center;gap:8px;font-size:13px;color:#cbb8bd}
.row input{width:auto;accent-color:#ff5261}
button{min-height:46px;border-radius:11px;border:1px solid #ff5058;background:linear-gradient(145deg,#bc3440,#771923);color:#fff;font:700 15px Jakarta,'Segoe UI',sans-serif;cursor:pointer}
button:hover{background:#9b2532;box-shadow:0 0 16px #f33a3340}
button:disabled{opacity:.5;cursor:not-allowed}
.err{min-height:22px;color:#ff9e9e;font-size:13px;text-align:center;margin:4px 0 0}
.warn{margin-top:18px;padding-top:14px;border-top:1px solid #49232b;font-size:12px;color:#b8a5aa}
</style>
</head>
<body>
<main class="card">
  <img src="/nexus-logo.png" alt="Mesh Nexus">
  <span class="eyebrow">ANUBIS DARKWATCH // LAN ACCESS</span>
  <h1>MESH NEXUS</h1>
  <p class="sub">Enter the session PIN shown in the Mesh Nexus console.</p>
  <form id="loginForm" autocomplete="off">
    <label for="pin">Session PIN</label>
    <input id="pin" type="password" inputmode="numeric" autocomplete="one-time-code" placeholder="000-000" maxlength="32" required autofocus>
    <label class="row"><input id="showPin" type="checkbox"> Show PIN</label>
    <button id="submitBtn" type="submit">Unlock Command Center</button>
    <div id="err" class="err" role="alert"></div>
  </form>
  <p class="warn">Trusted local Wi-Fi / LAN only. Traffic on this link is unencrypted HTTP—never forward port 8765 to the internet.</p>
</main>
<script>
const form=document.getElementById('loginForm'),pin=document.getElementById('pin'),show=document.getElementById('showPin'),err=document.getElementById('err'),btn=document.getElementById('submitBtn');
show.onchange=()=>{pin.type=show.checked?'text':'password'};
form.onsubmit=async e=>{
  e.preventDefault();
  err.textContent='';
  btn.disabled=true;
  try{
    const r=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({pin:pin.value})});
    const j=await r.json().catch(()=>({}));
    if(r.ok){location.replace('/');return}
    err.textContent=j.error||'Sign in failed';
    pin.select();
  }catch(ex){
    err.textContent='Connection failed: '+ex;
  }finally{
    btn.disabled=false;
  }
};
</script>
</body>
</html>
"""


def normalize_pin(raw):
    if not isinstance(raw, str):
        return ""
    return re.sub(r"[\s-]+", "", raw)


def generate_pin():
    return f"{secrets.randbelow(1_000_000):06d}"


def format_pin(pin):
    return f"{pin[:3]}-{pin[3:]}" if len(pin) == 6 and pin.isdecimal() else pin


def resolve_lan_pin(env_value=None):
    if env_value is None or not str(env_value).strip():
        return generate_pin()
    pin = normalize_pin(str(env_value))
    if len(pin) < 6 or len(pin) > 32:
        raise ValueError("NEXUS_LAN_PIN must be 6–32 non-whitespace characters")
    return pin


class LanAuth:
    """In-memory PIN verifier, per-IP brute-force throttle, and session store."""

    def __init__(self, pin=None, max_failures=5, lockout_seconds=60.0, max_sessions=16):
        self.pin = resolve_lan_pin(pin)
        self.max_failures = max_failures
        self.lockout_seconds = lockout_seconds
        self.max_sessions = max_sessions
        self._lock = threading.Lock()
        self._sessions = {}
        self._failures = {}

    @property
    def display_pin(self):
        return format_pin(self.pin)

    def login(self, raw_pin, client_ip, now=None):
        """Verify PIN and issue a session token.

        Returns (ok, http_status, response_dict, session_token_or_None).
        """
        ts = time.monotonic() if now is None else now
        ip = str(client_ip or "unknown")
        with self._lock:
            if len(self._failures) > 500:
                self._failures = {
                    k: v for k, v in self._failures.items() if v[1] > ts
                }
            count, locked_until = self._failures.get(ip, (0, 0.0))
            if locked_until > ts:
                retry_after = max(1, int(locked_until - ts + 0.999))
                return (
                    False,
                    429,
                    {
                        "error": f"Too many attempts. Try again in {retry_after}s.",
                        "retry_after": retry_after,
                    },
                    None,
                )
            if locked_until:
                count = 0

            candidate = normalize_pin(raw_pin)
            if candidate and secrets.compare_digest(candidate, self.pin):
                self._failures.pop(ip, None)
                session_token = secrets.token_urlsafe(32)
                if len(self._sessions) >= self.max_sessions:
                    self._sessions.pop(next(iter(self._sessions)))
                self._sessions[session_token] = ts
                return True, 200, {"ok": True}, session_token

            count += 1
            if count >= self.max_failures:
                retry_after = max(1, int(self.lockout_seconds))
                self._failures[ip] = (count, ts + self.lockout_seconds)
                return (
                    False,
                    429,
                    {
                        "error": f"Too many attempts. Locked for {retry_after}s.",
                        "retry_after": retry_after,
                    },
                    None,
                )
            self._failures[ip] = (count, 0.0)
            left = self.max_failures - count
            plural = "s" if left != 1 else ""
            return (
                False,
                401,
                {"error": f"Incorrect PIN ({left} attempt{plural} remaining)."},
                None,
            )

    @staticmethod
    def extract_session(cookie_header):
        if not cookie_header or not isinstance(cookie_header, str):
            return None
        cookie = SimpleCookie()
        try:
            cookie.load(cookie_header)
        except Exception:
            return None
        morsel = cookie.get(SESSION_COOKIE)
        return morsel.value if morsel and morsel.value else None

    def is_authenticated(self, cookie_header):
        token = self.extract_session(cookie_header)
        if not token:
            return False
        with self._lock:
            return any(secrets.compare_digest(token, active) for active in self._sessions)

    def logout(self, cookie_header):
        token = self.extract_session(cookie_header)
        if not token:
            return False
        with self._lock:
            for active in list(self._sessions):
                if secrets.compare_digest(token, active):
                    del self._sessions[active]
                    return True
        return False

    @staticmethod
    def session_cookie_header(token):
        return f"{SESSION_COOKIE}={token}; HttpOnly; SameSite=Strict; Path=/"

    @staticmethod
    def clear_cookie_header():
        return f"{SESSION_COOKIE}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"


def allowed_host(host_header, port, lan=False, local_names=None):
    """Validate Host header to mitigate DNS rebinding in local and LAN modes."""
    if not host_header or any(c.isspace() for c in host_header):
        return False
    if not lan:
        return host_header == f"127.0.0.1:{port}"

    if ":" in host_header:
        host_part, port_part = host_header.rsplit(":", 1)
        if not port_part.isdecimal() or int(port_part) != port:
            return False
    elif port == 80:
        host_part = host_header
    else:
        return False

    hostname = host_part.lower().rstrip(".")
    if not hostname:
        return False

    try:
        ip = ipaddress.IPv4Address(hostname)
        return (
            not ip.is_unspecified
            and not ip.is_multicast
            and (ip.is_private or ip.is_loopback or ip.is_link_local)
        )
    except ValueError:
        pass

    names = {"localhost"}
    try:
        machine = socket.gethostname().lower().rstrip(".")
        if machine:
            names.add(machine)
            names.add(machine + ".local")
    except OSError:
        pass
    if local_names:
        names.update(n.lower().rstrip(".") for n in local_names if n)
    return hostname in names


def lan_ipv4_addresses():
    """Return local private/link-local IPv4 addresses suitable for LAN dashboard URLs."""
    found = []

    def add(addr):
        try:
            ip = ipaddress.IPv4Address(addr)
        except ValueError:
            return
        if ip.is_loopback or ip.is_unspecified or ip.is_multicast:
            return
        if (ip.is_private or ip.is_link_local) and addr not in found:
            found.append(addr)

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("10.255.255.255", 1))
            add(sock.getsockname()[0])
    except OSError:
        pass

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            add(info[4][0])
    except OSError:
        pass

    return found
