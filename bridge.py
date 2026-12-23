"""Bridge from the Star Citizen Telemetry API (gRPC) to a browser dashboard.

Browsers cannot speak gRPC directly, so this script connects to the game's
local gRPC server, turns every frame into JSON and pushes it to the dashboard
over Server-Sent Events (SSE). It also serves the dashboard page itself.

    python bridge.py                     # connect to the game on 127.0.0.1:2942
    python bridge.py --mock              # use mock_server.py instead (port 2943)

The passphrase comes from --passphrase, the SC_TELEMETRY_PASSPHRASE environment
variable, or passphrase.txt (next to this script; in the installed app under
%APPDATA%\\SC-Telemetrie). Without one, the dashboard asks for it in the browser.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import sys
import webbrowser
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)  # running as the PyInstaller-built SC-Telemetrie.exe
HERE = Path(__file__).resolve().parent
BUNDLE = Path(getattr(sys, "_MEIPASS", HERE))  # where bundled files (web/) live
sys.path.insert(0, str(HERE / "generated"))

import updater  # noqa: E402

if __name__ == "__main__" and not FROZEN and updater.CHILD not in os.environ:
    sys.exit(updater.supervise())  # this process only watches; the bridge runs in a child it can restart

import grpc  # noqa: E402
from google.protobuf.json_format import MessageToDict  # noqa: E402

from sc.game.telemetry.v1 import api_pb2, api_pb2_grpc  # noqa: E402

WEB_DIR = BUNDLE / "web"
CONFIG_DIR = Path(os.environ.get("APPDATA", str(HERE))) / "SC-Telemetrie" if FROZEN else HERE
PASS_FILE = CONFIG_DIR / "passphrase.txt"
GAME_TARGET = "127.0.0.1:2942"
MOCK_TARGET = "127.0.0.1:2943"
MOCK_PASSPHRASE = "mock"


class Hub:
    """Holds the latest frame and connection status and wakes waiting SSE clients."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._version = 0
        self._events: list[tuple[int, list[str]]] = []  # the last game events with their frame, for clients that skip frames
        self.frame_json: str | None = None
        self.status_json: str = json.dumps({"state": "starting", "detail": ""})

    def publish_frame(self, frame: dict) -> None:
        with self._cond:
            self.frame_json = json.dumps(frame, separators=(",", ":"))
            self._version += 1
            types = [e.get("type", "") for e in (frame.get("events") or {}).get("events") or []]
            if types:
                self._events = [*self._events, (self._version, types)][-30:]
            self._cond.notify_all()

    def missed_events(self, after: int, before: int) -> list[str]:
        """Game events of the frames between two that a client got."""
        with self._cond:
            return [t for version, types in self._events if after < version < before for t in types]

    def publish_status(self, state: str, detail: str = "") -> None:
        with self._cond:
            self.status_json = json.dumps({"state": state, "detail": detail})
            if state != "connected":
                self.frame_json = None
            self._version += 1
            self._cond.notify_all()

    def wait(self, seen: int, timeout: float) -> int:
        with self._cond:
            self._cond.wait_for(lambda: self._version != seen, timeout=timeout)
            return self._version


class Secret:
    """The passphrase; the dashboard can replace it while the bridge runs."""

    def __init__(self, value: str | None) -> None:
        self.value = value
        self.changed = threading.Event()

    def set(self, value: str) -> None:
        self.value = value
        self.changed.set()


class ContractLatch:
    """Keeps the tracked contract's details between frames.

    The game sends ActorContract.details only once per revision (per gRPC
    client); later frames carry just the revision. Like ContractLatch in the
    SDK's sc-telemetry-client: keep the details of the current revision and
    put them back into every frame, so every browser tab sees them.
    """

    def __init__(self) -> None:
        self.revision = 0
        self.details: dict | None = None

    def apply(self, frame: dict) -> None:
        state = frame.get("actor", {}).get("state")
        tracked = state.get("tracked_contract") if state else None
        if not tracked or not tracked.get("revision"):
            self.revision, self.details = 0, None  # no contract tracked
            return
        revision = tracked["revision"]
        if "details" in tracked:
            self.revision, self.details = revision, tracked["details"]
        elif revision == self.revision and self.details is not None:
            tracked["details"] = self.details
        # else: new revision whose details haven't arrived yet - show nothing until they do


WIKI_API = "https://api.star-citizen.wiki/api/missions"
UUID_RE = re.compile(r"^[0-9a-fA-F-]{36}$")


class MissionLookup:
    """Looks up mission texts in the Star Citizen Wiki API (community data mined from the game files).

    First by the contract id the telemetry sends, then by the contract's base title.
    Results are cached per contract id, so each mission is fetched once.
    """

    def __init__(self) -> None:
        self._cache: dict[str, dict] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _get(url: str) -> dict | None:
        req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "sc-dashboard"})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as err:
            if err.code == 404:
                return None
            raise

    @staticmethod
    def base_title(title: str) -> str:
        # "Cease and Desist - (Kwame Slavik) 150 XP" -> "Cease and Desist"
        title = title.split(" - (", 1)[0]
        title = re.sub(r"\s*\(?\d+\s*XP\)?\s*$", "", title)
        return title.strip()

    @staticmethod
    def _summary(m: dict, match: str) -> dict:
        def clean(text):
            # "[TargetName|Last]" -> "[TargetName]": placeholders the game fills in
            text = re.sub(r"</?EM\d*>", "", text or "")  # HUD emphasis markup
            return re.sub(r"\[([^\]|]+)\|[^\]]*\]", r"[\1]", text).strip()
        return {
            "found": True,
            "match": match,  # "id" = exactly this mission, "title" = a mission with the same title
            "title": clean(m.get("title")),
            "description": clean(m.get("description")),
            "mission_type": m.get("mission_type"),
            "giver": m.get("mission_giver"),
            "reward_min": m.get("reward_min"),
            "reward_max": m.get("reward_max"),
            "currency": m.get("reward_currency"),
            "enemies_min": m.get("enemy_count_min"),
            "enemies_max": m.get("enemy_count_max"),
            "minutes": m.get("time_to_complete_minutes"),
            "reputation": m.get("reputation_amount"),
            "illegal": m.get("illegal"),
            "version": m.get("game_version") or m.get("version"),
            "url": m.get("web_url"),
        }

    def lookup(self, contract_id: str, title: str) -> dict:
        key = contract_id or "title:" + title
        with self._lock:
            if key in self._cache:
                return self._cache[key]
        search_url = "https://starcitizen.tools/index.php?" + urllib.parse.urlencode({"search": self.base_title(title)})
        result = {"found": False, "search_url": search_url}
        try:
            if contract_id and UUID_RE.match(contract_id):
                data = self._get(f"{WIKI_API}/{contract_id}")
                if data:
                    result = self._summary(data.get("data", data), "id")
            base = self.base_title(title)
            if not result["found"] and base:
                query = urllib.parse.urlencode({"filter[title]": base, "limit": 10})
                data = self._get(f"{WIKI_API}?{query}") or {}
                hits = [m for m in data.get("data", []) if m.get("title", "").strip().lower() == base.lower()]
                if hits:
                    full = self._get(f"{WIKI_API}/{hits[0]['uuid']}") or {}
                    result = self._summary(full.get("data", full) or hits[0], "title")
            result["search_url"] = search_url
        except (OSError, ValueError) as err:  # offline or bad answer: don't cache, try again later
            return {"found": False, "error": str(err), "search_url": search_url}
        with self._lock:
            self._cache[key] = result
        return result


MISSIONS = MissionLookup()

WIKI_LOCATIONS = "https://api.star-citizen.wiki/api/locations"


class ResourceLookup:
    """Mineable/harvestable resources of the player's location, from the Star Citizen Wiki API.

    The telemetry names the location hierarchy (system > planet > moon > outpost). We look the
    names up innermost first and use the first location the wiki has resource data for.
    """

    def __init__(self) -> None:
        self._by_name: dict[tuple[str, str], dict | None] = {}
        self._cache: dict[tuple, dict] = {}
        self._lock = threading.Lock()

    def _find(self, name: str, system: str) -> dict | None:
        key = (name.lower(), system.lower())
        if key in self._by_name:
            return self._by_name[key]
        query = urllib.parse.urlencode({"filter[name]": name, "limit": 20})
        data = MissionLookup._get(f"{WIKI_LOCATIONS}?{query}") or {}
        hits = [loc for loc in data.get("data", []) if loc.get("name", "").strip().lower() == name.lower()]
        same_system = [loc for loc in hits if not system or loc.get("system", "").lower() == system.lower()]
        found = (same_system or hits or [None])[0]
        self._by_name[key] = found
        return found

    @staticmethod
    def _summary(loc: dict) -> dict:
        groups = []
        for g in loc.get("resources") or []:
            items = []
            for r in g.get("resources") or []:
                mats = r.get("materials") or []
                items.append({
                    "label": r.get("label") or r.get("name"),
                    "tier": r.get("tier"),
                    "signature": r.get("signature"),
                    "chance": mats[0].get("relative_probability_percent") if mats else None,
                })
            items.sort(key=lambda i: -(i["chance"] or 0))
            groups.append({
                "mining_type": g.get("mining_type") or g.get("group_name"),
                "kind": g.get("resource_kind"),
                "share_min": g.get("group_probability_min_percent"),
                "share_max": g.get("group_probability_max_percent"),
                "items": items,
            })
        parent = loc.get("parent") or {}
        return {
            "found": bool(groups),
            "system": (loc.get("system") or "").replace(" System", ""),
            "parent": parent.get("name") if parent.get("type_name") not in (None, "Star") else None,
            "location": loc.get("name"),
            "type": (loc.get("type") or {}).get("name"),
            "version": loc.get("version"),
            "url": loc.get("web_url"),
            "groups": groups,
        }


    def lookup(self, names: list[str], system: str) -> dict:
        key = (tuple(n.lower() for n in names), system.lower())
        with self._lock:
            if key in self._cache:
                return self._cache[key]
        result = {"found": False, "searched": names}
        try:
            for name in names:  # innermost first
                loc = self._find(name, system)
                if loc and loc.get("has_resources"):
                    full = MissionLookup._get(f"{WIKI_LOCATIONS}/{loc['uuid']}?include=resources") or {}
                    summary = self._summary(full.get("data", full))
                    if summary["found"]:
                        summary["exact"] = name == names[0]
                        result = summary
                        break
        except (OSError, ValueError) as err:  # offline: don't cache
            return {"found": False, "error": str(err), "searched": names}
        with self._lock:
            self._cache[key] = result
        return result


RESOURCES = ResourceLookup()


class SignatureTable:
    """Radar signature of every mineable ore, gathered from all wiki locations with resources.

    The signature of an ore is the same everywhere; the location only decides which ores occur.
    The wiki returns resources one location at a time (the list ignores include=resources), so
    the table is built once in the background, kept in CONFIG_DIR and renewed after a week.
    Until then the snapshot shipped in web/signatures.json answers.
    """

    MAX_AGE = 7 * 24 * 3600
    FILE = "signatures.json"
    SCHEMA = 2  # 2: each ore lists where it occurs ("where")

    def __init__(self) -> None:
        self._table: dict | None = None
        self._lock = threading.Lock()
        self._building = False

    @staticmethod
    def build() -> dict:
        uuids: list[str] = []
        page = 1
        while True:
            query = urllib.parse.urlencode({"filter[has_resources]": "true", "page[size]": 100, "page[number]": page})
            data = MissionLookup._get(f"{WIKI_LOCATIONS}?{query}") or {}
            uuids += [loc["uuid"] for loc in data.get("data", []) if loc.get("uuid")]
            last = (data.get("meta") or {}).get("last_page") or 1
            if page >= last:
                break
            page += 1
        ores: dict[tuple, dict] = {}
        version = None
        for uuid in uuids:
            loc = MissionLookup._get(f"{WIKI_LOCATIONS}/{uuid}?include=resources")
            if not loc:
                continue
            summary = ResourceLookup._summary(loc.get("data", loc))
            version = version or summary.get("version")
            for g in summary["groups"]:
                for it in g["items"]:
                    if not it["label"] or not it["signature"]:
                        continue
                    key = (it["label"], it["signature"])
                    ore = ores.setdefault(key, {"label": it["label"], "signature": it["signature"],
                                                "tier": it["tier"], "mining_type": g["mining_type"],
                                                "kind": g["kind"], "locations": 0, "where": []})
                    ore["locations"] += 1
                    # where it occurs: place, system, the planet it belongs to, type, chance among this
                    # group's ores (%) and how much of the place's deposits the group makes up (%)
                    share = g["share_max"] if g["share_max"] is not None else g["share_min"]
                    ore["where"].append([summary["location"], summary["system"], summary["parent"], summary["type"],
                                         it["chance"], share])
        for ore in ores.values():
            ore["where"].sort(key=lambda w: -(w[4] or 0))
        return {"schema": SignatureTable.SCHEMA, "built": int(time.time()), "version": version, "location_count": len(uuids),
                "ores": sorted(ores.values(), key=lambda o: (o["signature"], o["label"]))}

    @staticmethod
    def _read(path: Path) -> dict | None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if data.get("ores") and data.get("schema", 1) >= SignatureTable.SCHEMA else None
        except (OSError, ValueError):
            return None

    def _refresh(self) -> None:
        try:
            table = self.build()
            if len(table["ores"]) >= 10:  # a half-failed run must not replace a good table
                CONFIG_DIR.mkdir(parents=True, exist_ok=True)
                (CONFIG_DIR / self.FILE).write_text(json.dumps(table, ensure_ascii=False), encoding="utf-8")
                with self._lock:
                    self._table = table
        except Exception as err:  # wiki offline: keep what we have, try again next start
            print(f"[bridge] Signaturtabelle nicht aktualisiert: {err}")
        finally:
            self._building = False

    def get(self) -> dict:
        with self._lock:
            if self._table is None:
                self._table = self._read(CONFIG_DIR / self.FILE) or self._read(WEB_DIR / self.FILE) or {"ores": []}
            table = self._table
            stale = time.time() - (table.get("built") or 0) > self.MAX_AGE
            if stale and not self._building:
                self._building = True
                threading.Thread(target=self._refresh, daemon=True).start()
        return table


SIGNATURES = SignatureTable()

WIKI_VEHICLES = "https://api.star-citizen.wiki/api/vehicles"
SCTOOLS_API = "https://starcitizen.tools/api.php"


class VehicleImage:
    """Finds a picture of the current vehicle on the community wiki starcitizen.tools.

    The Star Citizen Wiki API turns the game's class name (RSI_Zeus_CL) into the wiki page name
    (Zeus Mk II CL); the page's lead image comes from the MediaWiki "pageimages" API. Only the URL
    is returned - the browser loads the picture from the wiki, nothing is stored or bundled.
    """

    def __init__(self) -> None:
        self._cache: dict[str, dict] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _page_image(title: str) -> dict | None:
        query = urllib.parse.urlencode({"action": "query", "titles": title, "prop": "pageimages",
                                        "pithumbsize": 640, "redirects": 1, "format": "json"})
        data = MissionLookup._get(f"{SCTOOLS_API}?{query}") or {}
        for page in (data.get("query", {}).get("pages") or {}).values():
            if page.get("thumbnail", {}).get("source"):
                return {"found": True, "image": page["thumbnail"]["source"], "title": page.get("title"),
                        "page": "https://starcitizen.tools/" + urllib.parse.quote(page["title"].replace(" ", "_"))}
        return None

    def lookup(self, class_name: str, name: str) -> dict:
        key = class_name or name
        if not key:
            return {"found": False}
        with self._lock:
            if key in self._cache:
                return self._cache[key]
        titles: list[str] = []
        try:
            if re.fullmatch(r"[A-Za-z0-9_]{2,80}", class_name or ""):
                data = MissionLookup._get(f"{WIKI_VEHICLES}/{class_name}") or {}
                if data.get("data", {}).get("name"):
                    titles.append(data["data"]["name"])
            if name:
                titles += [name, name.split(" ", 1)[-1]]  # "RSI Zeus Mk II CL" -> "Zeus Mk II CL"
            result = {"found": False}
            for title in dict.fromkeys(t.strip() for t in titles if t.strip()):
                hit = self._page_image(title)
                if hit:
                    result = hit
                    break
        except (OSError, ValueError) as err:  # offline: don't cache
            return {"found": False, "error": str(err)}
        with self._lock:
            self._cache[key] = result
        return result


VEHICLE_IMAGES = VehicleImage()


