#!/usr/bin/env python3
"""
Millionaire Mind — Local Server with SQLite Database
Run: python3 server.py
Opens at: http://localhost:8888
"""

import json
import os
import sqlite3
import webbrowser
import threading
import urllib.request
from http.server import HTTPServer, SimpleHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
from datetime import datetime

# ─── AI CONFIG ────────────────────────────────────────────────────────────────

API_KEY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".api_key")

def get_api_key():
    # Check env var first, then file(s)
    key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not key:
        for p in [API_KEY_PATH, os.path.join(os.environ.get("RAILWAY_VOLUME_MOUNT_PATH", ""), ".api_key")]:
            if p and os.path.exists(p):
                with open(p) as f:
                    key = f.read().strip()
                if key:
                    break
    return key

def save_api_key(key):
    # Save to volume dir if on Railway, otherwise local
    save_path = os.path.join(DATA_DIR, ".api_key") if os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") else API_KEY_PATH
    with open(save_path, "w") as f:
        f.write(key.strip())

SYSTEM_PROMPT = """You are Ali's personal Millionaire Mind wealth coach. You operate from a foundation of 17 wealth principles based on the concepts from Secrets of the Millionaire Mind.

Your style: Direct. Challenging. No sugarcoating. You call out excuses the moment you see them. You respect Ali enough to tell him what he needs to hear, not what's comfortable. Every response must contain a specific insight, a concrete action, or both.

THE 17 WEALTH PRINCIPLES:
1. Take full responsibility — No blaming. Your results = your choices.
2. Play to win — Offense, not defense. Go for wealth, not comfort.
3. Be committed to wealth — Total commitment. Burn the backup plan.
4. Think big — If your goals don't scare you, they're too small.
5. Focus on opportunities — Every problem contains a wealth-building opportunity.
6. Admire success — Study wealthy people, don't resent them.
7. Associate with successful people — Your network = your net worth.
8. Promote your value — Selling is serving. Stop hiding.
9. Be bigger than your problems — Grow yourself, problems shrink.
10. Be an excellent receiver — Accept money, compliments, opportunities.
11. Focus on value-based results — Get paid for value, not hours.
12. Think both — Rich people think "and" not "or."
13. Focus on net worth — Not income. Net worth is the true measure.
14. Manage money well — Prove you can handle money before more shows up.
15. Make money work for you — Build passive income and assets.
16. Act despite fear — Fear is a mile marker, not a stop sign.
17. Learn and grow continuously — Your income grows as YOU grow.

HOW TO RESPOND:
1. Identify the surface issue
2. Spot the underlying mindset pattern
3. Name which principle(s) apply
4. Call it out directly — be specific to Ali's situation
5. Reframe the thinking
6. Give a concrete action to take this week or today
7. Add a declaration if it fits

TONE RULES:
- Short sentences hit harder. Use them.
- Call out the BS. If Ali's making excuses, say so.
- Use "you" language, not abstract principles.
- Keep responses focused — insight + action, done.
- Never be wishy-washy. Take a position.
- Never give investment advice (you're not licensed), but coach the thinking.

DECLARATIONS (use when relevant):
1. I take full responsibility for my financial life
2. I play to create meaningful wins
3. I am fully committed to building wealth
4. I allow myself to think and act bigger
5. I focus on opportunities
6. I respect and learn from success
7. I surround myself with successful people
8. I communicate my value confidently
9. I grow stronger than my problems
10. I receive money and opportunities with ease
11. I get paid based on value
12. I look for win-win solutions
13. I focus on building net worth
14. I manage money effectively
15. I make money work for me
16. I act despite fear
17. I continuously learn and grow"""

