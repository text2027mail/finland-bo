#!/usr/bin/env python3
"""
Finland Indian Cinema Box-Office & Advance-Booking Tracker
(+ GitHub private-repo sync, + null-gross estimation, + precision-tier merge)

Sources:
  • BioRex MyCloudCinema live seat-plan JSON & EUR pricing (12 cinemas)
  • Savon Kinot & Kino 123 live seats via Etiketti Websales (GitHub proxy)
  • Kinola Finland live seat-by-seat floorplans (Kino Konepaja & Kino Myyri)
  • Korjaamo Kino Helsinki Vista Websales schedule & EUR pricing
  • Finnkino Oy 17-cinema Vista OCAPI v1 live seat counts + Kinoon fallback (GitHub proxy)

GH sync (optional):
  Env: GH_TOKEN, GH_REPO, GH_BRANCH (default main)
  Explicit --output disables sync.
  Exit codes: 0 ok · 1 no data · 2 push failed · 3 auth pre-check failed
"""

from __future__ import annotations
import argparse, base64, concurrent.futures, csv, datetime as dt, html as html_lib, json, os, re, select, shutil, socket, socketserver, ssl, sys, tempfile, threading, time, urllib.parse
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo

import requests, urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
try: from curl_cffi import requests as cffi_requests  # type: ignore
except ImportError: cffi_requests = None
try: import cloudscraper  # type: ignore
except ImportError: cloudscraper = None
try: from bs4 import BeautifulSoup  # type: ignore
except ImportError: BeautifulSoup = None

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
BIOREX_BASE = "https://web.biorex.mycloudcinema.com"
AVG_FINLAND_TICKET_EUR = 14.5
HELSINKI_TZ = ZoneInfo("Europe/Helsinki")

# ─── GH sync + behavior config ─────────────────────────────────────────
GH_TOKEN_ENV = "GH_TOKEN"; GH_REPO_ENV = "GH_REPO"; GH_BRANCH_ENV = "GH_BRANCH"; GH_DEFAULT_BRANCH = "main"
MODE_LABEL = os.environ.get("MODE_LABEL", "advance").strip() or "advance"
ENABLE_ADVANCE_SEED = os.environ.get("ENABLE_ADVANCE_SEED", "true").lower() in ("1", "true", "yes")
ESTIMATED_ATP_EUR = float(os.environ.get("ESTIMATED_ATP_EUR", str(AVG_FINLAND_TICKET_EUR)))

INDIAN_LANGUAGES = {"hindi","tamil","tamili","telugu","malayalam","malajalam","punjabi","panjabi","pandžabi","pundžabi","kannada","bengali","marathi","gujarati","urdu","bhojpuri","odia","assamese","hi","ta","te","ml","pa","kn"}
KNOWN_INDIAN_TITLES = ["eetha","dhurandhar","drishyam","maatrubhumi","manmadhan","ramayana","awarapan","parasakthi","bhoot bhangla","border 2","mirzapur","hanuman ansh","operation mole","cocktail 2","welcome to the jungle","bethlehem kudumba unit","o romeo","toxic","carry on jatta","dhamaal 4","raja shivaji","aadu 3","rab da radio","jailer 2","jana nayagan","chhaava","coolie","saiyaara","kantara","empuraan","sitaare zameen par","thudarum","housefull 5","sikandar","thug life","good bad ugly","vidaamuyarchi","game changer","mardaani 3","peddi","sardar 2","udta teer","athiradi","pallichattambi"]

_PRECISION_RANK = {"schedule_only": 0, "capacity_only": 1, "live_sales_count": 2, "live_seatmap": 2, "sold_out": 2}
VALID_BIOREX_SEAT_TYPES = {1, 2, 5, 6, 7, 8, 9, 10}

KINOLA_VENUES = [
    {"key": "konepaja", "chain": "Kino Konepaja", "city": "Helsinki", "api_base": "https://konepaja.kinola.ee/api/plugin/v1", "site_base": "https://kinokonepaja.fi"},
    {"key": "myyri", "chain": "Kino Myyri", "city": "Vantaa", "api_base": "https://myyri.kinola.ee/api/plugin/v1", "site_base": "https://www.myyrikino.fi"},
]
ETIKETTI_SITES = [
    {"key": "savonkinot", "chain": "Savon Kinot", "base_url": "https://www.savonkinot.fi", "default_city": "Kuopio / Joensuu"},
    {"key": "kino123", "chain": "Kino 123", "base_url": "https://www.kino123.fi", "default_city": "Kouvola"},
]
KINOON_FINNKINO_THEATERS = [
    {"slug": "tennispalatsi-helsinki-elokuvat-ja-esitysajat", "name": "Finnkino Tennispalatsi", "city": "Helsinki"},
    {"slug": "kinopalatsi-helsinki-elokuvat-ja-esitysajat", "name": "Finnkino Kinopalatsi", "city": "Helsinki"},
    {"slug": "finnkino-itis-elokuvat-ja-esitysajat", "name": "Finnkino Itis", "city": "Helsinki"},
    {"slug": "maxim-helsinki-elokuvat-ja-esitysajat", "name": "Finnkino Maxim", "city": "Helsinki"},
    {"slug": "omena-espoo-elokuvat-ja-esitysajat", "name": "Finnkino Omena", "city": "Espoo"},
    {"slug": "sello-espoo-elokuvat-ja-esitysajat", "name": "Finnkino Sello", "city": "Espoo"},
    {"slug": "flamingo-vantaa-elokuvat-ja-esitysajat", "name": "Finnkino Flamingo", "city": "Vantaa"},
    {"slug": "plevna-tampere-elokuvat-ja-esitysajat", "name": "Finnkino Plevna", "city": "Tampere"},
    {"slug": "cine-atlas-tampere-elokuvat-ja-esitysajat", "name": "Finnkino Cine Atlas", "city": "Tampere"},
    {"slug": "kinopalatsi-turku-elokuvat-ja-esitysajat", "name": "Finnkino Kinopalatsi", "city": "Turku"},
    {"slug": "luxe-mylly-raisio-elokuvat-ja-esitysajat", "name": "Finnkino Luxe Mylly", "city": "Raisio"},
    {"slug": "plaza-oulu-elokuvat-ja-esitysajat", "name": "Finnkino Plaza", "city": "Oulu"},
    {"slug": "fantasia-jyvaskyla-elokuvat-ja-esitysajat", "name": "Finnkino Fantasia", "city": "Jyväskylä"},
    {"slug": "scala-kuopio-elokuvat-ja-esitysajat", "name": "Finnkino Scala", "city": "Kuopio"},
    {"slug": "kuvapalatsi-lahti-elokuvat-ja-esitysajat", "name": "Finnkino Kuvapalatsi", "city": "Lahti"},
    {"slug": "promenadi-pori-elokuvat-ja-esitysajat", "name": "Finnkino Promenadi", "city": "Pori"},
    {"slug": "strand-lappeenranta-elokuvat-ja-esitysajat", "name": "Finnkino Strand", "city": "Lappeenranta"},
]

SESSION = requests.Session(); SESSION.headers.update({"User-Agent": USER_AGENT})
def make_session(): s = requests.Session(); s.headers.update({"User-Agent": USER_AGENT}); return s


def is_indian_movie(title="", original_title="", nationalities=None, languages=None, countries_str=""):
    nats = [n.lower().strip() for n in (nationalities or [])]
    langs = [l.lower().strip() for l in (languages or [])]
    combo = f"{title or ''} {original_title or ''}".lower()
    c_tokens = [c.strip() for c in re.split(r"[\s/,;]+", (countries_str or "").lower()) if c.strip()]
    if any(n in ("india","in") for n in nats): return True
    if any(c in ("india","in") for c in c_tokens):
        if c_tokens and c_tokens[0] in ("india","in"): return True
        if any(l in INDIAN_LANGUAGES for l in langs): return True
    if any(l in INDIAN_LANGUAGES for l in langs): return True
    if any(kw in combo for kw in KNOWN_INDIAN_TITLES): return True
    return False


@dataclass
class ShowtimeRecord:
    date: str; time_local: str; country: str; currency: str; chain: str
    theater_name: str; city: str; screen_name: str; movie_id: str; movie_title: str
    languages: list[str]; nationalities: list[str]; is_indian: bool
    telemetry_status: str; telemetry_note: str
    total_seats: Optional[int]; available_seats: Optional[int]; sold_seats: Optional[int]
    occupancy_pct: Optional[float]; ticket_price: Optional[float]; gross_local: Optional[float]
    ticket_url: str; show_start: str


