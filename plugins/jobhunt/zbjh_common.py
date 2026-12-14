"""Job Hunt shared helpers: workspace paths, profile, job store, HTTP, browser, LLM."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote_plus, urljoin, urlparse

try:
    from core.plugins import ConnectorError
    from core.tooling import ToolResult
    from core import connector_runtime as runtime
except ImportError:  # pragma: no cover - allows running the plugin standalone
    class ConnectorError(RuntimeError):
        pass

    from dataclasses import dataclass, field

    @dataclass
    class ToolResult:
        text: str = ""
        data: str = ""
        images: list = field(default_factory=list)
        files: list = field(default_factory=list)
        is_error: bool = False
        url: str = ""
        path: str = ""
        untrusted: str = ""
    runtime = None


BASE = "shared/jobhunt"
PROFILE_PATH = BASE + "/profile.json"
JOBS_PATH = BASE + "/jobs.json"
CV_DIR = BASE + "/cvs"
LETTER_DIR = BASE + "/cover-letters"
APP_DIR = BASE + "/applications"
CERT_DIR = BASE + "/certificates"
CACHE_DIR = BASE + "/cache"
SOURCE_HEALTH_PATH = CACHE_DIR + "/source-health.json"
INDEX_PATH = BASE + "/jobs-index.sqlite3"

_API = None


def set_api(api) -> None:
    global _API
    _API = api


def api_http(ctx, method: str, url: str, **kw):
    if _API is None:
        raise ConnectorError("Job Hunt is not initialised.")
    return _API.http(ctx, method, url, **kw)


def runtime_workspace(ctx):
    """Return the account workspace for connector runtime state, if available."""
    try:
        return Path(ctx.engine.computer.workspace)
    except Exception:
        return None


def runtime_operation_key(namespace: str, *parts) -> str:
    if runtime:
        return runtime.operation_key(namespace, *parts)
    return hashlib.sha256("\x1f".join(str(x) for x in parts).encode()).hexdigest()[:32]


# ---------------------------------------------------------------- small utilities
def ws(ctx) -> Path:
    return Path(ctx.engine.computer.workspace)


def resolve(ctx, rel: str) -> Path:
    p = Path(str(rel))
    if not p.is_absolute():
        p = ws(ctx) / p
    return p


def rel(ctx, p: Path) -> str:
    try:
        return str(Path(p).resolve().relative_to(ws(ctx).resolve())).replace("\\", "/")
    except Exception:
        return str(p).replace("\\", "/")


def ensure_parent(p: Path) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def slug(s: str, fallback: str = "file") -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "-", str(s or "")).strip("-").lower()
    return (s[:70] or fallback)


def clamp(n, low: int, high: int) -> int:
    try:
        n = int(n)
    except (TypeError, ValueError):
        n = low
    return max(low, min(high, n))


def now_ts() -> int:
    return int(time.time())


def today_str(fmt: str = "%Y-%m-%d") -> str:
    return date.today().strftime(fmt)


def load_json(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(p: Path, data) -> None:
    ensure_parent(p).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def unique_path(p: Path) -> Path:
    if not p.exists():
        return p
    stem, suffix = p.stem, p.suffix
    for i in range(2, 200):
        q = p.with_name(f"{stem}-{i}{suffix}")
        if not q.exists():
            return q
    return p.with_name(f"{stem}-{int(time.time())}{suffix}")


def as_dict(v) -> dict:
    """Coerce a profile field to a dict.

    Profile files written by older versions (or by hand) store nested objects
    like "preferences" and "skills" as JSON *strings* rather than objects.
    Callers that do prof.get("preferences") would crash on a str, so every
    nested read goes through here.
    """
    if isinstance(v, dict):
        return v
    if isinstance(v, str):
        text = v.strip()
        if text.startswith("{"):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                return {}
        return {}
    return {}


def as_list(v) -> list:
    if v is None:
        return []
    if isinstance(v, list):
        return [x for x in v if x not in (None, "")]
    if isinstance(v, tuple):
        return list(v)
    if isinstance(v, dict):
        return [{"name": k, **(v2 if isinstance(v2, dict) else {"value": v2})} for k, v in v.items()]
    text = str(v).strip()
    if not text:
        return []
    # A JSON array stored as a string: parse it instead of splitting into lines.
    if text.startswith("["):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [x for x in parsed if x not in (None, "")]
        except Exception:
            pass
    lines = [x.strip(" -•\t") for x in text.splitlines() if x.strip(" -•\t")]
    if len(lines) <= 1:
        lines = [x.strip() for x in re.split(r"[;\u2022]+", text) if x.strip()]
    return lines


def one_line(v) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()


def with_article(role: str, lower: bool = False) -> str:
    """'Accountant' -> 'an Accountant'; keeps titles that already start with an article."""
    role = collapse(role)
    if not role:
        return "a professional"
    if re.match(r"(?i)^(a|an|the)\b", role):
        return role if not lower else role[0].lower() + role[1:]
    article = "an" if role[:1].lower() in "aeiou" else "a"
    if re.match(r"(?i)^(hr|it|m&e|qa|qc|ceo|cfo|coo|md|pa)\b", role):
        article = "an"
    out = f"{article} {role}"
    return out if not lower else out


def esc(s) -> str:
    """Escape text for reportlab Paragraph markup."""
    return (str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace("\u2019", "'").replace("\u2018", "'"))


def strip_html(html_text: str) -> str:
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html_text or "", "html.parser")
        for tag in soup(["script", "style", "noscript", "svg", "iframe"]):
            tag.decompose()
        text = soup.get_text("\n")
    except Exception:
        text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html_text or "")
        text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = text.replace("\r", "\n").replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    return text.strip()


def collapse(s: str) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def read_doc_text(ctx, rel_path: str) -> str:
    p = resolve(ctx, rel_path)
    if not p.is_file():
        raise ConnectorError(f"No such file: {rel_path}")
    ext = p.suffix.lower()
    if ext == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError:
            raise ConnectorError("pypdf is not installed on the server.")
        reader = PdfReader(str(p))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    if ext == ".docx":
        try:
            from docx import Document
        except ImportError:
            raise ConnectorError("python-docx is not installed on the server.")
        doc = Document(str(p))
        parts = [para.text for para in doc.paragraphs if para.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                parts.append(" | ".join(cell.text for cell in row.cells))
        return "\n".join(parts)
    return p.read_text(encoding="utf-8", errors="replace")


def file_info(ctx, p: Path) -> dict:
    st = p.stat()
    return {"path": rel(ctx, p), "name": p.name, "size": st.st_size,
            "mime": __import__("mimetypes").guess_type(p.name)[0] or "application/octet-stream"}


# ---------------------------------------------------------------- HTTP + browser
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")


def fetch_text(ctx, url: str, *, headers: dict | None = None, timeout: float = 30) -> str:
    h = {"User-Agent": UA, "Accept-Language": "en-GB,en;q=0.9"}
    if headers:
        h.update(headers)
    data = api_http(ctx, "GET", url, headers=h, timeout=timeout)
    if isinstance(data, (dict, list)):
        return json.dumps(data)
    return str(data or "")


def fetch_json(ctx, url: str, *, params: dict | None = None, headers: dict | None = None, timeout: float = 30):
    h = {"User-Agent": UA, "Accept": "application/json"}
    if headers:
        h.update(headers)
    data = api_http(ctx, "GET", url, params=params, headers=h, timeout=timeout)
    if isinstance(data, (dict, list)):
        return data
    try:
        return json.loads(str(data or "null"))
    except ValueError:
        raise ConnectorError(f"Expected JSON from {url}, got text.")


def _cache_key(url: str, params: dict | None = None) -> str:
    """Return a stable key for a public provider request.

    Job boards are public, frequently repeated reads. Keeping this key local to
    the account workspace avoids cross-user leakage while allowing the search
    plugin to reuse a single response across bots in that account.
    """
    query = "&".join(f"{k}={params[k]}" for k in sorted(params or {}))
    return hashlib.sha256((str(url) + "?" + query).encode("utf-8", "replace")).hexdigest()


def fetch_json_cached(ctx, url: str, *, params: dict | None = None, headers: dict | None = None,
                     timeout: float = 30, ttl: int = 300):
    """Fetch public JSON with a bounded on-disk cache and stale fallback.

    A failing provider should not make a previously successful search unusable.
    Fresh responses are reused for ``ttl`` seconds; stale data is returned only
    when the live request fails, and is marked with ``_stale`` for callers that
    want to surface that fact.
    """
    cache_path = resolve(ctx, f"{CACHE_DIR}/{_cache_key(url, params)}.json")
    cached = load_json(cache_path, {})
    now = now_ts()
    if isinstance(cached, dict) and "data" in cached and now - int(cached.get("fetched_at", 0) or 0) <= max(1, int(ttl)):
        return cached["data"]
    try:
        data = fetch_json(ctx, url, params=params, headers=headers, timeout=timeout)
        save_json(cache_path, {"url": url, "params": params or {}, "fetched_at": now, "data": data})
        return data
    except Exception:
        if isinstance(cached, dict) and "data" in cached:
            data = cached["data"]
            if isinstance(data, dict):
                data = dict(data)
                data["_stale"] = True
            return data
        raise


def source_health(ctx, source: str) -> dict:
    data = load_json(resolve(ctx, SOURCE_HEALTH_PATH), {})
    row = data.get(str(source), {}) if isinstance(data, dict) else {}
    return row if isinstance(row, dict) else {}


def record_source_health(ctx, source: str, ok: bool, error: str = "", method: str = "",
                         latency_ms: float = 0, result_count: int = 0) -> dict:
    """Record provider health without making a failed board stop all searches."""
    path = resolve(ctx, SOURCE_HEALTH_PATH)
    data = load_json(path, {})
    if not isinstance(data, dict):
        data = {}
    key = str(source or "unknown")
    row = dict(data.get(key) or {})
    now = now_ts()
    row["last_checked"] = now
    row["last_latency_ms"] = round(float(latency_ms or 0), 2)
    row["last_result_count"] = int(result_count or 0)
    prev_latency = float(row.get("avg_latency_ms", 0) or 0)
    row["avg_latency_ms"] = round((prev_latency * 0.8) + (float(latency_ms or 0) * 0.2), 2)
    if method:
        row["method"] = method
    if ok:
        row["last_success"] = now
        row["consecutive_failures"] = 0
        row.pop("last_error", None)
        row.pop("disabled_until", None)
    else:
        failures = int(row.get("consecutive_failures", 0) or 0) + 1
        row["consecutive_failures"] = failures
        row["last_error"] = str(error or "provider failed")[:240]
        # A flaky public board is cooled down briefly. Explicit source lists can
        # still be retried by the search call; this only controls defaults.
        if failures >= 3:
            row["disabled_until"] = now + 600
    data[key] = row
    save_json(path, data)
    try:
        ws = runtime_workspace(ctx)
        if runtime and ws:
            runtime.record_health(ws, "jobhunt:" + key, ok=ok, latency_ms=latency_ms,
                                  result_count=result_count, error=error)
    except Exception:
        pass
    return row


def source_available(ctx, source: str) -> bool:
    row = source_health(ctx, source)
    return int(row.get("disabled_until", 0) or 0) <= now_ts()


def _job_index(ctx):
    p = resolve(ctx, INDEX_PATH)
    ensure_parent(p)
    c = sqlite3.connect(str(p), timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("""CREATE TABLE IF NOT EXISTS jobs_index(
        id TEXT PRIMARY KEY, title TEXT, company TEXT, location TEXT, url TEXT, source TEXT,
        posted TEXT, salary TEXT, remote INTEGER DEFAULT 0, snippet TEXT, description TEXT,
        payload TEXT NOT NULL, indexed_at REAL NOT NULL)""")
    try:
        c.execute("CREATE VIRTUAL TABLE IF NOT EXISTS jobs_fts USING fts5(id UNINDEXED, title, company, location, snippet, description)")
    except sqlite3.OperationalError:
        pass
    return c


def index_jobs(ctx, jobs: list[dict]) -> int:
    if not jobs:
        return 0
    c = _job_index(ctx)
    try:
        count = 0
        for job in jobs:
            jid = str(job.get("id") or job_id(job.get("url", ""), job.get("title", ""), job.get("company", "")))
            row = {"id": jid, "title": job.get("title", ""), "company": job.get("company", ""),
                   "location": job.get("location", ""), "url": job.get("url", ""), "source": job.get("source", ""),
                   "posted": job.get("posted", ""), "salary": job.get("salary", ""), "remote": int(bool(job.get("remote"))),
                   "snippet": job.get("snippet", ""), "description": job.get("description", "")}
            c.execute("""INSERT INTO jobs_index(id,title,company,location,url,source,posted,salary,remote,snippet,description,payload,indexed_at)
                         VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET title=excluded.title,
                         company=excluded.company,location=excluded.location,url=excluded.url,source=excluded.source,
                         posted=excluded.posted,salary=excluded.salary,remote=excluded.remote,snippet=excluded.snippet,
                         description=excluded.description,payload=excluded.payload,indexed_at=excluded.indexed_at""",
                      (*[row[k] for k in ("id", "title", "company", "location", "url", "source", "posted", "salary", "remote", "snippet", "description")],
                       json.dumps(job, ensure_ascii=False), time.time()))
            try:
                c.execute("DELETE FROM jobs_fts WHERE id=?", (jid,))
                c.execute("INSERT INTO jobs_fts(id,title,company,location,snippet,description) VALUES(?,?,?,?,?,?)",
                          (jid, row["title"], row["company"], row["location"], row["snippet"], row["description"]))
            except sqlite3.OperationalError:
                pass
            count += 1
        c.commit()
        return count
    finally:
        c.close()


def search_index(ctx, query: str, limit: int = 20) -> list[dict]:
    q = collapse(query)
    if not q:
        return []
    c = _job_index(ctx)
    try:
        rows = []
        try:
            rows = c.execute("SELECT j.payload FROM jobs_fts f JOIN jobs_index j ON j.id=f.id WHERE jobs_fts MATCH ? ORDER BY j.indexed_at DESC LIMIT ?",
                             (" OR ".join(re.findall(r"[A-Za-z0-9_]+", q)) or q, max(1, int(limit)))).fetchall()
        except sqlite3.OperationalError:
            like = "%" + q.replace("%", "") + "%"
            rows = c.execute("SELECT payload FROM jobs_index WHERE title LIKE ? OR company LIKE ? OR description LIKE ? ORDER BY indexed_at DESC LIMIT ?",
                             (like, like, like, max(1, int(limit)))).fetchall()
        return [json.loads(r[0]) for r in rows if r[0]]
    finally:
        c.close()


def prune_jobhunt_state(ctx, *, cache_days: int = 7, index_days: int = 180) -> None:
    """Bound public-response cache and old indexed jobs without touching deliverables."""
    cutoff = time.time() - max(1, int(cache_days)) * 86400
    cache = resolve(ctx, CACHE_DIR)
    if cache.is_dir():
        for p in cache.glob("*.json"):
            if p.name == Path(SOURCE_HEALTH_PATH).name:
                continue
            try:
                if p.stat().st_mtime < cutoff:
                    p.unlink()
            except OSError:
                pass
    try:
        c = _job_index(ctx)
        c.execute("DELETE FROM jobs_index WHERE indexed_at < ?", (time.time() - max(1, int(index_days)) * 86400,))
        try:
            c.execute("DELETE FROM jobs_fts WHERE id NOT IN (SELECT id FROM jobs_index)")
        except sqlite3.OperationalError:
            pass
        c.commit(); c.close()
    except Exception:
        pass


def browser_page(ctx):
    br = ctx.engine.computer.browser
    scr = br.screen(ctx.bot["id"])
    page = br.call(scr.ensure_page)
    return br, scr, page


def browser_html(ctx, url: str, wait_ms: int = 1800) -> str:
    br = ctx.engine.computer.browser
    scr = br.screen(ctx.bot["id"])
    br.call(scr.goto, url)
    page = br.call(scr.ensure_page)
    try:
        br.call(page.wait_for_timeout, wait_ms)
    except Exception:
        pass
    return br.call(page.content)


def get_html(ctx, url: str, *, use_browser: str = "auto", wait_ms: int = 1800) -> tuple[str, str]:
    """Fetch a page. Returns (html, method). Falls back to the Bot browser."""
    if use_browser != "always":
        try:
            text = fetch_text(ctx, url)
            low = text[:400].lower()
            if len(text) > 500 and "enable javascript" not in low and "cf-browser-verification" not in low:
                return text, "http"
        except Exception:
            if use_browser == "never":
                raise
    if use_browser == "never":
        raise ConnectorError("The site did not return usable HTML over HTTP.")
    return browser_html(ctx, url, wait_ms), "browser"


# ---------------------------------------------------------------- profile
DEFAULT_PROFILE = {
    "full_name": "", "headline": "", "email": "", "phone": "", "location": "", "country": "ZW",
    "address": "", "linkedin": "", "portfolio": "", "github": "",
    "nationality": "", "date_of_birth": "", "gender": "", "id_number": "", "drivers_licence": "",
    "languages": ["English (fluent)"], "summary": "", "skills": [],
    "experience": [], "education": [], "certifications": [], "projects": [], "referees": [],
    "documents": {"certificates": [], "transcripts": [], "other": []},
    "preferences": {"titles": [], "locations": [], "regions": ["zw", "za"], "remote": True,
                    "min_salary": "", "job_types": []},
    "default_region": "zw", "writing_style": "plain, warm, professional",
    "work_authorization": "", "notice_period": "", "available_from": "",
}


def deep_merge(base: dict, extra: dict) -> dict:
    out = dict(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        elif v is not None:
            out[k] = v
    return out


def load_profile(ctx) -> dict:
    p = load_json(resolve(ctx, PROFILE_PATH), {})
    prof = deep_merge(DEFAULT_PROFILE, p if isinstance(p, dict) else {})
    return normalise_profile(prof)


# Nested profile fields that older profiles (and hand-edited files) stored as
# JSON strings. They are decoded on load so every caller sees real objects.
_PROFILE_JSON_FIELDS = ("preferences", "skills", "experience", "education",
                        "referees", "certifications", "projects", "documents")


def normalise_profile(prof: dict) -> dict:
    """Decode JSON-string profile fields into real dicts/lists."""
    out = dict(prof or {})
    for key in _PROFILE_JSON_FIELDS:
        if key not in out:
            continue
        val = out[key]
        if not isinstance(val, str):
            continue
        text = val.strip()
        if not text:
            out[key] = {} if key in ("preferences", "documents") else []
            continue
        try:
            parsed = json.loads(text)
        except Exception:
            continue
        if isinstance(parsed, (dict, list)):
            out[key] = parsed
    return out


def save_profile(ctx, data: dict) -> dict:
    prof = deep_merge(load_profile(ctx), data or {})
    save_json(resolve(ctx, PROFILE_PATH), prof)
    return prof


def profile_skills(prof: dict) -> list[str]:
    sk = as_dict(prof).get("skills")
    if isinstance(sk, dict):
        out = []
        for v in sk.values():
            out.extend(as_list(v))
        return out
    return as_list(sk)


def profile_summary_text(prof: dict) -> str:
    lines = []
    for key in ("full_name", "headline", "email", "phone", "location", "nationality"):
        if prof.get(key):
            lines.append(f"{key.replace('_', ' ').title()}: {prof[key]}")
    if prof.get("summary"):
        lines.append("Summary: " + collapse(prof["summary"]))
    if prof.get("skills"):
        lines.append("Skills: " + ", ".join(profile_skills(prof)))
    for e in as_list(prof.get("experience")):
        if isinstance(e, dict):
            lines.append(f"Experience: {e.get('title', '')} at {e.get('company', '')} ({e.get('start', '')}-{e.get('end', '')})")
            for b in as_list(e.get("bullets") or e.get("achievements")):
                lines.append("  - " + collapse(b))
        else:
            lines.append("Experience: " + collapse(e))
    for ed in as_list(prof.get("education")):
        if isinstance(ed, dict):
            lines.append(f"Education: {ed.get('qualification', '')} - {ed.get('institution', '')} ({ed.get('year', ed.get('end', ''))})")
        else:
            lines.append("Education: " + collapse(ed))
    return "\n".join(lines)[:12000]


# ---------------------------------------------------------------- job store
def load_jobs(ctx) -> dict:
    data = load_json(resolve(ctx, JOBS_PATH), {})
    if not isinstance(data, dict):
        data = {}
    data.setdefault("jobs", {})
    return data


def save_jobs(ctx, data: dict) -> None:
    data["updated"] = now_ts()
    save_json(resolve(ctx, JOBS_PATH), data)


def job_id(url: str, title: str = "", company: str = "") -> str:
    raw = (url or "") + "|" + (title or "") + "|" + (company or "")
    return hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()[:10]


def upsert_job(ctx, job: dict) -> dict:
    data = load_jobs(ctx)
    jobs = data["jobs"]
    jid = job.get("id") or job_id(job.get("url", ""), job.get("title", ""), job.get("company", ""))
    old = jobs.get(jid, {})
    merged = dict(old)
    merged.update({k: v for k, v in job.items() if v not in (None, "", [])})
    merged["id"] = jid
    merged.setdefault("status", "saved")
    merged.setdefault("first_seen", now_ts())
    merged["last_seen"] = now_ts()
    jobs[jid] = merged
    save_jobs(ctx, data)
    return merged


def get_job(ctx, jid: str) -> dict | None:
    data = load_jobs(ctx)
    job = data["jobs"].get(jid)
    if job:
        return job
    for j in data["jobs"].values():
        if j.get("url") == jid:
            return j
    return None


# ---------------------------------------------------------------- LLM helper
def llm(ctx, system: str, user: str, max_tokens: int = 2000) -> str:
    """One-shot model call using the Bot's own provider. Returns '' on any failure."""
    try:
        from core.providers import make_provider
        bot = ctx.bot or {}
        provider = make_provider(ctx.engine.settings, bot.get("profile") or None, bot.get("model") or None)
        res = provider.stream(system, [{"role": "user", "content": [{"type": "text", "text": user}]}],
                              [], lambda _t: None, lambda: False, max_tokens=max_tokens)
        try:
            ctx.engine.usage.record(bot.get("id", ""), getattr(ctx, "turn_id", "") or "",
                                    provider.profile.get("id", ""), provider.model,
                                    res.input_tokens, res.output_tokens)
        except Exception:
            pass
        return (res.text or "").strip()
    except Exception:
        return ""


def json_from(text: str) -> dict:
    if not text:
        return {}
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return {}
    try:
        data = json.loads(m.group(0))
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def quote(s: str) -> str:
    return quote_plus(str(s or ""))


def domain(url: str) -> str:
    try:
        return urlparse(url).netloc.replace("www.", "")
    except Exception:
        return ""


def abs_url(base: str, href: str) -> str:
    try:
        return urljoin(base, href or "")
    except Exception:
        return href or ""
