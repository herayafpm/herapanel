"""Shared Postfix milter block for SpamAssassin and optional DKIM signing."""
import json
from pathlib import Path

SPAMASS = 'unix:/var/spool/postfix/spamass/spamass.sock'
OPENDKIM = 'inet:127.0.0.1:8892'
BEGIN = '# hera-antispam-begin'
END = '# hera-antispam-end'


def apply(text, spamass, dkim):
    """Replace the managed milter block with the requested active filters."""
    lines, skipping = [], False
    for line in text.splitlines():
        if line.strip() == BEGIN:
            skipping = True
            continue
        if line.strip() == END:
            skipping = False
            continue
        if not skipping:
            lines.append(line)
    while lines and lines[-1] == '':
        lines.pop()
    milters = ([SPAMASS] if spamass else []) + ([OPENDKIM] if dkim else [])
    if milters:
        value = ', '.join(milters)
        lines += [BEGIN, f'smtpd_milters = {value}', f'non_smtpd_milters = {value}',
                  'milter_default_action = accept', 'milter_protocol = 2', END]
    return '\n'.join(lines) + '\n'


def _read_json(config, name):
    path = Path(config) / name
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def dkim_active(config):
    data = _read_json(config, 'outbound.json')
    return isinstance(data, dict) and isinstance(data.get('dkim'), dict) and data['dkim'].get('enabled') is True


def antispam_active(config):
    data = _read_json(config, 'antispam.json')
    return isinstance(data, dict) and data.get('enabled') is True