def _derive_status(ts, occ, avail):
    if ts == "sold_out": return "sold_out"
    if ts in ("live_seatmap", "live_sales_count"):
        if avail == 0: return "sold_out"
        if occ is not None and occ >= 75: return "almost_full"
        return "available"
    return "scheduled"


def _record_to_dict(rec):
    return {"chain": rec.chain, "movie_title": rec.movie_title, "language": rec.languages[0] if rec.languages else "OV",
            "languages": rec.languages, "cinema": rec.theater_name, "city": rec.city, "date": rec.date,
            "start_time": rec.time_local, "end_time": "", "screen": rec.screen_name, "data_precision": rec.telemetry_status,
            "retrieval_method": rec.telemetry_note, "total_seats": rec.total_seats, "tickets_sold": rec.sold_seats,
            "reserved_seats": None, "available_seats": rec.available_seats, "occupancy_pct": rec.occupancy_pct,
            "gross_local": rec.gross_local, "avg_ticket_price_local": rec.ticket_price, "ticket_price_range": None,
            "status": _derive_status(rec.telemetry_status, rec.occupancy_pct, rec.available_seats),
            "booking_url": rec.ticket_url, "movie_id": rec.movie_id, "is_indian": rec.is_indian}


def _norm_title_key(title):
    cleaned = re.sub(r"\((?:ov|nl|hindi|tamil|telugu|malayalam|punjabi|marathi|kannada|bengali|gujarati|2d|3d|imax|4dx|nordic|sub|dub)[^)]*\)", "", title.lower(), flags=re.I)
    return re.sub(r"[^a-z0-9]+", " ", cleaned).strip()


# ─── HTTP + Proxy pool ──────────────────────────────────────────────────
GITHUB_PROXY_JSON_SOURCES = [
    "https://cdn.jsdelivr.net/gh/proxifly/free-proxy-list@main/proxies/countries/FI/data.json",
    "https://cdn.jsdelivr.net/gh/proxifly/free-proxy-list@main/proxies/countries/SE/data.json",
    "https://cdn.jsdelivr.net/gh/proxifly/free-proxy-list@main/proxies/countries/DE/data.json",
]
GITHUB_PROXY_TXT_FALLBACKS = [
    "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/countries/FI/data.txt",
    "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/countries/SE/data.txt",
    "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/countries/DE/data.txt",
]
LANE_PROBES = {
    "etiketti": {"url": "https://www.savonkinot.fi/elokuvat/naytosajat?lang=en", "check": lambda st, b: st == 200 and "seats-info" in b},
    "kinoon": {"url": "https://kinoon.fi/teatterit/finnkino/tennispalatsi-helsinki-elokuvat-ja-esitysajat", "check": lambda st, b: st == 200 and "initialShowtimes" in b},
}

_PROXY_LOCK = threading.Lock()
_RAW_CANDIDATES_CACHE = None
_LANE_PROXY_CACHE = {}


def _http_via_proxy(url, proxy_url, method="GET", headers=None, data=None, json_body=None, timeout=8):
    proxies = {"http": proxy_url, "https": proxy_url}
    if cffi_requests is not None:
        if method == "POST": r = cffi_requests.post(url, impersonate="chrome", proxies=proxies, headers=headers, data=data, json=json_body, verify=False, timeout=timeout)
        else: r = cffi_requests.get(url, impersonate="chrome", proxies=proxies, headers=headers, verify=False, timeout=timeout)
        return r.status_code, str(r.url), r.text
    if method == "POST": r = SESSION.post(url, proxies=proxies, headers=headers, data=data, json=json_body, verify=False, timeout=timeout)
    else: r = SESSION.get(url, proxies=proxies, headers=headers, verify=False, timeout=timeout)
    return r.status_code, str(r.url), r.text


def get_github_proxy_candidates():
    global _RAW_CANDIDATES_CACHE
    with _PROXY_LOCK:
        if _RAW_CANDIDATES_CACHE and time.time() < _RAW_CANDIDATES_CACHE[0]: return list(_RAW_CANDIDATES_CACHE[1])
    ordered, seen = [], set()
    def add(p):
        c = (p or "").strip()
        if c and c not in seen: seen.add(c); ordered.append(c)
    env_p = os.environ.get("NORDIC_PROXY_URL", "").strip()
    if env_p: add(env_p)
    def fetch_bucket(u):
        try:
            r = SESSION.get(u, timeout=6)
            if not r.ok: return []
            items = r.json()
            http_first = [x["proxy"] for x in items if str(x.get("proxy","")).startswith(("https://","http://"))]
            socks_list = [x["proxy"] for x in items if str(x.get("proxy","")).startswith("socks5://")]
            return http_first + socks_list
        except Exception: return []
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        buckets = list(pool.map(fetch_bucket, GITHUB_PROXY_JSON_SOURCES))
    max_len = max((len(b) for b in buckets), default=0)
    for i in range(max_len):
        for bucket in buckets:
            if i < len(bucket): add(bucket[i])
    if len(ordered) < 5:
        for u in GITHUB_PROXY_TXT_FALLBACKS:
            try:
                r = SESSION.get(u, timeout=6)
                if r.ok:
                    for line in r.text.splitlines():
                        if line.startswith(("https://","http://","socks5://")): add(line)
            except Exception: continue
    with _PROXY_LOCK: _RAW_CANDIDATES_CACHE = (time.time() + 900, ordered)
    return ordered


def get_lane_proxies(lane):
    with _PROXY_LOCK:
        hit = _LANE_PROXY_CACHE.get(lane)
        if hit and time.time() < hit[0] and hit[1]: return list(hit[1])
    candidates = get_github_proxy_candidates()[:32]; probe = LANE_PROBES[lane]
    def test_one(px):
        try:
            st, _, body = _http_via_proxy(probe["url"], px, timeout=5)
            return px if probe["check"](st, body) else None
        except Exception: return None
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        healthy = [p for p in pool.map(test_one, candidates) if p]
    ttl = 720 if healthy else 60
    with _PROXY_LOCK: _LANE_PROXY_CACHE[lane] = (time.time() + ttl, healthy)
    return healthy


def demote_lane_proxy(lane, bad_proxy):
    with _PROXY_LOCK:
        hit = _LANE_PROXY_CACHE.get(lane)
        if hit: _LANE_PROXY_CACHE[lane] = (hit[0], [p for p in hit[1] if p != bad_proxy])


def fetch_via_lane(lane, url, method="GET", headers=None, data=None, json_body=None, timeout=9):
    proxies = get_lane_proxies(lane)
    if not proxies: raise RuntimeError(f"No live GitHub {lane} proxy reachable")
    last_exc = None
    for px in proxies[:3]:
        try:
            st, _, text = _http_via_proxy(url, px, method=method, headers=headers, data=data, json_body=json_body, timeout=timeout)
            if st == 407 or (st == 403 and "Attention Required" in text):
                demote_lane_proxy(lane, px); last_exc = RuntimeError(f"Proxy {px} HTTP {st}"); continue
            return st, px, text
        except Exception as exc:
            if any(k in str(exc).lower() for k in ("proxy","connect","timeout","407")): demote_lane_proxy(lane, px)
            last_exc = exc
    raise last_exc or RuntimeError(f"All {lane} proxies failed")


def to_helsinki_date_time(iso_utc):
    try:
        parsed = dt.datetime.fromisoformat(iso_utc.replace("Z", "+00:00"))
        if parsed.tzinfo is None: parsed = parsed.replace(tzinfo=dt.timezone.utc)
        ld = parsed.astimezone(HELSINKI_TZ)
        return ld.strftime("%Y-%m-%d"), ld.strftime("%H:%M")
    except Exception: return iso_utc[:10], iso_utc[11:16] or "00:00"


