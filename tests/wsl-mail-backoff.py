"""Deterministic timer test. Uses temporary state and a simulated UTC clock."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import runpy
import tempfile

module = runpy.run_path(str(Path(__file__).parents[1] / 'lab/mail-admin.py'))
timer = module['scheduled']
domain = 'aksara.mail.test'
box = 'alice@' + domain
second = 'team@' + domain


class Clock(datetime):
    instant = datetime(2026, 1, 1, 3, tzinfo=timezone.utc)

    @classmethod
    def now(cls, tz):
        return cls.instant


def test(root):
    settings = dict(enabled=True, mailbox='', time='02:00', keep=2)
    failing = True
    calls = []

    def command(args, **kwargs):
        calls.append(args)
        if failing and '--offsite' in args and box in args:
            raise OSError('simulated failure')
        return SimpleNamespace(stdout='a' * 64)

    timer.__globals__.update(CONFIG=root, DOMAINS=[domain], datetime=Clock,
                            current=lambda: ({box: [], second: []}, {}),
                            policy=lambda d: settings, offsite=lambda d: dict(enabled=True),
                            check_s3=Mock(), subprocess=SimpleNamespace(run=command, PIPE=-1,
                            CalledProcessError=RuntimeError, SubprocessError=RuntimeError),
                            traceback=Mock(), deliver_notice=Mock())
    status = lambda: module['read_state'](box)
    for n, minutes in enumerate([1, 2, 4, 8, 16, 32, 60, 60], 1):
        timer()
        job = status()['pending']['automatic']
        assert job['attempt'] == n
        due = Clock.instant + timedelta(minutes=minutes)
        assert datetime.fromisoformat(job['nextRetry']) == due
        Clock.instant = due - timedelta(seconds=1)
        count = len(calls)
        timer()
        assert len(calls) == count
        Clock.instant = due
    failing = False
    timer()
    timer()
    assert not status()['pending'] and len(status()['history']) == 9
    assert not module['status'](domain)['failed']
    assert len([args for args in calls if second in args]) == 2
    assert len([args for args in calls if box in args and '--offsite' not in args]) == 1
    assert all('error' not in row for row in module['backup_status']([domain]))
    for _ in range(52):
        module['run_offsite'](box)
    assert len(status()['history']) == 50
    failing = True
    module['save_retry'](dict(domain=domain, limit=2, initial=3, maximum=5), [domain])
    Clock.instant += timedelta(days=1)
    timer()
    for minutes in (3, 5):
        pending = status()['pending']['automatic']
        Clock.instant += timedelta(minutes=minutes)
        assert datetime.fromisoformat(pending['nextRetry']) == Clock.instant
        timer()
    pending = status()['pending']['automatic']
    assert pending['attempt'] == 3 and 'nextRetry' not in pending
    count = len(calls)
    Clock.instant += timedelta(hours=1)
    timer()
    assert len(calls) == count
    notices = timer.__globals__['deliver_notice']
    assert notices.call_count == 1
    module['run_offsite'](box, control=dict(action='cancel_retry', kind='automatic', token=pending['failedAt']))
    module['save_retry'](dict(domain=domain, limit=8, initial=1, maximum=10), [domain])
    timer()
    assert not status()['pending'] and len(calls) == count and status()['history'][0]['cancelled']
    Clock.instant += timedelta(days=1)
    failing = False
    timer()
    assert status()['completed'] == Clock.instant.date().isoformat()
    assert notices.call_count == 1  # Cancellation is not recovery.
    notices.reset_mock()
    notices.side_effect = OSError('delivery unavailable')
    failing = True
    Clock.instant += timedelta(days=1)
    module['save_retry'](dict(domain=domain, limit=0, initial=1, maximum=1), [domain])
    timer()
    event, = status()['outbox']
    assert not event['recovered'] and notices.call_count == 1
    assert event['attempts'] == 1 and datetime.fromisoformat(event['lastAttempt']) == Clock.instant
    Clock.instant += timedelta(seconds=59)
    timer()
    assert notices.call_count == 1 and len(status()['outbox']) == 1
    Clock.instant += timedelta(seconds=1)
    timer()
    retried, = status()['outbox']
    assert retried['incident'] == event['incident'] and retried['attempts'] == 2 and not retried['recovered']
    assert notices.call_count == 2
    notices.side_effect = None
    Clock.instant += timedelta(minutes=2)
    timer()
    timer()
    assert not status()['outbox'] and notices.call_count == 3
    calls = [call.args for call in notices.call_args_list]
    assert all(args[0] == box for args in calls)
    assert all(args[1]['incident'] == event['incident'] for args in calls)
    assert [args[1]['attempts'] for args in calls] == [1, 2, 3]
    failing = False
    Clock.instant += timedelta(days=1)
    timer()
    timer()
    recovery = notices.call_args.args[1]
    assert recovery['incident'] == event['incident'] and recovery['recovered']
    assert notices.call_count == 4 and not status()['incidents']
    print('PASS deferred delivery, stable incident and single automatic recovery')
    print('PASS custom backoff, exactly two retries, cancellation and next daily backup')
    print('PASS automatic backoff, cap, mailbox isolation, recovery and history limit')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        test(Path(tmp))
