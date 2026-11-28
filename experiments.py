# Experiment provisioning via the Flagsmith Management API.
# Given a multivariate flag, creates the metric, the experiment and its
# rollout, and starts it: no UI clicking. Results are read back for the
# dashboard. Same writer discipline as mgmt_api: read, write, read-back.
import os, requests
import mgmt_api as m

EXP_FLAG = os.environ.get('CANARYDOOM_EXP_FLAG', 'checkout_layout')
EXP_NAME = os.environ.get('CANARYDOOM_EXP_NAME', 'checkout_layout A/B')
METRIC_NAME = os.environ.get('CANARYDOOM_EXP_METRIC', 'checkout error rate')
METRIC_EVENT = os.environ.get('CANARYDOOM_EXP_EVENT', 'checkout_error')


def _feature():
    r = requests.get(f'{m.API}/projects/{m.PID}/features/', headers=m.H, timeout=20)
    r.raise_for_status()
    feats = r.json()['results'] if isinstance(r.json(), dict) else r.json()
    f = next((x for x in feats if x['name'] == EXP_FLAG), None)
    if not f:
        raise RuntimeError(f'experiment flag not found: {EXP_FLAG}')
    if not f.get('multivariate_options'):
        raise RuntimeError(f'{EXP_FLAG} is not multivariate; experiments need a multivariate flag')
    return f


def _experiments(ek):
    r = requests.get(f'{m.API}/environments/{ek}/experiments/', headers=m.H, timeout=20)
    r.raise_for_status()
    j = r.json()
    return j['results'] if isinstance(j, dict) else j


def _metrics(ek):
    r = requests.get(f'{m.API}/environments/{ek}/experiment-metrics/', headers=m.H, timeout=20)
    r.raise_for_status()
    j = r.json()
    return j['results'] if isinstance(j, dict) else j


def _ensure_metric(ek):
    ex = next((x for x in _metrics(ek) if x['name'] == METRIC_NAME), None)
    if ex:
        return ex['id']
    r = requests.post(f'{m.API}/environments/{ek}/experiment-metrics/', headers=m.H, timeout=20,
                      json={'name': METRIC_NAME, 'aggregation': 'count', 'direction': 'down',
                            'definition': {'version': 1, 'event': METRIC_EVENT}})
    r.raise_for_status()
    return r.json()['id']


def current(environment_name='Development'):
    """The active (else latest) experiment on the experiment flag, or None."""
    ek = m.env_key(environment_name)
    f = _feature()
    def fid(e):
        v = e.get('feature')
        return v.get('id') if isinstance(v, dict) else v
    exps = [e for e in _experiments(ek) if fid(e) == f['id']]
    if not exps:
        return None
    live = next((e for e in exps if e.get('status') in ('created', 'running', 'paused')), None)
    return live or exps[-1]


def provision(hypothesis, environment_name='Development'):
    """Create and start an experiment on the multivariate flag. Idempotent:
    an already-active experiment is returned unchanged (one per feature)."""
    ek = m.env_key(environment_name)
    f = _feature()
    ex = current(environment_name)
    if ex and ex.get('status') in ('created', 'running', 'paused'):
        return {'experiment': ex, 'created': False}
    mid = _ensure_metric(ek)
    mv = [{'multivariate_feature_option': o['id'], 'percentage_allocation': 50}
          for o in f['multivariate_options']]
    body = {'feature': f['id'], 'name': EXP_NAME, 'hypothesis': hypothesis,
            'metrics': [{'metric': str(mid), 'expected_direction': 'decrease'}],
            'experiment_rollout': {'enabled': True,
                                   'rollout_percentage': 100,
                                   'feature_state_value': {'type': 'boolean', 'value': 'true'},
                                   'multivariate_feature_state_values': mv}}
    r = requests.post(f'{m.API}/environments/{ek}/experiments/', headers=m.H, json=body, timeout=20)
    r.raise_for_status()
    exp = r.json()
    s = requests.post(f"{m.API}/environments/{ek}/experiments/{exp['id']}/start/",
                      headers=m.H, timeout=20)
    s.raise_for_status()
    back = requests.get(f"{m.API}/environments/{ek}/experiments/{exp['id']}/",
                        headers=m.H, timeout=20)
    back.raise_for_status()
    return {'experiment': back.json(), 'created': True}


def results(experiment_id, environment_name='Development'):
    ek = m.env_key(environment_name)
    r = requests.get(f'{m.API}/environments/{ek}/experiments/{experiment_id}/results/',
                     headers=m.H, timeout=20)
    r.raise_for_status()
    return r.json()
