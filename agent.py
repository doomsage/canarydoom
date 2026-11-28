# CanaryDoom release agent. The LLM investigates and proposes; code enforces the
# rules; a human approves. The agent module has NO write credential path: its
# only way to change anything is stage(), which creates a bound approval on the
# control plane. All numbers in a plan come from tool calls, never from the LLM.
import json, os, re, time, urllib.request, urllib.error
import agent_tools as T
import mgmt_api as m

CONTROL_BASE = os.environ.get('CONTROL_BASE', 'https://canarydoom-control.onrender.com')
GEMINI_KEY = os.environ.get('GEMINI_API_KEY')
GEMINI_MODEL = os.environ.get('GEMINI_MODEL', 'gemini-2.5-flash')

SCHEMA_HINT = (
    'Reply with strict JSON only: {"facts": [..], "assumptions": [..], '
    '"proposed_action": {"kind": "set_rollout_pct", "pct": <int 0-100>} or null, '
    '"reasoning": "<2-4 sentences>", "risks": [..]}. Numbers must be copied from '
    'the evidence pack, never invented.')

def gather_evidence():
    ev = {}
    for name in ('inspect_flag', 'inspect_segment', 'cohort_stats',
                 'sample_error_payloads', 'recent_changes'):
        try:
            ev[name] = T.call_tool(name)
        except Exception as e:
            ev[name] = {'error': str(e)[:200]}
    return ev

def _fallback_plan(goal, ev):
    """Deterministic plan when the LLM is unavailable. Rules, not prose."""
    if re.search(r"\b(not|don'?t|do not|never|no|keep|hold|stay|without|mat|nahi|nahin)\b", goal, re.I):
        return {'facts': [], 'assumptions': ['goal contains a negation or hold instruction; no action inferred without the LLM'], 'proposed_action': None, 'reasoning': 'Deterministic fallback plan (LLM unavailable). The goal reads like a hold or negative instruction, so nothing is proposed.', 'risks': []}
    m_pct = re.search(r'(\d{1,3})\s*%', goal)
    target = int(m_pct.group(1)) if m_pct else None
    facts, assumptions = [], []
    coh = ev.get('cohort_stats', {})
    if 'enabled_count' in coh:
        facts.append(f"live cohort: {coh['enabled_count']}/{coh['identities']} identities see checkout_v2")
    errs = ev.get('sample_error_payloads', {})
    if 'error_events' in errs:
        facts.append(f"recent errors: {errs['error_events']} of {errs['total_events']} sampled events")
    action = None
    if target is not None and 0 <= target <= 100:
        action = {'kind': 'set_rollout_pct', 'pct': target}
        assumptions.append(f'target {target}% parsed from the goal text')
    else:
        assumptions.append('no explicit target percentage in the goal; no action proposed')
    return {'facts': facts, 'assumptions': assumptions, 'proposed_action': action,
            'reasoning': 'Deterministic fallback plan (LLM unavailable).', 'risks': []}

import urllib.error
GEMINI_CHAIN = [GEMINI_MODEL] + [x for x in os.environ.get('GEMINI_FALLBACK_MODELS', 'gemini-3.5-flash,gemini-3-flash-preview,gemini-3.5-flash-lite,gemini-3.1-flash-lite').split(',') if x and x != GEMINI_MODEL]

def _gemini_call(prompt):
    """Retry transient 429/5xx with backoff, then fall through the model chain.
    Returns (parsed_json, model_used). Raises only when every model failed."""
    body = {'contents': [{'parts': [{'text': prompt}]}],
            'generationConfig': {'response_mime_type': 'application/json', 'temperature': 0.2}}
    last = None
    deadline = time.time() + 50  # overall budget so the UI never waits minutes
    for model in GEMINI_CHAIN:
        if time.time() > deadline:
            break
        url = f'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_KEY}'
        for attempt in range(3):
            try:
                req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                             headers={'Content-Type': 'application/json'})
                with urllib.request.urlopen(req, timeout=max(5, min(20, deadline - time.time()))) as r:
                    out = json.load(r)
                text = out['candidates'][0]['content']['parts'][0]['text']
                parsed = json.loads(text)
                if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
                    parsed = parsed[0]
                if not isinstance(parsed, dict):
                    raise ValueError('model returned non-object JSON')
                return parsed, model
            except urllib.error.HTTPError as e:
                last = f'{model} HTTP {e.code}'
                # 429 here is a per-model quota bucket: retrying the same model
                # only burns time, so go straight to the next model in the chain
                if e.code in (500, 502, 503, 504) and attempt < 2:
                    time.sleep(1.5 * (2 ** attempt)); continue
                break  # 404 / 400 / exhausted retries: next model
            except (ValueError, KeyError, IndexError) as e:
                last = f'{model} bad response: {str(e)[:60]}'
                break
            except Exception as e:
                last = f'{model} {str(e)[:60]}'
                if attempt < 2: time.sleep(1.5); continue
                break
    raise RuntimeError(last or 'gemini unavailable')

def _gemini_plan(goal, ev):
    prompt = (f'You are CanaryDoom, a release agent for a Flagsmith-managed checkout service. '
              f'Goal from the operator: {goal}\n\nEvidence pack (JSON, gathered live):\n'
              f'{json.dumps(ev, default=str)[:6000]}\n\n{SCHEMA_HINT}')
    return _gemini_call(prompt)

_INTENT = re.compile(r"roll ?back|revert|undo|disable|turn off|switch off|kill|increase|raise|bump|ramp|expand|reduce|lower|decrease|cut|halve|double|enable|turn on|full|everyone|all users|fully|none|zero|bada|badha|kam|band|chalu|kar do", re.I)
_DESTRUCT = re.compile(r"\b(delete|remove|destroy|drop|wipe|archive)\b", re.I)

