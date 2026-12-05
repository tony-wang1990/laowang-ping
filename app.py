#!/usr/bin/env python3
"""ping.199060.xyz 骨架后端（Python 标准库，零第三方依赖）。

聚合 4 个节点的拨测结果并提供静态前端：
  GET /               -> 前端 index.html
  GET /healthz        -> {"ok": true}
  GET /api/ping       -> 4 节点到白名单目标的延迟（JSON，60 秒后台缓存）
  GET /api/unlock     -> 4 节点 × 6 流媒体/AI 服务的解锁检测（JSON，60 秒后台缓存）

节点来源：
  - 凤凰城 / 苏黎世：拉取其 :38087 拨测接口（/opt/probe/probe.py，systemd 自启）
  - RN 主服：拉取其 :38087（已部署则返回真实数据，否则节点标为不可用）
  - LA-1（本机）：容器内直接做 TCP-connect 拨测（与 probe.py 同一套白名单逻辑）
"""
import http.client
import json
import os
import socket
import ssl
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urljoin, urlparse

PORT = int(os.environ.get("PORT", "8000"))

# 白名单目标：(显示名, 主机, 端口) —— 与 /opt/probe/probe.py 保持一致
TARGETS = [
    ("Cloudflare DNS", "1.1.1.1", 443),
    ("Google DNS", "8.8.8.8", 443),
    ("导航站 www", "www.199060.xyz", 443),
    ("转换器 sub", "sub.199060.xyz", 443),
    ("转换器演示 sub-demo", "sub-demo.199060.xyz", 443),
    ("订阅管理演示 sub-mgr", "sub-mgr.199060.xyz", 443),
    ("导航演示 nav-demo", "nav-demo.199060.xyz", 443),
]

# (节点名, 地区, 公网 IP, 拨测接口地址；LA-1 为 None 表示本机直测)
NODES = [
    ("rn-los-angeles", "洛杉矶 RackNerd", "67.215.229.127", "http://67.215.229.127:38087/"),
    ("cloudnium-la", "洛杉矶 Cloudnium", "107.150.7.116", None),
    ("oracle-phoenix", "凤凰城 Oracle", "141.148.134.234", "http://141.148.134.234:38087/"),
    ("oracle-zurich", "苏黎世 Oracle", "144.24.244.35", "http://144.24.244.35:38087/"),
]

CONNECT_TIMEOUT = 3.0
ATTEMPTS = 3
REMOTE_TIMEOUT = 10.0


def probe_once(host, port):
    t0 = __import__("time").monotonic()
    try:
        with socket.create_connection((host, port), timeout=CONNECT_TIMEOUT):
            return (__import__("time").monotonic() - t0) * 1000.0
    except Exception:
        return None


def probe_target(name, host, port):
    with ThreadPoolExecutor(max_workers=ATTEMPTS) as pool:
        results = [r for r in pool.map(lambda _: probe_once(host, port), range(ATTEMPTS))
                   if r is not None]
    try:
        resolved = socket.gethostbyname(host)
    except Exception:
        resolved = None
    if results:
        return {"name": name, "host": host, "ip": resolved, "port": port, "ok": True,
                "latency_ms": round(min(results), 1),
                "attempts_ms": [round(x, 1) for x in results]}
    return {"name": name, "host": host, "ip": resolved, "port": port, "ok": False,
            "latency_ms": None, "attempts_ms": []}


def local_probe(node, region):
    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = {pool.submit(probe_target, n, h, p): (n, h, p) for n, h, p in TARGETS}
        out = []
        for fut in as_completed(futs):
            try:
                out.append(fut.result())
            except Exception as e:
                n, h, p = futs[fut]
                out.append({"name": n, "host": h, "ip": None, "port": p, "ok": False,
                            "latency_ms": None, "attempts_ms": [], "error": str(e)})
    order = {t[0]: i for i, t in enumerate(TARGETS)}
    out.sort(key=lambda x: order.get(x["name"], 99))
    return {"node": node, "region": region, "source": "local",
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "targets": out}


