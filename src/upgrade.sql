-- Assign existing demo accounts only once. New accounts get an explicit plan.
SAVEPOINT bootstrap;
INSERT OR IGNORE INTO plans(manager,name,slots,disk)
 SELECT DISTINCT coalesce(u.parent,a.id),'Business',5,20
 FROM users u JOIN users a ON a.role='admin'
 WHERE u.role='customer' AND u.id NOT IN (SELECT uid FROM subscriptions);
INSERT OR IGNORE INTO plans(manager,name,slots,disk)
 SELECT a.id,'Agency',25,100 FROM users a WHERE a.role='admin'
 AND EXISTS(SELECT 1 FROM users WHERE role='reseller' AND id NOT IN (SELECT uid FROM subscriptions));
INSERT INTO subscriptions(uid,plan)
 SELECT u.id,p.id FROM users u JOIN users a ON a.role='admin'
 JOIN plans p ON p.manager=coalesce(u.parent,a.id)
 AND p.name=CASE u.role WHEN 'reseller' THEN 'Agency' ELSE 'Business' END
 WHERE u.role!='admin' AND u.id NOT IN (SELECT uid FROM subscriptions);
CREATE TABLE IF NOT EXISTS mail_domains(
 domain TEXT PRIMARY KEY, owner INTEGER UNIQUE REFERENCES users(id) ON DELETE SET NULL
);
INSERT OR IGNORE INTO mail_domains(domain,owner)
 SELECT name || '.mail.test',id FROM users WHERE role='customer'
 AND ((id=3 AND name='aksara') OR (id=4 AND name='selaras'))
 AND NOT EXISTS(SELECT 1 FROM mail_domains);
RELEASE bootstrap;
-- Installed PHP runtime versions and whether new sites may select them.
INSERT OR IGNORE INTO php_versions(version,enabled) VALUES('8.2',1),('8.3',1),('8.4',1),('8.5',1);