class FactionImage:
    """Logo of the jurisdiction (faction) the player is in, from starcitizen.tools.

    The wiki pages of the big jurisdictions don't all have their logo as lead image, so the known
    ones map to a logo file; any other name falls back to the lead image of its wiki page.
    Only the URL is returned - the browser loads the picture from the wiki.
    """

    LOGOS = {  # lower-case jurisdiction name (as the HUD shows it) -> (wiki page, logo file)
        "crusader industries": ("Crusader Industries", "Sc-logo-crusader.svg"),
        "crusader": ("Crusader Industries", "Sc-logo-crusader.svg"),
        "hurston dynamics": ("Hurston Dynamics", "Hurston_Dynamics_-_JP0905.svg"),
        "hurston": ("Hurston Dynamics", "Hurston_Dynamics_-_JP0905.svg"),
        "arccorp": ("ArcCorp (company)", "ArcCorp.svg"),
        "microtech": ("MicroTech", "Microtech.svg"),
        "united empire of earth": ("United Empire of Earth", "UEE-logo.svg"),
        "uee": ("United Empire of Earth", "UEE-logo.svg"),
        "people's alliance": ("People's Alliance", "Peoples-alliance-badge.png"),
        "peoples alliance": ("People's Alliance", "Peoples-alliance-badge.png"),
    }

    def __init__(self) -> None:
        self._cache: dict[str, dict] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _file_url(file: str) -> str | None:
        query = urllib.parse.urlencode({"action": "query", "titles": f"File:{file}", "prop": "imageinfo",
                                        "iiprop": "url", "iiurlwidth": 160, "format": "json"})
        data = MissionLookup._get(f"{SCTOOLS_API}?{query}") or {}
        for page in (data.get("query", {}).get("pages") or {}).values():
            info = (page.get("imageinfo") or [{}])[0]
            return info.get("thumburl") or info.get("url")
        return None

    @staticmethod
    def _page_url(title: str) -> str:
        return "https://starcitizen.tools/" + urllib.parse.quote(title.replace(" ", "_"))

    def lookup(self, name: str) -> dict:
        name = (name or "").strip()
        key = name.lower().replace("\u2019", "'")
        if not key:
            return {"found": False}
        with self._lock:
            if key in self._cache:
                return self._cache[key]
        try:
            result = {"found": False}
            if key in self.LOGOS:
                page, file = self.LOGOS[key]
                url = self._file_url(file)
                if url:
                    result = {"found": True, "image": url, "title": page, "page": self._page_url(page), "logo": True}
            if not result["found"]:
                hit = VehicleImage._page_image(name)
                if hit:
                    result = {**hit, "logo": False}
        except (OSError, ValueError) as err:  # offline: don't cache
            return {"found": False, "error": str(err)}
        with self._lock:
            self._cache[key] = result
        return result


FACTION_IMAGES = FactionImage()