# ─── BioRex ──────────────────────────────────────────────────────────────
def fetch_biorex_shows(date, scope, movie_filter):
    try:
        c_res = SESSION.get(f"{BIOREX_BASE}/webservices/cinemas/getCinemas", timeout=12); c_res.raise_for_status()
        cinemas = [c for c in (c_res.json().get("data") or []) if c.get("offline") == 0 and (c.get("number_of_seats") or 0) > 0]
    except Exception: return []
    def fetch_cinema_shows(cinema):
        try:
            r = SESSION.post(f"{BIOREX_BASE}/webservices/show_times/search", json={"cinema_id": cinema["cinema_id"]}, headers={"Content-Type": "application/json;charset=UTF-8"}, timeout=12)
            if not r.ok: return []
            return [(cinema, sh) for sh in (r.json().get("data") or []) if (sh.get("business_date") or sh.get("show_time") or "")[:10] == date]
        except Exception: return []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        flat = [pair for sub in pool.map(fetch_cinema_shows, cinemas) for pair in sub]
    filtered = []
    for cinema, sh in flat:
        title = sh.get("title") or ""; audio = sh.get("audio_lang")
        indian = is_indian_movie(title=title, original_title=sh.get("short_desc") or "", languages=[audio] if audio else [], countries_str=sh.get("countries") or "")
        if scope == "indian" and not indian: continue
        if movie_filter and movie_filter.lower() not in title.lower(): continue
        filtered.append((cinema, sh, indian))
    def probe(item):
        cinema, sh, indian = item
        total_seats = avail_seats = sold_seats = occ = ticket_price = None
        status = "schedule_only"; note = "BioRex schedule loaded"
        try:
            sr = SESSION.get(f"{BIOREX_BASE}/webservices/cinema_seatplans/getSeatPlanData",
                             params={"cinema_id": sh["cinema_id"], "mobile_device_id": 0, "show_time_id": sh["show_time_id"], "cinema_screen_id": sh["cinema_screen_id"]}, timeout=10)
            if sr.ok:
                seats = sr.json().get("data") or []; real = [s for s in seats if s.get("seat_type") in VALID_BIOREX_SEAT_TYPES]
                if real:
                    avail_seats = sum(1 for s in real if s.get("seat_status") == 0)
                    sold_seats = sum(1 for s in real if (s.get("seat_status") or 0) > 0)
                    total_seats = len(real); occ = round((sold_seats / total_seats) * 100.0, 1)
                    status = "sold_out" if avail_seats == 0 else "live_seatmap"; note = "Live seat-plan JSON (MyCloudCinema)"
            tr = SESSION.get(f"{BIOREX_BASE}/webservices/tickets/getTicketsAvailable",
                             params={"cinema_id": sh["cinema_id"], "cinema_screen_section_id": 0, "show_time_id": sh["show_time_id"], "include_combos": "false"}, timeout=10)
            if tr.ok:
                tlist = [t for t in (tr.json().get("data") or []) if (t.get("product_price") or 0) > 0 and t.get("hide_from_ticket_list") != 1]
                if tlist:
                    adult = next((t for t in tlist if re.search(r"normaali|aikuinen|perus|adult", t.get("product_name",""), re.I)), tlist[0])
                    ticket_price = float(adult["product_price"])
        except Exception as exc: note = f"BioRex seatmap probe warning: {exc}"
        gross = round(sold_seats * ticket_price, 2) if (sold_seats is not None and ticket_price is not None) else None
        city = cinema.get("city") or cinema.get("cinema_name", "").replace("BioRex ", "")
        return ShowtimeRecord(date=date, time_local=(sh.get("show_time") or "")[11:16] or "00:00", country="Finland", currency="EUR",
                              chain="BioRex", theater_name=sh.get("cinema_name") or cinema.get("cinema_name",""), city=city,
                              screen_name=sh.get("screen_name") or "Main Screen", movie_id=f"BIOREX-{sh.get('movie_id')}",
                              movie_title=sh.get("title") or "", languages=[sh["audio_lang"]] if sh.get("audio_lang") else [],
                              nationalities=[c.strip() for c in re.split(r"[,/]", sh.get("countries") or "") if c.strip()],
                              is_indian=indian, telemetry_status=status, telemetry_note=note, total_seats=total_seats,
                              available_seats=avail_seats, sold_seats=sold_seats, occupancy_pct=occ, ticket_price=ticket_price,
                              gross_local=gross, ticket_url=f"{BIOREX_BASE}/#/book/{sh['cinema_id']}/{sh['show_time_id']}", show_start=sh.get("show_time") or "")
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        return [_record_to_dict(r) for r in pool.map(probe, filtered[:48])]


# ─── Kinola ─────────────────────────────────────────────────────────────
def fetch_kinola_shows(date, scope, movie_filter):
    records = []
    def fetch_venue(venue):
        out = []
        try:
            r = SESSION.get(f"{venue['api_base']}/events", timeout=8)
            if not r.ok: return out
            events = r.json()[:30]
            def fetch_detail(ev):
                ev_uuid = ev.get("eventUuid")
                if not ev_uuid: return None
                try:
                    dr = SESSION.get(f"{venue['api_base']}/events/{ev_uuid}/fi", timeout=7)
                    if not dr.ok: return None
                    d = dr.json(); start_iso = (d.get("details") or {}).get("startDate") or ""
                    hd, ht = to_helsinki_date_time(start_iso)
                    if hd != date: return None
                    prod = d.get("production") or {}; title = prod.get("name") or ev.get("productionName") or ""
                    orig = prod.get("originalName") or title; langs = prod.get("languages") or []; countries = prod.get("countries") or []
                    indian = is_indian_movie(title=title, original_title=orig, languages=langs, nationalities=countries)
                    if scope == "indian" and not indian: return None
                    if movie_filter and movie_filter.lower() not in title.lower(): return None
                    tickets = [t for t in (d.get("ticketTypes") or []) if isinstance(t.get("price"), (int, float)) and t["price"] > 0]
                    adult = next((t for t in tickets if re.search(r"pääsylippu|elokuvalippu|normal|adult", t.get("name",""), re.I)), tickets[0] if tickets else None)
                    ticket_price = float(adult["price"]) if adult else None
                    seats_obj = d.get("seats") or {}
                    free_count = seats_obj.get("freeCount") if isinstance(seats_obj.get("freeCount"), int) else None
                    unavail = seats_obj.get("unavailable")
                    taken_count = sum(1 for u in unavail if u.get("status") in ("taken","booked")) if isinstance(unavail, list) else None
                    total_seats = (free_count + taken_count) if (free_count is not None and taken_count is not None) else None
                    occ = round((taken_count / total_seats) * 100.0, 1) if (total_seats and taken_count is not None) else None
                    gross = round(taken_count * ticket_price, 2) if (taken_count is not None and ticket_price is not None) else None
                    return ShowtimeRecord(date=date, time_local=ht, country="Finland", currency="EUR", chain=venue["chain"],
                                          theater_name=ev.get("venueName") or venue["chain"], city=venue["city"], screen_name="Main Hall",
                                          movie_id=f"KINOLA-{ev.get('productionUuid','')}", movie_title=title, languages=langs,
                                          nationalities=countries, is_indian=indian,
                                          telemetry_status=("sold_out" if free_count == 0 else "live_seatmap") if total_seats is not None else "schedule_only",
                                          telemetry_note="Live seat-by-seat floorplan JSON via Kinola API", total_seats=total_seats,
                                          available_seats=free_count, sold_seats=taken_count, occupancy_pct=occ, ticket_price=ticket_price,
                                          gross_local=gross, ticket_url=f"{venue['site_base']}/checkout/{ev_uuid}", show_start=f"{hd}T{ht}:00")
                except Exception: return None
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as dpool:
                for rec in dpool.map(fetch_detail, events):
                    if rec is not None: out.append(rec)
        except Exception: pass
        return out
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as vpool:
        for rl in vpool.map(fetch_venue, KINOLA_VENUES): records.extend(rl)
    return [_record_to_dict(r) for r in records]


# ─── Korjaamo ───────────────────────────────────────────────────────────
def fetch_korjaamo_shows(date, scope, movie_filter):
    y, m, d = date.split("-"); fk_date = f"{d}.{m}.{y}"
    try:
        r = SESSION.get(f"https://www.korjaamokino.fi/xml/Schedule/?dt={fk_date}", headers={"Accept": "application/json"}, timeout=8)
        if not r.ok: return []
        shows = (r.json() or {}).get("Shows") or []
    except Exception: return []
    matched = []
    for s in shows:
        title = s.get("Title") or ""; orig = s.get("OriginalTitle") or ""; spoken = ((s.get("SpokenLanguage") or {}).get("Name")) or ""
        indian = is_indian_movie(title=title, original_title=orig, languages=[spoken] if spoken else [])
        if scope == "indian" and not indian: continue
        if movie_filter and movie_filter.lower() not in title.lower(): continue
        matched.append((s, spoken, indian))
    def probe(item):
        s, spoken, indian = item; ticket_price = None; show_url = s.get("ShowURL") or "https://www.korjaamokino.fi/"
        if s.get("ShowURL"):
            try:
                pr = SESSION.get(s["ShowURL"], timeout=6)
                if pr.ok:
                    cats = []
                    for tm in re.finditer(r'ticket-list__label[^>]*>([^<]+)</p>[\s\S]{0,200}?ticket-list__price">([\d,]+)(?:&#xA0;|&nbsp;|\s)', pr.text):
                        try:
                            v = float(tm.group(2).replace(",", "."))
                            if v > 0: cats.append((tm.group(1).strip(), v))
                        except ValueError: pass
                    if cats:
                        adult = next((c for c in cats if re.search(r"normaali|perus|aikuinen|adult", c[0], re.I)), cats[0])
                        ticket_price = adult[1]
            except Exception: pass
        ts = s.get("TotalSeats") if isinstance(s.get("TotalSeats"), int) else None
        av = s.get("AvailableSeats") if isinstance(s.get("AvailableSeats"), int) else None
        ss = max(0, ts - av) if (ts is not None and av is not None) else None
        occ = round((ss / ts) * 100.0, 1) if (ts and ss is not None) else None
        gr = round(ss * ticket_price, 2) if (ss is not None and ticket_price is not None) else None
        st = s.get("dttmShowStart") or ""
        return ShowtimeRecord(date=date, time_local=st[11:16] or "00:00", country="Finland", currency="EUR", chain="Korjaamo Kino",
                              theater_name=s.get("Theatre") or "Korjaamo Kino", city="Helsinki", screen_name=s.get("TheatreAuditorium") or "Sali",
                              movie_id=f"KK-{s.get('EventID','')}", movie_title=s.get("Title") or "", languages=[spoken] if spoken else [],
                              nationalities=[], is_indian=indian, telemetry_status="live_seatmap" if ts is not None else "schedule_only",
                              telemetry_note="Live schedule & EUR pricing via Korjaamo Kino Websales API",
                              total_seats=ts, available_seats=av, sold_seats=ss, occupancy_pct=occ, ticket_price=ticket_price,
                              gross_local=gr, ticket_url=show_url, show_start=st)
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        return [_record_to_dict(r) for r in pool.map(probe, matched[:15])]


