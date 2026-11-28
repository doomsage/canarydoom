# Approval service: one record per proposal. Bound to an exact action hash AND
# the expected current config hash. Single use, expires. Executor accepts only
# an approval_id. LLM never sees this write path.
import os, json, time, uuid, sqlite3, hashlib

DB = os.environ.get('CANARYDOOM_JOURNAL_DB', 'canarydoom-journal.db')

def _c():
    c = sqlite3.connect(DB, timeout=30)
    c.execute('PRAGMA journal_mode=WAL')
    c.execute('''CREATE TABLE IF NOT EXISTS approvals(
        approval_id TEXT PRIMARY KEY, incident_id TEXT, flag TEXT, environment TEXT,
        action_hash TEXT, expected_config_hash TEXT, action TEXT,
        created_at REAL, expires_at REAL, approved INTEGER DEFAULT 0,
        approved_at REAL, consumed INTEGER DEFAULT 0, consumed_at REAL,
        refused TEXT)''')
    return c

def action_hash(action):
    return hashlib.sha256(json.dumps(action, sort_keys=True, separators=(',', ':')).encode()).hexdigest()

def create(incident_id, flag, environment, action, expected_config_hash, ttl_seconds=900):
    a = dict(approval_id=str(uuid.uuid4()), incident_id=incident_id, flag=flag,
             environment=environment, action_hash=action_hash(action),
             expected_config_hash=expected_config_hash, action=json.dumps(action, sort_keys=True),
             created_at=time.time(), expires_at=time.time() + ttl_seconds)
    c = _c()
    c.execute('''INSERT INTO approvals(approval_id,incident_id,flag,environment,action_hash,
        expected_config_hash,action,created_at,expires_at) VALUES (?,?,?,?,?,?,?,?,?)''',
        tuple(a[k] for k in ('approval_id','incident_id','flag','environment','action_hash',
                             'expected_config_hash','action','created_at','expires_at')))
    c.commit(); c.close()
    return a['approval_id']

def get(approval_id):
    c = _c()
    cur = c.execute('SELECT * FROM approvals WHERE approval_id=?', (approval_id,))
    r = cur.fetchone()
    cols = [d[0] for d in cur.description]; c.close()
    return dict(zip(cols, r)) if r else None

def approve(approval_id):
    # the human click. NOT consumption: the executor still re-checks everything.
    c = _c()
    cur = c.execute('''UPDATE approvals SET approved=1, approved_at=? WHERE approval_id=?
                       AND approved=0 AND refused IS NULL AND expires_at>?''',
                    (time.time(), approval_id, time.time()))
    n = cur.rowcount; c.commit(); c.close()
    return n == 1

def consume(approval_id):
    # atomic single use: exactly one executor run can pass this point
    c = _c()
    cur = c.execute('''UPDATE approvals SET consumed=1, consumed_at=? WHERE approval_id=?
                       AND approved=1 AND consumed=0 AND refused IS NULL AND expires_at>?''',
                    (time.time(), approval_id, time.time()))
    n = cur.rowcount; c.commit(); c.close()
    return n == 1

def refuse(approval_id, reason):
    c = _c()
    c.execute('UPDATE approvals SET refused=? WHERE approval_id=?', (reason, approval_id))
    c.commit(); c.close()
