"""Validate shared milter composition and outbound relay/DKIM config rendering without root."""
import argparse
import importlib.util
import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
import sys
import tempfile

LAB = Path(__file__).resolve().parents[1] / 'lab'
sys.path.insert(0, str(LAB))
import mailmilter

spec = importlib.util.spec_from_file_location('configure_deliverability',
                                              Path(__file__).resolve().parents[1] / 'deploy' / 'configure-mail-deliverability.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

base = ('myhostname = mail.hera.test\n'
        'default_transport = error:external delivery disabled\n'
        'relay_transport = error:external relay disabled\n')
spam = mailmilter.apply(base, True, False)
assert 'smtpd_milters = unix:/var/spool/postfix/spamass/spamass.sock' in spam
combined = mailmilter.apply(base, True, True)
assert 'smtpd_milters = unix:/var/spool/postfix/spamass/spamass.sock, inet:127.0.0.1:8892' in combined
assert 'non_smtpd_milters = unix:/var/spool/postfix/spamass/spamass.sock, inet:127.0.0.1:8892' in combined
assert mailmilter.apply(combined, True, True) == combined
assert mailmilter.apply(combined, True, False) == spam
assert '\nsmtpd_milters = inet:127.0.0.1:8892\n' in mailmilter.apply(combined, False, True)
assert 'smtpd_milters' not in mailmilter.apply(combined, False, False)

relay = {'host': 'smtp.example.test', 'port': 587, 'security': 'starttls', 'auth': True}
rendered = m.render_postfix(base, True, True, relay)
assert 'default_transport = smtp\n' in rendered and 'relay_transport = smtp\n' in rendered
assert 'default_transport = error' not in rendered and 'relay_transport = error' not in rendered
assert 'relayhost = [smtp.example.test]:587\n' in rendered
assert 'smtp_sasl_auth_enable = yes\n' in rendered
assert 'smtp_sasl_password_maps = hash:/etc/hera-mail/postfix/outbound-sasl\n' in rendered
assert 'smtp_tls_security_level = encrypt\n' in rendered
assert 'smtp_use_tls = yes\n' in rendered and 'smtp_tls_wrappermode = no\n' in rendered
assert 'smtpd_milters = unix:/var/spool/postfix/spamass/spamass.sock, inet:127.0.0.1:8892' in rendered
assert rendered.count('relayhost =') == 1
reapplied = m.render_postfix(rendered, True, True, relay)
assert reapplied == rendered
assert m.render_postfix(rendered, True, False, None) == base + (
    '# hera-antispam-begin\nsmtpd_milters = unix:/var/spool/postfix/spamass/spamass.sock\n'
    'non_smtpd_milters = unix:/var/spool/postfix/spamass/spamass.sock\n'
    'milter_default_action = accept\nmilter_protocol = 2\n# hera-antispam-end\n')
implicit = m.render_postfix(base, False, True, {'host': 'relay.test', 'port': 465, 'security': 'tls', 'auth': False})
assert 'smtp_tls_wrappermode = yes\n' in implicit and 'smtp_sasl_auth_enable = no\n' in implicit
assert 'smtp_sasl_password_maps =\n' in implicit
plain = m.render_postfix(base, False, False, {'host': '127.0.0.1', 'port': 2526, 'security': 'none', 'auth': False})
assert 'smtp_tls_security_level = none\n' in plain and 'smtp_tls_wrappermode = no\n' in plain
direct = m.render_postfix(base, True, True, None, direct=True)
assert 'default_transport = smtp\n' in direct and 'relay_transport = smtp\n' in direct
assert 'relayhost' not in direct and 'smtp_sasl_auth_enable = no\n' in direct
assert 'smtp_tls_security_level = may\n' in direct and 'smtp_tls_wrappermode = no\n' in direct
assert 'smtpd_milters = unix:/var/spool/postfix/spamass/spamass.sock, inet:127.0.0.1:8892' in direct
assert m.render_postfix(direct, True, True, None, direct=True) == direct
helo = m.render_postfix(base, False, True, None, direct=True, helo_host='mail.example.com')
assert 'myhostname = mail.example.com\n' in helo and 'myorigin' not in helo
assert m.render_postfix(helo, False, True, None, direct=True, helo_host='mail.example.com') == helo
assert m.render_postfix(rendered, True, True, None, direct=True) == direct
assert m.render_postfix(direct, True, False, None) == base + (
    '# hera-antispam-begin\nsmtpd_milters = unix:/var/spool/postfix/spamass/spamass.sock\n'
    'non_smtpd_milters = unix:/var/spool/postfix/spamass/spamass.sock\n'
    'milter_default_action = accept\nmilter_protocol = 2\n# hera-antispam-end\n')
master = ('127.0.0.1:2525 inet n - n - - smtpd\n'
          '127.0.0.1:1587 inet n - n - - smtpd\n'
          '  -o smtpd_recipient_restrictions=permit_sasl_authenticated,reject\n'
          'smtp       unix  -       -       n       -       -       smtp\n')
relay_master = m.render_master(master, True)
assert relay_master.count('-o smtpd_relay_restrictions=permit_sasl_authenticated,reject') == 1
assert '127.0.0.1:1587 inet n - n - - smtpd\n  -o smtpd_relay_restrictions=permit_sasl_authenticated,reject\n' in relay_master
assert m.render_master(relay_master, True) == relay_master
assert m.render_master(relay_master, False) == master

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    (root / 'antispam.json').write_text(json.dumps({'enabled': True}))
    (root / 'outbound.json').write_text(json.dumps({'dkim': {'enabled': True}}))
    assert mailmilter.antispam_active(root) and mailmilter.dkim_active(root)
    (root / 'outbound.json').write_text('{"dkim": {"enabled": false}}')
    assert not mailmilter.dkim_active(root)
    (root / 'outbound.json').write_text('not json')
    assert not mailmilter.dkim_active(root)
    domains = root / 'domains'
    domains.write_text('aksara.mail.test\nselaras.mail.test\n')
    old_domains = m.DOMAINS_FILE
    m.DOMAINS_FILE = domains
    try:
        assert m.validate_domain('AKSARA.mail.test.') == 'aksara.mail.test'
        for bad in ('unknown.test', 'bad domain', 'localhost', ''):
            try:
                m.validate_domain(bad)
            except ValueError:
                pass
            else:
                raise AssertionError(f'accepted domain {bad!r}')
    finally:
        m.DOMAINS_FILE = old_domains
    assert m.validate_selector('Hera') == 'hera'
    for bad in ('bad selector', '-x', ''):
        try:
            m.validate_selector(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f'accepted selector {bad!r}')
    secret = root / 'password'
    secret.write_text('s3cret:with-colon\n')
    args = argparse.Namespace(relay_host='SMTP.example.test', relay_port=2525, relay_security='starttls',
                              relay_user='mailer', relay_password_file=str(secret))
    settings = m.validate_relay(args)
    assert settings['host'] == 'smtp.example.test' and settings['port'] == 2525
    assert settings['auth'] is True and settings['password'] == 's3cret:with-colon'
    insecure = argparse.Namespace(relay_host='smtp.example.test', relay_port=25, relay_security='none',
                                  relay_user=None, relay_password_file=None)
    try:
        m.validate_relay(insecure)
    except ValueError:
        pass
    else:
        raise AssertionError('accepted remote plaintext relay')
    insecure.relay_host = '127.0.0.1'
    assert m.validate_relay(insecure)['security'] == 'none'
    insecure.relay_user, insecure.relay_password_file = 'user', str(secret)
    try:
        m.validate_relay(insecure)
    except ValueError:
        pass
    else:
        raise AssertionError('accepted relay auth without TLS')
    assert m.validate_mail_ip('203.0.113.7') == '203.0.113.7'
    try:
        m.validate_mail_ip('not-an-ip')
    except ValueError:
        pass
    else:
        raise AssertionError('accepted invalid mail IP')
    out = io.StringIO()
    with redirect_stdout(out):
        m.print_dns(['aksara.mail.test'], 'hera', {'aksara.mail.test': 'PUBKEY'}, '203.0.113.7', 'none', None)
    text = out.getvalue()
    assert 'hera._domainkey.aksara.mail.test TXT "v=DKIM1; k=rsa; p=PUBKEY"' in text
    assert '_dmarc.aksara.mail.test TXT "v=DMARC1; p=none; rua=mailto:postmaster@aksara.mail.test"' in text
    assert 'v=spf1 ip4:203.0.113.7 -all' in text and 'PTR:' in text

print('mail outbound OK')