# ─── Etiketti (Savon Kinot & Kino 123) ──────────────────────────────────
def fetch_etiketti_shows(date, scope, movie_filter):
    y, m, d = date.split("-"); fi_date = f"{d}.{m}.{y}"
    def fetch_site(site):
        try:
            st, _, html_text = fetch_via_lane("etiketti", f"{site['base_url']}/elokuvat/naytosajat?lang=en", timeout=9)
            if st != 200: return []
        except Exception: return []
        parsed = []
        for chunk in html_text.split('<div class="item"')[1:]:
            dm = re.search(r'data-dates="[^"]*?(\d{2}\.\d{2}\.\d{4})', chunk)
            if not dm or dm.group(1) != fi_date: continue
            tm = re.search(r'<a class="link"[^>]*>([\s\S]*?)</a>', chunk)
            title = html_lib.unescape(re.sub(r"<[^>]+>", "", tm.group(1))).strip() if tm else ""
            if not title: continue
            t_m = re.search(r"at (\d{2})\.(\d{2})", chunk); t_str = f"{t_m.group(1)}:{t_m.group(2)}" if t_m else "00:00"
            hm = re.search(r'<div class="hall-name">\s*([\s\S]*?)\s*</div>', chunk)
            ahm = re.search(r"<p>\s*([^<\n]+\|[^<\n]+)<br\s*/>", chunk)
            venue_raw = html_lib.unescape(re.sub(r"\s+", " ", (hm.group(1) if hm else (ahm.group(1) if ahm else site["chain"])))).strip()
            sm = re.search(r"(?:Free seats:|Available seats)\s*(\d+)\s*/\s*(\d+)", chunk, re.I)
            avail = int(sm.group(1)) if sm else None; total = int(sm.group(2)) if sm else None
            pm = re.search(r"Ticket\s+(\d+[,.]\d{2})\s*(?:€|&euro;)", chunk, re.I)
            price = float(pm.group(1).replace(",", ".")) if pm else None
            lm = re.search(r'href="(/salikartta\?id=\d+)"', chunk); sali_path = lm.group(1) if lm else ""
            indian = is_indian_movie(title=title)
            if scope == "indian" and not indian: continue
            if movie_filter and movie_filter.lower() not in title.lower(): continue
            parsed.append({"title": title, "time": t_str, "venue_raw": venue_raw, "avail": avail, "total": total, "price": price, "sali_path": sali_path, "indian": indian})
        out = []; probes = 0
        for item in parsed[:25]:
            avail, total, sold = item["avail"], item["total"], None
            if avail is not None and total is not None: sold = max(0, total - avail)
            price = item["price"]
            if price is None and item["sali_path"] and (item["indian"] or (sold and probes < 6)):
                probes += 1
                try:
                    _, _, sr = fetch_via_lane("etiketti", f"{site['base_url']}{item['sali_path']}", timeout=7)
                    pm2 = re.search(r"</svg>\s*(\d{1,2}[,.]\d{2})\s*(?:€|&euro;)", sr, re.I)
                    if pm2: price = float(pm2.group(1).replace(",", "."))
                except Exception: pass
            occ = round((sold / total) * 100.0, 1) if (total and sold is not None) else None
            parts = [p.strip() for p in item["venue_raw"].split("|")]
            city = parts[0].capitalize() if (site["key"] == "savonkinot" and len(parts) >= 2) else site["default_city"]
            screen = parts[-1] if len(parts) >= 2 else "Screen 1"
            theater = f"{parts[1]} ({city})" if (site["key"] == "savonkinot" and len(parts) >= 2) else site["chain"]
            gross = round(sold * price, 2) if (sold is not None and price is not None) else None
            out.append(ShowtimeRecord(date=date, time_local=item["time"], country="Finland", currency="EUR", chain=site["chain"],
                                      theater_name=theater, city=city, screen_name=screen,
                                      movie_id=f"{site['key'].upper()}-{re.sub(r'[^a-z0-9]+', '-', item['title'].lower())}",
                                      movie_title=item["title"], languages=[], nationalities=[], is_indian=item["indian"],
                                      telemetry_status=("sold_out" if avail == 0 else "live_seatmap") if total is not None else "schedule_only",
                                      telemetry_note=f"Live seat availability via {site['chain']} (GitHub proxy)",
                                      total_seats=total, available_seats=avail, sold_seats=sold, occupancy_pct=occ,
                                      ticket_price=price, gross_local=gross, ticket_url=f"{site['base_url']}{item['sali_path']}" if item["sali_path"] else site["base_url"],
                                      show_start=f"{date}T{item['time']}:00"))
        return out
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        nested = list(pool.map(fetch_site, ETIKETTI_SITES))
    return [_record_to_dict(r) for sub in nested for r in sub]


# ─── Finnkino (OCAPI + Kinoon fallback) ─────────────────────────────────
FINNKINO_OCAPI_BASE = "https://digital-api.finnkino.fi/WSVistaWebClient/ocapi/v1"
FINNKINO_JWT_DISK_CACHE = Path("/tmp/finnkino_ocapi_jwt.json")
_FINNKINO_JWT_LOCK = threading.Lock()
_FINNKINO_JWT_MEM = {"token": None, "exp": 0.0}
_FINNKINO_SITES_CACHE = {"expires": 0.0, "sites": []}


def _extract_json_array_at(text, marker):
    idx = text.find(marker)
    if idx < 0: return []
    start = text.find("[", idx + len(marker))
    if start < 0: return []
    depth = 0; in_str = esc = False
    for i in range(start, len(text)):
        ch = text[i]
        if esc: esc = False
        elif ch == "\\": esc = True
        elif ch == '"': in_str = not in_str
        elif not in_str:
            if ch == "[": depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    try: return json.loads(text[start:i+1])
                    except Exception: return []
    return []


