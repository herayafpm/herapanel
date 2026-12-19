"""Dynamic mail domains in the broker. Runs without root: Postfix tools are faked."""
import importlib.util
import tempfile
from pathlib import Path

spec = importlib.util.spec_from_file_location('mail_admin', Path(__file__).parent.parent / 'lab' / 'mail-admin.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    postfix = root / 'postfix'
    postfix.mkdir()
    calls = []

    def fake(*args, **options):
        calls.append(args[0])
        if args[0] == 'postmap':
            source = Path(args[-1].removeprefix('hash:'))
            if '-s' in args:
                return source.read_bytes() if source.exists() else b''
            source.with_suffix('.db').write_text('db')
        return b''

    m.run = fake
    # The broker runs as root and chowns its files. CI and developers are not root.
    m.os.fchown = lambda *args: None
    m.CONFIG, m.POSTFIX = root, postfix
    m.DOMAINS_FILE, m.USERS, m.ALIASES = root / 'domains', root / 'users', postfix / 'aliases'
    m.USERS.write_text('alice@aksara.mail.test:x:1:1::/h::\n')
    m.listing = lambda mailboxes, aliases, domains: dict(domains=domains)

    def expect(error, *args):
        try:
            m.apply(*args)
        except ValueError as exc:
            assert error in str(exc), (error, exc)
        else:
            raise AssertionError('expected failure: ' + error)

    # Defaults hold until a domains file exists.
    assert m.load_domains() == ('aksara.mail.test', 'selaras.mail.test')
    reply = m.apply(dict(action='add_domain', domain=' Toko.Example.COM '), 1, '*')
    assert reply['domains'] == ('aksara.mail.test', 'selaras.mail.test', 'toko.example.com'), reply
    assert (root / 'domains').read_text().split() == list(reply['domains'])
    assert 'toko.example.com OK' in (postfix / 'vdomains').read_text()
    assert 'toko.example.com REJECT' in (postfix / 'local-senders').read_text()
    assert 'postfix' in calls
    # Idempotent add; the new domain is now in scope for its tenant.
    assert m.apply(dict(action='add_domain', domain='toko.example.com'), 1, '*')['domains'] == reply['domains']
    m.apply(dict(action='list'), 1, 'toko.example.com')
    # Tenants cannot manage domains; bad names are rejected.
    expect('Khusus admin', dict(action='add_domain', domain='x.example.com'), 2, 'aksara.mail.test')
    expect('Khusus admin', dict(action='remove_domain', domain='aksara.mail.test'), 2, 'aksara.mail.test')
    for bad in ('nodot', 'a..b.com', '-a.com', 'a.123', 'mail.hera.test', 'x' * 70 + '.com', 'a b.com', None, 5):
        expect('Nama domain tidak valid', dict(action='add_domain', domain=bad), 1, '*')
    # A domain with mailboxes cannot be removed; an empty one can.
    expect('Hapus semua mailbox', dict(action='remove_domain', domain='aksara.mail.test'), 1, '*')
    reply = m.apply(dict(action='remove_domain', domain='toko.example.com'), 1, '*')
    assert reply['domains'] == ('aksara.mail.test', 'selaras.mail.test')
    assert 'toko.example.com' not in (postfix / 'vdomains').read_text()
    expect('Akses tidak diizinkan', dict(action='list'), 1, 'toko.example.com')
    # A failing postfix reload rolls the domain back.
    def broken(*args, **options):
        if args[0] == 'postfix':
            raise RuntimeError('reload failed')
        return fake(*args, **options)
    m.run = broken
    try:
        m.apply(dict(action='add_domain', domain='baru.example.com'), 1, '*')
    except RuntimeError:
        pass
    else:
        raise AssertionError('reload failure should propagate')
    assert 'baru.example.com' not in m.DOMAINS and 'baru.example.com' not in (root / 'domains').read_text()
    assert 'baru.example.com' not in (postfix / 'vdomains').read_text()
    print('mail domains OK')
