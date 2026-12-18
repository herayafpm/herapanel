<?php
$config = [
    'db_dsnw' => 'sqlite:////var/lib/hera-mail/webmail/roundcube.sqlite',
    'imap_host' => 'ssl://127.0.0.1:1993',
    'smtp_host' => 'tls://127.0.0.1:1587',
    'smtp_user' => '%u',
    'smtp_pass' => '%p',
    'plugins' => ['managesieve'],
    'managesieve_host' => 'tls://127.0.0.1:4190',
    'managesieve_vacation' => 1,
    'managesieve_disabled_extensions' => ['redirect'],
    'managesieve_conn_options' => ['ssl' => [
        'cafile' => '/etc/hera-mail/tls/ca.crt', 'verify_peer' => true, 'verify_peer_name' => true,
    ]],
    'imap_conn_options' => ['ssl' => [
        'cafile' => '/etc/hera-mail/tls/ca.crt', 'verify_peer' => true, 'verify_peer_name' => true,
    ]],
    'smtp_conn_options' => ['ssl' => [
        'cafile' => '/etc/hera-mail/tls/ca.crt', 'verify_peer' => true, 'verify_peer_name' => true,
    ]],
    'product_name' => 'Hera Webmail',
    'force_https' => true,
    'session_path' => '/',
    'identities_level' => 3,
    'temp_dir' => '/var/lib/hera-mail/webmail/tmp',
    'log_driver' => 'syslog',
    'des_key' => trim(file_get_contents('/etc/hera-mail/roundcube/session.key')),
];