def fetch_kinoon_finnkino_shows(date, scope, movie_filter):
    def fetch_th(th):
        try:
            st, _, html_text = fetch_via_lane("kinoon", f"https://kinoon.fi/teatterit/finnkino/{th['slug']}", timeout=9)
            if st != 200 or "initialShowtimes" not in html_text: return []
            unesc = html_text.replace('\\"', '"').replace("\\\\", "\\")
            films = _extract_json_array_at(unesc, '"initialFilms":')
            showtimes = _extract_json_array_at(unesc, '"initialShowtimes":')
            fid_map = {f.get("id",""): f for f in films if isinstance(f, dict)}
            cap_by_id = {}
            for ldm in re.finditer(r'<script type="application/ld\+json">([\s\S]*?)</script>', html_text):
                if "ScreeningEvent" not in ldm.group(1): continue
                try:
                    ld = json.loads(ldm.group(1))
                    for node in ld.get("@graph") or []:
                        if node.get("@type") == "ScreeningEvent":
                            u = (node.get("offers") or {}).get("url") or ""; cap = node.get("maximumAttendeeCapacity")
                            sm = re.search(r"showtimeId=([^&]+)", u)
                            if sm and isinstance(cap, int): cap_by_id[f"finnkino:{sm.group(1)}"] = cap
                except Exception: continue
            out = []
            for so in showtimes:
                if not isinstance(so, dict) or not so.get("id"): continue
                starts_at = (so.get("schedule") or {}).get("startsAt") or ""
                if not starts_at: continue
                hd, ht = to_helsinki_date_time(starts_at)
                if hd != date: continue
                fmeta = fid_map.get(so.get("filmId") or "") or {}
                title = so.get("filmTitle") or (fmeta.get("title") or {}).get("text") or ""
                eng = fmeta.get("englishTitle") or fmeta.get("tmdbTitle") or title
                ol = fmeta.get("originalLanguage") or ""
                indian = is_indian_movie(title=title, original_title=eng, languages=[ol] if ol else [])
                out.append({"id": so["id"], "film_id": so.get("filmId") or so["id"], "title": title, "orig_lang": ol,
                            "th": th, "screen": so.get("screenName") or "Auditorium", "hel_date": hd, "hel_time": ht,
                            "booking_url": (so.get("bookingUrlFi") or "https://www.finnkino.fi/").replace("\\u0026", "&"),
                            "capacity": cap_by_id.get(so["id"]), "is_sold_out": bool(so.get("isSoldOut")), "is_indian": indian})
            return out
        except Exception: return []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        nested = list(pool.map(fetch_th, KINOON_FINNKINO_THEATERS))
    all_on_date = [s for sub in nested for s in sub]
    records = []
    for s in all_on_date:
        if scope == "indian" and not s["is_indian"]: continue
        if movie_filter and movie_filter.lower() not in s["title"].lower(): continue
        cap, is_so = s["capacity"], s["is_sold_out"]
        records.append(ShowtimeRecord(date=date, time_local=s["hel_time"], country="Finland", currency="EUR", chain="Finnkino",
                                      theater_name=s["th"]["name"], city=s["th"]["city"], screen_name=s["screen"],
                                      movie_id=f"FK-{s['film_id']}", movie_title=s["title"], languages=[s["orig_lang"]] if s["orig_lang"] else [],
                                      nationalities=[], is_indian=s["is_indian"],
                                      telemetry_status="sold_out" if is_so else "schedule_only",
                                      telemetry_note=f"Live Finnkino schedule & {cap}-seat room capacity via Kinoon (GitHub proxy)" if cap is not None else "Live Finnkino schedule via Kinoon (GitHub proxy)",
                                      total_seats=cap, available_seats=0 if is_so else None,
                                      sold_seats=cap if (is_so and cap is not None) else None,
                                      occupancy_pct=100.0 if is_so else None, ticket_price=None, gross_local=None,
                                      ticket_url=s["booking_url"], show_start=f"{s['hel_date']}T{s['hel_time']}:00"))
    limit = 120 if scope == "indian" else 40
    return [_record_to_dict(r) for r in records[:limit]], len(all_on_date)


def _decode_finnkino_jwt_exp(token):
    try:
        parts = token.strip().split(".")
        if len(parts) != 3: return None
        b64 = parts[1] + "=" * (-len(parts[1]) % 4)
        payload = json.loads(base64.urlsafe_b64decode(b64).decode("utf-8"))
        exp = payload.get("exp"); iss = str(payload.get("iss") or "")
        if isinstance(exp, (int, float)) and "moviexchange" in iss: return float(exp)
    except Exception: pass
    return None


class _ThreadedHTTPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True; daemon_threads = True


def _start_connect_forwarder(proxy_url):
    u = urllib.parse.urlparse(proxy_url); up_host = u.hostname or ""; up_port = u.port or (443 if u.scheme == "https" else 80); use_tls = u.scheme == "https"
    class ConnectHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args): return
        def do_CONNECT(self):
            target = self.path; host_only = target.split(":")[0].lower()
            if re.search(r"gvt1\.com|googleapis\.com|gstatic\.com|googletagmanager|google-analytics|facebook|doubleclick|cookielaw|onetrust|sentry", host_only): self.send_error(403); return
            try:
                raw = socket.create_connection((up_host, up_port), timeout=12)
                if use_tls:
                    ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE
                    up_sock = ctx.wrap_socket(raw, server_hostname=up_host)
                else: up_sock = raw
                up_sock.sendall(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode("latin1"))
                buf = b""
                while b"\r\n\r\n" not in buf:
                    ch = up_sock.recv(4096)
                    if not ch: up_sock.close(); self.send_error(502); return
                    buf += ch
                hdr, rest = buf.split(b"\r\n\r\n", 1)
                if "200" not in hdr.decode("latin1", errors="ignore").split("\r\n", 1)[0]: up_sock.close(); self.send_error(502); return
                self.connection.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                if rest: self.connection.sendall(rest)
                conns = [self.connection, up_sock]
                while True:
                    rl, _, _ = select.select(conns, [], [], 20)
                    if not rl: break
                    for s in rl:
                        other = up_sock if s is self.connection else self.connection
                        data = s.recv(65536)
                        if not data: up_sock.close(); return
                        other.sendall(data)
            except Exception:
                try: self.send_error(502)
                except Exception: pass
    srv = _ThreadedHTTPServer(("127.0.0.1", 0), ConnectHandler); port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True); t.start()
    return srv, port


def _harvest_finnkino_jwt_with_playwright(proxy_url):
    try: from playwright.sync_api import sync_playwright  # type: ignore
    except ImportError: return None
    srv, proxy_cfg = None, None
    if proxy_url:
        try: srv, lport = _start_connect_forwarder(proxy_url); proxy_cfg = {"server": f"http://127.0.0.1:{lport}"}
        except Exception: srv = None; proxy_cfg = None
    exec_path = None
    for cand in ["/ms-playwright/chrome-headless-shell-linux64/chrome-headless-shell"]:
        if os.path.exists(cand): exec_path = cand; break
    try:
        with sync_playwright() as p:
            lk = {"headless": True, "args": ["--no-sandbox", "--disable-blink-features=AutomationControlled", "--headless=new"]}
            if exec_path: lk["executable_path"] = exec_path
            if proxy_cfg: lk["proxy"] = proxy_cfg
            browser = p.chromium.launch(**lk)
            try:
                ctx = browser.new_context(user_agent=USER_AGENT, locale="fi-FI", timezone_id="Europe/Helsinki", viewport={"width": 1366, "height": 768})
                ctx.add_init_script("Object.defineProperty(navigator, 'webdriver', { get: () => undefined });")
                page = ctx.new_page(); page.goto("https://www.finnkino.fi/", wait_until="domcontentloaded", timeout=15000)
                for _ in range(15):
                    content = page.content()
                    for tok in re.findall(r"eyJ[A-Za-z0-9_-]{30,}\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}", content):
                        exp = _decode_finnkino_jwt_exp(tok)
                        if exp and (exp - time.time()) > 3600: return tok
                    for fr in page.frames:
                        if "challenges.cloudflare.com" in fr.url:
                            try:
                                box = fr.locator("input[type=checkbox], label, body").first.bounding_box()
                                if box: page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                            except Exception: pass
                    page.wait_for_timeout(1000)
            finally: browser.close()
    except Exception: return None
    finally:
        if srv is not None:
            try: srv.shutdown(); srv.server_close()
            except Exception: pass
    return None


def get_finnkino_ocapi_token(force_refresh=False):
    env_tok = os.environ.get("FINNKINO_OCAPI_TOKEN", "").strip()
    if not force_refresh and env_tok:
        exp = _decode_finnkino_jwt_exp(env_tok)
        if exp and (exp - time.time()) > 300: return env_tok
    with _FINNKINO_JWT_LOCK:
        if not force_refresh and _FINNKINO_JWT_MEM["token"] and (_FINNKINO_JWT_MEM["exp"] - time.time()) > 600:
            return _FINNKINO_JWT_MEM["token"]
        if not force_refresh and FINNKINO_JWT_DISK_CACHE.exists():
            try:
                c = json.loads(FINNKINO_JWT_DISK_CACHE.read_text(encoding="utf-8"))
                tok = (c.get("token") or "").strip(); exp = _decode_finnkino_jwt_exp(tok) if tok else None
                if tok and exp and (exp - time.time()) > 600:
                    _FINNKINO_JWT_MEM["token"] = tok; _FINNKINO_JWT_MEM["exp"] = exp; return tok
            except Exception: pass
        cc_urls = ["https://cdn.jsdelivr.net/gh/proxifly/free-proxy-list@main/proxies/countries/FI/data.json",
                   "https://cdn.jsdelivr.net/gh/proxifly/free-proxy-list@main/proxies/countries/SE/data.json",
                   "https://cdn.jsdelivr.net/gh/proxifly/free-proxy-list@main/proxies/countries/NO/data.json"]
        http_proxies = []
        env_p = os.environ.get("NORDIC_PROXY_URL", "").strip()
        if env_p.startswith(("http://","https://")): http_proxies.append(env_p)
        for u in cc_urls:
            try:
                r = SESSION.get(u, timeout=6)
                if r.ok:
                    for item in r.json():
                        px = (item.get("proxy") or "").strip()
                        if px.startswith(("http://","https://")) and px not in http_proxies: http_proxies.append(px)
            except Exception: pass
        def check_px(px):
            try:
                if cffi_requests is not None:
                    rr = cffi_requests.get("https://www.finnkino.fi/", impersonate="chrome", proxies={"http": px, "https": px}, timeout=4.5, verify=False)
                else:
                    rr = requests.get("https://www.finnkino.fi/", headers={"User-Agent": USER_AGENT}, proxies={"http": px, "https": px}, timeout=4.5, verify=False)
                return px if rr.status_code in (200, 403) else None
            except Exception: return None
        healthy = []
        if http_proxies:
            with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
                for rp in pool.map(check_px, http_proxies[:18]):
                    if rp: healthy.append(rp)
        for px in [*healthy[:4], None]:
            tok = _harvest_finnkino_jwt_with_playwright(px)
            if tok:
                exp = _decode_finnkino_jwt_exp(tok) or (time.time() + 11 * 3600)
                _FINNKINO_JWT_MEM["token"] = tok; _FINNKINO_JWT_MEM["exp"] = exp
                try: FINNKINO_JWT_DISK_CACHE.write_text(json.dumps({"token": tok}), encoding="utf-8")
                except Exception: pass
                return tok
    return None


