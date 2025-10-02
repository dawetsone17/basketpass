# app/data/firebase.py
import os, time, datetime
from zoneinfo import ZoneInfo
from dataclasses import dataclass
from typing import Optional, Dict, Any, Tuple

from dotenv import load_dotenv
import firebase_admin
from firebase_admin import credentials, db


TZ = "Europe/Prague"

@dataclass
class Match:
    id: str
    data: Dict[str, Any]

def _now_utc_ms() -> int:
    return int(time.time() * 1000)

def _yyyyMMdd(ts_ms: Optional[int] = None, tz: str = TZ) -> str:
    if ts_ms is None:
        ts_ms = _now_utc_ms()
    dt = datetime.datetime.fromtimestamp(ts_ms/1000, ZoneInfo(tz))
    return dt.strftime("%Y%m%d")

def init():
    import platform

    system = platform.system().lower()
    env_file = None

    # automatická volba env podle OS
    if system == "windows" and os.path.exists("w.env"):
        env_file = "w.env"
    elif system in ("linux", "darwin") and os.path.exists("r.env"):
        env_file = "r.env"

    if env_file:
        print(f"[Firebase] Načítám {env_file}")
        load_dotenv(env_file)
    else:
        print("[Firebase] Načítám defaultní .env")
        load_dotenv()

    db_url = os.getenv("FIREBASE_DATABASE_URL")
    sa_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")

    print("[Firebase] DB_URL =", db_url)
    print("[Firebase] SA_PATH =", sa_path)

    # převeď případnou relativní cestu na absolutní
    if sa_path and not os.path.isabs(sa_path):
        root_dir = os.path.dirname(os.path.dirname(__file__))  # složka /app
        sa_path = os.path.abspath(os.path.join(root_dir, sa_path))

    if not db_url or not sa_path or not os.path.exists(sa_path):
        raise RuntimeError(f"Chybí FIREBASE_DATABASE_URL nebo GOOGLE_APPLICATION_CREDENTIALS (aktuálně: {sa_path})")

    if not firebase_admin._apps:
        cred = credentials.Certificate(sa_path)
        firebase_admin.initialize_app(cred, {"databaseURL": db_url})


def get_settings() -> Dict[str, Any]:
    ref = db.reference("settings")
    s = ref.get() or {}

    # defaulty
    defaults = {
        "visitWindowMinutesBefore": 30,
        "visitWindowMinutesAfter": 30,
        "timezone": TZ,
    }

    for key, val in defaults.items():
        if key not in s or s[key] is None:
            s[key] = val

    # validace číselných hodnot
    for k in ("visitWindowMinutesBefore", "visitWindowMinutesAfter"):
        try:
            s[k] = int(s[k])
            if s[k] < 0:
                s[k] = defaults[k]
        except (ValueError, TypeError):
            s[k] = defaults[k]

    # validace timezone – aspoň string
    if not isinstance(s["timezone"], str) or not s["timezone"]:
        s["timezone"] = defaults["timezone"]

    return s

def _iter_dates_for_window(now_ms: int, tz: str) -> Tuple[str, str, str]:
    # kvůli toleranci přes půlnoc zkontrolujeme včera/dnes/zítra
    dt = datetime.datetime.fromtimestamp(now_ms/1000, ZoneInfo(tz)).date()
    y = (dt - datetime.timedelta(days=1)).strftime("%Y%m%d")
    t = dt.strftime("%Y%m%d")
    z = (dt + datetime.timedelta(days=1)).strftime("%Y%m%d")
    return y, t, z

def _read_match(match_id: str) -> Optional[Match]:
    m = db.reference(f"matches/{match_id}").get()
    if not m:
        return None
    return Match(id=match_id, data=m)

def get_active_match(now_ms: Optional[int] = None) -> Optional[Match]:
    if now_ms is None:
        now_ms = _now_utc_ms()
    s = get_settings()
    before = int(s.get("visitWindowMinutesBefore", 30)) * 60_000
    after  = int(s.get("visitWindowMinutesAfter", 30)) * 60_000
    tz = s.get("timezone", TZ)

    def _norm(ts):
        ts = int(ts or 0)
        return ts * 1000 if ts and ts < 10**12 else ts

    base_date = datetime.datetime.fromtimestamp(now_ms/1000, ZoneInfo(tz)).date()
    date_variants = []
    for delta in (-1, 0, +1):
        d = base_date + datetime.timedelta(days=delta)
        date_variants.append(d.strftime("%Y%m%d"))
        date_variants.append(d.strftime("%Y-%m-%d"))

    for day in date_variants:
        ids = db.reference(f"matchesByDate/{day}").get() or {}
        if not isinstance(ids, dict):
            continue
        for match_id in ids.keys():
            m = _read_match(match_id)
            if not m:
                continue
            start_ts = _norm(m.data.get("startTs", 0))
            end_ts   = _norm(m.data.get("endTs",   0))
            if not start_ts or not end_ts:
                continue
            if (start_ts - before) <= now_ms <= (end_ts + after):
                return m
    return None

def record_visit(uid: str, gate_name: Optional[str] = None) -> Dict[str, Any]:
    card = get_card(uid)
    if not card:
        return {"ok": False, "reason": "unknown_card"}
    if not card.get("active", True):
        return {"ok": False, "reason": "inactive_card"}

    m = get_active_match()
    if not m:
        return {"ok": False, "reason": "no_active_match"}

    now = _now_utc_ms()
    daykey = _yyyyMMdd(now)
    gate = gate_name or (get_settings().get("gateName") or "hala Šestajovice")

    # 1) Idempotentní zapsání návštěvy přes transakci
    visit_ref = db.reference(f"visits/{m.id}/users/{uid}")

    def _create_once(current):
        # Pokud zápis neexistuje, vytvoř; jinak nech původní (už je zapsán)
        if current is None:
            return {"ts": now, "gate": gate}
        return current

    try:
        result = visit_ref.transaction(_create_once)
    except Exception:
        # Fallback (kdyby transakce selhala—např. dočasná chyba sítě)
        existing = visit_ref.get()
        if existing is not None:
            return {"ok": False, "reason": "already_checked_in", "match": m.data, "matchId": m.id}
        visit_ref.set({"ts": now, "gate": gate})
        result = {"ts": now, "gate": gate}

    # Pokud výsledek transakce není náš nový záznam (jiný timestamp), byl už zapsán
    if result and result.get("ts") != now:
        return {"ok": False, "reason": "already_checked_in", "match": m.data, "matchId": m.id}

    # 2) Zrcadlo do karty + statistiky
    db.reference(f"cards/{uid}/visited/{m.id}").set(now)
    db.reference(f"cards/{uid}/lastVisit").set(now)

    def _inc(x):
        return (x or 0) + 1
    new_total = db.reference(f"cards/{uid}/totalVisits").transaction(_inc)

    # 3) Log události
    db.reference(f"events/{daykey}").push({
        "uid": uid, "matchId": m.id, "ts": now, "gate": gate
    })

    return {"ok": True, "match": m.data, "matchId": m.id, "totalVisits": new_total, "card": card}


def get_card(uid: str) -> Optional[Dict[str, Any]]:
    c = db.reference(f"cards/{uid}").get()
    return c if isinstance(c, dict) else None