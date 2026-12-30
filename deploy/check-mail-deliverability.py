#!/usr/bin/env python3
"""Diagnosa deliverability email keluar tanpa mengirim email.

Memeriksa TXT SPF/DMARC/DKIM, MX, PTR/FCrDNS untuk host pengirim, dan (opsional)
koneksi port 25 + STARTTLS ke MX tujuan. Skrip ini hanya alat diagnosis: tidak
membuktikan email diterima di inbox penerima dan tidak mengubah konfigurasi DNS
atau Postfix. Gunakan `--strict` untuk gerbang go-live setelah domain, selector
DKIM, PTR, dan port 25 benar-benar tersedia.
"""
import argparse
import ipaddress
import json
import secrets
import smtplib
import socket
import ssl
import struct
import sys
from pathlib import Path

TYPES = {"A": 1, "NS": 2, "CNAME": 5, "PTR": 12, "MX": 15, "TXT": 16, "AAAA": 28}
NAMES = {value: key for key, value in TYPES.items()}


class DNSError(Exception):
    pass


def default_resolver(explicit=None):
    if explicit:
        return explicit
    try:
        for line in Path("/etc/resolv.conf").read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0] == "nameserver":
                return parts[1]
    except OSError:
        pass
    raise SystemExit("Resolver DNS tidak ditemukan; gunakan --resolver <ip>.")


def encode_name(name):
    labels = name.rstrip(".").split(".")
    if not name or any(not label or len(label.encode("idna")) > 63 for label in labels):
        raise ValueError(f"Nama DNS tidak valid: {name!r}")
    out = b""
    for label in labels:
        raw = label.encode("idna")
        out += bytes([len(raw)]) + raw
    return out + b"\x00"


def build_query(name, qtype):
    qid = secrets.randbelow(65536)
    header = struct.pack("!HHHHHH", qid, 0x0100, 1, 0, 0, 0)
    return qid, header + encode_name(name) + struct.pack("!HH", qtype, 1)


def skip_name(data, offset):
    seen = 0
    while True:
        if offset >= len(data):
            raise DNSError("nama DNS terpotong")
        length = data[offset]
        if length == 0:
            return offset + 1
        if length & 0xC0 == 0xC0:
            return offset + 2
        if length & 0xC0:
            raise DNSError("label DNS tidak valid")
        offset += 1 + length
        seen += 1
        if seen > 128:
            raise DNSError("nama DNS terlalu panjang")


def read_name(data, offset):
    labels = []
    next_offset = None
    seen = set()
    while True:
        if offset >= len(data):
            raise DNSError("nama DNS terpotong")
        if offset in seen:
            raise DNSError("pointer DNS berulang")
        seen.add(offset)
        length = data[offset]
        if length == 0:
            if next_offset is None:
                next_offset = offset + 1
            return ".".join(labels), next_offset
        if length & 0xC0 == 0xC0:
            if offset + 1 >= len(data):
                raise DNSError("pointer DNS terpotong")
            pointer = ((length & 0x3F) << 8) | data[offset + 1]
            if next_offset is None:
                next_offset = offset + 2
            offset = pointer
            continue
        if length & 0xC0:
            raise DNSError("label DNS tidak valid")
        offset += 1
        label = data[offset:offset + length]
        if len(label) != length:
            raise DNSError("label DNS terpotong")
        labels.append(label.decode("ascii", "replace"))
        offset += length


def decode_txt(rdata):
    parts = []
    offset = 0
    while offset < len(rdata):
        length = rdata[offset]
        offset += 1
        if offset + length > len(rdata):
            raise DNSError("TXT terpotong")
        parts.append(rdata[offset:offset + length].decode("utf-8", "replace"))
        offset += length
    return "".join(parts)


