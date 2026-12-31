PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,name TEXT UNIQUE NOT NULL,role TEXT NOT NULL CHECK(role IN ('admin','reseller','customer')),parent INTEGER REFERENCES users(id),digest TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sites(id INTEGER PRIMARY KEY,domain TEXT UNIQUE NOT NULL,owner INTEGER NOT NULL REFERENCES users(id),mode TEXT NOT NULL);
-- Retained backups and external settings are keyed by site ID, so deleted IDs must not be reused.
CREATE TABLE IF NOT EXISTS retired_site_ids(id INTEGER PRIMARY KEY);
CREATE TRIGGER IF NOT EXISTS retire_site_id AFTER DELETE ON sites BEGIN
 INSERT OR IGNORE INTO retired_site_ids(id) VALUES (OLD.id);
END;
CREATE TABLE IF NOT EXISTS sessions(digest TEXT PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,expires INTEGER NOT NULL);
-- Optional TOTP second factor (src/mfa.rs). Secrets are only stored in the private database.
CREATE TABLE IF NOT EXISTS mfa(
 user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
 secret TEXT NOT NULL DEFAULT '',
 pending TEXT,
 pending_expires INTEGER NOT NULL DEFAULT 0,
 last_step INTEGER NOT NULL DEFAULT 0,
 enabled INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS mfa_recovery(
 user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 digest TEXT NOT NULL,
 used INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(user_id,digest)
);
-- Short-lived pending login challenge between password and TOTP verification.
CREATE TABLE IF NOT EXISTS mfa_challenges(
 digest TEXT PRIMARY KEY,
 user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS plans(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 manager INTEGER NOT NULL REFERENCES users(id),
 name TEXT NOT NULL COLLATE NOCASE,
 slots INTEGER NOT NULL CHECK(slots BETWEEN 1 AND 100000),
 disk INTEGER NOT NULL CHECK(disk BETWEEN 1 AND 1000000),
 UNIQUE(manager,name)
);
CREATE TABLE IF NOT EXISTS subscriptions(
 uid INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
 plan INTEGER NOT NULL REFERENCES plans(id),
 suspended INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS paused(
 site INTEGER PRIMARY KEY REFERENCES sites(id) ON DELETE CASCADE
);
CREATE VIEW IF NOT EXISTS members AS
 SELECT u.id,u.name,u.role,u.parent,sub.plan,sub.suspended,
 (sub.suspended OR coalesce(up.suspended,0)) AS blocked,
 p.name AS package,p.slots,p.disk,p.manager,
 (SELECT count(*) FROM sites WHERE owner=u.id) AS used
 FROM users u JOIN subscriptions sub ON sub.uid=u.id
 JOIN plans p ON sub.plan=p.id LEFT JOIN subscriptions up ON up.uid=u.parent;
CREATE VIEW IF NOT EXISTS actors AS
 SELECT u.id,u.name,u.role,u.digest FROM users u LEFT JOIN members m ON m.id=u.id
 WHERE u.role='admin' OR m.blocked=0;

CREATE TABLE IF NOT EXISTS php_versions(
 version TEXT PRIMARY KEY,
 enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1))
);
CREATE TABLE IF NOT EXISTS deployments(
 site INTEGER PRIMARY KEY REFERENCES sites(id) ON DELETE RESTRICT,
 cpu INTEGER NOT NULL CHECK(cpu BETWEEN 10 AND 200),
 ram INTEGER NOT NULL CHECK(ram BETWEEN 256 AND 2048),
 disk INTEGER NOT NULL CHECK(disk BETWEEN 1 AND 10),
 tasks INTEGER NOT NULL CHECK(tasks BETWEEN 32 AND 512),
 state TEXT NOT NULL DEFAULT 'queued',
 generation INTEGER NOT NULL DEFAULT 1,
 message TEXT NOT NULL DEFAULT '',
 php_version TEXT NOT NULL DEFAULT '8.3'
);
CREATE TRIGGER IF NOT EXISTS deployment_freeze BEFORE UPDATE OF domain,owner,mode ON sites
WHEN EXISTS(SELECT 1 FROM deployments WHERE site=old.id)
BEGIN SELECT RAISE(ABORT,'deployed site'); END;

-- A deployed site is never deleted at once: it stops, waits out `due`, then the agent cleans up and
-- removes the rows. Only a waiting request can be cancelled.
CREATE TABLE IF NOT EXISTS deletions(
 site INTEGER PRIMARY KEY REFERENCES sites(id) ON DELETE RESTRICT,
 actor INTEGER NOT NULL,
 requested INTEGER NOT NULL DEFAULT (unixepoch()),
 due INTEGER NOT NULL,
 phase TEXT NOT NULL DEFAULT 'waiting' CHECK(phase IN ('waiting','purging','failed')),
 message TEXT NOT NULL DEFAULT ''
);
-- Automatic install retries: initial attempt plus up to three retries per deployment generation.
CREATE TABLE IF NOT EXISTS retries(
 site INTEGER PRIMARY KEY REFERENCES deployments(site) ON DELETE CASCADE,
 generation INTEGER NOT NULL,
 attempts INTEGER NOT NULL,
 next INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS operations(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 site INTEGER NOT NULL REFERENCES deployments(site),
 actor INTEGER NOT NULL REFERENCES users(id),
 session TEXT NOT NULL,
 generation INTEGER NOT NULL,
 kind TEXT NOT NULL,
 payload TEXT NOT NULL,
 requested_disk INTEGER NOT NULL DEFAULT 0,
 state TEXT NOT NULL DEFAULT 'queued',
 result TEXT NOT NULL DEFAULT '{}',
 created INTEGER NOT NULL DEFAULT (unixepoch())
);
CREATE UNIQUE INDEX IF NOT EXISTS one_operation ON operations(site)
 WHERE state IN ('queued','running');
CREATE TRIGGER IF NOT EXISTS revoke_queued_operations AFTER DELETE ON sessions
BEGIN
 UPDATE operations SET state='error',payload='{}',requested_disk=0,created=unixepoch(),
   result='{"error":"Sesi dicabut sebelum pekerjaan dimulai."}'
 WHERE state='queued' AND actor=old.user_id AND session=old.digest;
END;
CREATE TRIGGER IF NOT EXISTS deployment_busy BEFORE UPDATE OF generation ON deployments
WHEN EXISTS(SELECT 1 FROM operations WHERE site=old.site AND state IN ('queued','running'))
BEGIN SELECT RAISE(ABORT,'operation pending'); END;

-- GitHub push webhooks (src/management/hooks.rs). The agent deploys `hook_pending` and records `hook_runs`.
-- `secret` has to be kept as is because verifying an HMAC needs the key. The database is private to the panel user.
CREATE TABLE IF NOT EXISTS hooks(
 site INTEGER PRIMARY KEY REFERENCES sites(id) ON DELETE CASCADE,
 secret TEXT NOT NULL,
 repo TEXT NOT NULL,
 branch TEXT NOT NULL,
 enabled INTEGER NOT NULL DEFAULT 0,
 created INTEGER NOT NULL DEFAULT (unixepoch())
);
CREATE TABLE IF NOT EXISTS hook_deliveries(
 delivery TEXT PRIMARY KEY,
 site INTEGER NOT NULL,
 received INTEGER NOT NULL DEFAULT (unixepoch())
);
-- At most one wanted deployment per site: a newer push replaces an older one that has not started.
CREATE TABLE IF NOT EXISTS hook_pending(
 site INTEGER PRIMARY KEY REFERENCES sites(id) ON DELETE CASCADE,
 commit_id TEXT NOT NULL,
 delivery TEXT NOT NULL,
 received INTEGER NOT NULL DEFAULT (unixepoch())
);
CREATE TABLE IF NOT EXISTS hook_runs(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 site INTEGER NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
 time INTEGER NOT NULL DEFAULT (unixepoch()),
 commit_id TEXT NOT NULL DEFAULT '',
 outcome TEXT NOT NULL,
 message TEXT NOT NULL DEFAULT ''
);

-- A staging site is an ordinary site (own domain, database, volume and quota) linked to one production site.
-- `password` is the HTTP Basic password until the agent hashes it into an htpasswd file and clears it.
CREATE TABLE IF NOT EXISTS stagings(
 site INTEGER PRIMARY KEY REFERENCES sites(id) ON DELETE CASCADE,
 production INTEGER NOT NULL UNIQUE REFERENCES sites(id) ON DELETE RESTRICT,
 password TEXT,
 created INTEGER NOT NULL DEFAULT (unixepoch())
);

-- Dedicated MariaDB per hosting account (src/management/dedicated.rs). An account without a row uses the shared
-- instance. `wanted` is what the admin asked for, `actual` is what the agent has switched to: the agent moves the
-- data between instances and changes `actual` in one transaction together with queueing the owner's sites.
-- `leftover` names the instance that still holds the old copy until an admin discards it.
CREATE TABLE IF NOT EXISTS dbmodes(
 owner INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE RESTRICT,
 wanted TEXT NOT NULL CHECK(wanted IN ('Shared','Dedicated')),
 actual TEXT NOT NULL DEFAULT 'Shared' CHECK(actual IN ('Shared','Dedicated')),
 ram INTEGER NOT NULL CHECK(ram BETWEEN 128 AND 2048),
 state TEXT NOT NULL DEFAULT 'idle' CHECK(state IN ('idle','running','failed')),
 message TEXT NOT NULL DEFAULT '',
 leftover TEXT CHECK(leftover IN ('Shared','Dedicated') AND leftover<>actual),
 discard INTEGER NOT NULL DEFAULT 0,
 created INTEGER NOT NULL DEFAULT (unixepoch())
);

-- Module Manager (lab/modules.py). The agent writes `modules` (catalog entry plus installed, enabled and healthy) and
-- answers `module_plans`; the panel only reads the first and queues the second. Applying a plan is a command run on
-- the server, never something the panel does.
CREATE TABLE IF NOT EXISTS modules(
 id TEXT PRIMARY KEY,
 info TEXT NOT NULL,
 installed INTEGER NOT NULL DEFAULT 0,
 enabled INTEGER NOT NULL DEFAULT 0,
 healthy INTEGER NOT NULL DEFAULT 0,
 detail TEXT NOT NULL DEFAULT '',
 updated INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS module_plans(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 actor INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 request TEXT NOT NULL,
 state TEXT NOT NULL DEFAULT 'queued' CHECK(state IN ('queued','done','error')),
 result TEXT NOT NULL DEFAULT '{}',
 created INTEGER NOT NULL DEFAULT (unixepoch())
);
-- Admin apply requests for a reviewed module plan. The agent starts a transient systemd unit that
-- creates a verified panel state checkpoint and runs modules.py apply; the helper records the result.
CREATE TABLE IF NOT EXISTS module_actions(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 actor INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 plan_id INTEGER NOT NULL REFERENCES module_plans(id) ON DELETE CASCADE,
 request TEXT NOT NULL,
 state TEXT NOT NULL DEFAULT 'queued' CHECK(state IN ('queued','running','done','error')),
 result TEXT NOT NULL DEFAULT '',
 created INTEGER NOT NULL DEFAULT (unixepoch()),
 updated INTEGER NOT NULL DEFAULT (unixepoch())
);
-- Admin requests to migrate the running web server (Nginx <-> OpenLiteSpeed) through the dashboard.
-- The agent starts a transient unit outside hera-agent so the checkpoint backup does not interrupt it.
CREATE TABLE IF NOT EXISTS module_migrations(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 actor INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 target TEXT NOT NULL CHECK(target IN ('nginx','openlitespeed')),
 state TEXT NOT NULL DEFAULT 'queued' CHECK(state IN ('queued','running','done','error')),
 result TEXT NOT NULL DEFAULT '',
 created INTEGER NOT NULL DEFAULT (unixepoch()),
 updated INTEGER NOT NULL DEFAULT (unixepoch())
);

-- Admin requests from the Monitoring page for panel state backup control. The root agent
-- validates and executes them (trigger service or update the timer drop-in), then records the result.
CREATE TABLE IF NOT EXISTS backup_controls(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 actor INTEGER NOT NULL REFERENCES users(id),
 action TEXT NOT NULL CHECK(action IN ('trigger','schedule','reset')),
 at TEXT,
 delay_minutes INTEGER,
 state TEXT NOT NULL DEFAULT 'queued' CHECK(state IN ('queued','running','done','error')),
 message TEXT NOT NULL DEFAULT '',
 created INTEGER NOT NULL DEFAULT (unixepoch()),
 updated INTEGER NOT NULL DEFAULT (unixepoch())
);

-- Admin notification settings for Monitoring alerts. The panel validates and stores the settings;
-- the root agent writes /var/lib/hera-monitor/notify.json (root 0600) when applied=0 and runs test requests.
CREATE TABLE IF NOT EXISTS monitor_notify(
 id INTEGER PRIMARY KEY CHECK(id=1),
 enabled INTEGER NOT NULL DEFAULT 0,
 notify_resolved INTEGER NOT NULL DEFAULT 1,
 webhook_url TEXT NOT NULL DEFAULT '',
 webhook_secret TEXT NOT NULL DEFAULT '',
 telegram_token TEXT NOT NULL DEFAULT '',
 telegram_chat TEXT NOT NULL DEFAULT '',
 email_host TEXT NOT NULL DEFAULT '',
 email_port INTEGER NOT NULL DEFAULT 587,
 email_ssl INTEGER NOT NULL DEFAULT 0,
 email_starttls INTEGER NOT NULL DEFAULT 1,
 email_username TEXT NOT NULL DEFAULT '',
 email_password TEXT NOT NULL DEFAULT '',
 email_from TEXT NOT NULL DEFAULT '',
 email_to TEXT NOT NULL DEFAULT '',
 applied INTEGER NOT NULL DEFAULT 1,
 message TEXT NOT NULL DEFAULT '',
 updated INTEGER NOT NULL DEFAULT (unixepoch())
);
CREATE TABLE IF NOT EXISTS monitor_notify_actions(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 actor INTEGER NOT NULL REFERENCES users(id),
 action TEXT NOT NULL CHECK(action IN ('test')),
 state TEXT NOT NULL DEFAULT 'queued' CHECK(state IN ('queued','running','done','error')),
 result TEXT NOT NULL DEFAULT '',
 created INTEGER NOT NULL DEFAULT (unixepoch()),
 updated INTEGER NOT NULL DEFAULT (unixepoch())
);

-- GitHub App settings and encrypted user connection token for each hosting account.
-- The token is encrypted by the panel with the key in HERA_DATA/github.key.
CREATE TABLE IF NOT EXISTS account_github_settings(
 account INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
 client_id TEXT NOT NULL DEFAULT '',
 app_slug TEXT NOT NULL DEFAULT '',
 updated INTEGER NOT NULL DEFAULT (unixepoch())
);
CREATE TABLE IF NOT EXISTS account_github_connections(
 account INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
 login TEXT NOT NULL DEFAULT '',
 token TEXT NOT NULL DEFAULT '',
 expires INTEGER NOT NULL DEFAULT 0,
 updated INTEGER NOT NULL DEFAULT (unixepoch())
);
