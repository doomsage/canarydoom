# Durable core: append-only journal + pre-flight snapshots. SQLite WAL.
# Every state change and every step of a write is journaled BEFORE it matters.
import os, json, time, sqlite3

DB = os.environ.get('CANARYDOOM_JOURNAL_DB', 'canarydoom-journal.db')

def _c():
    c = sqlite3.connect(DB, timeout=30)
    c.execute('PRAGMA journal_mode=WAL')
    c.execute('''CREATE TABLE IF NOT EXISTS journal(
        seq INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, incident_id TEXT,
        kind TEXT, payload TEXT)''')
    return c

def append(incident_id, kind, payload):
    c = _c()
    cur = c.execute('INSERT INTO journal(ts, incident_id, kind, payload) VALUES (?,?,?,?)',
                    (time.time(), incident_id, kind, json.dumps(payload, sort_keys=True, default=str)))
    c.commit(); seq = cur.lastrowid; c.close()
    return seq

def read(incident_id=None):
    c = _c()
    if incident_id:
        rows = c.execute('SELECT seq,ts,incident_id,kind,payload FROM journal WHERE incident_id=? ORDER BY seq', (incident_id,)).fetchall()
    else:
        rows = c.execute('SELECT seq,ts,incident_id,kind,payload FROM journal ORDER BY seq').fetchall()
    c.close()
    return [dict(seq=r[0], ts=r[1], incident_id=r[2], kind=r[3], payload=json.loads(r[4])) for r in rows]

def latest_kind(incident_id):
    rows = read(incident_id)
    return rows[-1]['kind'] if rows else None

def latest_result_ts():
    # wall-clock of the most recent executed change, for policy bake-time checks
    c = _c()
    r = c.execute("SELECT MAX(ts) FROM journal WHERE kind='result'").fetchone()
    c.close()
    return r[0] if r and r[0] else None

def find_interrupted():
    # incidents whose last journal entry is 'intent' or 'executing' (write started, no result)
    c = _c()
    rows = c.execute('''SELECT incident_id, kind, MAX(seq) FROM journal GROUP BY incident_id''').fetchall()
    c.close()
    return [r[0] for r in rows if r[1] in ('intent', 'executing')]
