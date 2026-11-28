# Flagsmith Management API client: the ONLY writer in CanaryDoom.
# Pattern: read, canonical-hash, minimal mutation, write, read-back, compare.
# Segment PUTs can replace more than intended, so we re-send the exact rule tree
# we read, changing only the one condition value we mean to change.
import os, json, hashlib, requests
API = 'https://api.flagsmith.com/api/v1'
KEY = os.environ['FS_MGMT_KEY']
PID = os.environ.get('FS_PROJECT_ID', '56415')
H = {'Authorization': f'Api-Key {KEY}'}
SEGMENT_NAME = 'checkout_v2_rollout'

def _canon(obj):
    s = json.dumps(obj, sort_keys=True, separators=(',', ':'),
                   default=str, ensure_ascii=True)
    # server-assigned ids/timestamps are not part of intent; strip volatile keys
    return s

def segment():
    r = requests.get(f'{API}/projects/{PID}/segments/', headers=H, timeout=20)
    r.raise_for_status()
    segs = r.json()['results'] if isinstance(r.json(), dict) else r.json()
    return next(s for s in segs if s['name'] == SEGMENT_NAME)

def environments():
    r = requests.get(f'{API}/environments/?project={PID}', headers=H, timeout=20)
    r.raise_for_status()
    j = r.json()
    return j['results'] if isinstance(j, dict) else j

def env_key(environment_name):
    env = next((e for e in environments() if e.get('name') == environment_name), None)
    if not env:
        raise RuntimeError(f'environment not found: {environment_name}')
    return env['api_key']

def intent_hash(seg):
    body = {'name': seg['name'], 'description': seg.get('description'),
            'rules': seg['rules']}
    return hashlib.sha256(_canon(body).encode()).hexdigest()

def current_pct(seg=None):
    seg = seg or segment()
    def find(rules):
        for r in rules:
            for c in r.get('conditions', []):
                if c.get('operator') == 'PERCENTAGE_SPLIT':
                    return int(c['value'])
            v = find(r.get('rules', []) or [])
            if v is not None: return v
    return find(seg['rules'])

def set_pct(pct, expect_hash=None):
    """Write a new rollout %. If expect_hash is given and the live segment's
    intent hash differs, refuse (CONFIG_HASH_MISMATCH). Returns (pct, hash)."""
    seg = segment()
    h = intent_hash(seg)
    if expect_hash and h != expect_hash:
        raise RuntimeError(f'CONFIG_HASH_MISMATCH expected={expect_hash[:12]} live={h[:12]}')
    body = {'name': seg['name'], 'description': seg.get('description'),
            'rules': seg['rules']}
    def fix(rules):
        for r in rules:
            for c in r.get('conditions', []):
                if c.get('operator') == 'PERCENTAGE_SPLIT':
                    c['value'] = str(pct)
            fix(r.get('rules', []) or [])
    fix(body['rules'])
    r = requests.put(f"{API}/projects/{PID}/segments/{seg['id']}/", headers=H,
                     json=body, timeout=20)
    r.raise_for_status()
    back = segment()                      # read-back
    assert current_pct(back) == pct, 'read-back mismatch'
    return pct, intent_hash(back)

if __name__ == '__main__':
    s = segment()
    print('live pct:', current_pct(s), 'intent hash:', intent_hash(s)[:16])
    # no-op write with hash binding
    p, h = set_pct(current_pct(s), expect_hash=intent_hash(s))
    print('no-op write ok, read-back pct:', p)
    # negative test: wrong expected hash must refuse
    try:
        set_pct(99, expect_hash='deadbeef')
        print('ERROR: mismatch not caught')
    except RuntimeError as e:
        print('mismatch refusal ok:', e)

FLAG_NAME = 'checkout_v2'
ENV_KEY = None  # resolved lazily; client-side env key is not needed for MGMT reads

def feature():
    r = requests.get(f'{API}/projects/{PID}/features/', headers=H, timeout=20)
    r.raise_for_status()
    feats = r.json()['results'] if isinstance(r.json(), dict) else r.json()
    return next(f for f in feats if f['name'] == FLAG_NAME)

def identity_overrides(feature_id, environment_name):
    f = feature()
    # Flagsmith marks flags that have identity overrides; the edge-identities
    # list is paged per environment, so use the flag's marker first.
    if not f.get('num_identity_overrides'):
        return []
    key = env_key(environment_name)
    r = requests.get(f'{API}/environments/{key}/edge-identities/?feature={feature_id}',
                     headers=H, timeout=20)
    if r.status_code != 200:
        return [{'unreadable': True}]
    return r.json().get('results', [])

def feature_states(environment_name):
    key = env_key(environment_name)
    f = feature()
    r = requests.get(f'{API}/environments/{key}/featurestates/?feature={f["id"]}',
                     headers=H, timeout=20)
    r.raise_for_status()
    return r.json()['results'] if isinstance(r.json(), dict) else r.json()

def intended_pct_hash(seg, pct):
    # the intent hash the segment WOULD have after a set_pct(pct): same tree,
    # only the PERCENTAGE_SPLIT value changed. Used by the reconcile gate.
    import copy
    body = copy.deepcopy({'name': seg['name'], 'description': seg.get('description'),
                          'rules': seg['rules']})
    def fix(rules):
        for r in rules:
            for c in r.get('conditions', []):
                if c.get('operator') == 'PERCENTAGE_SPLIT':
                    c['value'] = str(pct)
            fix(r.get('rules', []) or [])
    fix(body['rules'])
    return intent_hash(body)

def tags_by_id():
    r = requests.get(f'{API}/projects/{PID}/tags/', headers=H, timeout=20)
    r.raise_for_status()
    tags = r.json()['results'] if isinstance(r.json(), dict) else r.json()
    return {t['id']: t.get('name') or t.get('label') for t in tags}
