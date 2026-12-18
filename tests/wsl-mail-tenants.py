"""Exercise dashboard tenant boundaries and verify recovery through IMAP."""
import runpy
import secrets
from pathlib import Path

controls = runpy.run_path(str(Path(__file__).with_name('wsl-mail-controls.py')))
api, login, mail = (controls[k] for k in ('api', 'login', 'mail'))


def main(offsite=False, check_rotation=None):
    a, b, other = map(login, ('aksara', 'selaras', 'bumi'))
    api('GET', 'mail', cookie=other, expected=403)
    token = secrets.token_hex(5)
    box = f'recovery-{token}@aksara.mail.test'
    alias = f'route-{token}@aksara.mail.test'
    foreign = mail.BUDI

    def post(cookie, action, address, expected=200, **fields):
        return api('POST', 'mail', dict(action=action, address=address, offsite=offsite, **fields), cookie, expected)

    for cookie, domain, denied in ((a, 'aksara.mail.test', foreign), (b, 'selaras.mail.test', box)):
        data = api('GET', 'mail', cookie=cookie)
        assert data['domains'] == [domain]
        assert all(m['address'].endswith('@' + domain) for m in data['mailboxes'] + data['aliases'])
        assert all(m['target'].endswith('@' + domain) for m in data['aliases'])
        for action in ('mailbox', 'alias', 'remove_alias', 'backup', 'snapshots', 'restore'):
            post(cookie, action, denied, 403, scope='*', quota=12, snapshot='a'*64)
    post(a, 'alias', alias, 403, target=foreign)
    print('PASS tenant listing, foreign writes, alias targets and backup access', flush=True)
    mail.PASSWORDS[box] = secrets.token_urlsafe(24)
    post(a, 'mailbox', box, password=mail.PASSWORDS[box], quota=10)
    post(a, 'alias', alias, target=box)
    post(b, 'remove_alias', alias, 403)
    post(a, 'remove_alias', alias)
    old, new = 'old-' + token, 'new-' + token
    with mail.imap(box) as client, mail.imap(foreign) as neighbor:
        def append(subject):
            content = ('Subject: ' + subject + '\r\n\r\n' + 'x'*4096).encode()
            assert client.append('INBOX', None, None, content)[0] == 'OK'
            return mail.wait_for(client, subject)

        uid = append(old)
        saved = post(a, 'backup', box)
        row = next(m for m in saved['mailboxes'] if m['address'] == box)
        assert row['usedKiB'] >= 4 and row['quota'] == 10, row
        snapshot = saved['result']
        assert post(a, 'snapshots', box)['snapshots'][0]['id'] == snapshot
        post(b, 'restore', box, 403, snapshot=snapshot)
        if check_rotation:
            check_rotation(box, snapshot, lambda: post(a, 'snapshots', box)['snapshots'])
            post(b, 'backup', foreign)
        assert client.uid('STORE', uid, '+FLAGS.SILENT', r'(\Deleted)')[0] == 'OK'
        assert client.uid('EXPUNGE', uid)[0] == 'OK'
        append(new)
        before = neighbor.uid('SEARCH', None, 'ALL')[1]
        prefix = post(a, 'restore', box, snapshot=snapshot)['result']
        assert prefix == 'Restore-' + snapshot[:12]
        for cookie, address in ((a, box), (b, foreign)):
            api('POST', 'mail', dict(action='restore', address=address, snapshot=snapshot, offsite=offsite),
                cookie, expect_error=True)
        print('PASS duplicate restore and foreign snapshot rejected', flush=True)
        assert client.select(prefix + '/INBOX')[0] == 'OK'
        assert mail.ids(client, old) and not mail.ids(client, new)
        assert client.select('INBOX')[0] == 'OK'
        assert mail.ids(client, new) and not mail.ids(client, old)
        assert neighbor.uid('SEARCH', None, 'ALL')[1] == before
        assert not any(prefix.encode() in entry for entry in neighbor.list()[1] if entry)
        print('PASS quota, snapshot listing, isolated restore and live INBOX', flush=True)
    for cookie in (a, b, other):
        api('POST', 'logout', {}, cookie, 204)


if __name__ == '__main__':
    main()
