"""Panel-managed Sieve filters and vacation replies. Sieve/Dovecot commands are faked."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile

spec = importlib.util.spec_from_file_location('mail_admin', Path(__file__).parent.parent / 'lab' / 'mail-admin.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

rules = [
    dict(field='subject', op='contains', value='promo "diskon"', action='folder', target='Promo'),
    dict(field='from', op='is', value='spam@example.com', action='discard', target=''),
]
normalized = m.validate_sieve_rules(rules)
assert normalized == rules
assert m.validate_sieve_rules([dict(field='from', op='contains', value='x', action='discard', target=None)])[0]['target'] == ''
vacation = dict(enabled=True, subject='Sedang cuti "singkat"', message='Halo,\n.Saya cuti.\r\nTerima kasih.', days=3)
assert m.validate_vacation(vacation)['message'] == 'Halo,\n.Saya cuti.\nTerima kasih.'
assert m.validate_vacation(dict(enabled=False, subject='', message='', days=7))['enabled'] is False

script = m.sieve_script(normalized, m.validate_vacation(vacation))
assert script.startswith('require ["fileinto", "vacation"];\n')
assert 'if header :contains "subject" "promo \\"diskon\\"" {\n  fileinto "Promo"; stop;\n}' in script
assert 'if header :is "from" "spam@example.com" {\n  discard; stop;\n}' in script
assert 'vacation :days 3 :subject "Sedang cuti \\"singkat\\"" text:\nHalo,\n..Saya cuti.\nTerima kasih.\n.\n;\n' in script
assert m.sieve_script([], dict(enabled=False, subject='', message='', days=7)) == ''


def rejected(fn, value):
    try:
        fn(value)
    except ValueError:
        return
    raise AssertionError(f'accepted invalid value: {value!r}')


for bad in [
    None, {}, [dict(field='body', op='contains', value='x', action='discard', target='')],
    [dict(field='from', op='matches', value='x', action='discard', target='')],
    [dict(field='from', op='contains', value='', action='discard', target='')],
    [dict(field='from', op='contains', value='x', action='discard', target='Folder')],
    [dict(field='from', op='contains', value='x', action='redirect', target='tim@example.com')],
    [dict(field='from', op='contains', value='x', action='folder', target='../lain')],
    [dict(field='from', op='contains', value='x', action='folder', target='/Promo')],
    [dict(field='from', op='contains', value='x', action='folder', target='A//B')],
    [dict(field='from', op='contains', value='x', action='folder', target='')],
    [dict(field='from', op='contains', value='a\nb', action='discard', target='')],
    [dict(field='from', op='contains', value='x' * 121, action='discard', target='')],
    [dict(field='from', op='contains', value='x', action='discard', target='', extra=1)],
    [dict(field='from', op='contains', value='x', action='discard', target='')] * 21,
]:
    rejected(m.validate_sieve_rules, bad)
for bad in [
    None, {}, dict(enabled=True, subject='', message='x', days=7),
    dict(enabled=True, subject='x', message=' ', days=7),
    dict(enabled=True, subject='x\ny', message='x', days=7),
    dict(enabled=True, subject='x', message='x', days=0),
    dict(enabled=True, subject='x', message='x', days=31),
    dict(enabled=True, subject='x', message='x', days=True),
    dict(enabled=True, subject='x', message='x' * 1001, days=7),
    dict(enabled=True, subject='x', message='x', days=7, extra=1),
    dict(enabled=False, subject='x', message='x' * 1001, days=7),
]:
    rejected(m.validate_vacation, bad)

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    m.CONFIG = root
    m.os.fchown = lambda *args: None
    (root / 'dovecot.conf').write_text('')
    state = {'scripts': {}, 'active': '', 'queries': []}

    def fake_run(*args, **options):
        state['queries'].append(args)
        if args[0] == 'sievec':
            candidate = Path(args[1])
            assert candidate.is_file() and candidate.read_text().startswith('require')
            return b''
        assert args[0] == 'doveadm'
        if args[3] == 'mailbox':
            assert args[4] in ('list', 'create') and args[6] == 'alice@aksara.mail.test'
            if args[4] == 'list':
                return ('INBOX\n' + ('Junk\n' if state.get('junk') else '')).encode()
            state['junk'] = True
            return b''
        command = args[4]
        key = args[6]
        assert key == 'alice@aksara.mail.test'
        if command == 'list':
            return ''.join(name + (' ACTIVE' if name == state['active'] else '') + '\n'
                           for name in sorted(state['scripts'])).encode()
        if command == 'put':
            state['scripts'][args[7]] = options['input'].decode()
        elif command == 'activate':
            assert args[7] in state['scripts']
            state['active'] = args[7]
        elif command == 'deactivate':
            state['active'] = ''
        elif command == 'delete':
            state['scripts'].pop(args[7], None)
            if state['active'] == args[7]:
                state['active'] = ''
        else:
            raise AssertionError(args)
        return b''

    m.run = fake_run
    key = 'alice@aksara.mail.test'
    initial = m.sieve_info(key)
    assert initial == {'rules': [], 'vacation': m.sieve_defaults(), 'antispam': m.sieve_antispam_defaults(),
                       'active': '', 'script_active': False, 'previous': '', 'scripts': []}, initial
    default_script = m.sieve_script([], m.sieve_defaults())
    spam = dict(enabled=True, action='junk', whitelist=['friend@example.test'], blacklist=['*@bad.test', 'spam@example.test'])
    script = m.sieve_script([], m.sieve_defaults(), spam)
    assert script.startswith('require ["fileinto"];\n')
    assert 'if allof(header :is "X-Spam-Flag" "YES", not anyof(address :is "from" "friend@example.test")) {\n  fileinto "Junk"; stop;\n}\n' in script
    assert 'if anyof(address :domain :is "from" "bad.test", address :is "from" "spam@example.test") {\n  fileinto "Junk"; stop;\n}\n' in script
    discard = dict(spam, action='discard', whitelist=[], blacklist=['spam@example.test'])
    script = m.sieve_script([], m.sieve_defaults(), discard)
    assert not script.startswith('require') and 'discard; stop;' in script
    for bad in [None, {}, dict(spam, extra=1), dict(spam, enabled=1), dict(spam, action='redirect'),
                dict(spam, whitelist='friend@example.test'), dict(spam, whitelist=['friend@example.test'] * 2),
                dict(spam, whitelist=['bad']), dict(spam, whitelist=['friend@example.test'], blacklist=['friend@example.test'])]:
        rejected(m.validate_sieve_antispam, bad)
    # Saving an empty configuration keeps an empty state and creates no script.
    empty = m.sieve_change(dict(action='sieve_save', rules=[], vacation=m.sieve_defaults()), 7, key)
    assert empty['active'] == '' and empty['script_active'] is False
    assert not m.sieve_state_path(key).exists() and not state['scripts']

    # A previously active script is remembered, then restored when panel filters are cleared.
    state['scripts']['roundcube'] = 'keep;'
    state['active'] = 'roundcube'
    saved = m.sieve_change(dict(action='sieve_save', rules=normalized, vacation=vacation), 7, key)
    assert saved['active'] == m.SIEVE_SCRIPT and saved['script_active'] is True and saved['previous'] == 'roundcube'
    assert saved['rules'] == normalized and saved['vacation']['enabled'] is True
    assert state['scripts'][m.SIEVE_SCRIPT] == m.sieve_script(normalized, m.validate_vacation(vacation))
    stored = json.loads(m.sieve_state_path(key).read_text())
    assert stored['previous'] == 'roundcube' and stored['rules'] == normalized
    assert m.sieve_info(key)['script_active'] is True
    # A second save while active keeps the remembered previous script.
    saved = m.sieve_change(dict(action='sieve_save', rules=[normalized[0]], vacation=m.sieve_defaults()), 7, key)
    assert saved['previous'] == 'roundcube' and saved['rules'] == [normalized[0]]
    cleared = m.sieve_change(dict(action='sieve_save', rules=[], vacation=m.sieve_defaults()), 7, key)
    assert cleared['active'] == 'roundcube' and cleared['script_active'] is False
    assert m.SIEVE_SCRIPT not in state['scripts'] and not m.sieve_state_path(key).exists()

    # Saving without a previous script deactivates the panel script when cleared.
    state['active'] = ''
    state['scripts'].pop('roundcube', None)
    saved = m.sieve_change(dict(action='sieve_save', rules=[], vacation=dict(vacation, days=5)), 7, key)
    assert saved['active'] == m.SIEVE_SCRIPT and saved['vacation']['days'] == 5 and saved['previous'] == ''
    cleared = m.sieve_change(dict(action='sieve_save', rules=[], vacation=m.sieve_defaults()), 7, key)
    assert cleared['active'] == '' and cleared['scripts'] == []

    # Per-mailbox spam actions are part of the panel script and survive clearing user filters.
    saved = m.sieve_change(dict(action='sieve_save', rules=[], vacation=m.sieve_defaults(), antispam=spam), 7, key)
    assert saved['antispam'] == spam and saved['script_active'] is True and saved['previous'] == ''
    assert state['scripts'][m.SIEVE_SCRIPT] == m.sieve_script([], m.sieve_defaults(), spam)
    cleared = m.sieve_change(dict(action='sieve_save', rules=[], vacation=m.sieve_defaults()), 7, key)
    assert cleared['antispam'] == spam and cleared['script_active'] is True
    disabled = m.sieve_change(dict(action='sieve_save', rules=[], vacation=m.sieve_defaults(),
                                   antispam=m.sieve_antispam_defaults()), 7, key)
    assert disabled['antispam'] == m.sieve_antispam_defaults() and disabled['script_active'] is False
    assert not m.sieve_state_path(key).exists()

    for bad in [dict(action='sieve_save', rules=normalized, vacation=vacation, extra=1),
                dict(action='sieve_save', rules=[], vacation=bad), dict(action='sieve_save', extra=1),
                dict(action='sieve_save', rules=[], vacation=m.sieve_defaults(), antispam=dict(spam, action='redirect')),
                dict(action='sieve_save', rules=[], vacation=m.sieve_defaults(), antispam=dict(spam, whitelist=['x']))]:
        rejected(lambda payload: m.sieve_save(payload, 7, key), bad)

print('mail sieve OK')
