"""SQLite is the source of truth; each write is committed before inference."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import hashlib
import secrets
import sqlite3
import uuid


def now():
    return datetime.now(timezone.utc).isoformat()


def encode(value):
    return json.dumps(value, ensure_ascii=False)


class Store:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with self.db() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS profiles (
                    id TEXT PRIMARY KEY, csrf TEXT NOT NULL, state TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS chats (
                    id TEXT PRIMARY KEY, profile TEXT NOT NULL REFERENCES profiles(id),
                    title TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY, chat TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                    role TEXT NOT NULL, content TEXT NOT NULL, created TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'done', meta TEXT NOT NULL DEFAULT '{}',
                    request_id TEXT, UNIQUE(chat, request_id));
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY, profile TEXT NOT NULL REFERENCES profiles(id),
                    key TEXT NOT NULL, value TEXT NOT NULL, source_id INTEGER NOT NULL,
                    quote TEXT NOT NULL, updated TEXT NOT NULL, UNIQUE(profile, key));
                CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
                    profile UNINDEXED, body, tokenize='unicode61');
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY, profile TEXT NOT NULL REFERENCES profiles(id),
                    kind TEXT NOT NULL, title TEXT NOT NULL, payload TEXT NOT NULL, created TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS feedback (
                    message_id INTEGER PRIMARY KEY REFERENCES messages(id), action TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS messages_chat ON messages(chat,id);
                CREATE INDEX IF NOT EXISTS events_profile ON events(profile,id);
            """)
            # A server restart must never leave a permanently spinning message.
            db.execute("UPDATE messages SET status='error', meta=json_set(meta,'$.error',?) WHERE status='pending'",
                       ("Сервер перезапущен. Сообщение сохранено; можно повторить ответ.",))

    @contextmanager
    def db(self):
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def profile(self, pid):
        with self.db() as db:
            row = db.execute("SELECT * FROM profiles WHERE id=?", (pid,)).fetchone()
        return {"id": row["id"], "csrf": row["csrf"], "state": json.loads(row["state"])} if row else None

    def create_profile(self, state):
        pid = uuid.uuid4().hex
        with self.db() as db:
            db.execute("INSERT INTO profiles VALUES (?,?,?)", (pid, secrets.token_urlsafe(32), encode(state)))
        return self.profile(pid)

    def save_state(self, pid, state, events=()):
        with self.db() as db:
            db.execute("UPDATE profiles SET state=? WHERE id=?", (encode(state), pid))
            for event in events:
                db.execute("INSERT INTO events(profile,kind,title,payload,created) VALUES (?,?,?,?,?)",
                           (pid, event["kind"], event["title"], encode(event["payload"]), now()))

    def events(self, pid, limit=100):
        with self.db() as db:
            rows = db.execute("SELECT * FROM events WHERE profile=? ORDER BY id DESC LIMIT ?", (pid, limit)).fetchall()
        return [{**dict(row), "payload": json.loads(row["payload"])} for row in rows]

    def new_chat(self, pid, greeting, meta):
        cid = uuid.uuid4().hex
        with self.db() as db:
            db.execute("INSERT INTO chats VALUES (?,?,?,?,?)", (cid, pid, "Новый разговор", now(), now()))
            db.execute("INSERT INTO messages(chat,role,content,created,meta) VALUES (?,?,?,?,?)",
                       (cid, "assistant", greeting, now(), encode(meta)))
        return cid

    def chats(self, pid):
        with self.db() as db:
            return [dict(row) for row in db.execute("SELECT * FROM chats WHERE profile=? ORDER BY updated DESC", (pid,))]

    def chat(self, cid, pid):
        with self.db() as db:
            row = db.execute("SELECT * FROM chats WHERE id=? AND profile=?", (cid, pid)).fetchone()
        return dict(row) if row else None

    def messages(self, cid):
        with self.db() as db:
            rows = db.execute("SELECT m.*,f.action AS feedback FROM messages m LEFT JOIN feedback f ON f.message_id=m.id WHERE chat=? ORDER BY m.id", (cid,)).fetchall()
        return [{**dict(row), "meta": json.loads(row["meta"])} for row in rows]

    def message(self, mid, pid):
        with self.db() as db:
            row = db.execute("SELECT m.* FROM messages m JOIN chats c ON c.id=m.chat WHERE m.id=? AND c.profile=?", (mid, pid)).fetchone()
        return {**dict(row), "meta": json.loads(row["meta"])} if row else None

    def pending(self, pid):
        with self.db() as db:
            row = db.execute("SELECT m.id,m.chat,m.created,m.meta FROM messages m JOIN chats c ON c.id=m.chat WHERE c.profile=? AND m.status='pending'", (pid,)).fetchone()
        return {**dict(row), "meta": json.loads(row["meta"])} if row else None

    def find_request(self, cid, rid):
        with self.db() as db:
            row = db.execute("SELECT id FROM messages WHERE chat=? AND request_id=?", (cid, rid)).fetchone()
        return row["id"] if row else None

    def add_user(self, cid, content, rid, meta):
        with self.db() as db:
            cursor = db.execute("INSERT INTO messages(chat,role,content,created,status,meta,request_id) VALUES (?,?,?,?,?,?,?)",
                                (cid, "user", content, now(), "pending", encode(meta), rid))
            db.execute("UPDATE chats SET updated=?,title=CASE WHEN title='Новый разговор' THEN ? ELSE title END WHERE id=?", (now(), content[:44], cid))
            return cursor.lastrowid

    def update_message(self, mid, status, meta):
        with self.db() as db:
            db.execute("UPDATE messages SET status=?,meta=? WHERE id=?", (status, encode(meta), mid))

    def finish(self, mid, cid, reply, meta):
        with self.db() as db:
            db.execute("INSERT INTO messages(chat,role,content,created,meta) VALUES (?,?,?,?,?)", (cid, "assistant", reply, now(), encode(meta)))
            db.execute("UPDATE messages SET status='done' WHERE id=?", (mid,))
            db.execute("UPDATE chats SET updated=? WHERE id=?", (now(), cid))

    def memories(self, pid):
        with self.db() as db:
            return [dict(row) for row in db.execute("SELECT * FROM memories WHERE profile=? ORDER BY id DESC", (pid,))]

    def remember(self, pid, key, value, mid, quote):
        # Identity/preferences are replaceable slots; explicit notes are a corpus.
        if key == "заметка":
            key += ":" + hashlib.sha256(value.casefold().encode()).hexdigest()[:12]
        with self.db() as db:
            old = db.execute("SELECT * FROM memories WHERE profile=? AND key=?", (pid, key)).fetchone()
            if old and old["value"] == value:
                return None
            db.execute("INSERT INTO memories(profile,key,value,source_id,quote,updated) VALUES (?,?,?,?,?,?) ON CONFLICT(profile,key) DO UPDATE SET value=excluded.value,source_id=excluded.source_id,quote=excluded.quote,updated=excluded.updated", (pid, key, value, mid, quote, now()))
            row = db.execute("SELECT * FROM memories WHERE profile=? AND key=?", (pid, key)).fetchone()
            db.execute("DELETE FROM memory_fts WHERE rowid=?", (row["id"],))
            db.execute("INSERT INTO memory_fts(rowid,profile,body) VALUES (?,?,?)", (row["id"], pid, key + ": " + value))
            return {"id":row["id"], "before":old["value"] if old else None, "after":value, "source_id":mid, "quote":quote}

    def forget(self, pid, mid):
        with self.db() as db:
            row = db.execute("SELECT id FROM memories WHERE id=? AND profile=?", (mid, pid)).fetchone()
            if not row:
                return False
            db.execute("DELETE FROM memories WHERE id=?", (mid,))
            db.execute("DELETE FROM memory_fts WHERE rowid=?", (mid,))
        return True

    def search_memories(self, pid, query, limit=5):
        with self.db() as db:
            rows = db.execute("SELECT m.*,bm25(memory_fts) AS rank FROM memory_fts JOIN memories m ON m.id=memory_fts.rowid WHERE memory_fts MATCH ? AND m.profile=? ORDER BY rank LIMIT ?", (query, pid, limit)).fetchall()
        return [dict(r) for r in rows]

    def add_feedback(self, mid, action):
        with self.db() as db:
            try:
                db.execute("INSERT INTO feedback VALUES (?,?)", (mid, action))
            except sqlite3.IntegrityError:
                return False
        return True