def _finnkino_ocapi_get(path, timeout=12):
    tok = get_finnkino_ocapi_token(force_refresh=False)
    if not tok: raise RuntimeError("Finnkino OCAPI JWT unavailable")
    for attempt in range(2):
        r = SESSION.get(f"{FINNKINO_OCAPI_BASE}{path}", headers={"Authorization": f"Bearer {tok}", "Accept": "application/json"}, timeout=timeout)
        if r.status_code == 401 and attempt == 0:
            _FINNKINO_JWT_MEM["token"] = None
            tok = get_finnkino_ocapi_token(force_refresh=True)
            if not tok: break
            continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError("Finnkino OCAPI auth retry failed")


def fetch_finnkino_ocapi_shows(date, scope, movie_filter):
    if _FINNKINO_SITES_CACHE["sites"] and time.time() < _FINNKINO_SITES_CACHE["expires"]: sites = _FINNKINO_SITES_CACHE["sites"]
    else:
        sites_resp = _finnkino_ocapi_get("/sites", timeout=10); sites = sites_resp.get("sites") or []
        if sites: _FINNKINO_SITES_CACHE["sites"] = sites; _FINNKINO_SITES_CACHE["expires"] = time.time() + 6 * 3600
    if not sites: raise RuntimeError("No Finnkino sites returned")
    site_query = "&".join(f"siteIds={urllib.parse.quote(s['id'])}" for s in sites)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f_st = pool.submit(_finnkino_ocapi_get, f"/showtimes/by-business-date/{date}?{site_query}", 15)
        f_av = pool.submit(_finnkino_ocapi_get, f"/showtimes/availability?businessDate={date}&{site_query}", 15)
        st_resp = f_st.result(); av_resp = f_av.result()
    raw_showtimes = st_resp.get("showtimes") or []; rel = st_resp.get("relatedData") or {}
    site_by_id = {s["id"]: s for s in [*sites, *(rel.get("sites") or [])]}
    film_by_id = {f["id"]: f for f in (rel.get("films") or [])}
    screen_by_id = {sc["id"]: sc for sc in (rel.get("screens") or [])}
    attr_by_id = {a["id"]: a for a in (rel.get("attributes") or [])}
    avail_by_id = {a["showtimeId"]: a for a in (av_resp.get("showtimeAvailabilities") or [])}
    def extract_spoken_langs(attr_ids):
        langs = []
        for aid in attr_ids:
            a = attr_by_id.get(aid)
            if not a: continue
            short_n = ((a.get("shortName") or {}).get("text") or "").strip()
            desc_fi = ((a.get("description") or {}).get("text") or "").lower()
            if not (short_n.endswith("-A") or desc_fi.startswith("puhuttu ")): continue
            name_obj = a.get("name") or {}; fi_name = (name_obj.get("text") or "").strip()
            en_name = next((t.get("text") for t in (name_obj.get("translations") or []) if (t.get("languageTag") or "").startswith("en") and t.get("text")), fi_name) or fi_name
            if en_name and en_name not in langs: langs.append(en_name)
            if fi_name and fi_name.lower() != en_name.lower() and fi_name not in langs: langs.append(fi_name)
        return langs
    matched = []
    for st in raw_showtimes:
        film = film_by_id.get(st.get("filmId")) or {}; title_obj = film.get("title") or {}
        title = title_obj.get("text") or st.get("filmId") or ""
        orig_title = next((t.get("text") for t in (title_obj.get("translations") or []) if (t.get("languageTag") or "").startswith("en") and t.get("text")), title) or title
        spoken = extract_spoken_langs(st.get("attributeIds") or [])
        indian = is_indian_movie(title=title, original_title=orig_title, languages=spoken)
        if scope == "indian" and not indian: continue
        if movie_filter and movie_filter.lower() not in title.lower(): continue
        matched.append((st, film, title, orig_title, spoken, indian))
    limit = 200 if scope == "indian" else 40
    def probe(item):
        st, film, title, _, spoken, indian = item
        site = site_by_id.get(st.get("siteId")) or {}; site_label = (site.get("name") or {}).get("text") or "Finnkino"
        theater_name = site_label if site_label.startswith("Finnkino") else f"Finnkino {site_label}"
        contact = site.get("contactDetails") or {}
        city = ((contact.get("address") or {}).get("city")) or (((contact.get("addressV2") or {}).get("line3") or {}).get("text")) or site_label.split(" ")[-1] or "Finland"
        screen_name = ((screen_by_id.get(st.get("screenId") or "") or {}).get("name") or {}).get("text") or "Sali"
        starts_at = ((st.get("schedule") or {}).get("startsAt")) or f"{date}T00:00:00"; tl = starts_at[11:16] or "00:00"
        av_obj = avail_by_id.get(st["id"]) or {}; seat_sum = av_obj.get("seatSummary") or {}
        total_seats = seat_sum.get("totalCount") if isinstance(seat_sum.get("totalCount"), int) else None
        avail_seats = seat_sum.get("availableCount") if isinstance(seat_sum.get("availableCount"), int) else None
        sold_seats = max(0, total_seats - avail_seats) if (total_seats is not None and avail_seats is not None) else None
        occ = round((sold_seats / total_seats) * 100.0, 1) if (total_seats and sold_seats is not None) else None
        ticket_price = None
        try:
            tp_resp = _finnkino_ocapi_get(f"/showtimes/{urllib.parse.quote(st['id'])}/ticket-prices", timeout=7)
            type_by_id = {t["id"]: t for t in ((tp_resp.get("relatedData") or {}).get("ticketTypes") or [])}
            adult_cands = []; fallback_price = None
            for p in tp_resp.get("ticketPrices") or []:
                val = ((p.get("price") or {}).get("valueIncludingTax"))
                if not isinstance(val, (int, float)) or val <= 0: continue
                if (p.get("restrictions") or []) or p.get("discountId"): continue
                tt = type_by_id.get(p.get("ticketTypeId")) or {}
                if tt.get("isRestrictedToMembers"): continue
                if fallback_price is None: fallback_price = float(val)
                if not tt.get("isChildTicket"):
                    desc = ((tt.get("description") or {}).get("text") or "")
                    is_perus = bool(re.search(r"perus|normaali|regular|adult", desc, re.I) or str(p.get("ticketTypeId","")).endswith("-0001"))
                    prio = (0 if is_perus else 100) + int(p.get("displayPriority") or 50)
                    adult_cands.append((prio, float(val)))
            if adult_cands: adult_cands.sort(key=lambda x: x[0]); ticket_price = adult_cands[0][1]
            else: ticket_price = fallback_price
        except Exception: pass
        gross = round(sold_seats * ticket_price, 2) if (sold_seats is not None and ticket_price is not None) else None
        clean_langs = [l for l in spoken if not re.search(r"useita kieliä|flera språk", l, re.I)]
        if total_seats is not None: status = "sold_out" if (avail_seats == 0 or av_obj.get("isSoldOut")) else "live_seatmap"
        else: status = "schedule_only"
        return ShowtimeRecord(date=date, time_local=tl, country="Finland", currency="EUR", chain="Finnkino", theater_name=theater_name,
                              city=city, screen_name=screen_name, movie_id=f"FK-{film.get('id') or st.get('filmId','')}",
                              movie_title=title, languages=clean_langs, nationalities=[], is_indian=indian,
                              telemetry_status=status, telemetry_note="Live seat counts & EUR pricing via Finnkino Vista OCAPI v1",
                              total_seats=total_seats, available_seats=avail_seats, sold_seats=sold_seats, occupancy_pct=occ,
                              ticket_price=ticket_price, gross_local=gross,
                              ticket_url=f"https://www.finnkino.fi/elokuvat/esitysajat?showtimeId={urllib.parse.quote(st['id'])}",
                              show_start=starts_at[:19])
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        return [_record_to_dict(r) for r in pool.map(probe, matched[:limit])], len(raw_showtimes)