def _sanity(goal, p):
    """Deterministic guard after the LLM: never turn a vague, out-of-range or
    unsupported goal into a rollout proposal the operator did not ask for."""
    if not isinstance(p, dict) or not p.get('proposed_action'):
        return p
    why = None
    nums = [int(x) for x in re.findall(r'(\d{1,4})\s*%', goal)]
    if _DESTRUCT.search(goal):
        why = 'CanaryDoom can only change the rollout percentage of checkout_v2. It cannot delete or archive flags. Say what rollout you want instead, for example "roll back to 0%".'
    elif any(n > 100 for n in nums):
        why = f'{max(nums)}% is out of range. A rollout percentage must be between 0 and 100.'
    elif not nums and not _INTENT.search(goal):
        why = 'That goal does not say what rollout change you want, so no action was proposed. Try "raise checkout_v2 rollout to 20%" or "roll back checkout_v2".'
    if why:
        p['proposed_action'] = None
        p.setdefault('assumptions', []).append(why)
        p['guard'] = why
    return p

def plan(goal):
    """Natural-language goal -> evidence-backed plan. Facts/assumptions separated."""
    ev = gather_evidence()
    if GEMINI_KEY:
        try:
            p, used = _gemini_plan(goal, ev)
            p['llm'] = used
        except Exception as e:
            p = _fallback_plan(goal, ev)
            p['llm'] = f'fallback (gemini error: {str(e)[:120]})'
    else:
        p = _fallback_plan(goal, ev)
        p['llm'] = 'fallback (no GEMINI_API_KEY)'
    p = _sanity(goal, p)
    p['evidence'] = ev
    p['goal'] = goal
    return p

def stage(p, incident_id=None, ttl_seconds=900, local=None):
    """Stage the plan's proposed action for human approval. Hash-bound."""
    action = p.get('proposed_action')
    if not action:
        return {'staged': False, 'reason': 'plan has no proposed_action'}
    try:
        seg = m.segment()
        h = m.intent_hash(seg)
    except Exception as e:
        return {'staged': False, 'reason': f'cannot read live config: {e}'}
    incident_id = incident_id or f'agent-{int(time.time())}'
    data = json.dumps({'incident_id': incident_id, 'flag': T.FLAG_NAME,
                       'environment': 'Development', 'action': action,
                       'expected_config_hash': h, 'ttl_seconds': ttl_seconds}).encode()
    if local is not None:
        # In-process call: avoids an HTTP round trip through the public proxy to ourselves.
        obj, code = local(json.loads(data))
        if code != 200:
            return {'staged': False, 'reason': f"refused by control plane: {obj.get('error', code)}"}
        return {'staged': True, 'incident_id': incident_id, 'approval_url': obj['url'],
                'approval_id': obj['approval_id'], 'config_hash': h}
    req = urllib.request.Request(f'{CONTROL_BASE}/api/stage', data=data, method='POST',
                                 headers={'Content-Type': 'application/json'})
    try:
        out = json.load(urllib.request.urlopen(req, timeout=30))
    except urllib.error.HTTPError as e:
        try: msg = json.load(e).get('error', str(e))
        except Exception: msg = str(e)
        return {'staged': False, 'reason': f'refused by control plane: {msg}'}
    except Exception as e:
        return {'staged': False, 'reason': f'stage failed: {e}'}
    return {'staged': True, 'incident_id': incident_id, 'approval_url': out['url'],
            'approval_id': out['approval_id'], 'config_hash': h}


RC_SCHEMA = (
    'Reply with strict JSON only: {"summary": "<2-3 sentences linking the errors '
    'to a specific config value>", "linked_config": {"flag": ..., "value": ...}, '
    '"error_evidence": ["<short quotes from error payloads>"], '
    '"suggested_action": {"kind": "set_rollout_pct", "pct": <int>} or null}. '
    'Use only values present in the evidence pack.')

_RC_CACHE = {'t': 0, 'v': None}

def root_cause(incident_id=None):
    if _RC_CACHE['v'] is not None and time.time() - _RC_CACHE['t'] < 30:
        return _RC_CACHE['v']  # absorb double-taps; brief is stale-safe for 30s
    out = _root_cause_uncached(incident_id)
    _RC_CACHE.update(t=time.time(), v=out)
    return out

def _root_cause_uncached(incident_id=None):
    """Link sampled error payloads to a remote config value. Numbers from tools."""
    ev = {'sample_error_payloads': T.call_tool('sample_error_payloads'),
          'inspect_flag': T.call_tool('inspect_flag'),
          'cohort_stats': T.call_tool('cohort_stats')}
    if not GEMINI_KEY:
        errs = ev['sample_error_payloads']
        return {'summary': 'Deterministic fallback: LLM unavailable.',
                'linked_config': None, 'error_evidence': [],
                'suggested_action': {'kind': 'set_rollout_pct', 'pct': 0} if errs.get('error_events') else None,
                'llm': 'fallback (no GEMINI_API_KEY)', 'evidence': ev}
    prompt = (f'You are CanaryDoom investigating errors in a Flagsmith-managed checkout service. '
              f'Link the error payloads to the exact remote config value that plausibly causes them.\n\n'
              f'Evidence pack (JSON, gathered live):\n{json.dumps(ev, default=str)[:6000]}\n\n{RC_SCHEMA}')
    brief, used = _gemini_call(prompt)
    brief['llm'] = used
    brief['evidence'] = ev
    return brief

if __name__ == '__main__':
    import sys
    goal = ' '.join(sys.argv[1:]) or 'raise checkout_v2 rollout to 15%'
    p = plan(goal)
    print(json.dumps({k: v for k, v in p.items() if k != 'evidence'}, indent=1))
