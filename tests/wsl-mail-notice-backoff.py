"""Run as root in WSL. Only temporary state and simulated delivery are used."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import runpy

m = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'lab/mail-admin.py'))
env = m['flush_notices'].__globals__
a, b = m['DOMAINS']
key = 'alice@' + a
start = datetime(2026, 1, 1, tzinfo=timezone.utc)
calls = []
saved = set()


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return start + timedelta(minutes=minute)


def deliver(key, event):
    calls.append(minute)
    if minute < 13:
        raise OSError('unavailable')
    saved.add(event['incident'])


def check(condition):
    try:
        condition()
    except ValueError:
        return
    raise AssertionError('unexpected acceptance')


with TemporaryDirectory() as directory:
    env.update(CONFIG=Path(directory), datetime=Clock, deliver_notice=deliver)
    policy = dict(action='notice_retry_policy', domain=a, limit=3, initial=2, maximum=5)
    check(lambda: m['apply'](policy, 'other', b))
    for invalid in [dict(limit=True), dict(limit=31), dict(initial=0), dict(maximum=1), dict(maximum=1441)]:
        check(lambda: m['save_retry'](policy | invalid, (a,)))
    m['save_retry'](policy, (a,))
    assert m['notice_retry'](b) == m['retry_policy'](a) == dict(limit=10, initial=1, maximum=60)
    assert (Path(directory) / ('delivery-retry-' + a + '.json')).stat().st_mode & 0o777 == 0o600
    minute = 0
    state = {'history': []}
    m['queue_notice'](state, 'manual')
    state['outbox'][0]['recipient'] = key
    m['save_offsite_state'](key, state)
    first = state['outbox'][0]['token']
    for minute in range(13):
        for _ in range(2):
            state = m['read_state'](key)
            m['flush_notices'](key, state)
    assert calls == [0, 2, 6, 11], calls
    row, = m['notice_history'](key, state)
    assert row['nextRetry'] is None and row['retries'] == 3
    check(lambda: m['control_notice'](key, first, 'resend_notice', 42))
    minute = 13
    m['save_retry'](policy | dict(limit=0), (a,))
    m['flush_notices'](key, state)
    assert len(calls) == 4
    sent, = m['control_notice'](key, row['token'], 'resend_notice', 42)['notices']
    assert sent['status'] == 'sent' and sent['retries'] == 3
    check(lambda: m['control_notice'](key, row['token'], 'resend_notice', 42))
    m['flush_notices'](key, m['read_state'](key))
    assert len(saved) == 1 and len(calls) == 5
    minute = 0
    state = m['read_state'](key)
    m['queue_notice'](state, 'manual', recovered=True)
    state['outbox'][0]['recipient'] = key
    m['save_offsite_state'](key, state)
    minute = 15
    m['flush_notices'](key, state)
    assert len(calls) == 6
    m['save_retry'](policy, (a,))
    m['flush_notices'](key, state)
    assert len(calls) == 7 and not state['outbox']
    print('PASS backoff 2/4/5, cap, disable/resume, replay, manual resend, isolation')

    assert [e['result'] for e in state['notice_audit']] == ['sent']
    minute = 0
    m['queue_notice'](state, 'automatic')
    state['outbox'][0]['recipient'] = key
    m['save_offsite_state'](key, state)
    token = state['outbox'][0]['token']

    def resend(actor):
        try:
            m['control_notice'](key, token, 'resend_notice', actor)
            return actor
        except ValueError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        winner, = filter(None, pool.map(resend, [51, 52]))
    state = m['read_state'](key)
    failed, sent = state['notice_audit']
    assert failed['actor'] == winner and failed['result'] == 'failed'
    assert sent['actor'] == 42 and sent['result'] == 'sent'
    assert len(calls) == 9 and token not in str(state['notice_audit'])
    for i in range(26):
        action = 'pause_notice' if i % 2 == 0 else 'resume_notice'
        token = state['outbox'][0]['token']
        m['control_notice'](key, token, action, 100 + i)
        state = m['read_state'](key)
    assert [e['actor'] for e in state['notice_audit']] == list(range(125, 100, -1))
    print('PASS concurrent failed resend recorded once, actor identity and 25-entry retention')

    retention = dict(action='audit_retention', domain=a, limit=100)
    check(lambda: m['apply'](retention, 'other', b))
    m['save_audit_retention'](retention, (a,))
    for i in range(102):
        action = 'pause_notice' if i % 2 == 0 else 'resume_notice'
        m['control_notice'](key, state['outbox'][0]['token'], action, 200 + i)
        state = m['read_state'](key)
    assert [e['actor'] for e in state['notice_audit']] == list(range(301, 201, -1))
    assert len(state['cleanup_history']) == 25
    assert all(e['source']=='rolling' and e['removed']==1 for e in state['cleanup_history'])
    for mailbox in ('second@'+a, 'budi@'+b):
        m['write'](m['state_path'](mailbox), m['json'].dumps(dict(history=[],notice_audit=state['notice_audit'][:10])), 0o600)
    m['save_audit_retention'](dict(retention, limit=1, confirm=True), (a,))
    assert m['audit_policy'](b) == (25, 0)
    assert len(m['read_state']('budi@'+b)['notice_audit']) == 10
    assert len(m['read_state']('second@'+a)['notice_audit']) == 1
    assert m['read_state'](key)['outbox'] == state['outbox']
    m['control_notice'](key, state['outbox'][0]['token'], 'pause_notice', 302)
    m['save_audit_retention'](retention, (a,))
    assert [e['actor'] for e in m['read_state'](key)['notice_audit']] == [302]
    print('PASS rolling retention at 100 and 1, domain-wide trim, tenant isolation and outbox preservation')

    import json
    now = Clock.now(timezone.utc)
    cutoff = now - timedelta(days=1)
    zone = timezone(timedelta(hours=7))
    def entry_at(delta):
        return dict(actor=delta, time=(cutoff + timedelta(microseconds=delta)).astimezone(zone).isoformat())
    entries = [entry_at(i) for i in (1, 0, -1)]
    rules = dict(retention, days=1, confirm=True)
    for bad in (-1, 366, True, None, '7', 1.5):
        check(lambda: m['save_audit_retention'](dict(rules, days=bad), (a,)))
    check(lambda: m['save_audit_retention'](dict(rules, confirm=False), (a,)))
    check(lambda: m['save_audit_retention'](rules, (b,)))
    m['save_audit_retention'](rules, (a,))
    for mailbox in (key, 'budi@'+b):
        state = m['read_state'](mailbox)
        state['notice_audit'] = entries
        m['write'](m['state_path'](mailbox), json.dumps(state), 0o600)
    before = m['read_state'](key)
    assert m['notice_response'](key, before)['noticeAudit'] == entries[:1]
    m['clean_audit'](a, now)
    after = m['read_state'](key)
    logs = after.pop('cleanup_history')
    assert logs[0]['source'] == 'timer' and logs[0]['removed'] == 2 and logs[0]['actor'] is None
    assert logs[1:] == before['cleanup_history'][:24]
    before.pop('cleanup_history')
    assert after == dict(before, notice_audit=entries[:1])
    assert m['read_state']('budi@'+b)['notice_audit'] == entries
    minute += 1
    m['save_audit_retention'](dict(rules,days=0), (a,))
    assert not m['read_state'](key)['notice_audit']
    m['save_audit_retention'](dict(rules, days=365), (a,))
    m['save_audit_retention'](retention, (a,))
    assert m['audit_policy'](a) == (100,365)
    print('PASS UTC +/-1 microsecond, exact expiry, disabled, 365 days, no resurrection, tenant isolation')

    # Preview multiple mailboxes without writing, then invalidate one same-size snapshot.
    now = Clock.now(timezone.utc)
    records = [dict(actor=i,time=(now-timedelta(days=i)).isoformat()) for i in range(5)]
    second = 'second@'+a
    for mailbox in (key, second):
        state = m['read_state'](mailbox)
        state['notice_audit'] = records
        m['write'](m['state_path'](mailbox), json.dumps(state), 0o600)
    before = {k:m['read_state'](k) for k in (key, second, 'budi@'+b)}
    query = dict(action='preview_audit_cleanup',domain=a,limit=3,days=2)
    check(lambda: m['apply'](query, 7, b))
    preview = m['apply'](query, 7, a)['preview']
    assert preview['remove'] == 6 and [r['keep'] for r in preview['rows']] == [2,2]
    assert all(m['read_state'](k)==v for k,v in before.items())
    cmd = dict(query,action='clean_audit',token=preview['token'],confirm=True)
    check(lambda: m['apply'](cmd, 8, a))
    check(lambda: m['apply'](cmd, 7, b))
    check(lambda: m['apply'](dict(cmd,confirm=1), 7, a))
    state = m['read_state'](second)
    state['notice_audit'][-1]['actor'] = 555
    m['write'](m['state_path'](second), json.dumps(state), 0o600)
    check(lambda: m['apply'](cmd, 7, a))
    assert m['read_state'](key)==before[key]
    cmd['token'] = m['apply'](query, 7, a)['preview']['token']
    assert m['apply'](cmd, 7, a)['removed'] == 6
    check(lambda: m['apply'](cmd, 7, a))
    for mailbox in (key,second):
        state = m['read_state'](mailbox)
        logs = state.pop('cleanup_history')
        assert logs[1:] == before[mailbox].pop('cleanup_history', [])[:24]
        assert state == dict(before[mailbox],notice_audit=records[:2])
        assert logs[0]['source'] == 'manual' and logs[0]['actor'] == 7
        assert (logs[0]['before'], logs[0]['removed'], logs[0]['remaining']) == (5,3,2)
    assert m['read_state']('budi@'+b) == before['budi@'+b]
    assert m['audit_policy'](a) == (100,365)
    print('PASS read-only preview, age/count, stale snapshot, actor, confirmation, replay and tenant isolation')

    history = dict(action='audit_cleanup_history', domain=a)
    check(lambda: m['apply'](history, 8, b))
    rows = m['apply'](history, 7, a)['cleanups']
    assert len(rows)==25 and all(row['address'].endswith('@'+a) for row in rows)
    assert m['apply'](dict(history,domain=b),8,b)['cleanups'] == []
    print('PASS cleanup history counts, rolling cap and domain isolation')

    setting = dict(action='cleanup_retention',domain=a,limit=100)
    check(lambda: m['apply'](setting,8,b))
    m['apply'](setting,7,a)
    assert m['cleanup_policy'](b)==(25,0)
    foreign = m['read_state']('budi@'+b)
    foreign['cleanup_history'] = rows[:4]
    m['write'](m['state_path']('budi@'+b),json.dumps(foreign),0o600)
    state = m['read_state'](key)
    for i in range(102):
        minute += 1
        state['notice_audit'] = records
        m['commit_audit'](key,state,records[:1],(1,0),'policy',i+1)
    assert [r['actor'] for r in m['read_state'](key)['cleanup_history']] == list(range(102,2,-1))
    assert len(m['apply'](history,7,a)['cleanups'])==100
    check(lambda: m['apply'](dict(setting,limit=1,confirm=1),7,a))
    result = m['apply'](dict(setting,limit=1,confirm=True),7,a)
    assert len(result['cleanups'])==1 and result['cleanups'][0]['actor']==102
    for mailbox in (key,second):
        assert len(m['read_state'](mailbox)['cleanup_history'])==1
    m['apply'](setting,7,a)
    assert len(m['apply'](history,7,a)['cleanups'])==2
    assert m['read_state']('budi@'+b)==foreign
    assert m['read_state'](key)['notice_audit']==records[:1]
    assert (Path(directory)/('cleanup-retention-'+a+'.json')).stat().st_mode & 0o777 == 0o600
    print('PASS cleanup history rolling retention, multi-mailbox trim, permissions, audit and tenant isolation')

    cutoff = Clock.now(timezone.utc) - timedelta(days=1)
    original = {k:m['read_state'](k) for k in (key,second)}
    before = {}
    for k, offsets in ((key,(3,2,1,0)), (second,(1,0,-1))):
        before[k] = dict(original[k],cleanup_history=[entry_at(i) for i in offsets])
        m['write'](m['state_path'](k),json.dumps(before[k]),0o600)
    query = dict(action='preview_cleanup_history',domain=a,limit=2,days=1)
    check(lambda: m['apply'](query,8,b))
    preview = m['apply'](query,7,a)['preview']
    assert preview['remove']==4 and preview['rows']==[
        dict(address=key,total=4,remove=2,keep=2),dict(address=second,total=3,remove=2,keep=1)]
    assert [(r['address'],r['time'],r['reason']) for r in preview['details']] == [
        (k,entry_at(i)['time'],reason) for k,i,reason in
        [(key,1,'limit'),(key,0,'age'),(second,0,'age'),(second,-1,'age')]]
    for page in (True,0,-1,2,'1'):
        check(lambda: m['apply'](dict(query,page=page,token=preview['token']),7,a))
    for mailbox in ('',key,second):
        for reason in ('','age','limit'):
            filtered = dict(query,mailbox=mailbox,reason=reason,token=preview['token'])
            result = m['apply'](filtered,7,a)['preview']
            expected = [r for r in preview['details'] if (not mailbox or r['address']==mailbox)
                        and (not reason or r['reason']==reason)]
            assert result['details']==expected and result['matched']==len(expected)
            assert result['remove']==4 and result['token']==preview['token']
            check(lambda: m['apply'](filtered,8,b))
            selection = dict(filtered,action='clean_cleanup_history',filtered=True,
                             token=result['selectionToken'],confirm=True)
            check(lambda: m['apply'](selection,8,b))
            check(lambda: m['apply'](selection,8,a))
            check(lambda: m['apply'](dict(selection,confirm=1),7,a))
            if not expected or not (mailbox or reason):
                check(lambda: m['apply'](selection,7,a))
                continue
            assert m['apply'](selection,7,a)==dict(removed=len(expected))
            check(lambda: m['apply'](selection,7,a))
            for k,state in before.items():
                deleted = {r['time'] for r in expected if r['address']==k}
                remaining = [r for r in state['cleanup_history'] if r['time'] not in deleted]
                assert m['read_state'](k)==dict(state,cleanup_history=remaining)
                m['write'](m['state_path'](k),json.dumps(state),0o600)
            assert m['read_state']('budi@'+b)==foreign
    print('PASS filtered cleanup mailbox, reason, combination, empty, actor, replay and foreign state')
    individual = dict(query,action='clean_cleanup_history',picks=[4,1],confirm=True,token=preview['pickToken'])
    for bad in ([],[True],[0],[-1],[1,1],[1,5],['1'],None,1):
        check(lambda: m['apply'](dict(individual,picks=bad),7,a))
    for change in (dict(confirm=1),dict(token=preview['token']),dict(reason='age'),dict(filtered=True)):
        check(lambda: m['apply'](dict(individual,**change),7,a))
    check(lambda: m['apply'](individual,8,a))
    check(lambda: m['apply'](individual,8,b))
    assert all(m['read_state'](k)==v for k,v in before.items())
    assert m['apply'](individual,7,a)==dict(removed=2)
    check(lambda: m['apply'](individual,7,a))
    for k,index in ((key,2),(second,2)):
        rows = before[k]['cleanup_history']
        assert m['read_state'](k)==dict(before[k],cleanup_history=rows[:index]+rows[index+1:])
        m['write'](m['state_path'](k),json.dumps(before[k]),0o600)
    assert m['read_state']('budi@'+b)==foreign
    print('PASS manual picks across mailboxes, exact remaining state, invalid picks and tenant isolation')
    check(lambda: m['apply'](dict(query,mailbox='budi@'+b),7,a))
    check(lambda: m['apply'](dict(query,reason='unknown'),7,a))
    check(lambda: m['apply'](dict(query,token=preview['token']),8,b))
    cmd = dict(query,action='clean_cleanup_history',token=preview['token'],confirm=True)
    for invalid in (dict(cmd,confirm=False),dict(cmd,confirm=1),dict(cmd,limit=3),
                    dict(cmd,token=''),dict(cmd,action='clean_audit')):
        check(lambda: m['apply'](invalid,7,a))
    check(lambda: m['apply'](cmd,8,a))
    check(lambda: m['apply'](cmd,8,b))
    assert all(m['read_state'](k)==v for k,v in before.items())
    before[second]['cleanup_history'][-1]['actor'] = 999
    m['write'](m['state_path'](second),json.dumps(before[second]),0o600)
    check(lambda: m['apply'](individual,7,a))
    check(lambda: m['apply'](cmd,7,a))
    assert m['read_state'](key)==before[key]
    cmd['token'] = m['apply'](query,7,a)['preview']['token']
    assert m['apply'](cmd,7,a)==dict(removed=4)
    check(lambda: m['apply'](cmd,7,a))
    empty = m['apply'](query,7,a)['preview']
    assert empty['remove']==0 and empty['details']==[]
    assert m['cleanup_policy'](a)==(100,0) and m['read_state']('budi@'+b)==foreign
    for k,n in ((key,2),(second,1)):
        assert m['read_state'](k)==dict(before[k],cleanup_history=before[k]['cleanup_history'][:n])
        m['write'](m['state_path'](k),json.dumps(original[k]),0o600)
    print('PASS history preview, confirmation, stale token, audit and tenant isolation')

    age = dict(setting, days=1, confirm=True)
    for bad in (-1,366,None,False,1.5,'7'):
        check(lambda: m['apply'](dict(age,days=bad),7,a))
    check(lambda: m['apply'](age,8,b))
    check(lambda: m['apply'](dict(age,confirm=False),7,a))
    m['apply'](age,7,a)
    now = Clock.now(timezone.utc)
    cutoff = now - timedelta(days=1)
    state = m['read_state'](key)
    state['cleanup_history'] = [entry_at(i) for i in (1,0,-1)]
    m['write'](m['state_path'](key),json.dumps(state),0o600)
    assert len(m['apply'](history,7,a)['cleanups']) == 2
    m['prune_cleanup_history'](a, now)
    assert m['read_state'](key) == dict(state,cleanup_history=[entry_at(1)])
    minute += 1
    m['apply'](dict(age,days=0),7,a)
    assert not m['read_state'](key)['cleanup_history']
    m['apply'](dict(age,days=365),7,a)
    m['apply'](setting,7,a)
    assert m['cleanup_policy'](a)==(100,365)
    assert m['read_state']('budi@'+b)==foreign
    print('PASS cleanup age UTC +/-1 microsecond, disable, 365 days, no resurrection, tenant isolation')