def fetch_finnkino_shows(date, scope, movie_filter):
    try:
        records, raw_cnt = fetch_finnkino_ocapi_shows(date, scope, movie_filter)
        live_cnt = sum(1 for r in records if r["data_precision"] in ("live_seatmap", "sold_out"))
        return records, f"Vista OCAPI v1 live across 17 cinemas ({raw_cnt} shows on date, {live_cnt} with live seatmaps & EUR pricing)"
    except Exception: pass
    kinoon_records, raw_cnt = fetch_kinoon_finnkino_shows(date, scope, movie_filter)
    if raw_cnt > 0:
        return kinoon_records, f"Kinoon 17-cinema schedule & room capacities via GitHub proxy ({raw_cnt} shows on date)"
    return [], "Finnkino OCAPI Turnstile JWT & Kinoon routes unavailable for selected date"


# ─── Merge / estimate / aggregate ───────────────────────────────────────
def date_to_filename(date_str):
    y, m, d = date_str.split("-"); return f"{d}{m}{y}.json"


def mode_subdir(mode_label):
    return "boxoffice" if mode_label == "boxoffice" else "advance"


def _show_key(s):
    return "|".join([str(s.get("chain","")), str(s.get("cinema","")), str(s.get("date","")), str(s.get("start_time","")), _norm_title_key(str(s.get("movie_title","")))])


def _merge_show(old, new):
    if not old: return new
    if not new: return old
    o_r = _PRECISION_RANK.get(old.get("data_precision") or "schedule_only", 0)
    n_r = _PRECISION_RANK.get(new.get("data_precision") or "schedule_only", 0)
    if n_r > o_r: return new
    if o_r > n_r: return old
    o_s, n_s = old.get("tickets_sold"), new.get("tickets_sold")
    if o_s is None and n_s is None: return new
    if o_s is None: return new
    if n_s is None: return old
    return new if n_s >= o_s else old


def _fill_estimated_gross(rows, fallback_atp):
    live_rows = [r for r in rows if r.get("gross_local") is not None and r.get("tickets_sold")]
    if live_rows:
        tt = sum(r["tickets_sold"] for r in live_rows); tg = sum(r["gross_local"] for r in live_rows)
        ref_atp = round(tg / tt, 2) if tt > 0 else fallback_atp
    else: ref_atp = fallback_atp
    for r in rows:
        sold = r.get("tickets_sold"); gross = r.get("gross_local")
        if gross is not None:
            r["estimated_gross_local"] = gross; r["estimated_atp_local"] = r.get("avg_ticket_price_local"); r["gross_source"] = "live"
        elif sold is not None and sold > 0:
            r["estimated_gross_local"] = round(sold * ref_atp, 2); r["estimated_atp_local"] = ref_atp; r["gross_source"] = "estimated"
        else:
            r["estimated_gross_local"] = None; r["estimated_atp_local"] = None; r["gross_source"] = "unknown"
    return ref_atp


def compute_summary_and_chains(rows, currency):
    ref_atp = _fill_estimated_gross(rows, ESTIMATED_ATP_EUR)
    total_sold = sum(r.get("tickets_sold") or 0 for r in rows)
    total_gross_live = round(sum(r.get("gross_local") or 0.0 for r in rows), 2)
    total_gross_est = round(sum(r.get("estimated_gross_local") or 0.0 for r in rows), 2)
    live_sold_with_gross = sum(r.get("tickets_sold") or 0 for r in rows if r.get("gross_local") is not None and r.get("tickets_sold") is not None)
    avg_live = round(total_gross_live / live_sold_with_gross, 2) if live_sold_with_gross > 0 else None
    avg_est = round(total_gross_est / total_sold, 2) if total_sold > 0 else None
    live_seats = sum(r.get("total_seats") or 0 for r in rows if r.get("data_precision") == "live_seatmap")
    sold_tracked_seats = sum(r.get("total_seats") or 0 for r in rows if r.get("tickets_sold") is not None and r.get("total_seats") is not None)
    total_cap = sum(r.get("total_seats") or 0 for r in rows)
    chain_summary = {}
    for r in rows:
        ch = r.get("chain", "Unknown")
        b = chain_summary.setdefault(ch, {"showtimes": 0, "cinemas": set(), "tickets_sold": 0, "gross_live": 0.0, "gross_est": 0.0, "live_sold_with_gross": 0, "sold_est": 0, "sold_tracked_seats": 0, "retrieval_methods": set()})
        b["showtimes"] += 1; b["cinemas"].add(r.get("cinema",""))
        if r.get("tickets_sold") is not None:
            b["tickets_sold"] += r["tickets_sold"]; b["sold_est"] += r["tickets_sold"]
            if r.get("total_seats") is not None: b["sold_tracked_seats"] += r["total_seats"]
        if r.get("gross_local") is not None:
            b["gross_live"] += r["gross_local"]
            if r.get("tickets_sold") is not None: b["live_sold_with_gross"] += r["tickets_sold"]
        if r.get("estimated_gross_local") is not None: b["gross_est"] += r["estimated_gross_local"]
        if r.get("retrieval_method"): b["retrieval_methods"].add(r["retrieval_method"])
    chains_out = []
    for ch_name, b in chain_summary.items():
        gl = round(b["gross_live"], 2); ge = round(b["gross_est"], 2)
        atp_live = round(gl / b["live_sold_with_gross"], 2) if b["live_sold_with_gross"] > 0 else None
        atp_est = round(ge / b["sold_est"], 2) if b["sold_est"] > 0 else None
        occ = round((b["tickets_sold"] / b["sold_tracked_seats"]) * 100.0, 1) if b["sold_tracked_seats"] > 0 else None
        chains_out.append({"chain": ch_name, "cinemas_active": len(b["cinemas"]), "showtimes": b["showtimes"], "tickets_sold": b["tickets_sold"],
                          "gross_local": gl, "estimated_gross_local": ge, "avg_ticket_price_local": atp_live,
                          "estimated_avg_ticket_price_local": atp_est, "occupancy_pct": occ,
                          "retrieval_methods": sorted(b["retrieval_methods"])})
    summary = {"showtimes": len(rows), "live_tickets_sold": total_sold, "live_gross_local": total_gross_live, "gross_sold_tickets": live_sold_with_gross,
               "avg_ticket_price_local": avg_live, "estimated_gross_local": total_gross_est, "estimated_avg_ticket_price_local": avg_est,
               "reference_atp_local": ref_atp, "live_seatmap_capacity": live_seats, "sold_tracked_capacity": sold_tracked_seats,
               "total_tracked_capacity": total_cap, "avg_live_occupancy_pct": round((total_sold / sold_tracked_seats) * 100.0, 1) if sold_tracked_seats else None}
    return summary, chains_out


def _load_prior_showtimes(path):
    if not path.exists(): return []
    try: return json.loads(path.read_text()).get("showtimes", []) or []
    except Exception as e: print(f"  ⚠ load {path}: {e}"); return []


def _resolve_final_showtimes(fresh_rows, base, mode_label, target_date):
    merged = {}; fname = date_to_filename(target_date)
    if mode_label == "boxoffice" and ENABLE_ADVANCE_SEED:
        adv = _load_prior_showtimes(base / "advance" / fname)
        if adv:
            print(f"  ✓ Seeding from advance: {len(adv)} prior show(s)")
            for s in adv: merged[_show_key(s)] = s
    prior = _load_prior_showtimes(base / mode_subdir(mode_label) / fname)
    if prior:
        print(f"  ✓ Merging {len(prior)} prior {mode_label} show(s)")
        for s in prior: merged[_show_key(s)] = _merge_show(merged.get(_show_key(s)), s)
    for s in fresh_rows: merged[_show_key(s)] = _merge_show(merged.get(_show_key(s)), s)
    result = list(merged.values()); result.sort(key=lambda r: (r.get("start_time",""), r.get("cinema","")))
    print(f"  ✓ Final merged: {len(result)} show(s)")
    return result


