<?php
function checkSite(): void {
    foreach (['/srv/hera','/run/fpm/php.sock','/var/mail','/var/lib/hera-lab','/mnt/c','/run/podman'] as $path) {
        if (file_exists($path)) throw new RuntimeException('Unexpected mount');
    }
    if (file_get_contents('/data/own') !== getenv('SITE')) throw new RuntimeException('Wrong volume');
    require '/app/check.php';
    if ($denied !== 4) throw new RuntimeException('Unexpected database grants');
}
if (in_array($argv[1], ['worker', 'steady', 'recover'], true)) {
    chdir('/data/www');
    require 'vendor/autoload.php';
    class HeraCheck implements Illuminate\Contracts\Queue\ShouldQueue {
        public static bool $done = false;
        public function handle(): void {
            checkSite();
            self::$done = true;
        }
    }
    $app = require 'bootstrap/app.php';
    $kernel = $app->make(Illuminate\Contracts\Console\Kernel::class);
    $kernel->bootstrap();
    $queue = 'hera-'.bin2hex(random_bytes(8));
    $db = $app['queue']->connection('database');
    function processJob($db, $queue, $kernel, $enqueue = true): void {
        HeraCheck::$done = false;
        if ($enqueue) $db->push(new HeraCheck(), '', $queue);
        // A nonblocking queue poll can return before the job is visible.
        for ($poll = 0; $poll < 40; $poll++) {
            $code = $kernel->call('queue:work', ['connection'=>'database', '--queue'=>$queue,
                '--once'=>true, '--sleep'=>0, '--tries'=>1, '--timeout'=>10]);
            if ($code) throw new RuntimeException('Worker command failed');
            if (HeraCheck::$done && !$db->size($queue)) return;
            if (HeraCheck::$done || !$db->size($queue)) break;
            usleep(100000);
        }
        throw new RuntimeException('Queue not drained: '.$queue);
    }
    if ($argv[1] === 'recover') {
        if (!preg_match('/^hera-[0-9a-f]{16}$/D', $argv[2])) exit(1);
        processJob($db, $argv[2], $kernel, false);
    } elseif ($argv[1] === 'steady') {
        echo "READY\n";
        while (fgets(STDIN) !== false) {
            processJob($db, $queue, $kernel);
            echo "DONE\n";
        }
    } else {
        processJob($db, $queue, $kernel);
    }
} else {
    checkSite();
    if ($argv[1] === 'cron') file_put_contents('/data/'.getenv('MARKER'), 'ok');
    if ($argv[1] === 'composer') {
        chdir('/data/www');
        $argv = $_SERVER['argv'] = ['composer','--no-plugins','--no-scripts','validate','--no-check-publish'];
        $argc = $_SERVER['argc'] = count($argv);
        require '/usr/bin/composer';
    }
}
echo "OK\n";
