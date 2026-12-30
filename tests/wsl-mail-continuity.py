"""Exercise mail independently of the dashboard on a synthetic WSL restore site."""
from pathlib import Path
import re
import runpy
import subprocess
import time

controls = runpy.run_path(str(Path(__file__).with_name("wsl-mail-controls.py")))
api, mail = controls["api"], controls["mail"]


def test_continuity():
    cookie = controls["login"]("admin")

    def sites():
        return api("GET", "me", cookie=cookie)["sites"]

    ready_native = [s for s in sites() if s["mode"] == "Native" and s["state"] == "ready"
                    and not s["paused"] and not s["blocked"]]
    target = next((s for s in ready_native if re.fullmatch(r"restore-[a-f0-9]+\.example", s["domain"])),
                  next(iter(ready_native), None))
    assert target is not None, "Tidak ada situs Native siap untuk uji kontinuitas email"
    unit = f"hera-hp_panel_{target['id']}"

    def active(name):
        return subprocess.call(["systemctl", "is-active", "--quiet", name]) == 0

    def pause(value):
        api("POST", "manage", dict(action="Pause", id=target["id"], value=value), cookie)
        expected = "stopped" if value else "ready"
        for _ in range(90):
            state = next(s["state"] for s in sites() if s["id"] == target["id"])
            if state == expected and active(unit) != value:
                return
            time.sleep(1)
        raise RuntimeError((unit, state))

    assert active(unit) and active("hera-panel")
    try:
        pause(True)
        try:
            subprocess.run(["systemctl", "stop", "hera-panel"], check=True)
            assert not active("hera-panel") and not active(unit)
            subject = "offline-" + mail.RUN
            mail.send(mail.ALICE, mail.BUDI, subject)
            with mail.imap(mail.BUDI) as b, mail.imap(mail.ALICE) as a:
                uid = mail.wait_for(b, subject)
                assert not mail.ids(a, subject)
                mail.test_webmail(uid, subject, "reply-" + subject)
                mail.wait_for(a, "reply-" + subject)
            assert not active("hera-panel") and not active(unit)
            print("PASS SMTP, IMAP and webmail with dashboard offline and site paused")
        finally:
            subprocess.run(["systemctl", "start", "hera-panel"], check=True)
            time.sleep(2)
    finally:
        pause(False)
        api("POST", "logout", {}, cookie, 204)
        print("PASS dashboard and synthetic site restored")


if __name__ == "__main__":
    test_continuity()