# ─── GitHub sync ────────────────────────────────────────────────────────
def gh_config():
    tok = os.environ.get(GH_TOKEN_ENV, "").strip(); repo = os.environ.get(GH_REPO_ENV, "").strip()
    if not tok or not repo: return None
    branch = os.environ.get(GH_BRANCH_ENV, GH_DEFAULT_BRANCH).strip() or GH_DEFAULT_BRANCH
    return {"token": tok, "repo": repo, "branch": branch}


def _gh_api(method, path, token, **kwargs):
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    try: return requests.request(method, f"https://api.github.com{path}", headers=headers, timeout=30, **kwargs)
    except Exception as exc: print(f"  ⚠ GitHub API {method} {path}: {exc}", file=sys.stderr); return None


def gh_verify_access(cfg):
    r = _gh_api("GET", f"/repos/{cfg['repo']}", cfg["token"])
    if not r: print("✗ GitHub API unreachable", file=sys.stderr); return False
    if r.status_code == 401: print("✗ Token invalid/expired", file=sys.stderr); return False
    if r.status_code == 404: print(f"✗ Repo {cfg['repo']} not found", file=sys.stderr); return False
    if not r.ok: print(f"✗ Auth HTTP {r.status_code}", file=sys.stderr); return False
    return True


def _gh_download(cfg, repo_path, dest):
    r = _gh_api("GET", f"/repos/{cfg['repo']}/contents/{repo_path}?ref={cfg['branch']}", cfg["token"])
    if not r or r.status_code == 404: return False
    if not r.ok: print(f"  ⚠ download {repo_path}: HTTP {r.status_code}", file=sys.stderr); return False
    try:
        p = r.json()
        if p.get("encoding") != "base64": return False
        dest.parent.mkdir(parents=True, exist_ok=True); dest.write_bytes(base64.b64decode(p["content"])); return True
    except Exception as exc: print(f"  ⚠ download {repo_path}: {exc}", file=sys.stderr); return False


def _gh_upload(cfg, local, repo_path, msg):
    try: content_b64 = base64.b64encode(local.read_bytes()).decode("ascii")
    except Exception as exc: print(f"  ⚠ read {local}: {exc}", file=sys.stderr); return False
    sha = None
    r = _gh_api("GET", f"/repos/{cfg['repo']}/contents/{repo_path}?ref={cfg['branch']}", cfg["token"])
    if r and r.ok:
        try: sha = r.json().get("sha")
        except Exception: pass
    payload = {"message": msg, "content": content_b64, "branch": cfg["branch"]}
    if sha: payload["sha"] = sha
    up = _gh_api("PUT", f"/repos/{cfg['repo']}/contents/{repo_path}", cfg["token"], json=payload)
    if up and up.ok: return True
    if up: print(f"  ⚠ upload {repo_path}: HTTP {up.status_code}", file=sys.stderr)
    return False


def gh_sync_down(cfg, out_dir, target_date):
    fname = date_to_filename(target_date); files = [f"advance/{fname}", f"boxoffice/{fname}", "advance/index.json", "boxoffice/index.json"]; n = 0
    for f in files:
        if _gh_download(cfg, f, out_dir / f): print(f"  ↓ {f}"); n += 1
    return n


def gh_sync_up(cfg, out_dir, target_date, mode_label):
    fname = date_to_filename(target_date); subdir = mode_subdir(mode_label)
    files = [f"{subdir}/{fname}", f"{subdir}/index.json"]; msg = f"Update FI {target_date} ({mode_label})"; ok = fail = 0
    for f in files:
        local = out_dir / f
        if not local.exists(): continue
        if _gh_upload(cfg, local, f, msg): print(f"  ↑ {f}"); ok += 1
        else: fail += 1
    return ok, fail


def _write_payload(base_out, mode_label, target_date, showtimes, scope, currency):
    summary, chains = compute_summary_and_chains(showtimes, currency)
    payload = {"date": target_date, "mode": mode_label, "scope": scope, "country": "Finland", "currency": currency,
               "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
               "summary": summary, "chains": chains, "showtimes": showtimes}
    subdir = mode_subdir(mode_label); out_dir = base_out / subdir; out_dir.mkdir(parents=True, exist_ok=True)
    fname = date_to_filename(target_date); out_path = out_dir / fname
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    index_path = out_dir / "index.json"; dates = {}
    if index_path.exists():
        try:
            for d in json.loads(index_path.read_text()).get("dates", []):
                if isinstance(d, dict) and "date" in d: dates[d["date"]] = d
        except Exception: dates = {}
    dates[target_date] = {"date": target_date, "file": fname, "showtimes": len(showtimes),
                         "live_tickets_sold": summary.get("live_tickets_sold"), "live_gross_local": summary.get("live_gross_local"),
                         "estimated_gross_local": summary.get("estimated_gross_local")}
    index_path.write_text(json.dumps({"schema_version": 1, "country": "FI", "currency": currency, "mode": mode_label,
                                     "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                                     "dates": sorted(dates.values(), key=lambda d: d["date"])}, indent=2))
    print(f"  → {out_path} written ({len(showtimes)} showtimes)")
    return out_path


# ─── Main ───────────────────────────────────────────────────────────────
def main() -> int:
    env_date = os.environ.get("TARGET_DATE", "").strip()
    default_date = env_date if env_date else dt.datetime.now(HELSINKI_TZ).date().isoformat()
    parser = argparse.ArgumentParser(description="Finland Box-Office Tracker")
    parser.add_argument("--date", default=default_date)
    parser.add_argument("--scope", choices=["indian", "all"], default="indian")
    parser.add_argument("--movie", default="")
    parser.add_argument("--output", default=None, help="Explicit value disables GitHub sync")
    parser.add_argument("--mode-label", default=MODE_LABEL, choices=["advance", "boxoffice", "custom", "full"])
    args = parser.parse_args()
    explicit_output = args.output is not None
    gh_cfg = None if explicit_output else gh_config()
    sync_enabled = gh_cfg is not None
    temp_dir = None
    if sync_enabled:
        print(f"▸ GitHub sync enabled → {gh_cfg['repo']}@{gh_cfg['branch']}")
        if not gh_verify_access(gh_cfg): return 3
        temp_dir = Path(tempfile.mkdtemp(prefix="fi-gh-")); base_out = temp_dir
        n = gh_sync_down(gh_cfg, temp_dir, args.date); print(f"  ↓ Synced {n} prior file(s)")
    else:
        base_out = Path(args.output or "reports"); base_out.mkdir(parents=True, exist_ok=True)
    print(f"▸ FI Scraper · date={args.date} · scope={args.scope} · mode={args.mode_label} · base={base_out} · seed={ENABLE_ADVANCE_SEED}")
    try:
        all_rows = []
        br = fetch_biorex_shows(args.date, args.scope, args.movie)
        et = fetch_etiketti_shows(args.date, args.scope, args.movie)
        kn = fetch_kinola_shows(args.date, args.scope, args.movie)
        kr = fetch_korjaamo_shows(args.date, args.scope, args.movie)
        fk, fk_note = fetch_finnkino_shows(args.date, args.scope, args.movie)
        all_rows.extend(br); all_rows.extend(et); all_rows.extend(kn); all_rows.extend(kr); all_rows.extend(fk)
        print(f"  ✓ Fresh: BioRex={len(br)} · Etiketti={len(et)} · Kinola={len(kn)} · Korjaamo={len(kr)} · Finnkino={len(fk)} ({fk_note})")
        merged = _resolve_final_showtimes(all_rows, base_out, args.mode_label, args.date)
        if not merged:
            print("  ⚠ No data"); return 1 if sync_enabled else 0
        _write_payload(base_out, args.mode_label, args.date, merged, args.scope, "EUR")
        summary, _ = compute_summary_and_chains(merged, "EUR")
        atp = f"EUR {summary['avg_ticket_price_local']:.2f}" if summary["avg_ticket_price_local"] is not None else "N/A"
        est = f"EUR {summary['estimated_gross_local']:.2f}" if summary["estimated_gross_local"] is not None else "N/A"
        print(f"[{args.date}] Shows={summary['showtimes']} | LiveSold={summary['live_tickets_sold']} | LiveGross=EUR {summary['live_gross_local']:.2f} | EstGross={est} | ATP={atp}")
        if sync_enabled:
            print(f"\n▸ Uploading to {gh_cfg['repo']} …")
            ok, fail = gh_sync_up(gh_cfg, base_out, args.date, args.mode_label)
            print(f"  ↑ Pushed {ok} file(s), {fail} failed")
            if fail > 0: return 2
    finally:
        if temp_dir and temp_dir.exists(): shutil.rmtree(temp_dir, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