def parse_response(data, qid):
    if len(data) < 12:
        raise DNSError("respons DNS terlalu pendek")
    rid, flags, qdcount, ancount, nscount, arcount = struct.unpack("!HHHHHH", data[:12])
    if rid != qid:
        raise DNSError("ID respons DNS tidak cocok")
    rcode = flags & 0x0F
    truncated = bool((flags >> 9) & 1)
    offset = 12
    for _ in range(qdcount):
        offset = skip_name(data, offset) + 4
    answers = []
    for _ in range(ancount):
        name, offset = read_name(data, offset)
        if offset + 10 > len(data):
            raise DNSError("record DNS terpotong")
        rtype, rclass, ttl, rdlength = struct.unpack("!HHIH", data[offset:offset + 10])
        offset += 10
        rdata_offset = offset
        rdata = data[offset:offset + rdlength]
        if len(rdata) != rdlength:
            raise DNSError("rdata DNS terpotong")
        offset += rdlength
        if rclass != 1:
            continue
        if rtype == TYPES["A"] and rdlength == 4:
            value = socket.inet_ntop(socket.AF_INET, rdata)
        elif rtype == TYPES["AAAA"] and rdlength == 16:
            value = socket.inet_ntop(socket.AF_INET6, rdata)
        elif rtype == TYPES["TXT"]:
            value = decode_txt(rdata)
        elif rtype in (TYPES["CNAME"], TYPES["NS"], TYPES["PTR"]):
            value, _ = read_name(data, rdata_offset)
        elif rtype == TYPES["MX"] and rdlength >= 2:
            preference = struct.unpack("!H", rdata[:2])[0]
            exchange, _ = read_name(data, rdata_offset + 2)
            value = f"{preference} {exchange}"
        else:
            value = f"type{rtype}:{rdlength}B"
        answers.append({"name": name, "type": NAMES.get(rtype, str(rtype)), "ttl": ttl, "value": value})
    return rcode, truncated, answers


def receive_exact(sock, length):
    chunks = []
    while length:
        chunk = sock.recv(length)
        if not chunk:
            raise DNSError("koneksi DNS ditutup")
        chunks.append(chunk)
        length -= len(chunk)
    return b"".join(chunks)


