"""Local editorial queue. No network access or social media posting."""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import secrets
import sqlite3
import sys
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

VERSION = "0.1.0"
DEFAULT_DB = Path(".social-engine/queue.sqlite3")
PLATFORMS = ("Reddit", "DEV Community", "Hashnode")
STATES = ("draft", "approved", "exported")
MAX_INPUT = 256_000


def now():
    return datetime.now(timezone.utc).isoformat()


def normalize(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def clean(raw):
    keys = ("title", "body", "platform", "destination", "category", "sources", "affiliation", "planned_at")
    if any(not isinstance(raw.get(k, ""), str) for k in keys):
        raise ValueError("Post fields must be strings.")
    d = {k: raw.get(k, "").strip() for k in keys}
    if not d["title"] or not d["body"]:
        raise ValueError("Title and body are required.")
    if len(d["title"]) > 300 or len(d["body"]) > 40000:
        raise ValueError("Title/body exceed the editorial limits (300/40000 characters).")
    if d["platform"] not in PLATFORMS:
        raise ValueError("Choose a supported export platform.")
    if d["platform"] == "Reddit" and not re.fullmatch(r"r/[A-Za-z0-9_]{3,21}", d["destination"]):
        raise ValueError("Reddit destination must be r/CommunityName (3–21 characters).")
    if not d["destination"] or len(d["destination"]) > 200:
        raise ValueError("A valid destination is required.")
    if d["planned_at"]:
        try:
            t = datetime.fromisoformat(d["planned_at"].replace("Z", "+00:00"))
            if t.tzinfo is None or t.utcoffset() is None:
                raise ValueError()
            d["planned_at"] = t.astimezone(timezone.utc).isoformat()
        except ValueError:
            raise ValueError("Planned time must be ISO 8601 with UTC offset, e.g. 2027-01-02T15:00:00+01:00.")
    for key in ("category", "affiliation"):
        if len(d[key]) > 200:
            raise ValueError(f"{key} is too long.")
    d["sources"] = "\n".join(dict.fromkeys(x.strip() for x in d["sources"].splitlines() if x.strip()))
    if len(d["sources"]) > 10000:
        raise ValueError("Sources are too long.")
    for url in d["sources"].splitlines():
        p = urlsplit(url)
        if p.scheme != "https" or not p.hostname or p.username or p.password or any(c.isspace() for c in url):
            raise ValueError("Use one HTTPS source URL per line, without credentials.")
    return d


def quality(d):
    """Structural checks only: no URL fetching, factual verification, or spam guarantee."""
    issues = []
    if not d["sources"]:
        issues.append("Add at least one source for manual verification.")
    if len(d["body"]) < 80:
        issues.append("Body is too short for the editorial minimum (80 characters).")
    if not d["category"]:
        issues.append("Choose a topic/category.")
    combined = (d["title"] + "\n" + d["body"] + "\n" + d["sources"]).casefold()
    if "github.com/skill4you/" in combined and not d["affiliation"]:
        issues.append("Disclose affiliation when linking Skill4you projects.")
    return issues


class Queue:
    def __init__(self, path=DEFAULT_DB):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS posts (
                id INTEGER PRIMARY KEY, payload TEXT NOT NULL, fingerprint TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL CHECK(status IN ('draft','approved','exported')),
                approved_hash TEXT, reviewed_at TEXT, exported_at TEXT)""")

    @contextmanager
    def connect(self):
        c = sqlite3.connect(self.path, timeout=5)
        c.row_factory = sqlite3.Row
        try:
            with c:
                yield c
        finally:
            c.close()

    @staticmethod
    def unpack(row):
        if row is None:
            raise ValueError("Post not found.")
        result = json.loads(row["payload"])
        result.update({k: row[k] for k in ("id", "status", "reviewed_at", "exported_at", "approved_hash")})
        return result

    @staticmethod
    def fp(d):
        return digest({"body": normalize(d["body"]), "title": normalize(d["title"]),
                       "platform": normalize(d["platform"]), "destination": normalize(d["destination"])})

    def save(self, data, post_id=None):
        d = clean(data)
        try:
            with self.connect() as c:
                args = (json.dumps(d, ensure_ascii=False), self.fp(d))
                if post_id is None:
                    return c.execute("INSERT INTO posts(payload,fingerprint,status) VALUES (?,?,'draft')", args).lastrowid
                row = c.execute("SELECT id FROM posts WHERE id=?", (post_id,)).fetchone()
                if row is None:
                    raise ValueError("Post not found.")
                c.execute("""UPDATE posts SET payload=?, fingerprint=?, status='draft',
                          approved_hash=NULL, reviewed_at=NULL, exported_at=NULL WHERE id=?""", (*args, post_id))
                return post_id
        except sqlite3.IntegrityError as e:
            raise ValueError("Exact duplicate title/body for this destination.") from e

    def list(self):
        with self.connect() as c:
            return [self.unpack(r) for r in c.execute("SELECT * FROM posts ORDER BY id DESC")]

    def get(self, post_id):
        with self.connect() as c:
            return self.unpack(c.execute("SELECT * FROM posts WHERE id=?", (post_id,)).fetchone())

    def approve(self, post_id, confirmed=False, expected_hash=None):
        if not confirmed:
            raise ValueError("Human confirmation of sources, content, affiliation and community rules is required.")
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT * FROM posts WHERE id=?", (post_id,)).fetchone()
            self.unpack(row)
            d = json.loads(row["payload"])
            if expected_hash is not None and digest(d) != expected_hash:
                raise ValueError("Draft changed since review; reload and review it again.")
            if row["status"] != "draft":
                raise ValueError("Only a draft can be approved.")
            if problems := quality(d):
                raise ValueError(" ".join(problems))
            c.execute("UPDATE posts SET status='approved', approved_hash=?, reviewed_at=? WHERE id=?",
                      (digest(d), now(), post_id))

    def export(self, post_id):
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT * FROM posts WHERE id=?", (post_id,)).fetchone()
            self.unpack(row)
            d = json.loads(row["payload"])
            if row["status"] not in ("approved", "exported") or row["approved_hash"] != digest(d):
                raise ValueError("Approve the current revision before exporting.")
            body = d["body"]
            if d["affiliation"]:
                body += "\n\nDisclosure: " + d["affiliation"]
            if d["sources"]:
                body += "\n\nSources:\n" + "\n".join("- " + s for s in d["sources"].splitlines())
            c.execute("UPDATE posts SET status='exported', exported_at=? WHERE id=?", (now(), post_id))
            return {"title": d["title"], "body": body, "destination": d["destination"],
                    "platform": d["platform"], "planned_at_utc": d["planned_at"],
                    "delivery": "manual_export_only", "published": False}

    def import_file(self, path):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
            raise ValueError("Import requires a JSON array of post objects.")
        # Validate first, then insert atomically. No imported approvals are trusted.
        cleaned = [clean(item) for item in data]
        try:
            with self.connect() as c:
                c.executemany("INSERT INTO posts(payload,fingerprint,status) VALUES (?,?,'draft')",
                              [(json.dumps(d, ensure_ascii=False), self.fp(d)) for d in cleaned])
        except sqlite3.IntegrityError as e:
            raise ValueError("Import contains a duplicate; no posts were added.") from e
        return len(cleaned)


def esc(x):
    return html.escape(str(x), quote=True)


CSS = """
*{box-sizing:border-box}body{margin:0;background:#f4f6f9;color:#14243b;font:15px/1.55 system-ui,sans-serif}
header{background:#10243e;color:#fff;padding:22px max(24px,calc((100vw - 1060px)/2));border-bottom:4px solid #22b8a7}
header h1{font-size:23px;margin:0}header p{margin:3px 0;color:#a8c3d6}main{max-width:1060px;margin:25px auto;padding:0 20px}
a{color:#087b84}nav{display:flex;gap:14px;align-items:center;margin-bottom:20px}a.primary,button{background:#087b84;border:0;color:white;border-radius:8px;padding:10px 15px;cursor:pointer;font:inherit;text-decoration:none}
section{background:white;border:1px solid #dfe5ec;border-radius:12px;padding:18px;margin:12px 0}
h2,h3{margin:0 0 8px}p{margin:8px 0}.meta{color:#52657b;font-size:13px}.state{display:inline-block;background:#e5edf6;padding:3px 9px;border-radius:20px;font-size:12px;font-weight:650}
.stats{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}.stat{padding:14px;background:white;border-radius:9px;border:1px solid #dfe5ec}.stat b{display:block;font-size:24px}
label{display:block;font-weight:600;margin:12px 0 4px}input:not([type=checkbox]),textarea,select{width:100%;padding:10px;border:1px solid #aebacc;border-radius:7px;font:inherit;background:white}textarea{min-height:110px}
button{margin-top:12px}.warning{background:#fff5da;border-color:#efcf74}.good{color:#087b4d}.grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}
pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f2f5f8;padding:12px;border-radius:8px}small{color:#52657b}
@media(max-width:600px){.grid{grid-template-columns:1fr}.stats{gap:5px}.stat{padding:8px}}
"""


def page(content):
    return ('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            '<title>Skill4you Social Engine</title><style>' + CSS + '</style><header><h1>Skill4you Social Engine</h1>'
            '<p>Local editorial workspace · no automatic publishing</p></header><main><nav>'
            '<a href="/">Editorial queue</a><a href="/new" class="primary">New draft</a></nav>' + content + '</main></html>')


def form(d, token):
    def inp(key, label, typ="input", placeholder=""):
        value = esc(d.get(key, ""))
        widget = (f'<textarea name="{key}" placeholder="{esc(placeholder)}">{value}</textarea>' if typ == "textarea"
                  else f'<input name="{key}" value="{value}" placeholder="{esc(placeholder)}">')
        return f'<label for="{key}">{label}</label>' + widget.replace(f'name="{key}"', f'name="{key}" id="{key}"', 1)
    options = "".join(f'<option{" selected" if d.get("platform")==x else ""}>{esc(x)}</option>' for x in PLATFORMS)
    return (f'<section><h2>{"Edit draft" if d.get("id") else "New draft"}</h2><form method="post" action="/save">'
            f'<input type="hidden" name="csrf" value="{token}"><input type="hidden" name="id" value="{esc(d.get("id",""))}">'
            + inp("title", "Title") + inp("body", "Body (Markdown)", "textarea")
            + '<div class="grid"><div><label for="platform">Platform</label><select name="platform" id="platform">'
            + options + '</select></div><div>' + inp("destination", "Destination", placeholder="r/AIAgentLab") + '</div></div>'
            + inp("category", "Topic") + inp("sources", "Source URLs (one HTTPS URL per line)", "textarea")
            + inp("affiliation", "Affiliation / disclosure", placeholder="I maintain this project, if applicable")
            + inp("planned_at", "Planned time, optional (ISO 8601 with UTC offset)", placeholder="2027-01-02T15:00:00+01:00")
            + '<p class="meta">Any edit resets approval. Planned time is a note, not a scheduled job.</p>'
            '<button>Save draft</button></form></section>')


def handler(queue, token, port):
    class Handler(BaseHTTPRequestHandler):
        def send_page(self, content, status=200):
            body = page(content).encode()
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)

        def valid_host(self):
            return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

        def do_GET(self):
            if not self.valid_host():
                return self.send_page("Invalid host.", 403)
            try:
                path = urlsplit(self.path)
                pid = int(parse_qs(path.query).get("id", ["0"])[0])
                if path.path == "/":
                    posts = queue.list()
                    counts = "".join(f'<div class="stat"><b>{sum(d["status"]==s for d in posts)}</b>{s.title()}</div>' for s in STATES)
                    cards = "".join(f'<section><span class="state">{esc(d["status"])}</span><h3><a href="/view?id={d["id"]}">{esc(d["title"])}</a></h3>'
                                    f'<p class="meta">{esc(d["platform"])} · {esc(d["destination"])} · {esc(d["category"])}</p>'
                                    f'<p>{esc(d["body"][:180])}{"…" if len(d["body"])>180 else ""}</p></section>' for d in posts)
                    self.send_page('<h2>Editorial queue</h2><div class="stats">'+counts+'</div>'+ (cards or '<section>No drafts yet. Create one or import the sample JSON.</section>'))
                elif path.path == "/new":
                    self.send_page(form({"platform":"Reddit"}, token))
                elif path.path == "/edit":
                    self.send_page(form(queue.get(pid), token))
                elif path.path == "/view":
                    d = queue.get(pid)
                    warnings = quality(d)
                    checks = ('<section class="warning"><h3>Needs attention</h3><ul>' + "".join(f'<li>{esc(w)}</li>' for w in warnings) + '</ul></section>') if warnings else '<section class="good">Structural checks passed. Facts and URLs still require human verification.</section>'
                    data = {k:d[k] for k in clean(d)}
                    fields = f'<input type="hidden" name="csrf" value="{token}"><input type="hidden" name="id" value="{pid}">'
                    action = (f'<form method="post" action="/approve">{fields}<input type="hidden" name="revision" value="{digest(data)}">'
                              '<label><input type="checkbox" name="confirm" required> I reviewed sources, accuracy, affiliation and community rules.</label>'
                              '<button>Approve current revision</button></form>' if d["status"]=="draft" else
                              f'<form method="post" action="/export">{fields}<button>Export text for manual posting</button></form>')
                    self.send_page(f'<section><span class="state">{esc(d["status"])}</span><h2>{esc(d["title"])}</h2><p class="meta">{esc(d["destination"])} · {esc(d["planned_at"] or "Not planned")}</p>'
                                   f'<pre>{esc(d["body"])}</pre><h3>Sources</h3><pre>{esc(d["sources"])}</pre><p>Disclosure: {esc(d["affiliation"] or "None")}</p>'
                                   f'<a href="/edit?id={pid}">Edit (resets approval)</a></section>'+checks+'<section>'+action+'</section>')
                else:
                    self.send_page("Not found.", 404)
            except Exception as e:
                self.send_page(f'<section class="warning">{esc(e)}</section>', 400)

        def do_POST(self):
            try:
                if not self.valid_host():
                    return self.send_page("Invalid host.", 403)
                if self.headers.get("Content-Type","").split(";")[0] != "application/x-www-form-urlencoded":
                    return self.send_page("Unsupported content type.", 415)
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= MAX_INPUT:
                    return self.send_page("Invalid request size.", 413)
                d = {k:v[0] for k,v in parse_qs(self.rfile.read(size).decode(), keep_blank_values=True, max_num_fields=20).items()}
                if not secrets.compare_digest(d.get("csrf",""), token):
                    return self.send_page("Invalid request token.", 403)
                pid = int(d.get("id") or 0)
                if self.path == "/save":
                    pid = queue.save(d, pid or None)
                elif self.path == "/approve":
                    queue.approve(pid, d.get("confirm")=="on", d.get("revision") or "")
                elif self.path == "/export":
                    result = queue.export(pid)
                    return self.send_page('<section><h2>Ready to copy</h2><p class="meta">Not published. Manually paste into the target community and use its native scheduler.</p>'
                                          f'<label>Title</label><textarea readonly>{esc(result["title"])}</textarea><label>Body</label><textarea readonly rows="15">{esc(result["body"])}</textarea></section>')
                else:
                    return self.send_page("Not found.", 404)
                self.send_response(303)
                self.send_header("Location", f"/view?id={pid}")
                self.end_headers()
            except Exception as e:
                self.send_page(f'<section class="warning">{esc(e)}</section>', 400)
    return Handler


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", type=Path, default=DEFAULT_DB)
    p.add_argument("--version", action="version", version=VERSION)
    sub = p.add_subparsers(dest="action", required=True)
    s = sub.add_parser("serve"); s.add_argument("--port", type=int, default=8765)
    s = sub.add_parser("import"); s.add_argument("file", type=Path)
    sub.add_parser("list")
    s = sub.add_parser("approve"); s.add_argument("id", type=int); s.add_argument("--reviewed", action="store_true")
    s = sub.add_parser("export"); s.add_argument("id", type=int)
    args = p.parse_args(argv)
    try:
        q = Queue(args.db)
        if args.action == "serve":
            if not 1024 <= args.port <= 65535:
                raise ValueError("Port must be between 1024 and 65535.")
            server = HTTPServer(("127.0.0.1", args.port), handler(q, secrets.token_urlsafe(32), args.port))
            print(f"Open http://127.0.0.1:{args.port} — press Ctrl+C to stop.", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                server.server_close()
        elif args.action == "import":
            print(json.dumps({"imported_drafts": q.import_file(args.file)}))
        elif args.action == "list":
            print(json.dumps(q.list(), indent=2, ensure_ascii=False))
        elif args.action == "approve":
            q.approve(args.id, args.reviewed); print(json.dumps({"approved": args.id}))
        elif args.action == "export":
            print(json.dumps(q.export(args.id), indent=2, ensure_ascii=False))
        return 0
    except (ValueError, OSError, sqlite3.Error) as e:
        print(str(e), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
