import json, time, requests
env = dict(l.split('=',1) for l in open('.env') if l.startswith('export ') for l in [l[7:].strip()])
SKEY = env['FS_SERVER_KEY'].strip("'"); MKEY = env['FS_MGMT_KEY'].strip("'"); PID = env['FS_PROJECT_ID'].strip("'")
API='https://api.flagsmith.com/api/v1'
H={'Authorization': f'Api-Key {MKEY}'}
def log(*a):
    print(*a, flush=True)
def get_seg():
    segs=requests.get(f'{API}/projects/{PID}/segments/', headers=H, timeout=20).json()
    segs=segs['results'] if isinstance(segs,dict) else segs
    return next(s for s in segs if s['name']=='checkout_v2_rollout')
def set_pct(pct):
    seg=get_seg()
    body={'name':seg['name'],'description':seg.get('description'),'rules':seg['rules']}
    def fix(rules):
        for r in rules:
            for c in r.get('conditions',[]):
                if c.get('operator')=='PERCENTAGE_SPLIT': c['value']=str(pct)
            fix(r.get('rules',[]) or [])
    fix(body['rules'])
    requests.put(f"{API}/projects/{PID}/segments/{seg['id']}/", headers=H, json=body, timeout=20).raise_for_status()
def doc_pct():
    d=requests.get(f'{API}/environment-document/', headers={'X-Environment-Key': SKEY}, timeout=20).json()
    for s in d.get('project',{}).get('segments',[]):
        if s['name']=='checkout_v2_rollout':
            return s['rules'][0]['rules'][0]['conditions'][0]['value']
t0=time.time(); set_pct(25); log('PUT 25 done at t=0')
seen=None
while time.time()-t0 < 420:
    v=doc_pct()
    if v=='25': seen=time.time()-t0; break
    time.sleep(10)
log('env doc showed 25 after', None if seen is None else round(seen,1), 's')
t1=time.time(); set_pct(10); log('PUT 10 (restore) sent')
seen=None
while time.time()-t1 < 420:
    if doc_pct()=='10': seen=time.time()-t1; break
    time.sleep(10)
log('env doc back to 10 after', None if seen is None else round(seen,1), 's')
