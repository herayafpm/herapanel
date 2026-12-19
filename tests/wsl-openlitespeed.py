"""Isolated OpenLiteSpeed pilot. No host volumes, published ports or external network."""
import concurrent.futures
import secrets
import statistics
import subprocess
import time

IMAGE = "litespeedtech/openlitespeed@sha256:76ee2596f0ff936092932e872ec6813b5419c3d5dcc073d7a23c8c68c407fd29"
ROOT = "/usr/local/lsws"
URL = "http://127.0.0.1:8088/check.php"


def docker(*args):
    return subprocess.check_output(["docker",*args],text=True,timeout=90).strip()


def valid_listener(config):
    # The native syntax checker can silently accept a broken listener.
    return any(line.split() == ["address", "*:8088"] for line in config.splitlines())


def exercise(uid):
    marker = secrets.token_hex(12)
    cid = docker("create","--network","none","--cpus","1","--pids-limit","128","--memory","384m",
                 "--entrypoint","sh",IMAGE,"-c","cd /usr/local/lsws && bin/lswsctrl start && exec sleep 180")
    def shell(cmd):
        return docker("exec",cid,"sh","-ec",f"cd {ROOT}; "+cmd)
    def probe():
        return shell(f"curl -fsS --max-time 4 {URL}")
    def verify():
        for _ in range(40):
            try:
                result = probe()
                if result == f"{marker}:{uid}":
                    break
            except subprocess.CalledProcessError:
                pass
            time.sleep(.25)
        else:
            raise RuntimeError(shell("tail -8 logs/error.log"))
        assert shell("cat /sys/fs/cgroup/pids.max") == "128"
        assert shell("cat /sys/fs/cgroup/memory.max") == str(384*1024**2)
        sockets = shell("find extapp-sock -type s -name 'lsphp.sock*' -printf '%f %m'").split()
        assert len(sockets) == 2 and sockets[0] == f"lsphp.sock.{uid}0" and not int(sockets[1],8) & 0o022, sockets
    try:
        docker("start",cid)
        time.sleep(2)
        shell(f"""useradd -M -u {uid} pilot
chown pilot:pilot Example/html
sed -i '/^virtualHost Example{{/,/^}}/s/setUIDMode .*0/setUIDMode 2/' conf/httpd_config.conf
echo '<?php echo "{marker}:",posix_geteuid();' > Example/html/check.php
chown pilot:pilot Example/html/check.php
bin/openlitespeed -t""")
        assert valid_listener(shell("cat conf/httpd_config.conf"))
        docker("restart","-t","1",cid)
        time.sleep(2)
        verify()
        times = shell(f"for i in $(seq 1 30); do curl -fsS -o /dev/null -w '%{{time_total}}\\n' {URL}; done")
        print(uid, "median ms", round(1000*statistics.median(map(float,times.splitlines())),3))
        shell("cp conf/httpd_config.conf conf/saved; sed -i 's/\\*:8088/INVALID_ADDRESS/' conf/httpd_config.conf")
        assert not valid_listener(shell("cat conf/httpd_config.conf"))
        assert probe() == f"{marker}:{uid}"
        shell("mv conf/saved conf/httpd_config.conf; bin/openlitespeed -t")
        assert valid_listener(shell("cat conf/httpd_config.conf"))
        docker("restart","-t","1",cid)
        time.sleep(2)
        verify()
        print("PASS isolated PHP identity, socket, limits, failed configuration and recovery",uid)
    finally:
        docker("rm","-f",cid)


if __name__ == "__main__":
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(exercise,[32101,32102]))
