"""Small shared helpers: working-day text, and dates for the database."""
import re
from datetime import date, datetime, timezone

DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def parse_days(txt):
    """'Mon-Fri' or 'Mon,Wed,Fri' -> ['Mon','Tue',...]; None when the text is not valid."""
    parts = [p.strip() for p in str(txt or "").split(",") if p.strip()]
    if not parts:
        return None
    cap = lambda s: s[:1].upper() + s[1:3].lower()
    got = set()
    for p in parts:
        m = [cap(x.strip()) for x in p.split("-")]
        if len(m) == 1 and m[0] in DAYS:
            got.add(m[0])
        elif len(m) == 2 and m[0] in DAYS and m[1] in DAYS and DAYS.index(m[0]) <= DAYS.index(m[1]):
            got.update(DAYS[DAYS.index(m[0]):DAYS.index(m[1]) + 1])
        else:
            return None
    return [d for d in DAYS if d in got]


def fmt_days(days):
    """['Mon','Tue','Wed','Fri'] -> 'Mon-Wed,Fri'. A run of 3 or more days is written as a range."""
    idx = sorted({DAYS.index(d) for d in days if d in DAYS})
    out, i = [], 0
    while i < len(idx):
        j = i
        while j + 1 < len(idx) and idx[j + 1] == idx[j] + 1:
            j += 1
        if j - i >= 2:
            out.append(f"{DAYS[idx[i]]}-{DAYS[idx[j]]}")
        else:
            out.extend(DAYS[k] for k in idx[i:j + 1])
        i = j + 1
    return ",".join(out)


def split_hours(txt):
    m = re.match(r"^([01]?\d|2[0-3]):([0-5]\d)\s*-\s*([01]?\d|2[0-3]):([0-5]\d)$", str(txt or ""))
    if not m:
        return None
    a, b = m.group(1).zfill(2) + ":" + m.group(2), m.group(3).zfill(2) + ":" + m.group(4)
    return (a, b) if a < b else None


def ts(v=None):
    """A datetime as the text MySQL stores for DATETIME columns (UTC)."""
    v = v or datetime.now(timezone.utc)
    if v.tzinfo:
        v = v.astimezone(timezone.utc).replace(tzinfo=None)
    return v.strftime("%Y-%m-%d %H:%M:%S")


def to_dt(v):
    """Whatever the database returned for a DATETIME -> an aware UTC datetime."""
    if v is None:
        return None
    if isinstance(v, str):
        v = datetime.fromisoformat(v)
    return v if v.tzinfo else v.replace(tzinfo=timezone.utc)


def day_text(v):
    if v is None:
        return None
    if isinstance(v, (datetime, date)):
        return v.isoformat()[:10]
    return str(v)[:10]


def clean_subjects(raw, limit=8):
    """'Maths II; Data Structures' (or a list) -> ['Maths II', 'Data Structures']. Letters, digits and a few marks only, so free text cannot carry anything else."""
    parts = re.split(r"[;|\n]", ";".join(str(x) for x in raw) if isinstance(raw, list) else str(raw or ""))
    out = []
    for p in parts:
        p = re.sub(r"\s+", " ", re.sub(r"[^A-Za-z0-9 &()\-/.,']", "", str(p))).strip(" ,.")[:40]
        if p and p.lower() not in [x.lower() for x in out]:
            out.append(p)
    return out[:limit]


def link_ok(url, timeout=6):
    """True if the web address opens. Used before a link the AI suggested is shown to anyone. Private and local addresses are refused."""
    import ipaddress
    from urllib.parse import urlparse
    try:
        u = urlparse(url)
        host = (u.hostname or "").lower()
        if u.scheme not in ("http", "https") or "." not in host or host == "localhost" or len(url) > 300:
            return False
        try:
            ipaddress.ip_address(host)
            return False
        except ValueError:
            pass
        import requests
        r = requests.get(url, timeout=timeout, stream=True, allow_redirects=True, headers={"User-Agent": "Mozilla/5.0 (link check)"})
        code = r.status_code
        r.close()
        return code < 400 or code in (401, 403, 405, 429)     # some official sites refuse automatic checks; they still open for people
    except Exception:
        return False
