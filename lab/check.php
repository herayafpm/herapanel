<?php
mysqli_report(MYSQLI_REPORT_ERROR | MYSQLI_REPORT_STRICT);
$name = getenv('HERA_DB');
$db = new mysqli('localhost', $name, '', $name, 0, '/run/db/mariadb.sock');
$identity = $db->query('SELECT CURRENT_USER(), DATABASE()')->fetch_row();
if ($identity !== [$name . '@localhost', $name]) {
    throw new RuntimeException('Unexpected database identity');
}
$db->begin_transaction();
$db->query("INSERT INTO lab_check VALUES (1, CURRENT_USER()) ON DUPLICATE KEY UPDATE marker=CURRENT_USER()");
if ($db->query('SELECT marker FROM lab_check WHERE id=1')->fetch_row()[0] !== $identity[0]) {
    throw new RuntimeException('Database marker mismatch');
}
$db->commit();
$denied = 0;
foreach (array_filter(explode(',', getenv('HERA_PEERS'))) as $peer) {
    foreach (["SELECT marker FROM `$peer`.lab_check", "UPDATE `$peer`.lab_check SET marker='test' WHERE 1=0"] as $sql) {
        try {
            $db->query($sql);
            throw new RuntimeException('Unexpected cross-site grant');
        } catch (mysqli_sql_exception $e) {
            if ($e->getCode() !== 1142) {
                throw $e;
            }
            $denied++;
        }
    }
}
