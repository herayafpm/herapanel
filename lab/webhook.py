"""Deploys commits announced by GitHub push webhooks. The panel only verifies and queues
(`hook_pending`, see src/management/hooks.rs). Everything here re-checks the site, because minutes or
hours may pass between the push and the moment the agent can act on it."""
import time, traceback
import siteops

# A push the agent could not act on for this long is dropped; the branch may have moved on.
EXPIRES = 24*3600


def record(db, site, commit, outcome, message):
    """Update the newest open run of the site, or add one."""
    changed = db.execute("""UPDATE hook_runs SET outcome=?,message=?,time=unixepoch(),commit_id=?
        WHERE id=(SELECT max(id) FROM hook_runs WHERE site=? AND outcome IN ('queued','running'))""",
        (outcome, message, commit, site)).rowcount
    if not changed:
        db.execute("INSERT INTO hook_runs(site,commit_id,outcome,message) VALUES (?,?,?,?)",
                   (site, commit, outcome, message))
    db.execute("DELETE FROM hook_runs WHERE site=?1 AND id NOT IN (SELECT id FROM hook_runs WHERE site=?1 ORDER BY id DESC LIMIT 20)", (site,))


def interrupted(db):
    """After an agent restart nothing is running, so any 'running' record was cut off."""
    db.execute("""UPDATE hook_runs SET outcome='failed',message='Agen terputus sebelum selesai. Push berikutnya akan diproses.'
                  WHERE outcome='running'""")


def due(db, query, descriptor, maintenance, accept):
    """(pending, site) for the oldest wanted deployment that can start now, else None.
    Rows that can never run (hook off, site gone, stopped or being deleted) are closed out here."""
    for pending in db.execute("SELECT * FROM hook_pending ORDER BY received").fetchall():
        site_id = pending['site']
        hook = db.execute("SELECT * FROM hooks WHERE site=? AND enabled=1", (site_id,)).fetchone()
        row = db.execute(query+" WHERE d.site=?", (site_id,)).fetchone()
        reason = None
        if not hook:
            reason = 'Webhook dimatikan.'
        elif not row:
            reason = 'Situs belum dipasang.'
        elif row['stopped']:
            reason = 'Situs dihentikan atau sedang dihapus.'
        elif time.time()-pending['received'] > EXPIRES:
            reason = 'Terlalu lama menunggu. Kirim push baru.'
        if reason:
            if db.execute("DELETE FROM hook_pending WHERE site=? AND delivery=?", (site_id, pending['delivery'])).rowcount:
                record(db, site_id, pending['commit_id'], 'skipped', reason)
            continue
        if row['state'] != 'ready':
            continue
        site = descriptor(row)
        name = site['linux_user']
        if maintenance(name) or not accept(name):
            continue
        if db.execute("SELECT 1 FROM operations WHERE site=? AND state IN ('queued','running')", (site_id,)).fetchone():
            continue
        return pending, site
    return None


def claim(db, pending):
    """Take the wanted deployment off the queue. False if a newer push replaced it meanwhile."""
    taken = db.execute("DELETE FROM hook_pending WHERE site=? AND delivery=?",
                       (pending['site'], pending['delivery'])).rowcount
    if taken:
        record(db, pending['site'], pending['commit_id'], 'running', 'Mengambil dan menerbitkan commit.')
    return bool(taken)


def run(db, pending, site, query, reload):
    """Fetch the branch and publish its head. The head, not the commit named in the event, is what gets
    deployed, so a late event can never roll the site back to an older commit."""
    site_id = pending['site']
    name = site['linux_user']
    hook = db.execute("SELECT * FROM hooks WHERE site=?", (site_id,)).fetchone()
    secret = hook['secret'] if hook else None

    def auth():
        now = db.execute("SELECT enabled,secret,branch FROM hooks WHERE site=?", (site_id,)).fetchone()
        row = db.execute(query+" WHERE d.site=?", (site_id,)).fetchone()
        siteops.require(now and now['enabled'] and now['secret'] == secret and now['branch'] == hook['branch'],
                        'Pengaturan webhook berubah.')
        siteops.require(row and row['state'] == 'ready' and not row['stopped'], 'Situs tidak lagi aktif.')
    commit = pending['commit_id']
    try:
        auth()
        branch = hook['branch']
        head = siteops.publish(site, 'git', {'branch': branch}, reload, auth)['commit']
        if siteops.active(name).startswith(head+'-'):
            record(db, site_id, head, 'unchanged', 'Commit ini sudah aktif.')
            return
        commit = head
        siteops.publish(site, 'publish', {'branch': branch, 'commit': head}, reload, auth)
        record(db, site_id, head, 'deployed', 'Diterbitkan.')
        print(f'webhook deployed site={site_id} commit={head}')
    except Exception as error:
        traceback.print_exc()
        # ValueError carries our own messages; anything else may hold command lines or paths.
        detail = str(error)[:160] if isinstance(error, ValueError) else 'Lihat jurnal hera-agent.'
        record(db, site_id, commit, 'failed', detail)
