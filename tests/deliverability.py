"""Offline unit tests for deploy/check-mail-deliverability.py DNS parsing and checks."""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location('check_deliverability',
                                              Path(__file__).resolve().parents[1] / 'deploy' / 'check-mail-deliverability.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

assert m.decode_txt(b'\x07v=spf1 \x04-all') == 'v=spf1 -all'
assert m.dkim_key('v=DKIM1; k=rsa; p=ABC')['p'] == 'ABC'

m.txt_values = lambda resolver, name: {
    'example.test': ['v=spf1 ip4:203.0.113.7 -all'],
    '_dmarc.example.test': ['v=DMARC1; p=quarantine; rua=mailto:dmarc@example.test'],
    'hera._domainkey.example.test': ['v=DKIM1; k=rsa; p=PUBLIC'],
    'revoked._domainkey.example.test': ['v=DKIM1; k=rsa; p='],
}[name]
spf = m.check_spf('dns', 'example.test')
assert spf['ok'] and spf['records'] == ['v=spf1 ip4:203.0.113.7 -all']
dmarc = m.check_dmarc('dns', 'example.test')
assert dmarc['ok'] and dmarc['policy'] == 'quarantine'
dkim = m.check_dkim('dns', 'example.test', ['hera', 'revoked'])
assert dkim['hera']['ok'] and not dkim['revoked']['ok']
m.txt_values = lambda resolver, name: ['v=spf1 -all', 'v=spf1 include:x.test -all']
assert not m.check_spf('dns', 'example.test')['ok']
m.txt_values = lambda resolver, name: ['v=DMARC1; p=bogus']
assert not m.check_dmarc('dns', 'example.test')['ok']
m.txt_values = lambda resolver, name: []
assert not m.check_spf('dns', 'example.test')['ok'] and not m.check_dmarc('dns', 'example.test')['ok']


def fake_resolve(resolver, name, qtype, timeout=5.0, depth=0):
    records = {
        ('example.test', m.TYPES['MX']): [
            {'type': 'MX', 'value': '20 mx2.example.test.'},
            {'type': 'MX', 'value': '10 mx1.example.test.'},
        ],
        ('mail.example.test', m.TYPES['A']): [{'type': 'A', 'value': '203.0.113.7'}],
        ('mail.example.test', m.TYPES['AAAA']): [],
        ('7.113.0.203.in-addr.arpa', m.TYPES['PTR']): [{'type': 'PTR', 'value': 'mail.example.test.'}],
        ('mail.example.test', m.TYPES['A']): [{'type': 'A', 'value': '203.0.113.7'}],
    }
    return records.get((name, qtype), []), []


m.resolve = fake_resolve
mx = m.check_mx('dns', 'example.test')
assert mx['ok'] and mx['hosts'] == ['mx1.example.test', 'mx2.example.test']
host = m.check_mail_host('dns', 'example.test', 'mail.example.test')
assert host['ok'] and host['a'] == ['203.0.113.7'] and host['ptr']['203.0.113.7'] == ['mail.example.test']


def bad_resolve(resolver, name, qtype, timeout=5.0, depth=0):
    records, _ = fake_resolve(resolver, name, qtype, timeout, depth)
    if qtype == m.TYPES['PTR']:
        records = [{'type': 'PTR', 'value': 'wrong.example.test.'}]
    if name == 'wrong.example.test' and qtype == m.TYPES['A']:
        records = [{'type': 'A', 'value': '203.0.113.99'}]
    return records, []


m.resolve = bad_resolve
assert not m.check_mail_host('dns', 'example.test', 'mail.example.test')['ok']
print('deliverability check OK')
