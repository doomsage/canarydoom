import os, time, json, requests, flagsmith
env = dict(l.split('=',1) for l in open('.env') if l.startswith('export ') for l in [l[7:].strip()])
SKEY = env['FS_SERVER_KEY'].strip("'"); MKEY = env['FS_MGMT_KEY'].strip("'"); PID = env['FS_PROJECT_ID'].strip("'")
API='https://api.flagsmith.com/api/v1'
H={'Authorization': f'Api-Key {MKEY}'}
N=300
ids=[f'user_{i:03d}' for i in range(1,N+1)]

fs = flagsmith.Flagsmith(environment_key=SKEY, enable_local_evaluation=True, environment_refresh_interval_seconds=5)
time.sleep(4)  # first environment document load

def cohort():
    on=set()
    for i in ids:
        f=fs.get_identity_flags(i)
        if f.is_feature_enabled('checkout_v2'): on.add(i)
    return on

def get_segment():
    r=requests.get(f'{API}/projects/{PID}/segments/', headers=H, timeout=20); r.raise_for_status()
    segs=r.json()['results'] if isinstance(r.json(),dict) else r.json()
    return next(s for s in segs if s['name']=='checkout_v2_rollout')

def set_pct(seg, pct):
    # minimal mutation: change only the % split rule value, keep everything else byte-identical
    body={'name':seg['name'],'description':seg.get('description'),'rules':seg['rules']}
    def fix(rules):
        for r in rules:
            for c in r.get('conditions',[]):
                if c.get('operator')=='PERCENTAGE_SPLIT': c['value']=str(pct)
            fix(r.get('rules',[]) or [])
    fix(body['rules'])
    r=requests.put(f"{API}/projects/{PID}/segments/{seg['id']}/", headers=H, json=body, timeout=20)
    r.raise_for_status(); return r.json()

print('--- Spike A: local eval per identity at 10% ---')
c10=cohort(); print('enabled at 10%:', len(c10), 'of', N)
print('--- Spike B: PATCH segment 10 -> 25 via Management API ---')
seg=get_segment(); print('segment id:', seg['id'])
set_pct(seg,25)
time.sleep(8)  # allow env document refresh
c25=cohort(); print('enabled at 25%:', len(c25), 'of', N)
print('--- Spike D: 10% cohort is subset of 25% cohort:', c10.issubset(c25))
print('--- restore to 10 ---')
seg2=get_segment(); set_pct(seg2,10); time.sleep(8)
c10b=cohort(); print('enabled back at 10%:', len(c10b), 'matches original:', c10b==c10)
print('value check:', fs.get_identity_flags(next(iter(c10))).get_feature_value('checkout_v2'))
