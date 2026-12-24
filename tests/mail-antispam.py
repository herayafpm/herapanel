"""Antispam settings validation, SpamAssassin config, Postfix milter toggle and rollback."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile

spec = importlib.util.spec_from_file_location('mail_admin', Path(__file__).parent.parent / 'lab' / 'mail-admin.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def rejected(fn, *args, **kwargs):
    try:
        fn(*args, **kwargs)
    except ValueError:
        return
    raise AssertionError(f'accepted invalid arguments: {args!r}')


defaults = m.antispam_defaults()
assert defaults == dict(enabled=False, required_score=5, whitelist=[], blacklist=[], rewrite_subject=False)
good = dict(enabled=True, required_score=4, whitelist=['Friend@Example.test', '*@trusted.test'],
            blacklist=['spammer@example.test'], rewrite_subject=True)
normalized = m.validate_antispam(good)
assert normalized == dict(enabled=True, required_score=4, whitelist=['friend@example.test', '*@trusted.test'],
                          blacklist=['spammer@example.test'], rewrite_subject=True), normalized
for bad in [None, {}, dict(good, extra=1), dict(good, enabled=1), dict(good, rewrite_subject='no'),
            dict(good, required_score=0), dict(good, required_score=21), dict(good, required_score=True),
            dict(good, whitelist='friend@example.test'), dict(good, whitelist=['bad address']),
            dict(good, whitelist=['friend@example.test'] * 2), dict(good, whitelist=['a@b']),
            dict(good, whitelist=['friend@example.test'], blacklist=['friend@example.test']),
            dict(good, blacklist=['x@bad\nline']), dict(good, blacklist=['a@b.test'] * 51)]:
    rejected(m.validate_antispam, bad)
cf = m.antispam_cf(normalized)
assert 'required_score 4\n' in cf and 'whitelist_from friend@example.test\n' in cf
assert 'whitelist_from *@trusted.test\n' in cf and 'blacklist_from spammer@example.test\n' in cf
assert 'rewrite_header Subject [SPAM]\n' in cf and 'report_safe 0\n' in cf
assert 'rewrite_header' not in m.antispam_cf(dict(normalized, rewrite_subject=False))
postfix = 'myhostname = mail.hera.test\nsmtpd_policy_service_timeout = 5s\n'
enabled = m.antispam_postfix(postfix, True)
assert m.ANTISPAM_BEGIN in enabled and 'smtpd_milters = unix:/var/spool/postfix/spamass/spamass.sock' in enabled
assert 'milter_protocol = 2' in enabled and enabled.strip().endswith(m.ANTISPAM_END)
assert m.antispam_postfix(enabled, False) == postfix
assert m.antispam_postfix(m.antispam_postfix(postfix, True), True) == enabled

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    m.CONFIG = root / 'mail'
    m.POSTFIX = m.CONFIG / 'postfix'
    m.ANTISPAM_DIR = m.CONFIG / 'spamassassin'
    m.ANTISPAM_STATE = m.CONFIG / 'antispam.json'
    m.ANTISPAM_CF = m.ANTISPAM_DIR / 'local.cf'
    m.ANTISPAM_AVAILABLE = True
    m.POSTFIX.mkdir(parents=True)
    m.POSTFIX.joinpath('main.cf').write_text(postfix)
    m.os.fchown = lambda *args: None
    m.antispam_owner = lambda info: True
    m.antispam_available = lambda: True
    assert m.antispam_read() == defaults
    calls = []
    original_run = m.run
    def fake_run(*args, **opts):
        calls.append(args)
        return b''
    m.run = fake_run
    try:
        assert m.antispam_save(dict(good, action='antispam_save'), 7)['enabled'] is True
        assert m.antispam_read() == normalized
        assert 'smtpd_milters' in m.POSTFIX.joinpath('main.cf').read_text()
        assert m.ANTISPAM_CF.is_file() and 'required_score 4' in m.ANTISPAM_CF.read_text()
        assert calls[-3:] == [('postfix', '-c', m.POSTFIX, 'check'), ('postfix', '-c', m.POSTFIX, 'reload'),
                              ('systemctl', 'restart', 'spamd.service')], calls
        # Disabling removes the milter block and updates the configuration.
        disabled = dict(normalized, enabled=False, rewrite_subject=False)
        m.antispam_save(dict(disabled, action='antispam_save'), 7)
        assert m.POSTFIX.joinpath('main.cf').read_text() == postfix
        assert 'rewrite_header' not in m.ANTISPAM_CF.read_text()
        # A reload failure restores all files and the previous milter state.
        before_state = m.antispam_read()
        before_main = m.POSTFIX.joinpath('main.cf').read_text()
        before_cf = m.ANTISPAM_CF.read_text()
        def broken(*args, **opts):
            calls.append(args)
            if args[:1] == ('systemctl',):
                raise m.subprocess.CalledProcessError(1, args)
            return b''
        m.run = broken
        rejected(m.antispam_save, dict(good, action='antispam_save'), 7)
        assert m.antispam_read() == before_state
        assert m.POSTFIX.joinpath('main.cf').read_text() == before_main
        assert m.ANTISPAM_CF.read_text() == before_cf
        # Unsafe state files are rejected.
        m.run = fake_run
        m.ANTISPAM_STATE.chmod(0o644)
        rejected(m.antispam_read)
        m.ANTISPAM_STATE.chmod(0o600)
        m.ANTISPAM_STATE.write_text(json.dumps(good))
        assert m.antispam_read()['enabled'] is True
        m.ANTISPAM_STATE.write_text('{}')
        rejected(m.antispam_read)
        m.ANTISPAM_STATE.write_text('{' + 'x' * 70000)
        rejected(m.antispam_read)
        m.ANTISPAM_STATE.unlink()
        other = root / 'other.json'
        other.write_text(json.dumps(good))
        m.ANTISPAM_STATE.symlink_to(other)
        rejected(m.antispam_read)
        m.ANTISPAM_STATE.unlink()
        m.antispam_available = lambda: False
        rejected(m.antispam_save, dict(good, action='antispam_save'), 7)
    finally:
        m.run = original_run
print('mail-antispam OK')