def query_udp(resolver, packet, timeout):
    info = socket.getaddrinfo(resolver, 53, type=socket.SOCK_DGRAM)[0]
    with socket.socket(info[0], socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        sock.connect(info[4])
        sock.send(packet)
        return sock.recv(4096)


def query_tcp(resolver, packet, timeout):
    info = socket.getaddrinfo(resolver, 53, type=socket.SOCK_STREAM)[0]
    with socket.socket(info[0], socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        sock.connect(info[4])
        sock.sendall(struct.pack("!H", len(packet)) + packet)
        length = struct.unpack("!H", receive_exact(sock, 2))[0]
        return receive_exact(sock, length)


def query(resolver, name, qtype, timeout=5.0):
    qid, packet = build_query(name, qtype)
    data = query_udp(resolver, packet, timeout)
    rcode, truncated, answers = parse_response(data, qid)
    if truncated:
        data = query_tcp(resolver, packet, timeout)
        rcode, _, answers = parse_response(data, qid)
    if rcode not in (0, 3):
        raise DNSError(f"rcode {rcode} untuk {name} {NAMES.get(qtype, qtype)}")
    return answers


def resolve(resolver, name, qtype, timeout=5.0, depth=0):
    answers = query(resolver, name, qtype, timeout)
    matched = [item for item in answers if item["type"] == NAMES[qtype]]
    if matched:
        return matched, answers
    if depth < 4:
        cname = next((item for item in answers if item["type"] == "CNAME"), None)
        if cname:
            nested, _ = resolve(resolver, cname["value"], qtype, timeout, depth + 1)
            return nested, answers
    return [], answers


def txt_values(resolver, name):
    records, _ = resolve(resolver, name, TYPES["TXT"])
    return [item["value"] for item in records]


def dkim_key(txt):
    parts = {}
    for part in txt.split(";"):
        if "=" in part:
            key, value = part.split("=", 1)
            parts[key.strip().lower()] = value.strip()
    return parts


def check_spf(resolver, domain):
    records = [value for value in txt_values(resolver, domain) if value.lower().startswith("v=spf1")]
    return {
        "records": records,
        "ok": len(records) == 1,
        "detail": "satu record SPF" if len(records) == 1 else
                  "record SPF tidak ada" if not records else "lebih dari satu record SPF",
    }


def check_dmarc(resolver, domain):
    records = [value for value in txt_values(resolver, "_dmarc." + domain) if value.lower().startswith("v=dmarc1")]
    policy = ""
    if len(records) == 1:
        policy = dkim_key(records[0]).get("p", "")
    return {
        "records": records,
        "policy": policy,
        "ok": len(records) == 1 and policy in ("none", "quarantine", "reject"),
        "detail": "satu record DMARC" if len(records) == 1 else
                  "record DMARC tidak ada" if not records else "lebih dari satu record DMARC",
    }


def check_dkim(resolver, domain, selectors):
    result = {}
    for selector in selectors:
        name = f"{selector}._domainkey.{domain}"
        records = [value for value in txt_values(resolver, name)
                   if value.lower().startswith("v=dkim1") or "p=" in value.lower()]
        valid = False
        if len(records) == 1:
            tags = dkim_key(records[0])
            valid = tags.get("p", "") not in ("", None) and tags.get("v", "DKIM1").upper() == "DKIM1"
        result[selector] = {
            "name": name,
            "records": records,
            "ok": valid,
            "detail": "kunci publik DKIM" if valid else
                      "record DKIM tidak ada" if not records else "record DKIM tidak valid/kosong",
        }
    return result


def check_mx(resolver, domain):
    records, _ = resolve(resolver, domain, TYPES["MX"])
    pairs = []
    for item in records:
        try:
            preference, host = item["value"].split(" ", 1)
            host = host.rstrip(".")
            if host:
                pairs.append((int(preference), host))
        except ValueError:
            pass
    pairs.sort()
    return {
        "records": [item["value"] for item in records],
        "hosts": [host for _, host in pairs],
        "ok": bool(pairs),
    }


def check_mail_host(resolver, domain, host):
    a_records, _ = resolve(resolver, host, TYPES["A"])
    aaaa_records, _ = resolve(resolver, host, TYPES["AAAA"])
    addresses = [item["value"] for item in a_records + aaaa_records]
    ptr = {}
    fcrdns = bool(addresses)
    for address in addresses:
        reverse = ipaddress.ip_address(address).reverse_pointer
        try:
            records, _ = resolve(resolver, reverse, TYPES["PTR"])
            names = [item["value"].rstrip(".") for item in records]
        except DNSError:
            names = []
        ptr[address] = names
        matched = False
        for name in names:
            if name.lower() == host.lower() or name.lower().endswith("." + domain.lower()):
                try:
                    forward, _ = resolve(resolver, name, TYPES["A"] if ":" not in address else TYPES["AAAA"])
                    if any(item["value"] == address for item in forward):
                        matched = True
                except DNSError:
                    pass
        if not matched:
            fcrdns = False
    return {
        "host": host,
        "a": [item["value"] for item in a_records],
        "aaaa": [item["value"] for item in aaaa_records],
        "ptr": ptr,
        "fcrdns_ok": fcrdns,
        "ok": bool(addresses) and fcrdns,
    }


def check_port25(hosts, helo):
    results = []
    context = ssl.create_default_context()
    for host in hosts:
        entry = {"host": host, "tcp25": False, "starttls": False, "error": ""}
        smtp = None
        try:
            smtp = smtplib.SMTP(host, 25, timeout=8, local_hostname=helo or socket.getfqdn())
            entry["tcp25"] = True
            smtp.ehlo()
            smtp.starttls(context=context)
            smtp.ehlo()
            entry["starttls"] = True
        except Exception as error:  # diagnosis: laporkan kegagalan jaringan/TLS tanpa menghentikan MX lain
            entry["error"] = f"{type(error).__name__}: {str(error)[:160]}"
        finally:
            if smtp is not None:
                try:
                    smtp.close()
                except Exception:
                    pass
        results.append(entry)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--domain", required=True, help="domain pengirim, mis. contoh.id")
    parser.add_argument("--selector", action="append", default=[], help="selector DKIM (boleh berulang)")
    parser.add_argument("--mail-host", help="nama HELO/PTR host pengirim, mis. mail.contoh.id")
    parser.add_argument("--resolver", help="server DNS (bawaan: nameserver pertama /etc/resolv.conf)")
    parser.add_argument("--check-port25", action="store_true", help="uji TCP 25 + STARTTLS ke MX tujuan")
    parser.add_argument("--json", action="store_true", help="keluarkan JSON")
    parser.add_argument("--strict", action="store_true", help="kode keluar 1 bila ada pemeriksaan gagal/tidak lengkap")
    args = parser.parse_args()
    resolver = default_resolver(args.resolver)
    domain = args.domain.strip().rstrip(".").lower()
    report = {
        "domain": domain,
        "resolver": resolver,
        "spf": check_spf(resolver, domain),
        "dmarc": check_dmarc(resolver, domain),
        "dkim": check_dkim(resolver, domain, args.selector),
        "mx": check_mx(resolver, domain),
    }
    if args.mail_host:
        report["mail_host"] = check_mail_host(resolver, domain, args.mail_host.strip().rstrip(".").lower())
    if args.check_port25 and report["mx"]["hosts"]:
        report["port25"] = check_port25(report["mx"]["hosts"], args.mail_host)

    failures = []
    if not report["spf"]["ok"]:
        failures.append("SPF")
    if not report["dmarc"]["ok"]:
        failures.append("DMARC")
    if not args.selector:
        failures.append("DKIM (selector belum diberikan)")
    else:
        failures.extend(f"DKIM {selector}" for selector, item in report["dkim"].items() if not item["ok"])
    if not report["mx"]["ok"]:
        failures.append("MX")
    if "mail_host" not in report:
        failures.append("PTR/FCrDNS (gunakan --mail-host)")
    elif not report["mail_host"]["ok"]:
        failures.append("PTR/FCrDNS")
    if args.check_port25:
        for item in report.get("port25", []):
            if not item["tcp25"] or not item["starttls"]:
                failures.append(f"port25/STARTTLS {item['host']}")
    elif args.strict:
        failures.append("port25 (gunakan --check-port25)")

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"Domain: {domain} (resolver {resolver})")
        print(f"SPF   : {'OK' if report['spf']['ok'] else 'GAGAL'} - {report['spf']['detail']}")
        for record in report["spf"]["records"]:
            print(f"        {record}")
        print(f"DMARC : {'OK' if report['dmarc']['ok'] else 'GAGAL'} - {report['dmarc']['detail']}"
              + (f", p={report['dmarc']['policy']}" if report["dmarc"]["policy"] else ""))
        for record in report["dmarc"]["records"]:
            print(f"        {record}")
        if args.selector:
            for selector, item in report["dkim"].items():
                print(f"DKIM  : {'OK' if item['ok'] else 'GAGAL'} [{selector}] {item['name']} - {item['detail']}")
        else:
            print("DKIM  : TIDAK DIPERIKSA (gunakan --selector)")
        print(f"MX    : {'OK' if report['mx']['ok'] else 'GAGAL'} - {', '.join(report['mx']['hosts']) or 'tidak ada'}")
        if "mail_host" in report:
            item = report["mail_host"]
            addresses = item["a"] + item["aaaa"]
            print(f"PTR   : {'OK' if item['ok'] else 'GAGAL'} - {item['host']} -> {', '.join(addresses) or 'tidak ada A/AAAA'}")
            for address, names in item["ptr"].items():
                print(f"        {address} -> {', '.join(names) or 'tanpa PTR'}")
        else:
            print("PTR   : TIDAK DIPERIKSA (gunakan --mail-host)")
        if "port25" in report:
            for item in report["port25"]:
                state = "OK" if item["tcp25"] and item["starttls"] else "GAGAL"
                print(f"PORT25: {state} {item['host']} tcp25={item['tcp25']} starttls={item['starttls']}"
                      + (f" ({item['error']})" if item["error"] else ""))
        else:
            print("PORT25: TIDAK DIPERIKSA (gunakan --check-port25)")
    if args.strict and failures:
        print("Belum siap go-live: " + "; ".join(failures), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
