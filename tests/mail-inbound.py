"""Validate optional public SMTP inbound rendering without root."""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    'configure_inbound', Path(__file__).resolve().parents[1] / 'deploy' / 'configure-mail-inbound.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

base_main = 'myhostname = mail.example.test\ninet_interfaces = loopback-only\n'
assert m.get_value(base_main, 'inet_interfaces') == 'loopback-only'
updated = m.set_value(base_main, 'inet_interfaces', '127.0.0.1, 93.184.216.34')
assert 'inet_interfaces = 127.0.0.1, 93.184.216.34\n' in updated
assert m.set_value(updated, 'inet_interfaces', 'loopback-only').count('inet_interfaces') == 1

base_master = ('127.0.0.1:2525 inet n - n - - smtpd\n'
               '127.0.0.1:1587 inet n - n - - smtpd\n'
               'smtp       unix  -       -       n       -       -       smtp\n')
out = m.render_master(base_master, '93.184.216.34')
assert '# hera-inbound-begin' in out and '93.184.216.34:25 inet n - n - - smtpd' in out
assert '  -o smtpd_relay_restrictions=reject_unauth_destination' in out
assert '  -o smtpd_sasl_auth_enable=no' in out and '  -o smtpd_tls_security_level=may' in out
assert out.count('93.184.216.34:25 inet') == 1
assert m.render_master(out, '93.184.216.34') == out
assert m.render_master(out, None) == base_master
assert m.render_master(base_master, None) == base_master
import tempfile
with tempfile.TemporaryDirectory() as folder:
    cert = Path(folder) / 'public.crt'
    key = Path(folder) / 'public.key'
    cert.write_text('cert')
    key.write_text('key')
    assert m.validate_tls(str(cert), str(key)) == (str(cert), str(key))
    out_tls = m.render_master(base_master, '93.184.216.34', str(cert), str(key))
    assert f'  -o smtpd_tls_cert_file={cert}' in out_tls
    assert f'  -o smtpd_tls_key_file={key}' in out_tls
    for bad in ((str(cert), None), (None, str(key)), ('rel.pem', 'rel.key')):
        try:
            m.validate_tls(*bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f'accepted tls {bad!r}')
assert m.validate_host('MAIL.Example.COM.') == 'mail.example.com'
for bad in ('localhost', 'bad host', ''):
    try:
        m.validate_host(bad)
    except ValueError:
        pass
    else:
        raise AssertionError(f'accepted host {bad!r}')
assert m.validate_bind('93.184.216.34') == '93.184.216.34'
for bad in ('10.0.0.1', '127.0.0.1', 'not-ip', '::1'):
    try:
        m.validate_bind(bad)
    except ValueError:
        pass
    else:
        raise AssertionError(f'accepted bind {bad!r}')
print('mail inbound OK')