class MakerLogo:
    """Logo of a vehicle maker from the German Star Citizen Wiki (category "Logo (Unternehmen)").
    Only the address of the SVG is returned; the browser loads it itself (nothing is bundled)."""

    API = "https://star-citizen.wiki/api.php"
    # maker codes at the start of class names (e.g. "GRIN_UTV", "DRAK_Cutlass_Black")
    CODES = {"DRAK": "Drake Interplanetary", "GRIN": "Greycat Industrial", "RSI": "Roberts Space Industries",
             "AEGS": "Aegis Dynamics", "ANVL": "Anvil Aerospace", "ORIG": "Origin Jumpworks", "CRUS": "Crusader Industries",
             "MISC": "Musashi Industrial", "ARGO": "Argo Astronautics", "CNOU": "Consolidated Outland",
             "KRIG": "Kruger Intergalactic", "ESPR": "Esperia", "TMBL": "Tumbril", "BANU": "Banu", "XIAN": "Aopoa",
             "XNAA": "Aopoa", "GAMA": "Gatac", "MRAI": "Mirai", "VNCL": "Vanduul"}

    def __init__(self) -> None:
        self._files: dict[str, str] | None = None  # normalised name -> file title
        self._cache: dict[str, dict] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _norm(s: str) -> str:
        return re.sub(r"[^a-z0-9]", "", s.lower().replace("&", "and"))

    def _get(self, params: dict) -> dict:
        req = urllib.request.Request(f"{self.API}?{urllib.parse.urlencode({**params, 'format': 'json'})}",
                                     headers={"User-Agent": "SC-BroilerDash"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _list(self) -> dict[str, str]:
        files, cont = {}, {}
        for _ in range(5):
            d = self._get({"action": "query", "list": "categorymembers", "cmtitle": "Kategorie:Logo_(Unternehmen)",
                           "cmlimit": 500, "cmtype": "file", **cont})
            for m in d.get("query", {}).get("categorymembers", []):
                title = m.get("title", "")
                if title.lower().endswith(".svg"):
                    files[self._norm(title.split(":", 1)[-1][:-4])] = title
            cont = d.get("continue") or {}
            if not cont:
                break
        return files

    def lookup(self, maker: str, cls: str) -> dict:
        name = maker.strip() or self.CODES.get((cls.split("_", 1)[0] if cls else "").upper(), "")
        key = self._norm(name)
        if not key:
            return {"found": False}
        with self._lock:
            if key in self._cache:
                return self._cache[key]
        try:
            if self._files is None:
                self._files = self._list()
            title = self._files.get(key) or next(
                (t for n, t in sorted(self._files.items(), key=lambda x: len(x[0])) if n.startswith(key) or key.startswith(n)), None)
            result = {"found": False}
            if title:
                d = self._get({"action": "query", "titles": title, "prop": "imageinfo", "iiprop": "url"})
                info = next(iter(d.get("query", {}).get("pages", {}).values()), {}).get("imageinfo") or [{}]
                url = info[0].get("url", "")
                if url.startswith("https://cdn.star-citizen.wiki/"):
                    result = {"found": True, "name": name, "image": url, "page": info[0].get("descriptionurl", "")}
        except (OSError, ValueError) as err:  # offline: don't cache
            return {"found": False, "error": str(err)}
        with self._lock:
            self._cache[key] = result
        return result


MAKER_LOGOS = MakerLogo()


COMPONENT_TYPES = ("PowerPlant", "Shield", "Cooler")


def component_summary(item: dict) -> dict:
    """Name, grade and power figure of a ship component: segments made (power plant) or drawn."""
    power = None
    for state in (item.get("resource_network") or {}).get("states") or []:
        if state.get("name") != "Online":
            continue
        for delta in state.get("deltas") or []:
            if delta.get("resource") == "Power" and delta.get("type") in ("Generation", "Conversion", "Consumption"):
                power = delta.get("rate")
        break
    if power is None and item.get("power_plant"):
        power = item["power_plant"].get("power_segment_generation")
    return {"class_name": item.get("class_name"), "name": item.get("name"), "grade": item.get("grade"),
            "class": item.get("class"), "maker": (item.get("manufacturer") or {}).get("code"), "power": power}


class ComponentCatalog:
    """All power plants / shield generators / coolers of one size, from the Star Citizen Wiki API."""

    def __init__(self) -> None:
        self._cache: dict[tuple, dict] = {}
        self._lock = threading.Lock()

    def lookup(self, kind: str, size: int) -> dict:
        if kind not in COMPONENT_TYPES or not 0 <= size <= 12:
            return {"ok": False, "items": []}
        key = (kind, size)
        with self._lock:
            if key in self._cache:
                return self._cache[key]
        query = urllib.parse.urlencode({"filter[type]": kind, "filter[size]": size, "page[size]": 200})
        try:
            data = MissionLookup._get(f"https://api.star-citizen.wiki/api/items?{query}") or {}
        except (OSError, ValueError) as err:  # offline: don't cache
            return {"ok": False, "error": str(err), "items": []}
        items = [component_summary(it) for it in data.get("data") or []]
        items = [it for it in items if it["class_name"] and it["power"] is not None]
        items.sort(key=lambda it: (-(it["power"] or 0), it["name"] or ""))
        result = {"ok": True, "items": items}
        with self._lock:
            self._cache[key] = result
        return result


COMPONENTS = ComponentCatalog()


class ItemNames:
    """Display name of an item from its class name (some weapons arrive as "KLWE_LaserRepeater_S1_<id>")."""

    def __init__(self) -> None:
        self._cache: dict[str, dict] = {}
        self._lock = threading.Lock()

    def lookup(self, class_name: str) -> dict:
        class_name = re.sub(r"_\d{6,}$", "", class_name or "")  # drop the entity id
        if not re.fullmatch(r"[A-Za-z0-9_]{3,80}", class_name):
            return {"found": False}
        with self._lock:
            if class_name in self._cache:
                return self._cache[class_name]
        try:
            hit = self._exact(class_name)
            result = {"found": True, "name": hit["name"]} if hit and hit.get("name") else {"found": False}
            # a picture: the item's own, else its base model's (paint variants often have none)
            base, image = class_name, self._image(hit)
            for _ in range(2):
                if image or "_" not in base:
                    break
                base = base.rsplit("_", 1)[0]
                image = self._image(self._exact(base))
            if result["found"] and image:
                result["image"] = image
        except (OSError, ValueError) as err:  # offline: don't cache
            return {"found": False, "error": str(err)}
        with self._lock:
            self._cache[class_name] = result
        return result

    @staticmethod
    def _exact(class_name: str) -> dict | None:
        query = urllib.parse.urlencode({"filter[class_name]": class_name, "page[size]": 50})
        data = MissionLookup._get(f"https://api.star-citizen.wiki/api/items?{query}") or {}
        return next((it for it in data.get("data") or [] if (it.get("class_name") or "").lower() == class_name.lower()), None)

    @staticmethod
    def _image(hit: dict | None) -> str:
        """First picture URL of a wiki item, from the hosts the wiki API itself links to."""
        for img in (hit or {}).get("images") or []:
            url = img.get("thumbnail_url") or img.get("original_url") or ""
            if re.match(r"https://(media\.starcitizen\.tools|cstone\.space|cdn\.star-citizen\.wiki)/", url):
                return url
        return ""


ITEM_NAMES = ItemNames()


class VehiclePower:
    """Power budget of a vehicle's stock loadout, from the Star Citizen Wiki API.

    The telemetry only says which system groups are on; how many power segments the power plant
    makes and what each system draws at full load is static ship data, which the wiki mines from
    the game files. It describes the stock loadout, not upgraded components.
    """

    def __init__(self) -> None:
        self._cache: dict[str, dict] = {}
        self._lock = threading.Lock()

    def lookup(self, class_name: str) -> dict:
        if not re.fullmatch(r"[A-Za-z0-9_]{2,80}", class_name or ""):
            return {"found": False}
        with self._lock:
            if class_name in self._cache:
                return self._cache[class_name]
        try:
            data = (MissionLookup._get(f"{WIKI_VEHICLES}/{class_name}") or {}).get("data") or {}
        except (OSError, ValueError) as err:  # offline: don't cache
            return {"found": False, "error": str(err)}
        power, cooling = data.get("power") or {}, data.get("cooling") or {}
        result = {"found": False}
        mining = stock_mining(data.get("ports"))
        if power.get("generation_segments"):
            result = {
                "found": True,
                "name": data.get("name"),
                "role": data.get("role"),  # e.g. "Light Mining" - the dashboard shows mining tools for miners
                "version": (data.get("version") or "").split("-")[0],
                "generation": power["generation_segments"],
                "used_shields": power.get("used_segments_shields"),
                "used_quantum": power.get("used_segments_quantum"),
                "groups": power.get("used_segments_grouped") or {},
                "cooling_generation": cooling.get("generation_segments"),
                "page": data.get("web_url"),
                "slots": [
                    {"port": p.get("name"), "kind": p["equipped_item"]["type"],
                     "size": p["equipped_item"].get("size"), "stock": component_summary(p["equipped_item"])}
                    for p in data.get("ports") or []
                    if (p.get("equipped_item") or {}).get("type") in COMPONENT_TYPES
                ],
            }
        if mining:
            result["mining"] = mining  # also for vehicles without power data
        with self._lock:
            self._cache[class_name] = result
        return result


VEHICLE_POWER = VehiclePower()


def stock_mining(ports) -> list[dict]:
    """The mining laser heads a ship comes with, and the modules stuck in them (stock loadout)."""
    heads: list[dict] = []

    def walk(items) -> None:
        for port in items or []:
            item = port.get("equipped_item") or {}
            if item.get("type") == "WeaponMining":
                mods = [(q.get("equipped_item") or {}).get("class_name") for q in item.get("ports") or []]
                heads.append({"port": port.get("name"), "laser": item.get("class_name"),
                              "modules": [m for m in mods if m and m.startswith("Mining_Modules")]})
                continue
            walk(item.get("ports"))
            walk(port.get("ports"))

    walk(ports)
    return heads


class MiningGear:
    """Mining lasers, modules and gadgets with their power and resistance modifiers, from the wiki.

    The breakability calculator in the page needs them; the game does not say what is fitted, so
    the page lets the player pick and starts from the ship's stock heads.
    """

    TTL = 12 * 3600

    def __init__(self) -> None:
        self._data: dict | None = None
        self._at = 0.0
        self._lock = threading.Lock()

    @staticmethod
    def _fetch(kind: str) -> list[dict]:
        query = urllib.parse.urlencode({"filter[type]": kind, "page[size]": 200})
        return (MissionLookup._get(f"https://api.star-citizen.wiki/api/items?{query}") or {}).get("data") or []

    @staticmethod
    def _mods(m) -> dict:
        out = {}
        for k, v in (m or {}).items() if isinstance(m, dict) else []:
            try:
                out[str(k)[:40]] = float(v)
            except (TypeError, ValueError):
                pass
        return out

    def get(self) -> dict:
        with self._lock:
            if self._data and time.time() - self._at < self.TTL:
                return self._data
        try:
            lasers_raw, mods_raw, gadgets_raw = (self._fetch(k) for k in ("WeaponMining", "MiningModifier", "Gadget"))
        except (OSError, ValueError) as err:  # offline: don't cache
            return {"ok": False, "error": str(err)}
        test = re.compile(r"test", re.I)
        lasers, modules, gadgets = [], [], []
        for it in lasers_raw:
            ml = it.get("mining_laser") or {}
            power = ml.get("laser_power") or {}
            if test.search(it.get("class_name") or "") or not power.get("max"):
                continue
            lasers.append({"cls": it["class_name"], "name": (it.get("name") or "").replace(" Mining Laser", ""),
                           "size": it.get("size"), "min": power.get("min"), "max": power.get("max"),
                           "slots": ml.get("module_slots") or 0, "mods": self._mods(ml.get("modifier_map"))})
        for it in mods_raw:
            mm = it.get("mining_modifier") or {}
            mods = self._mods(mm.get("modifier_map"))
            if not mm or (not mods and not mm.get("power_modifier")):
                continue  # the generic "Mining Modules" item and the ROC's empty one change nothing
            modules.append({"cls": it["class_name"], "name": (it.get("name") or "").replace(" Module", ""),
                            "active": mm.get("type") == "Active", "power": 1 + float(mm.get("power_modifier") or 0),
                            "uses": mm.get("charges"), "secs": mm.get("duration"), "mods": mods})
        for it in gadgets_raw:
            mm = it.get("mining_modifier") or {}
            if not (it.get("class_name") or "").startswith("Mining_Gadget"):
                continue  # the type also holds chess pieces
            gadgets.append({"cls": it["class_name"], "name": it.get("name"), "mods": self._mods(mm.get("modifier_map"))})
        for group in (lasers, modules, gadgets):
            group.sort(key=lambda x: (x.get("size") or 0, x["name"] or ""))
        data = {"ok": True, "lasers": lasers, "modules": modules, "gadgets": gadgets}
        with self._lock:
            self._data, self._at = data, time.time()
        return data


MINING_GEAR = MiningGear()


# Emotes of the player on foot, as the game lists them (category player_emotes, Alpha 5.0).
EMOTES = {f"emote_{n}" for n in (
    "agree angry atease attention blah bored bow burp cheer chicken clap come cry dance disagree "
    "failure flex flirt gasp gloat greet laugh launch point rude salute sit sleep smell taunt "
    "threaten wait wave whistle "
).split()}

# Actions the dashboard may trigger. Everything else (self destruct, eject ...) is refused,
# so a page in the browser can never fire more than these buttons.
ALLOWED_ACTIONS = {
    "v_power_set_on", "v_power_set_off", "v_power_toggle",
    "v_power_set_thrusters_on", "v_power_set_thrusters_off",
    "v_power_set_shields_on", "v_power_set_shields_off",
    "v_power_set_weapons_on", "v_power_set_weapons_off",
    "v_flightready", "v_lights_on", "v_lights_off", "v_light_amplification_on", "v_light_amplification_off",
    "v_deploy_landing_system", "v_retract_landing_system",
    "v_open_all_doors", "v_close_all_doors", "v_lock_all_doors", "v_unlock_all_doors",
    "v_vtol_on", "v_vtol_off",
    "v_master_mode_set_nav", "v_master_mode_set_scm", "v_ifcs_vector_decoupling_on", "v_ifcs_vector_decoupling_off",
    # toggles: for vehicles the game sends no state for (e.g. Greycat UTV)
    "v_power_toggle_thrusters", "v_toggle_landing_system", "v_vtol_toggle", "v_lights", "v_light_amplification_toggle",
    "v_toggle_all_doors",
    "v_atc_request", "v_toggle_qdrive_engagement", "v_invoke_ping",
    # mining view
    "v_set_flight_mode", "v_set_scan_mode", "v_set_mining_mode",
    "v_scanning_trigger_scan", "v_inc_scan_focus_level", "v_dec_scan_focus_level",
    "v_toggle_mining_laser_type", "v_mining_use_consumable1", "v_mining_use_consumable2", "v_mining_use_consumable3",
    "v_jettison_volatile_cargo",
    # salvage view
    "v_set_salvage_mode", "v_salvage_focus_all_heads", "v_salvage_focus_left", "v_salvage_focus_right",
    "v_salvage_focus_fracture", "v_salvage_focus_disintegrate", "v_salvage_cycle_modifiers_focused",
    "v_salvage_decrease_beam_spacing", "v_salvage_increase_beam_spacing", "v_salvage_toggle_beam_spacing_axis",
    "v_salvage_toggle_gimbal_mode", "v_salvage_reset_gimbal",
    "tractor_beam_vehicle_decrease_distance", "tractor_beam_vehicle_increase_distance",
    # combat
    "v_set_guns_mode", "v_weapon_gimbals_state_toggle", "v_weapon_staggered_fire_toggle", "v_weapon_pip_toggle_lead_lag",
    "v_target_hail",
    # cargo
    "v_atc_loading_area_request", "v_toggle_docking_request",
} | EMOTES
ACTION_STATUS = {
    "TRIGGER_GAME_ACTION_STATUS_OK": "ausgeführt",
    "TRIGGER_GAME_ACTION_STATUS_UNKNOWN_ACTION": "Aktion unbekannt",
    "TRIGGER_GAME_ACTION_STATUS_MAP_INACTIVE": "im Moment nicht verfügbar – Spielfenster aktiv und im Pilotensitz?",
    "TRIGGER_GAME_ACTION_STATUS_RATE_LIMITED": "zu schnell – kurz warten",
    "TRIGGER_GAME_ACTION_STATUS_FAILED": "fehlgeschlagen",
    "TRIGGER_GAME_ACTION_STATUS_HOLD_NOT_ALLOWED": "Halten nicht erlaubt",
    "TRIGGER_GAME_ACTION_STATUS_FILTERED": "vom Spiel blockiert (Spielfenster nicht aktiv, Menü, Cutscene …)",
}
# The game only takes actions while its window has the keyboard focus; a click in the
# browser takes the focus away. These statuses are worth one retry after refocusing.
FOCUS_STATUSES = {"TRIGGER_GAME_ACTION_STATUS_MAP_INACTIVE", "TRIGGER_GAME_ACTION_STATUS_FILTERED"}


def game_window() -> int:
    """The Star Citizen game window (Windows only), 0 if there is none."""
    if sys.platform != "win32":
        return 0
    import ctypes
    user32 = ctypes.windll.user32
    # The game window has the class CryENGINE and the title "Star Citizen " - other tools
    # (launcher helpers) own hidden windows titled "Star Citizen" that may hang.
    hwnd = user32.FindWindowW("CryENGINE", None)
    title = ctypes.create_unicode_buffer(64)
    if hwnd:
        user32.InternalGetWindowText(hwnd, title, 64)
    if (not hwnd or not title.value.startswith("Star Citizen")
            or not user32.IsWindowVisible(hwnd) or user32.IsHungAppWindow(hwnd)):
        return 0
    return hwnd


def focus_game_window() -> bool | None:
    """Bring the Star Citizen window to the front (Windows only).
    True: it got focus now, False: it already had focus, None: not possible."""
    hwnd = game_window()
    if not hwnd:
        return None
    import ctypes
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    fg = user32.GetForegroundWindow()
    if fg == hwnd:
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    # Windows only lets the foreground thread hand out focus: borrow its input queue.
    fg_thread = user32.GetWindowThreadProcessId(fg, None)
    me = kernel32.GetCurrentThreadId()
    attached = bool(fg_thread and fg_thread != me and user32.AttachThreadInput(me, fg_thread, True))
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(me, fg_thread, False)
    return user32.GetForegroundWindow() == hwnd


class ActionClient:
    """Triggers game actions (TriggerGameAction) - needs "Game Telemetry Actions" on in the game."""

    def __init__(self, target: str, secret: "Secret", focus: bool = True) -> None:
        self.target, self.secret = target, secret
        # Refocusing only makes sense when the game runs on this machine.
        self.focus = focus and target.split(":")[0] in ("127.0.0.1", "localhost", "[::1]")
        self._channel = grpc.insecure_channel(target)
        self._stub = api_pb2_grpc.GameTelemetryServiceStub(self._channel)
        self._available: tuple[float, set[str]] | None = None

    def _md(self):
        return (("authorization", f"Bearer {self.secret.value or ''}"),)

    def available(self) -> dict:
        """The allowed actions the game offers right now (cached for a minute)."""
        if self._available and time.time() - self._available[0] < 60:
            return {"ok": True, "actions": sorted(self._available[1])}
        try:
            resp = self._stub.ListTriggerableActions(api_pb2.ListTriggerableActionsRequest(),
                                                     metadata=self._md(), timeout=5)
        except grpc.RpcError as err:
            return {"ok": False, "message": err.details() or err.code().name}
        names = {a.action_name for a in resp.actions} & ALLOWED_ACTIONS
        self._available = (time.time(), names)
        return {"ok": True, "actions": sorted(names)}

    def _send(self, name: str):
        return self._stub.TriggerGameAction(api_pb2.TriggerGameActionRequest(action_name=name),
                                            metadata=self._md(), timeout=5)

    def trigger(self, name: str) -> dict:
        if name not in ALLOWED_ACTIONS:
            return {"ok": False, "status": "NOT_ALLOWED", "message": "Diese Aktion ist im Dashboard nicht freigegeben."}
        try:
            focused = focus_game_window() if self.focus else None
            if focused:
                time.sleep(0.25)  # let the game activate its action maps
            resp = self._send(name)
            if self.focus and focused is not None and \
                    api_pb2.TriggerGameActionStatus.Name(resp.status) in FOCUS_STATUSES:
                if focus_game_window() is not None:
                    time.sleep(0.35)
                    resp = self._send(name)
        except grpc.RpcError as err:
            code = err.code()
            hint = {
                grpc.StatusCode.UNAVAILABLE: "Spiel nicht erreichbar.",
                grpc.StatusCode.UNAUTHENTICATED: "Passphrase falsch.",
                grpc.StatusCode.PERMISSION_DENIED: "Im Spiel „Game Telemetry Actions“ einschalten.",
                grpc.StatusCode.FAILED_PRECONDITION: "Im Spiel „Game Telemetry Actions“ einschalten.",
            }.get(code, f"{code.name}: {err.details()}")
            return {"ok": False, "status": code.name, "message": hint}
        status = api_pb2.TriggerGameActionStatus.Name(resp.status)
        text = ACTION_STATUS.get(status, status)
        if name in EMOTES and status == "TRIGGER_GAME_ACTION_STATUS_MAP_INACTIVE":
            text = "gerade nicht möglich – Spielfenster aktiv und zu Fuß unterwegs?"
        if resp.message and status != "TRIGGER_GAME_ACTION_STATUS_OK":
            text += f" ({resp.message})"
        return {"ok": status == "TRIGGER_GAME_ACTION_STATUS_OK", "status": status.replace("TRIGGER_GAME_ACTION_STATUS_", ""),
                "message": text}


def frame_to_dict(frame: api_pb2.TelemetryStreamResponse) -> dict:
    return MessageToDict(
        frame,
        preserving_proto_field_name=True,
        always_print_fields_with_no_presence=True,
        unquote_int64_if_possible=True,
    )


# Status codes the API documents, mapped to a German hint for the dashboard.
STATUS_HINTS = {
    grpc.StatusCode.UNAUTHENTICATED: (
        "auth",
        "Passphrase fehlt oder ist falsch (Options → Comms → Game Telemetry).",
    ),
    grpc.StatusCode.RESOURCE_EXHAUSTED: (
        "auth",
        "Zu viele falsche Passphrasen – kurze Sperre.",
    ),
    grpc.StatusCode.UNAVAILABLE: (
        "waiting",
        "Spiel nicht erreichbar – läuft Star Citizen und ist Game Telemetry an?",
    ),
}


def stream_loop(hub: Hub, target: str, secret: Secret) -> None:
    backoff = 1.0
    failed = False
    while True:
        if not secret.value:
            hub.publish_status("nopass", "Passphrase eingeben, um zu verbinden.")
            secret.changed.wait()
            secret.changed.clear()
            failed = False
            continue
        metadata = (("authorization", f"Bearer {secret.value}"),)
        if not failed:  # on retries keep showing the last error instead of flickering
            hub.publish_status("connecting", f"Verbinde mit {target} …")
        failed = True
        try:
            with grpc.insecure_channel(target) as channel:
                stub = api_pb2_grpc.GameTelemetryServiceStub(channel)
                stream = stub.TelemetryStream(
                    api_pb2.TelemetryStreamRequest(), metadata=metadata
                )
                first = True
                contract = ContractLatch()  # a new connection gets the details sent again
                for frame in stream:
                    if first:
                        hub.publish_status("connected", target)
                        backoff = 1.0
                        first = False
                        failed = False
                    data = frame_to_dict(frame)
                    contract.apply(data)
                    hub.publish_frame(data)
            hub.publish_status("waiting", "Stream wurde vom Spiel beendet.")
        except grpc.RpcError as err:
            code = err.code()
            state, hint = STATUS_HINTS.get(code, ("error", f"{code.name}: {err.details()}"))
            hub.publish_status(state, hint)
            print(f"[bridge] {code.name}: {err.details()}", file=sys.stderr)
        # wait before retrying - but retry at once when a new passphrase arrives
        if secret.changed.wait(backoff):
            secret.changed.clear()
            failed, backoff = False, 1.0
        else:
            backoff = min(backoff * 2, 5.0)



class GameLog:
    """Contracts of the current game session, read from the game's Game.log.

    The telemetry only sends the tracked contract. The game writes every contract the player
    accepts into Game.log: the HUD notifications ("Contract Accepted: <title>", "New Objective:
    <text>", ...) carry the MissionId and ObjectiveId, <EndMission> says how it ended and the
    objective marker line names the contract definition (for the wiki lookup). Notification texts
    are in the game's language; their kind is recognised by the English or German prefix, the rest
    of the parsing only uses the ids. Only this file is read, nothing is written or sent.
    """

    ID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    NIL = "00000000-0000-0000-0000-000000000000"
    STAMP = re.compile(r"^<(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)[^>]*>\s?")
    # "A Refinery Work Order has been Completed at Levski: " / "2 Refinery Work Orders have been Completed at ...: "
    REFINED = re.compile(r'Added notification "(A|\d+) Refinery Work Orders? ha(?:s|ve) been Completed at (.+?):\s*"', re.I)
    NOTIF = re.compile(r'Added notification "(.*?)" \[\d+\] to queue\..*?MissionId: \[(' + ID + r')\], ObjectiveId: \[([^\]]*)\]', re.S)
    MARKER = re.compile(r"Creating objective marker: missionId \[(" + ID + r")\], generator name \[([^\]]*)\], "
                        r"contract \[([^\]]*)\], contractDefinitionId\[(" + ID + r")\]")
    END = re.compile(r"<EndMission> .*?MissionId\[(" + ID + r")\].*?CompletionType\[([A-Za-z]+)\]")
    ENDED = re.compile(r"<MissionEnded> .*?mission_id (" + ID + r") - mission_state MISSION_STATE_([A-Z_]+)")
    UPSERT = re.compile(r"<ObjectiveUpserted> .*?mission_id (" + ID + r") - objective_id ([0-9a-f-]+) - state "
                        r"MISSION_OBJECTIVE_STATE_([A-Z_]+)")
    TAG = re.compile(r"<EM\d>(.*?)</EM\d>")
    # what the player carries: written at every spawn and every change of the loadout
    ATTACH = re.compile(r"<AttachmentReceived> Player\[[^\]]*\] Attachment\[[^,\]]*, ([^,\]]+), (\d+)\] "
                        r"Status\[\w+\] Port\[([^\]]+)\]")
    # notification kinds by their prefix (English and German game text)
    ACCEPT = ("contract accepted", "auftrag angenommen")
    DONE = ("contract complete", "auftrag abgeschlossen")
    FAILED = ("contract failed", "auftrag fehlgeschlagen")
    OBJ_NEW = ("new objective", "neuer auftrag", "neues ziel")
    OBJ_DONE = ("objective complete", "abgeschlossen", "ziel abgeschlossen")
    OBJ_GONE = ("objective withdrawn", "ziel zurückgezogen", "ziel entfernt")
    OBJ_FAILED = ("objective failed", "ziel fehlgeschlagen")

    def __init__(self, path: str | None = None) -> None:
        self._fixed = Path(path) if path else None
        self.path: Path | None = None
        self._lock = threading.Lock()
        self._reset()

    def _reset(self) -> None:
        self.missions: dict[str, dict] = {}
        self.refined: list[dict] = []  # refinery work orders the game reported as finished: {at, loc, count}
        self.gear: dict[str, dict] = {}  # port -> item
        self.gear_at: str | None = None
        self._gear_last: str | None = None
        self.session_start: str | None = None
        self._pending = ""  # a notification whose text runs over several lines

    def _read_backups(self, path: Path) -> None:
        """Contracts that ended in the game sessions of the last 24 h (logbackups), so a contract finished
        before a restart of the game is not shown again. Contracts still open there are left out: whether
        they still run is not known."""
        try:
            logs = sorted((p for p in (path.parent / "logbackups").glob("*.log")
                           if time.time() - p.stat().st_mtime < 86400), key=lambda p: p.stat().st_mtime)[-3:]
        except OSError:
            return
        for log in logs:
            try:
                with open(log, "rb") as fh:
                    data = fh.read(64 * 1024 * 1024)
            except OSError:
                continue
            self._pending = ""
            for line in data.decode("utf-8", "replace").splitlines():
                self._line(line)
        self.missions = {k: m for k, m in self.missions.items() if m["state"] != "active"}
        self.session_start, self._pending = None, ""
        self.gear, self.gear_at, self._gear_last = {}, None, None  # only what is carried in this session

    @staticmethod
    def candidates() -> list[Path]:
        roots = []
        for drive in "CDEFGHIJ":
            for base in (r"Program Files\Roberts Space Industries", "Roberts Space Industries", "Games\\Roberts Space Industries",
                         "Program Files (x86)\\Roberts Space Industries", "", "Games"):
                for build in ("LIVE", "PTU", "EPTU", "TECH-PREVIEW", "HOTFIX"):
                    roots.append(Path(f"{drive}:\\") / base / "StarCitizen" / build / "Game.log")
        return [p for p in roots if p.is_file()]

    def _find(self) -> Path | None:
        if self._fixed:
            return self._fixed if self._fixed.is_file() else None
        found = self.candidates()
        return max(found, key=lambda p: p.stat().st_mtime) if found else None

    # ------------------------------------------------------------- parsing
    @classmethod
    def _split(cls, text: str) -> tuple[str, str, list[str]]:
        """'Contract Accepted:  Protect Vital Asset <EM4>[BP]</EM4> <EM4>200 XP</EM4>: ' -> prefix, title, tags"""
        head, _, rest = text.partition(":")
        tags = [t.strip() for t in cls.TAG.findall(rest) if t.strip()]
        rest = cls.TAG.sub("", rest).strip()
        rest = re.sub(r"\s*:\s*$", "", rest).strip()
        return head.strip().lower(), re.sub(r"\s+", " ", rest), tags

    def _mission(self, mid: str, ts: str) -> dict:
        m = self.missions.get(mid)
        if m is None:
            m = self.missions[mid] = {"id": mid, "title": "", "tags": [], "contract": "", "definition_id": "",
                                      "accepted": ts, "objectives": {}, "state": "active", "ended": None}
        return m

    def _line(self, line: str) -> None:
        stamp = self.STAMP.match(line)
        ts = stamp.group(1) if stamp else ""
        body = line[stamp.end():] if stamp else line
        if self.session_start is None and ts:
            self.session_start = ts
        if self._pending:
            self._pending += "\n" + body
            if "] to queue." in body or len(self._pending) > 4000:
                text, self._pending = self._pending, ""
                self._notification(text, ts)
            return
        if "Added notification" in body:
            if "] to queue." in body:
                self._notification(body, ts)
            else:
                self._pending = body
            return
        if "<" not in body:
            return
        if "<AttachmentReceived>" in body:
            if m := self.ATTACH.search(body):
                self._attach(m.group(1), m.group(2), m.group(3), ts)
            return
        if m := self.MARKER.search(body):
            mid, _gen, contract, defid = m.groups()
            mis = self._mission(mid, ts)
            mis["contract"], mis["definition_id"] = contract, defid
        elif m := self.END.search(body):
            mis = self.missions.get(m.group(1))
            if mis:
                kind = m.group(2).lower()
                mis["state"] = {"complete": "completed", "abandon": "abandoned", "fail": "failed"}.get(kind, kind)
                mis["ended"] = ts
        elif m := self.ENDED.search(body):
            mis = self.missions.get(m.group(1))
            if mis and mis["state"] == "active":
                mis["state"] = {"COMPLETED": "completed", "FAILED": "failed", "ABANDONED": "abandoned"}.get(m.group(2), m.group(2).lower())
                mis["ended"] = ts
        elif m := self.UPSERT.search(body):
            mis = self.missions.get(m.group(1))
            obj = mis and mis["objectives"].get(m.group(2))
            if obj:
                obj["state"] = {"INPROGRESS": "active", "COMPLETED": "done", "FAILED": "failed",
                                "WITHDRAWN": "withdrawn"}.get(m.group(3), obj["state"])

    @staticmethod
    def gear_kind(port: str) -> str | None:
        p = port.lower()
        if p.startswith("armor_") or p in ("backpack", "helmethook_attach"):
            return "armor"
        if p.startswith(("wep_", "weapon_attach_hand")):
            return "weapon"
        if p.startswith("utility_attach") or "gadget" in p:
            return "utility"
        if p.startswith("grenade_attach"):
            return "grenade"
        if p.startswith(("medpen_attach", "oxypen_attach")):
            return "medical"
        if re.fullmatch(r"magazine_attach_\d+", p):
            return "ammo"
        return None

    def _attach(self, cls: str, iid: str, port: str, ts: str) -> None:
        if port == "Body_ItemPort":  # a new body: the whole loadout follows
            self.gear, self._gear_last, self.gear_at = {}, None, ts
            return
        kind = self.gear_kind(port)
        if kind is None:
            # a magazine, module or scope in the item attached just before
            parent = self.gear.get(self._gear_last or "")
            if parent and re.fullmatch(r"(magazine|module|optics|barrel|underbarrel|scope|battery)_attach", port.lower()) and all(c["id"] != iid for c in parent["children"]):
                parent["children"].append({"id": iid, "class": cls, "port": port})
            return
        children = []
        for p, it in list(self.gear.items()):  # the same item moved, e.g. from the holster into the hand
            if it["id"] == iid:
                children = it["children"]
                del self.gear[p]
        self.gear[port] = {"port": port, "class": cls, "id": iid, "kind": kind, "children": children}
        self._gear_last, self.gear_at = port, ts

    def refined_snapshot(self) -> list[dict]:
        with self._lock:
            return [dict(x) for x in self.refined]

    def gear_snapshot(self) -> dict:
        with self._lock:
            return {"found": self.path is not None, "at": self.gear_at,
                    "items": [{**it, "children": [dict(c) for c in it["children"]]} for it in self.gear.values()]}

    def _notification(self, text: str, ts: str) -> None:
        r = self.REFINED.search(text)
        if r:
            n = 1 if r.group(1).upper() == "A" else int(r.group(1))
            if not any(x["at"] == ts and x["loc"] == r.group(2).strip() for x in self.refined):
                self.refined.append({"at": ts, "loc": r.group(2).strip(), "count": n})
            return
        m = self.NOTIF.search(text)
        if not m or m.group(2) == self.NIL:
            return
        prefix, rest, tags = self._split(m.group(1))
        mid, oid = m.group(2), m.group(3).strip()
        if not oid:
            if prefix.startswith(self.ACCEPT):
                mis = self._mission(mid, ts)
                mis["title"], mis["tags"], mis["accepted"] = rest or mis["title"], tags or mis["tags"], ts
                mis["state"], mis["ended"] = "active", None
            elif mid in self.missions:
                mis = self.missions[mid]
                if prefix.startswith(self.DONE):
                    mis["state"], mis["ended"] = "completed", ts
                elif prefix.startswith(self.FAILED):
                    mis["state"], mis["ended"] = "failed", ts
                if not mis["title"] and rest:
                    mis["title"] = rest
            return
        if mid not in self.missions:
            return  # objective of a contract accepted before this log began
        objs = self.missions[mid]["objectives"]
        state = ("done" if prefix.startswith(self.OBJ_DONE) else "withdrawn" if prefix.startswith(self.OBJ_GONE)
                 else "failed" if prefix.startswith(self.OBJ_FAILED) else "active")
        obj = objs.get(oid)
        if obj is None:
            obj = objs[oid] = {"text": rest, "state": state, "since": ts}
        else:
            obj["state"] = state
            if rest:
                obj["text"] = rest

    # ------------------------------------------------------------- tailing
    def run(self) -> None:
        pos, ident = 0, None
        while True:
            try:
                path = self.path if self.path and self.path.is_file() else self._find()
                if path is None:
                    with self._lock:
                        self.path = None
                        self._reset()
                    time.sleep(15)
                    continue
                st = path.stat()
                # a new game start writes a new file (the old one goes to logbackups)
                if path != self.path or (ident and st.st_ctime != ident) or st.st_size < pos:
                    with self._lock:
                        self.path, ident, pos = path, st.st_ctime, 0
                        self._reset()
                        self._read_backups(path)
                if st.st_size > pos:
                    with open(path, "rb") as fh:
                        fh.seek(pos)
                        data = fh.read(8 * 1024 * 1024)
                    cut = data.rfind(b"\n") + 1  # only whole lines; the rest comes next round
                    if cut:
                        pos += cut
                        with self._lock:
                            for line in data[:cut].decode("utf-8", "replace").splitlines():
                                self._line(line)
                        continue
                time.sleep(1.0)
            except OSError:
                time.sleep(5)

    def snapshot(self) -> dict:
        with self._lock:
            out = []
            for m in self.missions.values():
                if not m["title"] and not m["objectives"]:
                    continue
                objs: list[dict] = []
                for o in m["objectives"].values():
                    if o["state"] == "withdrawn" or not o["text"]:
                        continue
                    state = "done" if m["state"] == "completed" and o["state"] == "active" else o["state"]
                    same = next((x for x in objs if x["text"] == o["text"]), None)  # e.g. 4x "Collect Shipment"
                    if same:
                        same["count"] += 1
                        same["done"] += state == "done"
                        same["state"] = "done" if same["done"] == same["count"] else "active"
                    else:
                        objs.append({"text": o["text"], "state": state, "count": 1, "done": int(state == "done")})
                out.append({**{k: m[k] for k in ("id", "title", "tags", "contract", "definition_id", "accepted", "state", "ended")},
                            "objectives": objs})
            active = [m for m in out if m["state"] == "active"]
            ended = sorted((m for m in out if m["state"] != "active"), key=lambda m: m["ended"] or "", reverse=True)
            active.sort(key=lambda m: m["accepted"], reverse=True)
            return {"found": self.path is not None, "build": self.path.parent.name if self.path else None,
                    "session_start": self.session_start, "contracts": active + ended[:10]}


GAME_LOG = GameLog()


class Refinery:
    """Refinery work orders. Handing one in is not written anywhere the dashboard can read, so the player
    enters it (place, contents, the duration the terminal shows); the game's "Work Order has been Completed
    at <place>" notification in Game.log then ticks it off. Kept in CONFIG_DIR/refinery.json, shared by
    the PC and every tablet."""

    FILE = "refinery.json"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._path = CONFIG_DIR / self.FILE
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        self.orders: list[dict] = [o for o in data.get("orders", []) if isinstance(o, dict) and o.get("id")]
        self.used: list[str] = [str(k) for k in data.get("used", [])][-200:]  # completions already given to an order

    def _save(self) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(json.dumps({"orders": self.orders, "used": self.used[-200:]}, ensure_ascii=False, indent=1),
                                  encoding="utf-8")
        except OSError:
            pass

    @staticmethod
    def _norm(loc: str) -> str:
        return re.sub(r"[^a-z0-9]+", "", (loc or "").lower())

    @staticmethod
    def _ms(ts: str) -> int:
        try:
            return int(datetime.datetime.fromisoformat(ts.replace("Z", "+00:00")).replace(tzinfo=datetime.timezone.utc).timestamp() * 1000)
        except ValueError:
            return 0

    def _match(self) -> list[dict]:
        """Give each new completion from Game.log to the open orders at that place (the earliest due first).
        Returns the completions no entered order fits."""
        free, changed = [], False
        for c in sorted(GAME_LOG.refined_snapshot(), key=lambda c: c["at"]):
            key = f"{c['at']}|{c['loc']}"
            at = self._ms(c["at"])
            if key in self.used:
                continue
            here = sorted((o for o in self.orders if not o.get("done_at") and o["submitted"] <= at + 1000 and
                           (self._norm(o["loc"]) in self._norm(c["loc"]) or self._norm(c["loc"]) in self._norm(o["loc"]))
                           and self._norm(o["loc"])), key=lambda o: o["submitted"] + o["minutes"] * 60000)
            left = c["count"]
            for o in here[:left]:
                o["done_at"], o["done_by"] = at, "log"
                left -= 1
                changed = True
            if left < c["count"]:
                self.used.append(key)
                changed = True
            if left > 0:
                free.append({"at": at, "loc": c["loc"], "count": left})
        if changed:
            self._save()
        return free

    def get(self) -> dict:
        with self._lock:
            free = self._match()
            return {"orders": [dict(o) for o in self.orders], "reported": free,
                    "places": sorted({c["loc"] for c in GAME_LOG.refined_snapshot()} | {o["loc"] for o in self.orders if o.get("loc")})}

    def change(self, body: dict) -> dict:
        op = body.get("op")
        with self._lock:
            if op == "add":
                loc, what = str(body.get("loc", "")).strip()[:80], str(body.get("what", "")).strip()[:160]
                try:
                    minutes = float(body.get("minutes", 0))
                except (TypeError, ValueError):
                    minutes = 0
                if not loc or not 0 < minutes <= 14 * 24 * 60:
                    return {"ok": False, "error": "Ort und Dauer angeben"}
                now = int(time.time() * 1000)
                self.orders.append({"id": f"{now:x}{len(self.orders)}", "loc": loc, "what": what, "minutes": round(minutes, 2),
                                    "submitted": now, "done_at": None})
                self.orders = self.orders[-60:]
            elif op == "remove":
                self.orders = [o for o in self.orders if o["id"] != body.get("id")]
            else:
                return {"ok": False, "error": "unbekannt"}
            self._save()
        return {"ok": True, **self.get()}


REFINERY = Refinery()


class ScanReader:
    """Reads the RS number of a mining scan off the screen with Windows' own text recognition.

    Off until the dashboard switches it on (and only while a dashboard page keeps saying so, every
    few seconds). It only looks while Star Citizen is the window in front and the player sits in a
    vehicle. The picture is read in memory and dropped: nothing is saved, nothing leaves the PC.
    The number sits near the crosshair, so the middle of the game window is read often, the whole
    window now and then, and once found the spot around it. White HUD text is kept, the orange and
    blue HUD drops out. A number counts when it fits the signature table and reads the same twice.
    """

    NUM = re.compile(r"(?<![\d.,])(\d{1,3})[.,] ?(\d{3})(?![\d.,])")

    def __init__(self) -> None:
        self.on_until = 0.0          # switched on by the page, renewed by its heartbeat
        self.seat = False
        self.job: tuple[int, ...] = ()  # signatures of the ores the contract asks for; their values are read first
        self.why = "aus"
        self.last: dict | None = None
        self.recent: list[dict] = []  # the last confirmed reads, newest first (shown in /scan-ocr for diagnosis)
        self.rock: dict | None = None  # the SCAN RESULTS panel, read the same twice running
        self.rock_why = ""             # why the last look at the panel gave nothing
        self.hold: dict | None = None  # the cargo list under the scan panel (some ships show it), read now and then
        self._geo: dict | None = None  # where the last panel's rows are, for the slower read of what is under them
        self._reach = 8.7  # from the labels' left edge to the end of the value column, in row distances; measured again on every read
        self._engine = None
        self._error = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------ setup
    def available(self) -> bool:
        if self._engine is not None:
            return True
        if self._error or sys.platform != "win32":
            return False
        try:
            from winrt.windows.media.ocr import OcrEngine  # noqa: F401
            self._engine = OcrEngine.try_create_from_user_profile_languages()
            if self._engine is None:
                for lang in OcrEngine.available_recognizer_languages:
                    self._engine = OcrEngine.try_create_from_language(lang)
                    if self._engine:
                        break
            if self._engine is None:
                self._error = "keine Texterkennungs-Sprache in Windows installiert"
        except Exception as err:  # winrt missing or Windows too old
            self._error = f"Windows-Texterkennung nicht verfügbar ({err.__class__.__name__})"
        return self._engine is not None

    def set(self, on: bool, seat: bool, job=None) -> dict:
        with self._lock:
            self.on_until = time.time() + 12 if on else 0
            self.seat = seat
            if isinstance(job, list):
                self.job = tuple(int(j) for j in job[:8] if isinstance(j, (int, float)) and 500 <= j <= 100000)
            if on and self.available() and not (self._thread and self._thread.is_alive()):
                self._thread = threading.Thread(target=self._run, daemon=True)
                self._thread.start()
        return self.status()

    def status(self) -> dict:
        return {"available": self.available(), "error": self._error, "on": time.time() < self.on_until,
                "why": self.why, "last": self.last, "recent": self.recent, "rock": self.rock, "rock_why": self.rock_why,
                "hold": self.hold}

    # ------------------------------------------------------------ reading
    @staticmethod
    def _client_rect(hwnd: int) -> tuple[int, int, int, int] | None:
        import ctypes
        from ctypes import wintypes
        rc, pt = wintypes.RECT(), wintypes.POINT(0, 0)
        if not ctypes.windll.user32.GetClientRect(hwnd, ctypes.byref(rc)) or not ctypes.windll.user32.ClientToScreen(hwnd, ctypes.byref(pt)):
            return None
        if rc.right < 200 or rc.bottom < 200:
            return None
        return pt.x, pt.y, pt.x + rc.right, pt.y + rc.bottom

    def _words(self, img, win_h: int, keep: str = "white", scale: float | None = None, soft: bool = False) -> list[list[dict]]:
        """The text in the picture: lines of words, each {t, x, y, w, h} in the picture's pixels.

        keep "white": only white text survives (the orange and blue HUD drops out).
        keep "bright": any bright text, whatever its colour (orange labels, red or green numbers too)."""
        from PIL import Image, ImageChops, ImageOps
        r, g, b = img.convert("RGB").split()
        if keep == "white":
            lo, cut = ImageChops.darker(ImageChops.darker(r, g), b), 125  # white stays bright, orange/blue get dark
        elif keep == "strokes":  # letters without what is behind them (see _strokes)
            lo, cut = self._stretch(self._strokes(img, 14 * win_h / 1440), 25, 140), 110
        elif keep == "gray":  # plain brightness: tiny digits with coloured fringes keep their strokes
            lo, cut = img.convert("L"), 150
        else:
            lo, cut = ImageChops.lighter(ImageChops.lighter(r, g), b), 140
        scale = scale or max(1.0, min(2.5, 2880 / max(1, win_h)))
        w, h = int(lo.width * scale), int(lo.height * scale)
        top = 9000  # Windows OCR takes at most 10000 px a side
        if max(w, h) > top:
            k = top / max(w, h)
            w, h, scale = int(w * k), int(h * k), scale * k
        if soft:  # kept grey, only turned dark on light: small lone numbers often read better so
            lo = ImageOps.invert(lo.resize((w, h), Image.LANCZOS))
        else:
            lo = lo.resize((w, h), Image.BILINEAR).point(lambda v: 0 if v > cut else 255)  # black text on white
        return self._ocr_gray(lo, scale)

    def _ocr_gray(self, img, scale: float = 1.0) -> list[list[dict]]:
        """Windows' text recognition on a grey picture; boxes divided by scale."""
        import asyncio
        from winrt.windows.graphics.imaging import SoftwareBitmap, BitmapPixelFormat
        from winrt.windows.storage.streams import DataWriter
        writer = DataWriter()
        writer.write_bytes(img.tobytes())
        bmp = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.GRAY8, img.width, img.height)
        result = asyncio.run(self._engine.recognize_async(bmp))
        out = []
        for line in result.lines:
            out.append([{"t": wd.text, "x": wd.bounding_rect.x / scale, "y": wd.bounding_rect.y / scale,
                         "w": wd.bounding_rect.width / scale, "h": wd.bounding_rect.height / scale} for wd in line.words])
        return out

    def _ocr(self, img, win_h: int, scale: float | None = None, soft: bool = False,
             keep: str = "white") -> list[tuple[int, tuple[float, float, float, float]]]:
        """Numbers like 7,770 in the picture, with their box (in the picture's pixels)."""
        hits = []
        for words in self._words(img, win_h, keep, scale, soft):
            # the OCR sometimes splits "7,770" into "7 ,770": glue the separator back on
            text = re.sub(r"(\d)\s*([.,])\s*(?=\d{3})", r"\1\2", " ".join(w["t"] for w in words))
            digits = [w for w in words if any(ch.isdigit() for ch in w["t"])]
            if not digits:
                continue
            x0 = min(w["x"] for w in digits); y0 = min(w["y"] for w in digits)
            x1 = max(w["x"] + w["w"] for w in digits); y1 = max(w["y"] + w["h"] for w in digits)
            for m in self.NUM.finditer(text):
                hits.append((int(m.group(1) + m.group(2)), (x0, y0, x1 - x0, y1 - y0)))
        return hits

    @staticmethod
    def _grab(win: tuple[int, int, int, int], box: tuple[float, float, float, float]):
        from PIL import ImageGrab
        x0, y0, x1, y1 = win
        W, H = x1 - x0, y1 - y0
        bx = (int(x0 + W * box[0]), int(y0 + H * box[1]), int(x0 + W * box[2]), int(y0 + H * box[3]))
        return ImageGrab.grab(bbox=bx, all_screens=True), (bx[0] - x0, bx[1] - y0), (W, H)

    def _vote(self, img, win_h: int, box: tuple[float, float, float, float]) -> int | None:
        """Read one number again, alone and larger, eight ways; the value most of them agree on.

        Small HUD digits get mixed up (the 8 of "8,600" read as a 3), and both values can fit the
        signature table. A clear majority of the readings decides; a tie gives nothing."""
        from collections import Counter
        x, y, w, h = box
        lh = max(6.0, h)
        cx, cy = x + w / 2, y + h / 2
        half = max(w * .8, lh * 4)
        crop = img.crop((int(max(0, cx - half)), int(max(0, cy - lh * 1.6)),
                         int(min(img.width, cx + half)), int(min(img.height, cy + lh * 1.6))))
        k = 14 / lh  # the digits' height sets the scale
        votes = Counter()
        for keep, scale, soft in (("white", 2 * k, True), ("white", 2 * k, False), ("white", 3 * k, True),
                                  ("white", 3 * k, False), ("white", 4 * k, True), ("white", 4 * k, False),
                                  ("white", 6 * k, False), ("white", 1.5 * k, True),
                                  ("gray", 2 * k, False), ("gray", 3 * k, False), ("gray", 3 * k, True), ("gray", 4 * k, True)):
            for value, _ in self._ocr(crop, win_h, max(1.0, scale), soft, keep):
                if value >= 1000 and self._fits(value):
                    votes[value] += 1
        top = votes.most_common(2)
        if not top or top[0][1] < 2 or (len(top) > 1 and top[1][1] >= top[0][1]):
            return None
        return top[0][0]

    def _look(self, win: tuple[int, int, int, int], box: tuple[float, float, float, float],
              skip: tuple[float, float, float, float] | None = None, deep: bool = False) -> tuple[int, tuple] | None:
        """Read one part of the window (box in fractions of the window). Returns value and its spot.
        skip: a part of the window (fractions) whose numbers don't count - the SCAN RESULTS panel.
        deep: when the normal reading finds nothing, read again larger (small numbers on a cockpit
        screen, like the Golem's scan value under its radar, only show up so)."""
        img, (ox, oy), (W, H) = self._grab(win, box)
        try:
            return self._find(img, ox, oy, W, H, skip, deep)
        finally:
            del img

    def _find(self, img, ox: int, oy: int, W: int, H: int, skip=None, deep: bool = False) -> tuple[int, tuple] | None:
        """The scan value in a picture taken at (ox, oy) of a W x H window; see _look."""
        found = self._ocr(img, H)
        big = max(1.0, min(4.0, 4320 / max(1, H)))  # about 3x on a 1440 px high window
        for keep, soft in (("gray", False), ("white", True)) if deep else ():
            if any(v >= 1000 and self._fits(v) for v, _ in found):
                break
            found = self._ocr(img, H, big, soft, keep)
        cands = []
        for value, (x, y, w, h) in found:
            if value < 1000 or not self._fits(value):
                continue
            cx, cy = (ox + x + w / 2) / W, (oy + y + h / 2) / H  # middle of the number, in the window
            if skip and skip[0] <= cx <= skip[2] and skip[1] <= cy <= skip[3]:
                continue
            # a value that fits the contract first, then nearest the crosshair
            cands.append((not self._fits_job(value), (cx - .5) ** 2 + (cy - .4) ** 2, (cx, cy), (x, y, w, h)))
        for *_, spot, wbox in sorted(cands)[:3]:
            value = self._vote(img, H, wbox)
            if value is not None:
                return value, spot
        return None

    # ------------------------------------------------------------ the SCAN RESULTS panel
    # Its rows are found by their labels (orange), in English or German; each number sits right of its
    # label on the same row (white, or red/green when the laser in use already changes it).
    LABELS = {"mass": ("MASS", "MASSE"), "res": ("RESISTANCE", "WIDERSTAND"),
              "inst": ("INSTABILITY", "INSTABILITAT", "INSTABILITAET")}
    TITLES = ("SCANRESULTS", "SCANERGEBNISSE", "SCANERGEBNIS", "SCANRESULT")
    COMPS = ("COMPOSITION", "ZUSAMMENSETZUNG")

    @staticmethod
    def _tidy(text: str) -> str:
        """Undo the OCR's usual slips: "7 ,770" -> "7,770", "23.450/0" or "45 °/o" -> "23.45%"."""
        text = re.sub(r"(\d)\s*([.,])\s*(?=\d)", r"\1\2", text)
        text = re.sub(r"(\d)\s*(?:[0°o]\s*/\s*[0o6]|%[o0])", r"\1%", text)
        return text

    @staticmethod
    def _p_mass(text: str) -> int | None:
        """A mass: a whole number, written 12345 or 12,345 (a lone digit after a point is the pointer beside it)."""
        for tok in re.findall(r"\d[\d.,]*", text.replace("O", "0")):
            tok = tok.rstrip(".,")
            if re.fullmatch(r"\d{1,3}(?:[.,]?\d{3})+|\d{1,7}", tok):  # a separator may get lost
                v = int(re.sub(r"\D", "", tok))
                return v if 0 < v < 10_000_000 else None
            if re.fullmatch(r"\d{1,7}[.,]\d", tok):
                return int(re.split(r"[.,]", tok)[0]) or None
        return None

    @staticmethod
    def _p_res(text: str) -> int | None:
        """A resistance: 0 to 100 percent."""
        m = re.search(r"(?<![\d.,])(\d{1,3})\s*%", text) or re.fullmatch(r"\s*(\d{1,3})\s*", text)
        return int(m.group(1)) if m and int(m.group(1)) <= 100 else None

    @staticmethod
    def _p_inst(text: str) -> float | None:
        """An instability: the last plain number on its row (a laser's +10% can stand before it)."""
        nums = [n for n in re.finditer(r"(?<![\d.,])\d{1,5}(?:[.,]\d{1,3})?(?![\d.,])", text)
                if not text[n.end():].lstrip().startswith("%")]
        return float(nums[-1].group(0).replace(",", ".")) if nums else None

    @staticmethod
    def _letters(s: str) -> str:
        s = s.upper().replace("Ä", "A").replace("Ö", "O").replace("Ü", "U")
        return re.sub(r"[^A-Z]", "", s)

    @classmethod
    def _like(cls, text: str, wanted: tuple[str, ...]) -> bool:
        import difflib
        s = cls._letters(text)
        if len(s) < 4:
            return False
        for w in wanted:
            if s == w or (len(w) >= 8 and difflib.SequenceMatcher(None, s, w).ratio() >= .8):
                return True
        return False

    def _labels(self, words: list[dict]) -> tuple | None:
        """MASS, RESISTANCE, INSTABILITY: one under the other, lined up on the left, evenly spaced."""
        for w in words:
            w["cy"] = w["y"] + w["h"] / 2
        labels = {}
        for key, wanted in self.LABELS.items():
            found = [w for w in words if self._like(re.sub(r"[\d.,:%]+$", "", w["t"]), wanted)]
            if found:
                labels[key] = found
        if "mass" not in labels and "res" in labels and "inst" in labels:
            # the short word went missing, as small letters do: its place follows from the other two
            labels["mass"] = []
            for a in labels["res"]:
                for b in labels["inst"]:
                    d = b["cy"] - a["cy"]
                    if a["h"] * 1.2 < d < a["h"] * 4 and abs(a["x"] - b["x"]) < a["h"] and a["cy"] - d > 0:
                        labels["mass"].append({"t": "MASS", "x": a["x"], "y": a["y"] - d, "w": a["h"] * 3.4, "h": a["h"], "cy": a["cy"] - d})
        if len(labels) < 3:
            return None
        best = None
        for m in labels["mass"]:
            for r in labels["res"]:
                for i in labels["inst"]:
                    lh = max(m["h"], r["h"], i["h"])
                    d1, d2 = r["cy"] - m["cy"], i["cy"] - r["cy"]
                    if not (lh * .8 < d1 < lh * 6 and lh * .8 < d2 < lh * 6 and abs(d1 - d2) < max(d1, d2) * .5):
                        continue
                    if max(m["x"], r["x"], i["x"]) - min(m["x"], r["x"], i["x"]) > lh * 3:
                        continue
                    if best is None or d1 + d2 < best[3]:
                        best = (m, r, i, d1 + d2)
        return best

    # The HUD floats in front of whatever is behind it. Over sunlit rock a plain brightness cut keeps the rock's
    # texture, and the OCR then finds nothing. So everything wider than a pen stroke is taken away first.
    @staticmethod
    def _strokes(img, lh: float, chan: str = "rg"):
        """Only what is thin and brighter than its surroundings (letters), as a grey picture."""
        from PIL import Image, ImageChops, ImageFilter
        r, g, _ = img.convert("RGB").split()
        lum = g if chan == "g" else Image.blend(r, g, .5) if chan == "rg" else img.convert("L")
        n = max(5, int(lh * .65) | 1)
        return ImageChops.subtract(lum, lum.filter(ImageFilter.MinFilter(n)).filter(ImageFilter.MaxFilter(n)))

    @staticmethod
    def _stretch(g, lo: float, hi: float):
        k = 255 / max(1.0, hi - lo)
        return g.point(lambda v: max(0, min(255, int((v - lo) * k))))

    @classmethod
    def _flat(cls, img, lh: float, ink: float):
        """The picture with its background taken away; ink: how bright the panel's own letters are in _strokes."""
        from PIL import Image
        g = cls._stretch(cls._strokes(img, lh), ink * .3, ink * .8)
        return Image.merge("RGB", (g, g, g))

    @classmethod
    def _ink(cls, img, label: dict, lh: float) -> float:
        box = (int(label["x"]), int(label["y"]), int(label["x"] + label["w"]) + 1, int(label["y"] + label["h"]) + 1)
        v = sorted(cls._strokes(img.crop(box), lh).tobytes())
        return max(40.0, v[int(len(v) * .9)] if v else 40.0)

    DIGITS = str.maketrans("BSsOoIl|\u00d8\u00f8", "8550011100")

    def _read(self, img, win_h: int, box: tuple, lh: float, parse, label: dict | None = None):
        """One block of text without its background, read a few ways until two agree: (value, text) or (None, text).

        The OCR drops short lone words like "54%". Behind its label, and written three times, it reads them."""
        from collections import Counter
        from PIL import Image, ImageOps

        def cut(b, chan):
            crop = img.crop((max(0, int(b[0])), max(0, int(b[1])), min(img.width, int(b[2]) + 1), min(img.height, int(b[3]) + 1)))
            g = self._strokes(crop, lh, chan)
            v = sorted(g.tobytes())
            top, lo = v[int(len(v) * .93)], v[int(len(v) * .55)]
            return self._stretch(g, lo + (top - lo) * .25, lo + (top - lo) * 1.05)

        y0, y1 = box[1], box[3]
        val = (box[0] - lh * .3, y0, box[2] + lh * .3, y1)
        times = 3 if box[2] - box[0] < lh * 6 else 1
        votes: Counter = Counter()
        texts: dict = {}
        first = ""
        for chan, k in (("g", 3), ("rg", 2), ("g", 2), ("L", 2), ("rg", 3), ("L", 3), ("g", 4)):
            k *= 14 / max(1.0, lh)
            parts = [cut(val, chan)] * times
            if label:
                parts.insert(0, cut((label["x"] - 2, y0, label["x"] + label["w"] + lh * .4, y1), chan))
            pad = int(lh * .45)
            row = Image.new("L", (sum(p.width + 2 for p in parts) + 2 * pad, parts[0].height + 2 * pad), 0)
            x = pad
            for p in parts:
                row.paste(p, (x, pad))
                x += p.width + 2
            row = ImageOps.invert(row.resize((max(1, int(row.width * k)), max(1, int(row.height * k))), Image.LANCZOS))
            text = " ".join(w["t"] for line in self._ocr_gray(row) for w in line)
            if label:  # the label's own word goes; what is left are the readings
                text = " ".join(t for t in text.split() if len(self._letters(t)) < 4)
            text = re.sub(r"(\d)\s*[\u2022\u00b7]\s*(?=\d)", r"\1.", self._tidy(text.replace("\u00d8", "0").replace("\u00f8", "0")))
            first = first or text
            if times == 1:
                got = [parse(self._fix(text))]
            else:
                got = [parse(t.translate(self.DIGITS) if re.fullmatch(r"[\dBSsOoIl|.,%+\-*'\"]+", t) else t) for t in text.split()]
            got = [v for v in got if v is not None]
            if not got:
                continue
            v = Counter(got).most_common(1)[0][0]
            votes[v] += 1
            texts.setdefault(v, text)
            top = votes.most_common(2)
            if top[0][1] - (top[1][1] if len(top) > 1 else 0) >= 3:
                break
        self._votes = dict(votes)
        top = votes.most_common(2)
        if top and (len(top) == 1 or top[0][1] > top[1][1]):
            return top[0][0], texts[top[0][0]]
        return None, first

    def _digits(self, img, box: tuple, lh: float, chan: str) -> tuple[str, float]:
        """One number in the HUD's own font: (text, how badly it fits); see hud_digits.py."""
        import hud_digits
        m = int(lh * .4)
        c = img.crop((max(0, int(box[0]) - m), max(0, int(box[1])), min(img.width, int(box[2]) + m), min(img.height, int(box[3]))))
        if lh < 12.4:  # a small window: enlarged to the size the samples have, read with those for small letters
            from PIL import Image
            f = 14 / lh
            c = c.resize((max(1, round(c.width * f)), max(1, round(c.height * f))), Image.LANCZOS)
            m, lh, chan = int(m * f), 14.0, chan + "-"
        g = self._strokes(c, lh, chan[0])
        v = sorted(g.tobytes())
        top, lo = v[int(len(v) * .95)], v[int(len(v) * .5)]
        g = self._stretch(g, lo + (top - lo) * .12, lo + (top - lo))
        w, h = g.size
        px = g.tobytes()
        # the tallest run of rows with ink in them is the number
        rows = [sum(1 for v in px[y * w + m:(y + 1) * w - m] if v > 120) >= max(1, (w - 2 * m) * .1) for y in range(h)] + [False]
        a = b = 0
        start = None
        for y, on in enumerate(rows):
            if on and start is None:
                start = y
            elif not on and start is not None:
                if y - start > b - a:
                    a, b = start, y
                start = None
        if lh * .75 <= b - a <= lh * 1.15:
            tries = [(a + i, b - a + j) for i, j in ((0, 0), (-1, 1), (0, 1), (1, -1), (0, -1))]
        else:  # something else sticks to it: it stands in the middle of its row
            cap = max(5, round(lh * .93))
            tries = [(round((h - cap) / 2) + i, cap) for i in (-2, -1, 0, 1, 2)]
        best = ("", 9.0)
        for y, tall in tries:
            if y >= 0 and tall > 4 and y + tall <= h:
                got = hud_digits.match(hud_digits.columns(g, y, tall), chan)
                if got[1] < best[1]:
                    best = got
        return best

    def _modifier(self, img, win_h: int, box: tuple, lh: float, label: dict | None = None) -> float | None:
        self._votes = {}
        v = self._read(img, win_h, box, lh, self._p_mod, label)[0]
        return v if v and self._votes.get(v, 0) >= 2 else None

    def _number(self, img, win_h: int, box: tuple, lh: float, parse, label: dict):
        """A value of the panel: the HUD font's own reader and Windows' text recognition vote. (value, text)."""
        from collections import Counter
        percent = parse == self._p_res
        votes: Counter = Counter()
        text = ""
        for chan in ("g", "L"):
            t, bad = self._digits(img, box, lh, chan)
            text = text or t
            v = parse(t) if bad < .34 and t.count("%") == percent else None
            if v is not None:
                votes[v] += 2.5 if bad < .2 else 1.5
        self._votes = {}
        _, t = self._read(img, win_h, box, lh, parse, label)
        own = [str(v) for v in votes]
        for v, n in self._votes.items():
            # Windows drops digits (8004 -> 4, 3.08 -> 3.0): a piece of what the font reader saw is no other opinion
            piece = str(v)[:-2] if str(v).endswith(".0") else str(v)
            if v not in votes and any(len(o) > len(piece) and (o.startswith(piece) or o.endswith(piece)) for o in own):
                continue
            votes[v] += min(n, 3) * .8
        top = votes.most_common(2)
        if top and top[0][1] >= 1.5 and (len(top) == 1 or top[0][1] > top[1][1]):
            return top[0][0], str(top[0][0])
        return None, text or t

    NO_ROCK = "leer"

    @classmethod
    def _p_mass_or_none(cls, text: str):
        """A mass, or NO_ROCK for the 0.00 the panel shows while it has no rock in its sights."""
        if re.fullmatch(r"\D?[0-9OoCceEQ][.,][0-9OoCceEQz][0-9OoCceEQnt]", text) and sum(c in "123456789" for c in text) <= 1:
            return cls.NO_ROCK
        return cls._p_mass(text)

    @staticmethod
    def _lum(img, box):
        """The brightest channel of a part of the picture (text of any colour is bright)."""
        from PIL import ImageChops
        r, g, b = img.crop(tuple(int(v) for v in box)).convert("RGB").split()
        return ImageChops.lighter(ImageChops.lighter(r, g), b)

    def _cells(self, img, y0: float, y1: float, x0: float, x1: float, gap: float) -> list[tuple[int, int]]:
        """Blocks of text on one row, split where there is a wide gap: (left, right) in the picture."""
        x0, x1 = max(0, int(x0)), min(img.width, int(x1))
        y0, y1 = max(0, int(y0)), min(img.height, int(y1))
        if x1 - x0 < 2 or y1 - y0 < 2:
            return []
        lum = self._lum(img, (x0, y0, x1, y1))
        w, h = lum.size
        px = lum.tobytes()
        out, start, last = [], None, None
        for x in range(w):
            if any(px[y * w + x] > 150 for y in range(h)):
                if start is None:
                    start = x
                elif x - last > gap:
                    out.append((x0 + start, x0 + last + 1))
                    start = x
                last = x
        if start is not None:
            out.append((x0 + start, x0 + last + 1))
        return out

    def _bands(self, img, x0: float, x1: float, y0: float, y1: float, lh: float) -> list[tuple[int, int]]:
        """Lines of text in a part of the picture: (top, bottom)."""
        x0, x1 = max(0, int(x0)), min(img.width, int(x1))
        y0, y1 = max(0, int(y0)), min(img.height, int(y1))
        if x1 - x0 < 2 or y1 - y0 < 2:
            return []
        lum = self._lum(img, (x0, y0, x1, y1))
        w, h = lum.size
        px = lum.tobytes()
        out, start = [], None
        for y in range(h + 1):
            n = sum(1 for v in px[y * w:(y + 1) * w] if v > 150) if y < h else 0
            if n >= 2 and start is None:
                start = y
            elif n < 2 and start is not None:
                if lh * .45 <= y - start <= lh * 2.2:
                    out.append((y0 + start, y0 + y))
                start = None
        return out

    @staticmethod
    def _fix(text: str) -> str:
        """Usual slips in numbers: 41.5B% -> 41.58%, 1 s.2S -> 15.25, 58.410/0 -> 58.41%, BB6 -> 886."""
        text = ScanReader._tidy(text.replace("\ufffd", ""))
        def num(m):
            t = m.group(0)
            if sum(c.isdigit() for c in t) * 2 < len(t.replace(".", "").replace(",", "")):
                return t  # a word, not a number
            return t.translate(str.maketrans("BSsOoIl|\u00d8\u00f8", "8550011100"))
        text = re.sub(r"(?<![A-Za-z])[\dBSsOoIl|\u00d8\u00f8][\dBSsOoIl|\u00d8\u00f8.,]*(?![A-Za-z])", num, text)
        return re.sub(r"(\d)\s+(?=[.,]\d)|(?<=\d[.,])\s+(?=\d)", r"\1", text).strip()

    def _cell(self, img, win_h: int, box: tuple, lh: float, parse=None):
        """Read one block of text alone, a few ways, until two readings agree; (value, text) or (None, "")."""
        from collections import Counter
        from PIL import Image
        x0, y0, x1, y1 = box
        crop = img.crop((max(0, int(x0) - 2), max(0, int(y0) - 3), min(img.width, int(x1) + 2), min(img.height, int(y1) + 3)))
        pad = max(4, int(lh))
        bg = Image.new("RGB", (crop.width + 2 * pad, crop.height + 2 * pad), (16, 22, 18))
        bg.paste(crop, (pad, pad))
        k = 14 / max(1.0, lh)
        votes: Counter = Counter()
        seen: dict = {}
        for keep, scale, soft in (("gray", 4 * k, True), ("gray", 6 * k, True), ("white", 3 * k, True),
                                  ("gray", 3 * k, False), ("bright", 4 * k, True), ("gray", 2 * k, True),
                                  ("white", 4 * k, True), ("gray", 8 * k, True), ("bright", 6 * k, True), ("gray", 5 * k, False)):
            text = self._fix(" ".join(w["t"] for line in self._words(bg, win_h, keep, max(1.0, scale), soft) for w in line))
            if not text:
                continue
            value = parse(text) if parse else text
            if value is None:
                continue
            votes[value] += 1
            seen.setdefault(value, text)
            if votes[value] >= 2:
                break
        if not votes:
            return None, ""
        value = votes.most_common(1)[0][0]
        return value, seen[value]

    @staticmethod
    def _p_mod(text: str) -> float | None:
        """A laser modifier like +24% (the plus sign often comes out as 4, 0 or *)."""
        m = re.fullmatch(r"\s*([+\-\u2212\u2013*'\"]|[40](?=\d{2}\s*%))?\s*(\d{1,3}(?:[.,]\d)?)\s*%\s*", text)
        if not m:
            return None
        v = float(m.group(2).replace(",", "."))
        return -v if m.group(1) in ("-", "\u2212", "\u2013") else v if v <= 300 else None

    def _column(self, img, win_h: int, label: dict, col: float, lh: float, parse, have: bool = False):
        """The row right of a label, block by block: (value in the value column, modifier before it, its words),
        or None when the row has no block in the value column. have: the value is read already (value None then)."""
        y0, y1 = label["cy"] - lh * .75, label["cy"] + lh * .75
        cells = [c for c in self._cells(img, y0, y1, label["x"] + label["w"] + lh * .3, col + lh * 2.5, lh * .7)
                 if c[1] - c[0] >= lh * .6]  # the pointer beside the value is narrow
        if not cells:
            return None
        near = min(cells, key=lambda c: abs(c[1] - col))
        if abs(near[1] - col) > lh * 1.5:
            return None
        value = None if have else self._cell(img, win_h, (near[0], y0, near[1], y1), lh, parse)[0]
        mod = None
        before = [c for c in cells if c[1] <= near[0]]
        if before:
            mod, _ = self._cell(img, win_h, (before[-1][0], y0, before[-1][1], y1), lh, self._p_mod)
        words = [{"t": "", "x": near[0], "y": y0, "w": near[1] - near[0], "h": y1 - y0}]
        return value, mod, words

    def _row(self, img, win_h: int, label: dict, lh: float, ink: float, parse, col: float | None = None):
        """The row right of a label, without its background: (value, modifier before it, value's box, text), or None.
        col: where the value column ends; without it the row's last block counts."""
        y0, y1 = label["cy"] - lh * .85, label["cy"] + lh * .85
        x0 = int(label["x"] + label["w"] + lh * .5)
        x1 = min(img.width, int(col + lh * .8 if col else x0 + lh * 24))
        if x1 - x0 < lh:
            return None
        flat = self._flat(img.crop((x0, max(0, int(y0)), x1, min(img.height, int(y1)))), lh, ink)
        cells = []
        for a, b in self._cells(flat, 0, flat.height, 0, flat.width, lh * .7):
            tall = [y for y in range(flat.height) if max(flat.crop((a, y, b, y + 1)).getchannel(0).tobytes()) > 150]
            if b - a >= lh * .45 and tall and lh * .55 <= tall[-1] - tall[0] + 1:
                cells.append((x0 + a, x0 + b))
        if col:
            cells = [c for c in cells if c[1] <= col + lh * .8]
        text = ""
        value = box = None
        for c in [c for c in reversed(cells) if lh * .6 <= c[1] - c[0] <= lh * 8]:  # from the right
            if col and abs(c[1] - col) > lh * 1.2:  # without col a block of the rock's texture may stand there
                break
            box = (c[0], y0, c[1], y1)
            value, t = self._number(img, win_h, box, lh, parse, label)
            text = text or t
            if value is not None or col:
                break
        if col is None:
            return (value, None, box, text) if value is not None else (None, None, None, text)
        if value is None:  # texture grown into the number: look at the spot where it must be
            box = (col - lh * 3.5, y0, col, y1)
            value, t = self._number(img, win_h, box, lh, parse, label)
            text = text or t
        if value is None:
            return None, None, None, text
        mod = None  # the laser's modifier, in smaller letters before the value
        for c in reversed(cells):
            if c[1] < box[0] and lh * 1.2 <= c[1] - c[0] <= lh * 5:
                mod = self._modifier(img, win_h, (c[0], y0, c[1], y1), lh)
                break
        if mod is None:
            mod = self._modifier(img, win_h, (col - lh * 8, y0, col - lh * 4.7, y1), lh, label)
        return value, mod, box, text

    # the bar under the three rows: how hard the rock is to break with the laser in use (0 easy .. 4 impossible)
    LEVELS = {"EASY": 0, "EINFACH": 0, "LEICHT": 0, "MEDIUM": 1, "MITTEL": 1, "HARD": 2, "SCHWER": 2,
              "EXTREME": 3, "EXTREM": 3, "IMPOSSIBLE": 4, "UNMOGLICH": 4}

    # ore names as the scan panel writes them, to straighten out what the OCR makes of them
    MINERALS = ("AGRICIUM", "ALUMINUM", "ALUMINIUM", "APHORITE", "ASLARITE", "BERYL", "BEXALITE", "BORASE", "CARINITE",
                "COPPER", "CORUNDUM", "DIAMOND", "DOLIVINE", "FEYNMALINE", "GOLD", "HADANITE", "HEPHAESTANITE", "ICE",
                "INERT MATERIALS", "IRON", "JACLIUM", "JANALITE", "LARANITE", "LINDINIUM", "OURATITE", "QUANTAINIUM",
                "QUARTZ", "RICCITE", "SADARYX", "SALDYNIUM", "SAVRILIUM", "SILICON", "STILERON", "TARANITE", "TIN",
                "TITANIUM", "TORITE", "TUNGSTEN")

    @classmethod
    def _mineral(cls, text: str) -> str | None:
        import difflib
        m = re.match(r"\s*([A-Za-z][A-Za-z .'\-]*?)\s*(?:[(\[{]\s*([A-Za-z!|]{2,5})\W*)?$", text or "")
        if not m:
            return None
        base = re.sub(r"[^A-Z ]", "", m.group(1).upper()).strip()
        hit = difflib.get_close_matches(base, cls.MINERALS, 1, .7) or \
            difflib.get_close_matches(base.replace(" ", ""), [x.replace(" ", "") for x in cls.MINERALS], 1, .7)
        if not hit:
            return None
        name = next(x for x in cls.MINERALS if x.replace(" ", "") == hit[0].replace(" ", "")).title()
        if m.group(2):
            tag = difflib.get_close_matches(m.group(2).upper(), ("RAW", "ORE", "GEM"), 1, .3)
            if tag:
                name += f" ({tag[0]})"
        return name

    def _plausible(self, text: str) -> str | None:
        """Text worth keeping under the panel: numbers, an ore's name, or one of the headings."""
        import difflib
        if re.search(r"\d", text) or self._mineral(text):
            return text
        word = self._letters(text)
        if self._like(word, self.COMPS) or difflib.get_close_matches(word, list(self.LEVELS) + ["CARGO", "FRACHT", "LADUNG"], 1, .75) \
                or re.fullmatch(r"\s*S\s*[CG]\s*U\s*", text, re.I):
            return text
        return None

    def _below(self, win: tuple[int, int, int, int]) -> dict | None:
        """What some HUDs show under the three rows: the composition with each part's quality and the deposit's
        SCU, and the cargo hold (used / capacity, and its contents with quality). Slow: read now and then."""
        g = self._geo
        if not g:
            return None
        img, _, _ = self._grab(win, (max(0, g["x0"]), max(0, g["y0"]), min(1, g["x1"]), min(1, g["y1"])))
        try:
            lh, H = g["lh"], g["H"]
            import difflib
            comp, items, scu, hold, diff = [], [], None, None, None
            part = None
            flat = self._flat(img, lh, g["ink"])
            for y0, y1 in self._bands(flat, 0, img.width, 0, img.height, lh):
                cells = self._cells(flat, y0, y1, 0, img.width, lh * .7)
                texts = []
                for a, b in cells:
                    if b - a < lh * .6:
                        continue
                    t = self._read(img, H, (a, y0 - lh * .3, b, y1 + lh * .3), lh, self._plausible)[0]
                    texts.append(t or self._cell(img, H, (a, y0, b, y1), lh, self._plausible)[1])
                line = " ".join(t for t in texts if t).strip()
                if not line:
                    continue
                head = self._letters(line.split(" ")[0])
                if self._like(head, self.COMPS) or self._like(line[:16], self.COMPS):
                    part = "comp"
                    m = re.search(r"(\d+[.,]\d+)\s*S\s*[CG]\s*U", line, re.I)
                    scu = float(m.group(1).replace(",", ".")) if m else scu
                    continue
                if part is None and diff is None:
                    hit = difflib.get_close_matches(self._letters(line), self.LEVELS, 1, .75)
                    if hit:
                        diff = self.LEVELS[hit[0]]
                        continue
                m = re.match(r"\s*(?:CARGO|CARSO|FRACHT|LADUNG|C\w{2}GO)\b\W*(\d+[.,]\d+)\s*/?\s*(\d+[.,]\d+)", line, re.I)
                if m:
                    part = "hold"
                    hold = {"used": float(m.group(1).replace(",", ".")), "cap": float(m.group(2).replace(",", "."))}
                    continue
                if part == "comp":
                    m = re.match(r"\s*(\d{1,3}(?:[.,]\d{1,2})?)\s*%\s*(.+?)\s*(\d{1,4})?\s*$", line) or None
                    if m:
                        name = self._mineral(m.group(2))
                        if name:
                            q = int(m.group(3)) if m.group(3) and int(m.group(3)) <= 1000 else None
                            comp.append({"name": name, "pct": float(m.group(1).replace(",", ".")), "q": q})
                elif part == "hold":
                    m = re.match(r"\s*(\d{1,4}[.,]\d{1,2})\s*(?:S\s*[CG]\s*U)?\s*(.+?)\s*(\d{1,4})?\s*$", line, re.I)
                    if m:
                        name = self._mineral(m.group(2))
                        if name:
                            q = int(m.group(3)) if m.group(3) and int(m.group(3)) <= 1000 else None
                            items.append({"scu": float(m.group(1).replace(",", ".")), "name": name, "q": q})
            if not comp and not hold and not diff:
                return None
            if hold:
                hold["items"] = items[:12]
            return {"comp": comp[:8], "scu": scu, "hold": hold, "diff": diff}
        finally:
            del img

    def _rock(self, win: tuple[int, int, int, int], box: tuple[float, float, float, float]) -> tuple[dict, tuple] | None:
        """Read the SCAN RESULTS panel in one part of the window: the rock, and where the panel is (fractions)."""
        img, (ox, oy), (W, H) = self._grab(win, box)
        try:
            # bright text first; HUDs drawn in one colour on a lit background (Drake amber) read better in grey
            best = None
            for keep, soft in (("strokes", False), ("bright", False), ("gray", False), ("gray", True)):
                words = [w for line in self._words(img, H, keep, None, soft) for w in line]
                best = self._labels(words)
                if best:
                    break
            if best is None:
                self.rock_why = "kein Scan-Ergebnis-Feld"
                return None
            m, r, i, _ = best
            lh = max(m["h"], r["h"], i["h"])

            def row(label: dict, parse) -> tuple[object, str, list[dict]]:
                """The number right of the label on its row: (value or None, text read, its words)."""
                tail = re.search(r"[\d][\d.,%]*$", label["t"])  # digits the OCR glued onto the label
                right = [w for w in words if w is not label and abs(w["cy"] - label["cy"]) < lh * .6
                         and w["x"] > label["x"] + label["w"] * .8 and w["x"] - (label["x"] + label["w"]) < lh * 25]
                right.sort(key=lambda w: w["x"])
                text = self._tidy(" ".join(([tail.group(0)] if tail else []) + [w["t"] for w in right]))
                value = parse(text)
                if value is not None:
                    return value, text, right
                # the OCR missed it among everything else (short lone numbers like "45%" often go):
                # read that row alone, larger, a few ways, until one gives a proper number
                x0 = label["x"] + label["w"] + lh * .3
                y0 = max(0, label["cy"] - lh * 1.6)
                y1 = min(img.height, label["cy"] + lh * 1.6)
                strip = img.crop((int(x0), int(y0), int(min(img.width, x0 + lh * 25)), int(y1)))
                k = 14 / max(1, lh)  # the letters' height sets the scale
                for keep, scale, soft in (("bright", 2 * k, True), ("bright", 2 * k, False), ("bright", 3 * k, True), ("bright", 4 * k, False),
                                          ("bright", 6 * k, False), ("bright", 4 * k, True), ("bright", 1.5 * k, True),
                                          ("gray", 4 * k, True), ("gray", 2 * k, False)):
                    got = [{**w, "x": w["x"] + x0, "y": w["y"] + y0}
                           for line in self._words(strip, H, keep, max(1.0, scale), soft) for w in line]
                    t2 = self._tidy(" ".join(w["t"] for w in got))
                    value = parse(t2)
                    if value is not None:
                        return value, t2, got
                    text = text or t2
                return None, text, right

            ink = self._ink(img, r, lh)
            clean = self._row(img, H, m, lh, ink, self._p_mass_or_none)
            pitch = (i["cy"] - m["cy"]) / 2  # the rows' distance measures the panel, however large it is drawn
            if not clean or clean[0] is None:  # its edge drowned in the rock's texture: where the column ends on this panel
                c = min(img.width, m["x"] + self._reach * pitch)
                box = (c - lh * 3.5, m["cy"] - lh * .85, c, m["cy"] + lh * .85)
                v, t = self._number(img, H, box, lh, self._p_mass_or_none, m)
                clean = (v, None, box, t)
            elif clean[0] != self.NO_ROCK:
                self._reach = (clean[2][2] - m["x"]) / pitch
            if clean and clean[0] == self.NO_ROCK:
                self.rock_why = "kein Stein im Visier"
                return None, self._panel_box(m, i, lh, ox, oy, W, H)
            if clean and clean[0] is not None:
                mass, mass_t = clean[0], clean[3]
                mass_w = [{"t": str(mass), "x": clean[2][0], "y": clean[2][1], "w": clean[2][2] - clean[2][0], "h": lh}]
            else:
                mass, mass_t, mass_w = row(m, self._p_mass)
            if mass is None:
                self.rock_why = f"Feld gesehen, Masse nicht gelesen ({mass_t[:20]!r})"
                return None
            edge = mass_w[0]["x"] + mass_w[0]["w"] if clean and clean[0] is not None else None
            clean_r = self._row(img, H, r, lh, ink, self._p_res, edge) if edge else None
            clean_i = self._row(img, H, i, lh, ink, self._p_inst, edge) if edge else None
            clean_r = clean_r if clean_r and clean_r[0] is not None else None
            clean_i = clean_i if clean_i and clean_i[0] is not None else None

            def boxed(c) -> tuple:
                return c[0], c[3], [{"t": str(c[0]), "x": c[2][0], "y": c[2][1], "w": c[2][2] - c[2][0], "h": c[2][3] - c[2][1]}]
            res, res_t, res_w = boxed(clean_r) if clean_r else row(r, self._p_res)
            inst, _, inst_w = boxed(clean_i) if clean_i else row(i, self._p_inst)
            # the value column: the mass's right edge. Some HUDs put the laser's modifier ("+24%") in front of
            # the value and a pointer behind it; the OCR then often misses the short value itself.
            digits = [w for w in mass_w if re.search(r"\d", w["t"])]
            col = max(w["x"] + w["w"] for w in digits) if digits else None
            res_mod = inst_mod = None
            if col is not None:
                def aligned(value, ws) -> bool:
                    """Read at once, and its last block ends in the value column (not just a modifier read)."""
                    nums = [w for w in ws if re.search(r"\d", w["t"])]
                    return value is not None and bool(nums) and abs(max(w["x"] + w["w"] for w in nums) - col) <= lh * 1.5
                got_r = clean_r[:2] + (res_w,) if clean_r else self._column(img, H, r, col, lh, self._p_res, aligned(res, res_w))
                if got_r:
                    if got_r[0] is not None:
                        res, res_w = got_r[0], got_r[2]
                    res_mod = got_r[1]
                elif res is not None and not aligned(res, res_w):
                    res = None  # a number, but not in the value column
                got_i = clean_i[:2] + (inst_w,) if clean_i else self._column(img, H, i, col, lh, self._p_inst, aligned(inst, inst_w))
                if got_i:
                    if got_i[0] is not None:
                        inst = got_i[0]
                    inst_mod = got_i[1]
            if res is None:
                self.rock_why = f"Feld gesehen, Widerstand nicht gelesen ({res_t[:20]!r})"
                return None

            # the resistance's colour: red = the laser makes it worse, green = better, white = the rock's own
            side = 0
            if res_w:
                xs0 = min(w["x"] for w in res_w); xs1 = max(w["x"] + w["w"] for w in res_w)
                ys0 = min(w["y"] for w in res_w); ys1 = max(w["y"] + w["h"] for w in res_w)
                crop = img.convert("RGB").crop((int(xs0), int(ys0), int(xs1) + 1, int(ys1) + 1))
                lit = [p for p in crop.getdata() if max(p) > 150]
                if len(lit) >= 8:
                    tint = sum(p[0] - p[1] for p in lit) / len(lit)
                    side = 1 if tint > 110 else -1 if tint < -45 else 0  # orange is only the HUD's own colour
            if res_mod:  # the modifier says it outright
                side = 1 if res_mod > 0 else -1

            # rows of text, to find the rock's name (above MASS) and what it is made of (under INSTABILITY)
            rows: list[list[dict]] = []
            for w in sorted(words, key=lambda w: w["cy"]):
                if rows and abs(rows[-1][0]["cy"] - w["cy"]) < lh * .5:
                    rows[-1].append(w)
                else:
                    rows.append([w])
            left, span = min(m["x"], r["x"], i["x"]), lh * 30
            name = ""
            title = None
            line = self._flat(img.crop((max(0, int(left - lh)), max(0, int(m["cy"] - lh * 3.2)), min(img.width, int(left + lh * 19)),
                                        max(1, int(m["cy"] - lh * 1.1)))), lh, ink)
            seen_name = self._mineral(" ".join(w["t"] for ln in self._words(line, H, "gray", None, True) for w in ln))
            for rw in rows:
                if m["cy"] - lh * 5 < rw[0]["cy"] < m["cy"] - lh * .7:
                    near = sorted((w for w in rw if left - lh * 3 < w["x"] < left + span), key=lambda w: w["x"])
                    t = " ".join(w["t"] for w in near).strip()
                    if self._like(t, self.TITLES):
                        title = near
                    elif len(self._letters(t)) >= 3 and not re.search(r"\d", t):
                        name = t[:40]  # the line nearest MASS wins
            name = seen_name or name
            comp = []
            for rw in rows:
                if not (i["cy"] + lh * .7 < rw[0]["cy"] < i["cy"] + lh * 20):
                    continue
                near = sorted((w for w in rw if left - lh * 3 < w["x"] < left + span), key=lambda w: w["x"])
                t = self._tidy(" ".join(w["t"] for w in near))
                cm = re.match(r"\s*([A-Za-zÄÖÜäöüß()'\- ]{3,}?)\s*:?\s*(\d{1,3}(?:[.,]\d{1,2})?)\s*%", t)
                if cm and not self._like(cm.group(1), self.COMPS):
                    comp.append({"name": cm.group(1).strip()[:30], "pct": float(cm.group(2).replace(",", "."))})
                if len(comp) >= 8:
                    break

            # where the panel is, in the window
            px0 = left - lh * 2
            py0 = (title[0]["y"] if title else m["y"] - lh * 3) - lh
            px1 = max([w["x"] + w["w"] for w in mass_w + res_w] + [m["x"] + m["w"] * 3]) + lh * 2
            py1 = i["y"] + lh * 14
            panel = (max(0, (ox + px0) / W), max(0, (oy + py0) / H), min(1, (ox + px1) / W), min(1, (oy + py1) / H))
            rock = {"mass": mass, "res": res, "inst": inst, "side": side, "name": name, "comp": comp,
                    "res_mod": res_mod, "inst_mod": inst_mod}
            # for the slower read of what is under the three rows (composition, cargo)
            self._geo = {"x0": (ox + left - lh * 1.5) / W, "x1": (ox + (col or left + lh * 18) + lh * 2) / W,
                         "y0": (oy + i["y"] + i["h"] + lh * .3) / H, "y1": (oy + i["cy"] + lh * 40) / H, "lh": lh, "H": H, "ink": ink}
            self.rock_why = ""
            return rock, panel
        finally:
            del img

    @staticmethod
    def _panel_box(m: dict, i: dict, lh: float, ox: int, oy: int, W: int, H: int) -> tuple:
        """Where the panel is, from its labels alone (fractions of the window)."""
        x = min(m["x"], i["x"])
        return (max(0, (ox + x - lh * 2) / W), max(0, (oy + m["y"] - lh * 6) / H),
                min(1, (ox + x + lh * 22) / W), min(1, (oy + i["y"] + lh * 14) / H))

    def _fits_job(self, value: int) -> bool:
        for sig in self.job:
            k = round(value / sig)
            if 1 <= k <= 60 and abs(value - k * sig) <= value * 0.002:
                return True
        return False

    @staticmethod
    def _fits(value: int) -> bool:
        """Whether some ore (or salvage) signature makes this number: n rocks x signature."""
        for ore in SIGNATURES.get().get("ores", []):
            sig = ore.get("signature") or 0
            if sig:
                k = round(value / sig)
                if 1 <= k <= 60 and abs(value - k * sig) <= value * 0.002:
                    return True
        return False

    def _run(self) -> None:
        import ctypes
        try:
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # real pixels, also on scaled screens
        except (AttributeError, OSError):
            pass
        spot, candidate, seen, misses = None, None, 0, 0
        last_mid = last_full = 0.0
        rk = {"panel": None, "at": 0.0, "tries": 0, "misses": 0, "cand": None, "seen": 0}
        while time.time() < self.on_until:
            try:
                hwnd = game_window()
                if not hwnd:
                    self.why = "Spiel läuft nicht"
                elif ctypes.windll.user32.GetForegroundWindow() != hwnd:
                    self.why = "Spielfenster nicht im Vordergrund"
                elif not self.seat:
                    self.why = "nur in einem Fahrzeug"
                else:
                    win = self._client_rect(hwnd)
                    if not win:
                        self.why = "Spielfenster minimiert"
                    else:
                        self.why = "liest"
                        self._rock_step(win, rk, misses)
                        skip = rk["panel"]
                        now, hit = time.time(), None
                        if spot:  # follow it: a small box round where it was
                            cx, cy = spot
                            hit = self._look(win, (max(0, cx - .12), max(0, cy - .08), min(1, cx + .12), min(1, cy + .08)), skip, deep=True)
                        if hit is None and now - last_mid > (0.6 if misses < 30 else 0.9):
                            last_mid = now
                            hit = self._look(win, (.30, .10, .70, .75), skip, deep=True)  # round the crosshair and the cockpit screens
                        if hit is None and now - last_full > (3 if misses < 30 else 6):
                            last_full = now
                            hit = self._look(win, (0, 0, 1, 1), skip)
                        if hit:
                            value, spot = hit
                            misses = 0
                            seen = seen + 1 if value == candidate else 1
                            candidate = value
                            if seen == 2:  # the same twice running
                                self.last = {"value": value, "at": time.time()}
                                self.recent = [self.last, *self.recent][:12]
                            time.sleep(0.3 if seen >= 2 else 0.06)
                            continue
                        misses += 1
                        if misses >= 4:
                            spot, seen = None, 0
                time.sleep(0.25 if self.why == "liest" else 1.0)
            except Exception as err:  # keep going; one bad frame must not stop it
                self.why = f"Fehler: {err.__class__.__name__}"
                time.sleep(2)
        self.why = "aus"

    def _rock_step(self, win: tuple[int, int, int, int], rk: dict, idle: int) -> None:
        """Look for the SCAN RESULTS panel: right of the middle, the whole window every fourth time,
        then follow it. Its numbers count once the mass reads the same twice running."""
        now = time.time()
        if now - rk["at"] < (0.45 if rk["panel"] else 1.5):
            return
        rk["at"] = now
        if rk["panel"]:
            a, b, c, d = rk["panel"]
            w, h = c - a, d - b
            box = (max(0, a - w * .4), max(0, b - h * .3), min(1, c + w * .4), min(1, d + h * .3))
        else:
            rk["tries"] += 1
            box = (0, 0, 1, 1) if rk["tries"] % 4 == 0 else (.45, .10, 1, .90)
        got = self._rock(win, box)
        if got is None:
            rk["misses"] += 1
            if rk["misses"] >= 6:
                rk["panel"], rk["seen"], rk["cand"] = None, 0, None
                if self.rock and self.rock.get("live"):
                    self.rock = {**self.rock, "live": False}  # gone from the screen; the page keeps showing the last one
            return
        rock, rk["panel"] = got
        rk["misses"] = 0
        if rock is None:  # the panel is there, but nothing in its sights
            rk["seen"], rk["cand"] = 0, None
            if self.rock and self.rock.get("live") and now - self.rock["seen"] > 1.2:
                self.rock = {**self.rock, "live": False}
            return
        cur = self.rock
        if cur and rk.get("masses") and now - cur["seen"] < 20 and rock["inst"] is not None and rk["insts"].get(rock["inst"], 0) >= 2:
            # an instability known from this rock: it is still the same one, and the mass most looks agree on is right
            rk["masses"][rock["mass"]] = rk["masses"].get(rock["mass"], 0) + 1
            best = max(rk["masses"], key=rk["masses"].get)
            if best != cur["mass"]:
                self.rock = cur = {**cur, "mass": best}
            rock["mass"] = best
        key = rock["mass"]  # the resistance moves while the laser and its modules work; the mass is the rock's own
        rk["seen"] = rk["seen"] + 1 if key == rk["cand"] else 1
        rk["cand"] = key
        if rk["seen"] >= 2:
            old = self.rock if self.rock and self.rock["mass"] == key else None
            if not old:
                rk["res"], rk["mods"], rk["insts"], rk["masses"] = {}, {}, {}, {key: 2}
            rk["insts"][rock["inst"]] = rk["insts"].get(rock["inst"], 0) + 1
            # every state of the laser gives another resistance; a value never seen on this rock has to come twice
            n = rk["res"][rock["res"]] = rk["res"].get(rock["res"], 0) + 1
            if old and n < 2:
                for k in ("res", "inst", "res_mod", "inst_mod", "side"):
                    rock[k] = old[k]
            else:
                if rock["res_mod"] is not None:
                    rk["mods"][rock["res"]] = (rock["res_mod"], rock["side"])
                elif rock["res"] in rk["mods"]:  # missed this time, but the same resistance had it before
                    rock["res_mod"], rock["side"] = rk["mods"][rock["res"]]
            if old:  # same rock: keep what was read before when this look missed it
                rock["inst"] = rock["inst"] if rock["inst"] is not None else old.get("inst")
                rock["name"] = rock["name"] or old.get("name", "")
                rock["comp"] = rock["comp"] or old.get("comp", [])
            if old:
                for k in ("comp_q", "scu", "diff"):
                    if k in old:
                        rock[k] = old[k]
            # composition with quality, the cargo hold: slower, so for a new rock and every few seconds
            if rk.get("xkey") != key or now - rk.get("xat", 0) > (15 if old and old.get("comp_q") else 6):
                rk["xkey"], rk["xat"] = key, now
                below = self._below(win)
                if below:
                    if below["comp"]:
                        rock["comp_q"] = below["comp"]
                    if below["scu"] is not None:
                        rock["scu"] = below["scu"]
                    if below["diff"] is not None:
                        rock["diff"] = below["diff"]
                    if below["hold"]:
                        self.hold = {**below["hold"], "at": now}
            self.rock = {**rock, "at": old["at"] if old else now, "seen": now, "live": True}


SCAN_READER = ScanReader()


PASS_RE = re.compile(r"^[\x21-\x7e]{1,128}$")  # printable ASCII, as the game allows


class QuietServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64  # the default of 5 refuses connections when PC and tablet load the page together
    restarting = False

    def restart(self) -> None:
        self.restarting = True
        self.shutdown()

    tablet = False  # True for the server that answers the local network (tablet access)
    tls = None      # SSL context: https on the same port as http, told apart by the first byte

    def finish_request(self, request, client_address):
        if self.tls is None:
            super().finish_request(request, client_address)
            return
        # runs in the client's own thread, so a slow or silent client holds up nobody
        import socket
        import ssl
        request.settimeout(15)
        try:
            if request.recv(1, socket.MSG_PEEK) != b"\x16":  # 0x16 = TLS handshake
                super().finish_request(request, client_address)
                return
            secure = self.tls.wrap_socket(request, server_side=True)
        except (ssl.SSLError, OSError):
            return  # certificate not accepted (yet), or the client went away
        try:
            super().finish_request(secure, client_address)
        except ssl.SSLError:
            pass
        finally:
            self.shutdown_request(secure)

    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            return  # browser tab closed or reloaded
        super().handle_error(request, client_address)


def lan_ip() -> str | None:
    """This PC's address in the local network (the one its default route uses). Nothing is sent."""
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # UDP connect only picks the route, no packet leaves
        ip = s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()
    return None if not ip or ip.startswith("127.") or ip == "0.0.0.0" else ip


class Tablet:
    """Tablet access: a second web server on this PC's LAN address, switched on from the dashboard.

    Only devices that opened the link with the key (QR code on the PC) get in: the key is kept as a
    cookie on the tablet. A new key locks out every tablet that has the old one. The setting and the
    key are kept in CONFIG_DIR/tablet.json.
    """

    FILE = "tablet.json"

    def __init__(self) -> None:
        import secrets
        self._lock = threading.Lock()
        self._server: QuietServer | None = None
        self.ip: str | None = None
        self.error = ""
        self.ca = b""       # certificate of our own CA, for the tablet to install
        self.ca_print = ""  # its SHA-256 fingerprint
        self.tls_error = ""
        self.port = 0
        self.handler = None
        data = {}
        try:
            data = json.loads((CONFIG_DIR / self.FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        self.on = bool(data.get("on"))
        self.key = str(data.get("key") or secrets.token_urlsafe(12))

    def _save(self) -> None:
        try:
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            (CONFIG_DIR / self.FILE).write_text(json.dumps({"on": self.on, "key": self.key}), encoding="utf-8")
        except OSError as err:
            print(f"[bridge] Tablet-Einstellung nicht gespeichert: {err}", file=sys.stderr)

    def configure(self, port: int, handler) -> None:
        self.port, self.handler = port, handler
        if self.on:
            with self._lock:
                self._start()

    def _start(self) -> None:
        self.error = ""
        if self._server:
            return
        ip = lan_ip()
        if not ip:
            self.error = "Kein lokales Netzwerk gefunden."
            return
        try:
            server = QuietServer((ip, self.port), self.handler)
        except OSError as err:
            self.error = f"Netzwerk-Port {self.port} nicht verfügbar ({err.strerror or err})."
            return
        server.tablet = True
        try:
            import lan_tls
            server.tls, self.ca, self.ca_print = lan_tls.server_context(ip)
            self.tls_error = ""
        except ImportError:
            self.tls_error = "Python-Paket cryptography fehlt (pip install -r requirements.txt)."
        except Exception as err:  # http still works
            self.tls_error = f"{err.__class__.__name__}: {err}"
        if self.tls_error:
            print(f"[bridge] Kein https für das Tablet: {self.tls_error}", file=sys.stderr)
        self._server, self.ip = server, ip
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print(f"[bridge] Tablet-Zugang an: http://{ip}:{self.port}/ (nur mit Schlüssel aus dem QR-Code)")

    def _stop(self) -> None:
        server, self._server = self._server, None
        if server:
            server.shutdown()
            server.server_close()
            print("[bridge] Tablet-Zugang aus.")

    def set(self, on: bool, new_key: bool = False) -> dict:
        import secrets
        with self._lock:
            if new_key:
                self.key = secrets.token_urlsafe(12)
            self.on = on
            self._save()
            if on:
                self._start()
            else:
                self._stop()
                self.error = ""
        return self.status()

    def link(self) -> str | None:
        return f"http://{self.ip}:{self.port}/?k={self.key}" if self._server and self.ip else None

    def status(self) -> dict:
        link = self.link()
        qr = ""
        if link:
            try:
                import io
                import segno
                buf = io.BytesIO()
                segno.make(link, error="m").save(buf, kind="svg", scale=5, border=3, dark="#000", light="#fff", xmldecl=False)
                qr = buf.getvalue().decode("utf-8")
            except ImportError:
                qr = ""
        return {"on": self.on, "running": bool(self._server), "url": link, "address": f"http://{self.ip}:{self.port}/" if link else None,
                "qr": qr, "error": self.error, "ca": self.ca_print, "tls_error": self.tls_error}

    def key_ok(self, key: str) -> bool:
        import hmac
        return self.on and bool(key) and hmac.compare_digest(key.encode(), self.key.encode())


TABLET = Tablet()


def make_handler(hub: Hub, secret: Secret, actions: "ActionClient", remote_actions: bool):
    # needed before a device has the key, and nothing in them is secret
    public = {"/manifest.webmanifest": "application/manifest+json", "/sw.js": "text/javascript; charset=utf-8",
              "/icon-192.png": "image/png", "/icon-512.png": "image/png", "/icon-maskable-512.png": "image/png"}
    packed: dict[str, tuple[int, bytes, bytes]] = {}  # file -> (mtime, content, gzipped)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"  # keep connections open: a tablet would pay a TLS handshake for every poll
        timeout = 30                   # and drop them when idle, or when a client vanished

        def log_message(self, fmt, *args):  # keep the console quiet
            pass

        def _local(self) -> bool:
            # the PC itself, on the normal (localhost) server
            return not self.server.tablet and self.client_address[0] in ("127.0.0.1", "::1")

        def _tablet_ok(self) -> bool:
            """Requests on the tablet server need the key: from the link once, then from the cookie."""
            if not self.server.tablet:
                return True
            from http.cookies import SimpleCookie
            jar = SimpleCookie()
            try:
                jar.load(self.headers.get("Cookie", ""))
            except Exception:
                pass
            return TABLET.key_ok(jar["sct"].value if "sct" in jar else "")

        def _locked(self) -> None:
            body = ("<!DOCTYPE html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
                    "<body style='font:16px system-ui;background:#0b1620;color:#dde;padding:30px'>"
                    "<h2>SC Telemetrie</h2><p>Kein Zugang. Öffne das Dashboard am PC, schalte dort <b>Tablet</b> ein "
                    "und scanne den QR-Code mit diesem Gerät.</p><p>No access. Scan the QR code shown on the PC.</p>").encode("utf-8")
            self.send_response(HTTPStatus.FORBIDDEN)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")  # a POST body may still be unread
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path in public:
                self._file(WEB_DIR / path[1:], public[path])
                return
            if path == "/ca.crt" and self.server.tablet and TABLET.ca:
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/x-x509-ca-cert")
                self.send_header("Content-Disposition", 'attachment; filename="SC-Telemetrie-CA.crt"')
                self.send_header("Content-Length", str(len(TABLET.ca)))
                self.end_headers()
                self.wfile.write(TABLET.ca)
                return
            if self.server.tablet and path in ("/", "/index.html"):
                key = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("k", [""])[0]
                if TABLET.key_ok(key):
                    # first visit from the QR code: serve the page right away and keep the key as a cookie.
                    # Lax, not Strict: a link opened from the camera app counts as coming from outside, and
                    # a Strict cookie would not be sent then. The page removes ?k= from the address itself.
                    self._file(WEB_DIR / "index.html", "text/html; charset=utf-8",
                               cookie=f"sct={TABLET.key}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Lax")
                    return
                if key:
                    print(f"[bridge] Tablet: falscher Schlüssel von {self.client_address[0]}")
            if not self._tablet_ok():
                if path in ("/", "/index.html"):
                    print(f"[bridge] Tablet: Aufruf ohne gültigen Schlüssel von {self.client_address[0]} "
                          f"({'Cookie veraltet' if 'sct=' in self.headers.get('Cookie', '') else 'kein Cookie'})")
                self._locked()
                return
            if path == "/tablet":
                if not self._local():
                    self.send_error(HTTPStatus.FORBIDDEN, "Nur vom eigenen PC aus")
                    return
                self._json(TABLET.status())
                return
            if path == "/events":
                self._events()
            elif path == "/mission":
                self._mission()
            elif path == "/resources":
                self._resources()
            elif path == "/maker-logo":
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                self._json(MAKER_LOGOS.lookup(query.get("maker", [""])[0][:80], query.get("class", [""])[0][:80]))
            elif path == "/vehicle-image":
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                self._json(VEHICLE_IMAGES.lookup(query.get("class", [""])[0][:80], query.get("name", [""])[0][:80]))
            elif path == "/vehicle-power":
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                self._json(VEHICLE_POWER.lookup(query.get("class", [""])[0][:80]))
            elif path == "/mining-gear":
                self._json(MINING_GEAR.get())
            elif path == "/faction-image":
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                self._json(FACTION_IMAGES.lookup(query.get("name", [""])[0][:80]))
            elif path == "/components":
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                size = query.get("size", ["-1"])[0]
                self._json(COMPONENTS.lookup(query.get("type", [""])[0], int(size) if size.isdigit() else -1))
            elif path == "/item-name":
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                self._json(ITEM_NAMES.lookup(query.get("class", [""])[0][:100]))
            elif path == "/scan-ocr":
                self._json(SCAN_READER.status())
            elif path == "/contracts":
                self._json(GAME_LOG.snapshot())
            elif path == "/gear":
                self._json(GAME_LOG.gear_snapshot())
            elif path == "/refinery":
                self._json(REFINERY.get())
            elif path == "/signatures":
                self._json(SIGNATURES.get())
            elif path == "/actions":
                self._json(actions.available())
            elif path in ("/", "/index.html"):
                self._file(WEB_DIR / "index.html", "text/html; charset=utf-8")
            else:
                self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self):
            # a page from elsewhere, open in the same browser, must not switch things here
            origin = self.headers.get("Origin")
            if origin and urllib.parse.urlsplit(origin).netloc.lower() != self.headers.get("Host", "").lower():
                self.send_error(HTTPStatus.FORBIDDEN, "Fremde Herkunft")
                return
            if not self._tablet_ok():
                self._locked()
                return
            if self.path == "/tablet":
                if not self._local():
                    self.send_error(HTTPStatus.FORBIDDEN, "Nur vom eigenen PC aus")
                    return
                try:
                    length = min(int(self.headers.get("Content-Length", 0)), 1024)
                    body = json.loads(self.rfile.read(length) or b"{}")
                except ValueError:
                    body = {}
                self._json(TABLET.set(bool(body.get("on")), bool(body.get("new_key"))))
                return
            if self.path == "/action":
                self._action()
                return
            if self.path == "/update":
                if not self._local():
                    self.send_error(HTTPStatus.FORBIDDEN, "Nur vom eigenen PC aus")
                    return
                result = updater.update(FROZEN, BUNDLE)
                result["restarting"] = bool(result.get("restart") and result.get("supervised"))
                self._json(result)
                if result["restarting"]:
                    threading.Timer(0.7, self.server.restart).start()  # let the answer out first
                return
            if self.path == "/refinery":
                try:
                    length = min(int(self.headers.get("Content-Length", 0)), 2048)
                    body = json.loads(self.rfile.read(length) or b"{}")
                except ValueError:
                    body = {}
                self._json(REFINERY.change(body if isinstance(body, dict) else {}))
                return
            if self.path == "/scan-ocr":
                # the PC, or a tablet with the key (it keeps Auto-Lesen running while the game is in front)
                if not (self._local() or self.server.tablet):
                    self.send_error(HTTPStatus.FORBIDDEN, "Nur vom eigenen PC aus")
                    return
                try:
                    length = min(int(self.headers.get("Content-Length", 0)), 1024)
                    body = json.loads(self.rfile.read(length) or b"{}")
                except ValueError:
                    body = {}
                self._json(SCAN_READER.set(bool(body.get("on")), bool(body.get("seat")), body.get("job")))
                return
            if self.path != "/passphrase":
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            if not self._local():
                self.send_error(HTTPStatus.FORBIDDEN, "Nur vom eigenen PC aus")
                return
            try:
                length = min(int(self.headers.get("Content-Length", 0)), 4096)
                value = json.loads(self.rfile.read(length) or b"{}").get("passphrase", "").strip()
            except (ValueError, AttributeError):
                value = ""
            if not PASS_RE.match(value):
                self.send_error(HTTPStatus.BAD_REQUEST, "Ungueltige Passphrase")
                return
            try:
                CONFIG_DIR.mkdir(parents=True, exist_ok=True)
                PASS_FILE.write_text(value + "\n", encoding="utf-8")
            except OSError as err:
                print(f"[bridge] Passphrase nicht gespeichert: {err}", file=sys.stderr)
            secret.set(value)
            self.send_response(HTTPStatus.NO_CONTENT)
            self.end_headers()

        def _action(self) -> None:
            local = self._local() or self.server.tablet  # a tablet has the key (checked in do_POST)
            if not local and not remote_actions:
                self._json({"ok": False, "status": "FORBIDDEN",
                            "message": "Steuern nur am PC – oder Bridge mit --remote-actions starten."})
                return
            try:
                length = min(int(self.headers.get("Content-Length", 0)), 4096)
                name = str(json.loads(self.rfile.read(length) or b"{}").get("action", ""))
            except (ValueError, AttributeError):
                name = ""
            self._json(actions.trigger(name))

        def _mission(self) -> None:
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            result = MISSIONS.lookup(query.get("id", [""])[0], query.get("title", [""])[0])
            body = json.dumps(result, ensure_ascii=False).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _resources(self) -> None:
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            names = [n for n in query.get("name", []) if n.strip()][:6]
            self._json(RESOURCES.lookup(names, query.get("system", [""])[0]))

        def _json(self, result: dict) -> None:
            body = json.dumps(result, ensure_ascii=False).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _file(self, file: Path, ctype: str, cookie: str | None = None) -> None:
            import gzip
            try:
                mtime = file.stat().st_mtime_ns
                if packed.get(file.name, (0,))[0] != mtime:
                    raw = file.read_bytes()
                    packed[file.name] = (mtime, raw, gzip.compress(raw, 9))
            except OSError:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            _, body, small = packed[file.name]
            tag = f'"{mtime:x}"'
            if not cookie and self.headers.get("If-None-Match") == tag:
                self.send_response(HTTPStatus.NOT_MODIFIED)
                self.send_header("ETag", tag)
                self.end_headers()
                return
            zipped = "gzip" in self.headers.get("Accept-Encoding", "") and not ctype.startswith("image/")
            if zipped:
                body = small
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            if zipped:
                self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding, Cookie")
            self.send_header("Cache-Control", "no-store" if cookie else "no-cache")  # no-cache = ask, 304 if unchanged
            self.send_header("ETag", tag)
            if cookie:
                self.send_header("Set-Cookie", cookie)
                self.send_header("Referrer-Policy", "no-referrer")  # the address still holds the key
            self.end_headers()
            self.wfile.write(body)

        def _events(self) -> None:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")  # no length: the stream ends with the connection
            self.end_headers()
            hz = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("hz", [""])[0]
            gap = 1 / max(1, min(20, int(hz))) if hz.isdigit() else 0.0  # slow devices ask for fewer frames
            last_sent = 0.0
            seen = -1
            last_status = None
            try:
                while self._tablet_ok():  # ends when tablet access is switched off or the key changes
                    if gap:
                        time.sleep(max(0.0, last_sent + gap - time.monotonic()))
                    before, seen = seen, hub.wait(seen, timeout=5)
                    last_sent = time.monotonic()
                    chunks = []
                    missed = hub.missed_events(before, seen) if gap and before >= 0 else []
                    if missed:
                        chunks.append(f"event: game\ndata: {json.dumps(missed)}\n\n")
                    if hub.status_json != last_status:
                        last_status = hub.status_json
                        chunks.append(f"event: status\ndata: {last_status}\n\n")
                    frame = hub.frame_json
                    if frame is not None and seen != before:
                        chunks.append(f"event: frame\ndata: {frame}\n\n")
                    if not chunks:
                        chunks.append("event: ping\ndata: 1\n\n")  # the page notices a dead line by its absence
                    self.wfile.write("".join(chunks).encode("utf-8"))
                    self.wfile.flush()
            except OSError:  # gone, or no longer reading (timeout)
                pass

    return Handler


def read_passphrase(args) -> str | None:
    if args.passphrase:
        return args.passphrase
    if os.environ.get("SC_TELEMETRY_PASSPHRASE"):
        return os.environ["SC_TELEMETRY_PASSPHRASE"]
    if PASS_FILE.exists():
        return PASS_FILE.read_text(encoding="utf-8").strip() or None
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mock", action="store_true", help="mit mock_server.py statt dem Spiel verbinden")
    parser.add_argument("--target", help=f"gRPC-Adresse (Standard {GAME_TARGET})")
    parser.add_argument("--passphrase", help="Passphrase aus den Spieleinstellungen")
    parser.add_argument("--host", default="127.0.0.1",
                        help="HTTP-Adresse; 0.0.0.0 macht das Dashboard im LAN sichtbar (ohne Passwort!)")
    parser.add_argument("--port", type=int, default=8742, help="HTTP-Port (Standard 8742)")
    parser.add_argument("--open", action="store_true", help="Dashboard im Browser öffnen (Standard in der .exe)")
    parser.add_argument("--no-open", action="store_true", help="Browser nicht öffnen")
    parser.add_argument("--remote-actions", action="store_true",
                        help="Schalter auch von anderen Geräten im LAN erlauben (mit --host 0.0.0.0)")
    parser.add_argument("--game-log", help="Pfad zur Game.log von Star Citizen (Standard: automatisch suchen)")
    parser.add_argument("--no-game-log", action="store_true", help="Game.log nicht lesen (keine Auftragsliste)")
    parser.add_argument("--no-focus", action="store_true",
                        help="Spielfenster vor einer Aktion nicht automatisch in den Vordergrund holen")
    args = parser.parse_args()
    open_browser = (args.open or FROZEN) and not args.no_open

    target = args.target or (MOCK_TARGET if args.mock else GAME_TARGET)
    passphrase = MOCK_PASSPHRASE if args.mock and not args.passphrase else read_passphrase(args)
    if not passphrase:
        print("[bridge] Noch keine Passphrase - das Dashboard fragt im Browser danach.")
    secret = Secret(passphrase)
    hub = Hub()

    shown = "localhost" if args.host in ("127.0.0.1", "0.0.0.0") else args.host
    url = f"http://{shown}:{args.port}/"
    try:
        actions = ActionClient(target, secret, focus=not args.no_focus)
        handler = make_handler(hub, secret, actions, args.remote_actions)
        server = QuietServer((args.host, args.port), handler)
    except OSError:
        # port taken - most likely the dashboard is already running: just show it
        print(f"[bridge] Port {args.port} ist belegt - läuft das Dashboard schon? Öffne {url}")
        if open_browser:
            webbrowser.open(url)
        return
    if args.host in ("127.0.0.1", "localhost", "::1"):
        TABLET.configure(args.port, handler)  # with --host 0.0.0.0 the whole network sees it anyway
    threading.Thread(target=stream_loop, args=(hub, target, secret), daemon=True).start()
    if not args.no_game_log:
        if args.game_log:
            GAME_LOG._fixed = Path(args.game_log)
        threading.Thread(target=GAME_LOG.run, daemon=True).start()
    print(f"[bridge] Dashboard: {url}   (Telemetrie von {target})")
    print("[bridge] Dieses Fenster offen lassen; Schließen beendet das Dashboard.")
    if open_browser:
        webbrowser.open(url)
    if args.host == "0.0.0.0":
        print("[bridge] Achtung: im ganzen Netzwerk erreichbar, ohne Anmeldung.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    if server.restarting:
        sys.stdout.flush()
        os._exit(updater.RESTART)  # updater.supervise() starts the new code


if __name__ == "__main__":
    main()
