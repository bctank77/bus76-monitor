import json, os, time, urllib.error, urllib.parse, urllib.request, xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROUTE_ID = "222000181"
STATION_KEY = (os.environ.get("GBIS_STATION_KEY") or "").strip()
LOCATION_KEY = (os.environ.get("GBIS_LOCATION_KEY") or "").strip()
STATION_URLS = [
    "https://apis.data.go.kr/6410000/busrouteservice/v2/getBusRouteStationListv2",
    "https://apis.data.go.kr/6410000/busrouteservice/v2/getBusRouteStationList",
]
LOCATION_URLS = ["https://apis.data.go.kr/6410000/buslocationservice/v2/getBusLocationListv2"]

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_FILE = os.path.join(BASE_DIR, "stations_76_cache.json")
HTML_FILE = os.path.join(BASE_DIR, "index.html")

_CACHE_TTL = 180
_PAYLOAD_CACHE = {"ts": 0.0, "data": None}

def parse_response(raw, tag):
    t = raw.lstrip()
    if t.startswith("{"):
        d = json.loads(t)
        h = (d.get("response") or {}).get("msgHeader") or d.get("msgHeader") or {}
        b = (d.get("response") or {}).get("msgBody") or d.get("msgBody") or {}
        rows = b.get(tag) or b.get("itemList") or b.get("item") or []
        if isinstance(rows, dict):
            rows = [rows]
        return rows, {
            "format": "json",
            "resultCode": str(h.get("resultCode", "")),
            "resultMsg": str(h.get("resultMsg", "")),
            "count": len(rows),
        }
    r = ET.fromstring(t)
    rows = [{c.tag: (c.text or "").strip() for c in n} for n in (r.findall(f".//{tag}") or r.findall(".//item"))]
    return rows, {
        "format": "xml",
        "resultCode": (r.findtext(".//resultCode") or "").strip(),
        "resultMsg": (r.findtext(".//resultMsg") or "").strip(),
        "count": len(rows),
    }

def fetch_items(urls, key, tag):
    if not key:
        return [], {"error": "missing_api_key"}
    raw_k = urllib.parse.unquote(key)
    enc_k = urllib.parse.quote(raw_k, safe="")
    err = {}
    for u in urls:
        for idx, fu in enumerate([f"{u}?serviceKey={key}&routeId={ROUTE_ID}", f"{u}?serviceKey={enc_k}&routeId={ROUTE_ID}"]):
            raw = ""
            try:
                req = urllib.request.Request(fu, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=10) as resp:
                    raw = resp.read().decode("utf-8", "replace")
                rows, meta = parse_response(raw, tag)
                meta.update({"url": u, "mode": idx})
                if meta.get("resultCode") in ("0", "00", "") and (rows or u == urls[-1]):
                    return rows, meta
                err = meta
            except urllib.error.HTTPError as e:
                err = {"url": u, "mode": idx, "http": e.code, "body": e.read().decode("utf-8", "replace")[:300]}
            except Exception as e:
                err = {"url": u, "mode": idx, "error": str(e), "head": raw[:300]}
    return [], err

def load_cache():
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, list) and d:
                return d
        except Exception:
            pass
    return []

def save_cache(rows):
    if rows:
        try:
            with open(CACHE_FILE, "w", encoding="utf-8") as f:
                json.dump(rows, f, ensure_ascii=False)
        except Exception:
            pass

def stub_stations(rows):
    seen = {
        int(r.get("stationSeq") or 0): {
            "stationId": str(r.get("stationId") or r.get("stationSeq") or 0),
            "stationSeq": int(r.get("stationSeq") or 0),
            "stationName": f"정류장 {int(r.get('stationSeq') or 0)}",
        }
        for r in rows
    }
    return [seen[k] for k in sorted(seen)]

def build_payload():
    st, st_meta = fetch_items(STATION_URLS, STATION_KEY, "busRouteStationList")
    if st:
        save_cache(st)
    else:
        st = load_cache()
        if st:
            st_meta["cache_used"] = len(st)

    loc, loc_meta = fetch_items(LOCATION_URLS, LOCATION_KEY, "busLocationList")

    st_sorted = sorted(st, key=lambda r: int(r.get("stationSeq") or 0))
    loc_sorted = sorted(loc, key=lambda r: int(r.get("stationSeq") or 0))

    if not st_sorted and loc_sorted:
        st_sorted = stub_stations(loc_sorted)

    return {
        "routeId": ROUTE_ID,
        "merged": True,
        "api_debug": {"station": st_meta, "location": loc_meta},
        "stations": {"all": st_sorted, "up": st_sorted, "down": []},
        "buses": {"all": loc_sorted, "up": loc_sorted, "down": []},
    }

def payload():
    now = time.time()
    if _PAYLOAD_CACHE["data"] is not None and (now - _PAYLOAD_CACHE["ts"]) < _CACHE_TTL:
        return _PAYLOAD_CACHE["data"]
    data = build_payload()
    _PAYLOAD_CACHE["ts"] = now
    _PAYLOAD_CACHE["data"] = data
    return data

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            if os.path.exists(HTML_FILE):
                with open(HTML_FILE, "rb") as f:
                    body = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass
                return
            self.send_response(404)
            self.end_headers()
            return

        if path.startswith("/api/bus76"):
            data = json.dumps(payload(), ensure_ascii=False).encode("utf-8")
            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *args):
        pass

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    print(f"Serving http://0.0.0.0:{port}/api/bus76")
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
