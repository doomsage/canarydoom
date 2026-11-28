# Policy engine (pure code, no LLM). Every proposed change must pass here
# BEFORE an approval record can exist. Rules from the architecture:
# max jump per step, min bake time, min sample, tag canarydoom:managed required,
# refuse identity overrides or shadowing segment overrides, stricter for critical.
import os
import mgmt_api as m

MANAGED_TAG = 'canarydoom:managed'
CRITICAL_TAG = 'canarydoom:critical'
def _rules():
    # env overrides exist so the live demo can compress bake time without
    # weakening the code defaults a real deployment would ship with
    return {
        'normal':   {'max_step_pct': int(os.environ.get('CANARYDOOM_MAX_STEP_PCT', '25')),
                     'min_bake_seconds': int(os.environ.get('CANARYDOOM_MIN_BAKE_S', '1800')),
                     'min_unique_identities': int(os.environ.get('CANARYDOOM_MIN_UNIQUE_IDS', '30'))},
        'critical': {'max_step_pct': int(os.environ.get('CANARYDOOM_CRIT_MAX_STEP_PCT', '10')),
                     'min_bake_seconds': int(os.environ.get('CANARYDOOM_CRIT_MIN_BAKE_S', '3600')),
                     'min_unique_identities': int(os.environ.get('CANARYDOOM_CRIT_MIN_UNIQUE_IDS', '100'))},
    }

class Refusal(Exception):
    pass

def _tags(feature):
    by_id = None
    names = set()
    for t in feature.get('tags') or []:
        if isinstance(t, dict):
            names.add(t['name'])
        elif isinstance(t, int):
            if by_id is None:
                by_id = m.tags_by_id()
            names.add(by_id.get(t, str(t)))
        else:
            names.add(str(t))
    return names

def check_flag_managed(feature):
    tags = _tags(feature)
    if MANAGED_TAG not in tags:
        raise Refusal(f'flag is not tagged {MANAGED_TAG}')
    return 'critical' if CRITICAL_TAG in tags else 'normal'

def check_no_identity_overrides(feature_id, environment_name):
    # identity overrides beat segment rules: a silent divergence between what we
    # change and what those users get. Refuse while any exist.
    overrides = m.identity_overrides(feature_id, environment_name)
    if overrides:
        raise Refusal(f'{len(overrides)} identity override(s) exist on the flag')

def check_no_shadowing_overrides(feature_states, our_segment_id):
    # more than one enabled segment override: priority decides which wins, and a
    # higher-priority one would shadow our change
    others = [fs for fs in feature_states
              if fs.get('enabled') and fs.get('feature_segment') and
              fs['feature_segment'].get('segment') != our_segment_id]
    if others:
        raise Refusal('another enabled segment override exists and may shadow ours')

def check_step(current_pct, target_pct, tier, last_change_ts, now_ts, unique_ids):
    r = _rules()[tier]
    if target_pct <= current_pct:
        return  # reducing exposure only lowers risk; rollbacks are never blocked
    if abs(target_pct - current_pct) > r['max_step_pct']:
        raise Refusal(f"step {current_pct}->{target_pct} exceeds max {r['max_step_pct']} points ({tier})")
    if now_ts - last_change_ts < r['min_bake_seconds']:
        raise Refusal(f"bake time {now_ts-last_change_ts:.0f}s < min {r['min_bake_seconds']}s ({tier})")
    if unique_ids < r['min_unique_identities']:
        raise Refusal(f"unique identities {unique_ids} < min {r['min_unique_identities']} ({tier})")

def validate_proposal(target_pct, now_ts, last_change_ts, unique_ids, environment_name):
    # live reads; raises Refusal with a reason, or returns the tier
    feature = m.feature()
    tier = check_flag_managed(feature)
    check_no_identity_overrides(feature['id'], environment_name)
    seg = m.segment()
    states = m.feature_states(environment_name)
    check_no_shadowing_overrides(states, seg['id'])
    check_step(m.current_pct(seg), target_pct, tier, last_change_ts, now_ts, unique_ids)
    return tier
