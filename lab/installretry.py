"""Automatic retries for failed installs: the first attempt plus three retries, 1, 5 and 15 minutes apart.

Counted per deployment generation, so a manual retry from the dashboard (which starts a new generation)
begins again with a full set. Sites that were stopped, paused or scheduled for deletion are not retried.
"""
DELAYS = (60, 300, 900)


def record_failure(db, site, generation):
    """Count one failed attempt and return the message shown on the dashboard."""
    row = db.execute('SELECT attempts FROM retries WHERE site=? AND generation=?', (site, generation)).fetchone()
    failures = (row['attempts'] if row else 0) + 1
    exhausted = failures > len(DELAYS)
    delay = 0 if exhausted else DELAYS[failures - 1]
    db.execute("""INSERT INTO retries(site,generation,attempts,next) VALUES(?,?,?,CASE WHEN ?4=0 THEN 0 ELSE unixepoch()+?4 END)
        ON CONFLICT(site) DO UPDATE SET generation=excluded.generation,attempts=excluded.attempts,next=excluded.next""",
               (site, generation, failures, delay))
    if exhausted:
        return (f'Gagal setelah {len(DELAYS)} percobaan ulang otomatis. '
                'Periksa jurnal hera-agent, lalu coba lagi secara manual.')
    return (f'Gagal. Percobaan ulang otomatis {failures}/{len(DELAYS)} dalam {delay // 60} menit. '
            'Periksa jurnal hera-agent bila terus gagal.')


def requeue(db):
    """Queue failed installs whose wait is over. Returns how many were queued."""
    return db.execute("""UPDATE deployments SET state='queued',message='Percobaan ulang otomatis berjalan.'
        WHERE state='failed' AND site IN (
          SELECT r.site FROM retries r JOIN deployments d ON d.site=r.site AND d.generation=r.generation
          JOIN sites s ON s.id=d.site JOIN members m ON m.id=s.owner
          WHERE r.next>0 AND r.next<=unixepoch() AND NOT m.blocked
            AND NOT EXISTS(SELECT 1 FROM paused WHERE site=s.id)
            AND NOT EXISTS(SELECT 1 FROM deletions WHERE site=s.id))""").rowcount


def clear(db, site):
    db.execute('DELETE FROM retries WHERE site=?', (site,))