def fetch_remote(node, region, url):
    req = urllib.request.Request(url, headers={"User-Agent": "ping-site/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=REMOTE_TIMEOUT) as r:
            data = json.loads(r.read().decode("utf-8"))
        data["node"] = node  # 统一用本站配置的规范节点名（远端 probe 的 NODE_NAME 可能简称）
        data["source"] = "remote-probe"
        data["region"] = region
        return data
    except Exception as e:
        return {"node": node, "region": region, "source": "remote-probe",
                "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "ok": False, "error": f"拨测接口无响应（{url}）：{e}",
                "targets": []}


def collect_all():
    def job(n):
        node, region, _ip, url = n
        return local_probe(node, region) if url is None else fetch_remote(node, region, url)

    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = {pool.submit(job, n): n for n in NODES}
        results = [f.result() for f in as_completed(futs)]
    order = {n[0]: i for i, n in enumerate(NODES)}
    results.sort(key=lambda x: order.get(x.get("node"), 99))
    for r, n in zip(results, NODES):
        r["ip"] = n[2]
    return {"generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "nodes": results}


# ---- 流媒体 / AI 解锁检测（与 /opt/probe/probe.py 同一套逻辑）----
# 匿名 GET，不提交任何账号信息；只用 IPv4（部分节点 IPv6 出口不通）。
UNLOCK_SERVICES = [
    ("ChatGPT", "https://chatgpt.com/"),
    ("Claude", "https://claude.ai/"),
    ("Gemini", "https://gemini.google.com/"),
    ("Netflix", "https://www.netflix.com/"),
    ("Disney+", "https://www.disneyplus.com/"),
    ("Spotify", "https://open.spotify.com/"),
]

UNLOCK_TIMEOUT = 8.0
UNLOCK_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
             "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
UNLOCK_BODY_LIMIT = 200 * 1024
UNLOCK_REMOTE_TIMEOUT = 15.0

BLOCK_KEYWORDS = [
    "not available in your country",
    "not available in your region",
    "isn't available in your country",
    "is not available in your country",
    "not available in your location",
    "unavailable in your region",
    "not available in your area",
    "access denied",
    "not available in the country",
]
CHALLENGE_KEYWORDS = [
    "attention required",
    "cf-browser-verification",
    "checking your browser",
    "just a moment",
    "challenges.cloudflare.com",
    "verify you are human",
    "are you a robot",
    "unusual traffic",
]


class _IPv4HTTPSConnection(http.client.HTTPSConnection):
    """连 IPv4 地址，但用真实域名做 SNI 与证书校验。"""

    def __init__(self, ip, port, hostname, timeout, context):
        super().__init__(ip, port, timeout=timeout, context=context)
        self._sni_hostname = hostname

    def connect(self):
        http.client.HTTPConnection.connect(self)
        self.sock = self._context.wrap_socket(
            self.sock, server_hostname=self._sni_hostname)


def _fetch_once(host, ip, port, path, headers, timeout):
    ctx = ssl.create_default_context()
    conn = _IPv4HTTPSConnection(ip, port, host, timeout, ctx)
    try:
        conn.request("GET", path, headers=headers)
        resp = conn.getresponse()
        code = resp.status
        location = resp.getheader("Location")
        body = resp.read(UNLOCK_BODY_LIMIT).decode("utf-8", errors="ignore").lower()
        return code, location, body
    finally:
        conn.close()


def _ipv4_get(url, timeout):
    """IPv4-only HTTPS GET，手动跟随重定向（最多 5 次），多 IPv4 逐个尝试。"""
    cur = url
    for _ in range(6):
        parsed = urlparse(cur)
        host = parsed.hostname
        port = parsed.port or 443
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        headers = {
            "User-Agent": UNLOCK_UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Host": host,
        }
        infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
        if not infos:
            raise OSError(f"DNS 无 IPv4 记录：{host}")
        last_err = None
        redirected = False
        for info in infos:
            ip = info[4][0]
            try:
                code, location, body = _fetch_once(
                    host, ip, port, path, headers, timeout)
            except Exception as e:
                last_err = e
                continue
            if code in (301, 302, 303, 307, 308) and location:
                cur = urljoin(cur, location)
                redirected = True
                break
            return code, cur, body
        if redirected:
            continue
        raise last_err or OSError("所有 IPv4 地址均失败")
    raise OSError("重定向次数过多")


def _classify_unlock(name, code, text, final_url):
    if code in (403, 451):
        return {"service": name, "status": "blocked", "http": code,
                "detail": f"HTTP {code}"}
    if any(k in text for k in BLOCK_KEYWORDS):
        return {"service": name, "status": "blocked", "http": code,
                "detail": "页面含地区限制提示"}
    if any(k in text for k in CHALLENGE_KEYWORDS):
        return {"service": name, "status": "unknown", "http": code,
                "detail": "遇到人机验证页，无法判断"}
    if code == 200:
        return {"service": name, "status": "ok", "http": code,
                "detail": "HTTP 200，可达"}
    return {"service": name, "status": "unknown", "http": code,
            "detail": f"HTTP {code}"}


def check_unlock_service(name, url):
    try:
        code, _final_url, text = _ipv4_get(url, UNLOCK_TIMEOUT)
    except Exception as e:
        return {"service": name, "status": "unknown", "http": None,
                "detail": f"请求失败：{type(e).__name__}"}
    return _classify_unlock(name, code, text, url)


def local_unlock(node, region):
    """本机（LA-1）直测 6 个服务。"""
    with ThreadPoolExecutor(max_workers=len(UNLOCK_SERVICES)) as pool:
        futs = {pool.submit(check_unlock_service, n, u): (n, u)
                for n, u in UNLOCK_SERVICES}
        out = []
        for fut in as_completed(futs):
            try:
                out.append(fut.result())
            except Exception as e:
                n, _u = futs[fut]
                out.append({"service": n, "status": "unknown", "http": None,
                            "detail": f"检测异常：{e}"})
    order = {t[0]: i for i, t in enumerate(UNLOCK_SERVICES)}
    out.sort(key=lambda x: order.get(x["service"], 99))
    return {"node": node, "region": region, "source": "local",
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "services": out}


def fetch_remote_unlock(node, region, base_url):
    url = base_url.rstrip("/") + "/unlock"
    req = urllib.request.Request(url, headers={"User-Agent": "ping-site/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=UNLOCK_REMOTE_TIMEOUT) as r:
            data = json.loads(r.read().decode("utf-8"))
        data["node"] = node
        data["source"] = "remote-probe"
        data["region"] = region
        return data
    except Exception as e:
        return {"node": node, "region": region, "source": "remote-probe",
                "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "ok": False, "error": f"解锁接口无响应（{url}）：{e}",
                "services": []}


def collect_all_unlock():
    def job(n):
        node, region, _ip, url = n
        return local_unlock(node, region) if url is None else fetch_remote_unlock(node, region, url)

    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = {pool.submit(job, n): n for n in NODES}
        results = [f.result() for f in as_completed(futs)]
    order = {n[0]: i for i, n in enumerate(NODES)}
    results.sort(key=lambda x: order.get(x.get("node"), 99))
    for r, n in zip(results, NODES):
        r["ip"] = n[2]
    return {"generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "nodes": results}


# ---- 结果缓存：页面打开即有数据，不用等 7 秒现测 ----
# 后台线程每 60 秒刷新一次；/api/ping 直接返回缓存（<0.1s），
# 只有 ?fresh=1（用户点“重新检测”）才同步现测。
_CACHE = {"data": None, "at": 0.0}
_CACHE_LOCK = threading.Lock()
CACHE_TTL = 60


def refresh_cache():
    try:
        data = collect_all()
    except Exception:
        return
    with _CACHE_LOCK:
        _CACHE["data"] = data
        _CACHE["at"] = time.monotonic()


def get_cached():
    with _CACHE_LOCK:
        return _CACHE["data"], _CACHE["at"]


def cache_loop():
    while True:
        refresh_cache()
        time.sleep(CACHE_TTL)


# ---- 解锁检测缓存：与 /api/ping 同一套模式 ----
_UNLOCK_CACHE = {"data": None, "at": 0.0}
_UNLOCK_CACHE_LOCK = threading.Lock()


def refresh_unlock_cache():
    try:
        data = collect_all_unlock()
    except Exception:
        return
    with _UNLOCK_CACHE_LOCK:
        _UNLOCK_CACHE["data"] = data
        _UNLOCK_CACHE["at"] = time.monotonic()


def get_unlock_cached():
    with _UNLOCK_CACHE_LOCK:
        return _UNLOCK_CACHE["data"], _UNLOCK_CACHE["at"]


def unlock_cache_loop():
    while True:
        refresh_unlock_cache()
        time.sleep(CACHE_TTL)


HERE = os.path.dirname(os.path.abspath(__file__))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, body: bytes, ctype, code=200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8", code)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            with open(os.path.join(HERE, "index.html"), "rb") as f:
                self._send(f.read(), "text/html; charset=utf-8")
        elif self.path == "/healthz":
            self._json({"ok": True})
        elif self.path == "/api/ping" or self.path.startswith("/api/ping?"):
            if "fresh=1" in self.path:
                data = collect_all()
                with _CACHE_LOCK:
                    _CACHE["data"] = data
                    _CACHE["at"] = time.monotonic()
                self._json(data)
            else:
                data, _at = get_cached()
                if data is None:
                    data = collect_all()
                    with _CACHE_LOCK:
                        _CACHE["data"] = data
                        _CACHE["at"] = time.monotonic()
                self._json(data)
        elif self.path == "/api/unlock" or self.path.startswith("/api/unlock?"):
            if "fresh=1" in self.path:
                data = collect_all_unlock()
                with _UNLOCK_CACHE_LOCK:
                    _UNLOCK_CACHE["data"] = data
                    _UNLOCK_CACHE["at"] = time.monotonic()
                self._json(data)
            else:
                data, _at = get_unlock_cached()
                if data is None:
                    data = collect_all_unlock()
                    with _UNLOCK_CACHE_LOCK:
                        _UNLOCK_CACHE["data"] = data
                        _UNLOCK_CACHE["at"] = time.monotonic()
                self._json(data)
        else:
            self._json({"error": "not found"}, code=404)

    def do_POST(self):
        self._json({"error": "method not allowed"}, code=405)


if __name__ == "__main__":
    threading.Thread(target=cache_loop, daemon=True).start()
    threading.Thread(target=unlock_cache_loop, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"ping-site listening on 0.0.0.0:{PORT}", flush=True)
    srv.serve_forever()