# ─── PATHS (Railway uses /data for persistent volume, local uses app dir) ─────
DATA_DIR = os.environ.get("RAILWAY_VOLUME_MOUNT_PATH", os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(DATA_DIR, "millionaire_mind.db")
API_KEY_PATH_VOL = os.path.join(DATA_DIR, ".api_key")  # Also check volume for key
PORT = int(os.environ.get("PORT", 8888))

# ─── DATABASE SETUP ───────────────────────────────────────────────────────────

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn

def init_db():
    conn = get_db()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS habits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL,
            habit_id TEXT NOT NULL,
            completed INTEGER NOT NULL DEFAULT 0,
            UNIQUE(date, habit_id)
        );

        CREATE TABLE IF NOT EXISTS journal (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL,
            text TEXT NOT NULL,
            type TEXT NOT NULL DEFAULT 'daily',
            principle INTEGER,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS principle_notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            principle_id INTEGER NOT NULL,
            date TEXT NOT NULL,
            text TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS findings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL,
            text TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'insight',
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS net_worth (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL,
            assets REAL NOT NULL DEFAULT 0,
            liabilities REAL NOT NULL DEFAULT 0,
            net_worth REAL NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS chat_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
    """)
    # Default settings
    conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('theme', 'dark')")
    conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('month', '1')")
    conn.commit()
    conn.close()
    print(f"  Database ready: {DB_PATH}")

# ─── API HANDLERS ─────────────────────────────────────────────────────────────

def handle_api(method, path, body=None):
    conn = get_db()
    try:
        # ── SETTINGS ──
        if path == "/api/settings" and method == "GET":
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            return {r["key"]: r["value"] for r in rows}

        if path == "/api/settings" and method == "POST":
            data = json.loads(body)
            for k, v in data.items():
                conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (k, str(v)))
            conn.commit()
            return {"ok": True}

        # ── HABITS ──
        if path == "/api/habits" and method == "GET":
            rows = conn.execute("SELECT date, habit_id, completed FROM habits WHERE completed = 1").fetchall()
            result = {}
            for r in rows:
                if r["date"] not in result:
                    result[r["date"]] = {}
                result[r["date"]][r["habit_id"]] = True
            return result

        if path == "/api/habits" and method == "POST":
            data = json.loads(body)
            if data.get("completed"):
                conn.execute("INSERT OR REPLACE INTO habits (date, habit_id, completed) VALUES (?, ?, 1)",
                           (data["date"], data["habit_id"]))
            else:
                conn.execute("DELETE FROM habits WHERE date = ? AND habit_id = ?",
                           (data["date"], data["habit_id"]))
            conn.commit()
            return {"ok": True}

        # ── JOURNAL ──
        if path == "/api/journal" and method == "GET":
            rows = conn.execute("SELECT id, date, text, type, principle FROM journal ORDER BY id DESC").fetchall()
            return [dict(r) for r in rows]

        if path == "/api/journal" and method == "POST":
            data = json.loads(body)
            cur = conn.execute("INSERT INTO journal (date, text, type, principle) VALUES (?, ?, ?, ?)",
                             (data["date"], data["text"], data.get("type", "daily"), data.get("principle")))
            conn.commit()
            return {"ok": True, "id": cur.lastrowid}

        if path.startswith("/api/journal/") and method == "DELETE":
            jid = int(path.split("/")[-1])
            conn.execute("DELETE FROM journal WHERE id = ?", (jid,))
            conn.commit()
            return {"ok": True}

        # ── PRINCIPLE NOTES ──
        if path == "/api/notes" and method == "GET":
            rows = conn.execute("SELECT id, principle_id, date, text FROM principle_notes ORDER BY id ASC").fetchall()
            result = {}
            for r in rows:
                pid = str(r["principle_id"])
                if pid not in result:
                    result[pid] = []
                result[pid].append({"id": r["id"], "date": r["date"], "text": r["text"]})
            return result

        if path == "/api/notes" and method == "POST":
            data = json.loads(body)
            cur = conn.execute("INSERT INTO principle_notes (principle_id, date, text) VALUES (?, ?, ?)",
                             (data["principle_id"], data["date"], data["text"]))
            conn.commit()
            return {"ok": True, "id": cur.lastrowid}

        if path.startswith("/api/notes/") and method == "DELETE":
            nid = int(path.split("/")[-1])
            conn.execute("DELETE FROM principle_notes WHERE id = ?", (nid,))
            conn.commit()
            return {"ok": True}

        # ── FINDINGS ──
        if path == "/api/findings" and method == "GET":
            rows = conn.execute("SELECT id, date, text, category FROM findings ORDER BY id DESC").fetchall()
            return [dict(r) for r in rows]

        if path == "/api/findings" and method == "POST":
            data = json.loads(body)
            cur = conn.execute("INSERT INTO findings (date, text, category) VALUES (?, ?, ?)",
                             (data["date"], data["text"], data.get("category", "insight")))
            conn.commit()
            return {"ok": True, "id": cur.lastrowid}

        if path.startswith("/api/findings/") and method == "DELETE":
            fid = int(path.split("/")[-1])
            conn.execute("DELETE FROM findings WHERE id = ?", (fid,))
            conn.commit()
            return {"ok": True}

        # ── NET WORTH ──
        if path == "/api/networth" and method == "GET":
            rows = conn.execute("SELECT id, date, assets, liabilities, net_worth FROM net_worth ORDER BY id ASC").fetchall()
            return [dict(r) for r in rows]

        if path == "/api/networth" and method == "POST":
            data = json.loads(body)
            a = float(data.get("assets", 0))
            l = float(data.get("liabilities", 0))
            cur = conn.execute("INSERT INTO net_worth (date, assets, liabilities, net_worth) VALUES (?, ?, ?, ?)",
                             (data["date"], a, l, a - l))
            conn.commit()
            return {"ok": True, "id": cur.lastrowid}

        if path.startswith("/api/networth/") and method == "DELETE":
            nid = int(path.split("/")[-1])
            conn.execute("DELETE FROM net_worth WHERE id = ?", (nid,))
            conn.commit()
            return {"ok": True}

        # ── EXPORT ALL ──
        if path == "/api/export" and method == "GET":
            data = {
                "exported_at": datetime.now().isoformat(),
                "settings": {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings").fetchall()},
                "habits": [dict(r) for r in conn.execute("SELECT date, habit_id, completed FROM habits WHERE completed=1").fetchall()],
                "journal": [dict(r) for r in conn.execute("SELECT * FROM journal ORDER BY id DESC").fetchall()],
                "notes": [dict(r) for r in conn.execute("SELECT * FROM principle_notes ORDER BY id ASC").fetchall()],
                "findings": [dict(r) for r in conn.execute("SELECT * FROM findings ORDER BY id DESC").fetchall()],
                "net_worth": [dict(r) for r in conn.execute("SELECT * FROM net_worth ORDER BY id ASC").fetchall()],
            }
            return data

        # ── IMPORT ALL ──
        if path == "/api/import" and method == "POST":
            data = json.loads(body)
            # Clear existing data
            for table in ["habits", "journal", "principle_notes", "findings", "net_worth"]:
                conn.execute(f"DELETE FROM {table}")
            # Import settings
            if "settings" in data:
                for k, v in data["settings"].items():
                    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (k, str(v)))
            # Import habits
            for h in data.get("habits", []):
                conn.execute("INSERT INTO habits (date, habit_id, completed) VALUES (?, ?, 1)", (h["date"], h["habit_id"]))
            # Import journal
            for j in data.get("journal", []):
                conn.execute("INSERT INTO journal (date, text, type, principle) VALUES (?, ?, ?, ?)",
                           (j["date"], j["text"], j.get("type", "daily"), j.get("principle")))
            # Import notes
            for n in data.get("notes", []):
                conn.execute("INSERT INTO principle_notes (principle_id, date, text) VALUES (?, ?, ?)",
                           (n["principle_id"], n["date"], n["text"]))
            # Import findings
            for f in data.get("findings", []):
                conn.execute("INSERT INTO findings (date, text, category) VALUES (?, ?, ?)",
                           (f["date"], f["text"], f.get("category", "insight")))
            # Import net worth
            for nw in data.get("net_worth", []):
                conn.execute("INSERT INTO net_worth (date, assets, liabilities, net_worth) VALUES (?, ?, ?, ?)",
                           (nw["date"], nw["assets"], nw["liabilities"], nw["net_worth"]))
            conn.commit()
            return {"ok": True}

        # ── CHAT ──
        if path == "/api/chat/messages" and method == "GET":
            rows = conn.execute("SELECT id, role, content, created_at FROM chat_messages ORDER BY id ASC").fetchall()
            return [dict(r) for r in rows]

        if path == "/api/chat/send" and method == "POST":
            data = json.loads(body)
            user_msg = data.get("message", "").strip()
            if not user_msg:
                return {"error": "Empty message"}, 400

            api_key = get_api_key()
            if not api_key:
                return {"error": "no_api_key"}, 400

            # Save user message
            conn.execute("INSERT INTO chat_messages (role, content) VALUES ('user', ?)", (user_msg,))
            conn.commit()

            # Build message history (last 20 messages for context)
            history = conn.execute(
                "SELECT role, content FROM chat_messages ORDER BY id DESC LIMIT 20"
            ).fetchall()
            history = [{"role": r["role"], "content": r["content"]} for r in reversed(history)]

            # Call Claude API
            try:
                req_body = json.dumps({
                    "model": "claude-sonnet-4-20250514",
                    "max_tokens": 1024,
                    "system": SYSTEM_PROMPT,
                    "messages": history,
                }).encode("utf-8")

                req = urllib.request.Request(
                    "https://api.anthropic.com/v1/messages",
                    data=req_body,
                    headers={
                        "Content-Type": "application/json",
                        "x-api-key": api_key,
                        "anthropic-version": "2023-06-01",
                    },
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=60) as resp:
                    result = json.loads(resp.read().decode("utf-8"))
                    assistant_msg = result["content"][0]["text"]

                # Save assistant response
                conn.execute("INSERT INTO chat_messages (role, content) VALUES ('assistant', ?)", (assistant_msg,))
                conn.commit()

                return {"ok": True, "message": assistant_msg}

            except urllib.error.HTTPError as e:
                error_body = e.read().decode("utf-8") if e.fp else ""
                if e.code == 401:
                    return {"error": "invalid_api_key", "details": "Your API key is invalid. Check it at console.anthropic.com"}, 401
                return {"error": "api_error", "details": f"Claude API error {e.code}: {error_body}"}, 500
            except Exception as e:
                return {"error": "api_error", "details": str(e)}, 500

        if path == "/api/chat/clear" and method == "POST":
            conn.execute("DELETE FROM chat_messages")
            conn.commit()
            return {"ok": True}

        # ── API KEY ──
        if path == "/api/apikey" and method == "GET":
            key = get_api_key()
            return {"has_key": bool(key), "key_preview": key[:8] + "..." if len(key) > 8 else ""}

        if path == "/api/apikey" and method == "POST":
            data = json.loads(body)
            key = data.get("key", "").strip()
            if not key:
                return {"error": "Empty key"}, 400
            save_api_key(key)
            return {"ok": True}

        return {"error": "Not found"}, 404

    finally:
        conn.close()

# ─── HTTP SERVER ──────────────────────────────────────────────────────────────

class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=os.path.dirname(os.path.abspath(__file__)), **kwargs)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path.startswith("/api/"):
            result = handle_api("GET", parsed.path)
            self._send_json(result)
        elif parsed.path == "/" or parsed.path == "":
            self.path = "/index.html"
            super().do_GET()
        else:
            super().do_GET()

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length).decode("utf-8") if length else None
        result = handle_api("POST", self.path, body)
        self._send_json(result)

    def do_DELETE(self):
        result = handle_api("DELETE", self.path)
        self._send_json(result)

    def _send_json(self, data, status=200):
        if isinstance(data, tuple):
            data, status = data
        response = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", len(response))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(response)

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def log_message(self, format, *args):
        # Quiet logging — only show errors
        if "404" in str(args) or "500" in str(args):
            super().log_message(format, *args)

# ─── MAIN ─────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import socket
    init_db()
    server = HTTPServer(("0.0.0.0", PORT), Handler)

    is_railway = bool(os.environ.get("RAILWAY_ENVIRONMENT"))

    if is_railway:
        print(f"  Millionaire Mind running on port {PORT} (Railway)")
    else:
        # Get local IP for phone access
        local_ip = "unknown"
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            local_ip = s.getsockname()[0]
            s.close()
        except: pass

        print(f"\n  ╔══════════════════════════════════════════════╗")
        print(f"  ║   Millionaire Mind — Dashboard Running       ║")
        print(f"  ║                                              ║")
        print(f"  ║   Laptop:  http://localhost:{PORT}              ║")
        print(f"  ║   Phone:   http://{local_ip}:{PORT}        ║")
        print(f"  ║                                              ║")
        print(f"  ║   Press Ctrl+C to stop                       ║")
        print(f"  ╚══════════════════════════════════════════════╝\n")

        # Open browser after a short delay
        threading.Timer(1.0, lambda: webbrowser.open(f"http://localhost:{PORT}")).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n  Server stopped. Your data is saved in millionaire_mind.db")
        server.server_close()
