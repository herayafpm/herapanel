#!/usr/bin/env python3
"""Small HTTP/HTTPS/1.1 keep-alive load generator for repeatable HeraPanel capacity checks.

Run from any Linux host with Python 3.10+ (stdlib only). It sends GET requests to one
HTTP or HTTPS target and reports per-stage request counts, status/error buckets, latency
percentiles, and generator CPU usage as JSON. HTTPS verifies the system CA and URL
hostname by default; use --cafile for a private CA or --insecure only for a test host.

Example (stage syntax is concurrency:seconds):
    python3 -B tests/http-load.py \
      --url http://203.0.113.10:18080/ --host selaras.example \
      --stages 30:30,70:1800 --name main-vps --out /tmp/load-main.json

    python3 -B tests/http-load.py \
      --url https://hera.203.0.113.10.nip.io:18443/bench/ --host selaras.example \
      --stages 15:20,30:120 --name tls-app --out /tmp/load-tls.json

Use --paths '/app,/app.css,/api.php' to cycle several paths per worker (mixed traffic),
and --connection-close to force a fresh TCP/TLS connection for every request. HTTPS
verification is on by default; --cafile and --insecure are only for special test hosts.

For two or more real source IPs, copy this file to each source host, choose a shared
future epoch with --start-at so stages begin together, and keep each source's
concurrency below the target's per-IP limit. See deploy/SERVER-UJI.md for the temporary
public reverse-proxy setup used by the panel2 tests; do not expose the panel itself.
"""
import argparse
import asyncio
import json
import resource
import ssl
import sys
import time
from datetime import datetime, timezone

USER_AGENT = 'HeraPanel-LoadTest/1.0'


def parse_stages(raw):
    stages = []
    for item in raw.split(','):
        item = item.strip()
        if not item:
            continue
        try:
            conc_s, sec_s = item.split(':')
            concurrency, duration = int(conc_s), float(sec_s)
        except ValueError as exc:
            raise ValueError(f'format tahap tidak valid: {item!r} (contoh 30:30,70:1800)') from exc
        if concurrency < 1 or duration <= 0:
            raise ValueError(f'tahap harus positif: {item!r}')
        stages.append((concurrency, duration))
    if not stages:
        raise ValueError('minimal satu tahap diperlukan')
    return stages


def pct(sorted_values, fraction):
    if not sorted_values:
        return None
    idx = max(0, min(len(sorted_values) - 1, int(len(sorted_values) * fraction) - 1))
    return round(sorted_values[idx] * 1000.0, 2)


async def read_chunked(reader, timeout):
    total = 0
    while True:
        line = await asyncio.wait_for(reader.readline(), timeout=timeout)
        if not line:
            raise ConnectionError('EOF in chunk size')
        size = int(line.split(b';', 1)[0].strip(), 16)
        if size == 0:
            while True:
                trailer = await asyncio.wait_for(reader.readline(), timeout=timeout)
                if trailer in (b'\r\n', b'\n', b''):
                    break
            return total
        data = await asyncio.wait_for(reader.readexactly(size + 2), timeout=timeout)
        total += len(data) - 2


async def worker(worker_id, stop_event, deadline, target_host, target_port, request_list, timeout,
                 ssl_context=None, server_hostname=None, force_close=False):
    reader = None
    writer = None
    statuses = {}
    errors = {}
    latencies = []
    total_bytes = 0
    request_index = worker_id
    loop = asyncio.get_running_loop()
    try:
        while not stop_event.is_set() and loop.time() < deadline:
            try:
                if writer is None or writer.is_closing():
                    reader, writer = await asyncio.wait_for(
                        asyncio.open_connection(
                            target_host, target_port, ssl=ssl_context,
                            server_hostname=server_hostname if ssl_context else None,
                        ), timeout=timeout)
                request_bytes = request_list[request_index % len(request_list)]
                request_index += 1
                t0 = time.perf_counter()
                writer.write(request_bytes)
                await asyncio.wait_for(writer.drain(), timeout=timeout)
                status_line = await asyncio.wait_for(reader.readline(), timeout=timeout)
                if not status_line:
                    raise ConnectionError('EOF before status')
                parts = status_line.split(None, 2)
                if len(parts) < 2:
                    raise ValueError('bad status line')
                status = int(parts[1])
                headers = {}
                while True:
                    line = await asyncio.wait_for(reader.readline(), timeout=timeout)
                    if line in (b'\r\n', b'\n'):
                        break
                    if not line:
                        raise ConnectionError('EOF in headers')
                    key, _, value = line.partition(b':')
                    headers[key.strip().lower()] = value.strip().lower()
                close = headers.get(b'connection') == b'close' or parts[0] == b'HTTP/1.0'
                if b'chunked' in headers.get(b'transfer-encoding', b''):
                    body_len = await read_chunked(reader, timeout)
                elif b'content-length' in headers:
                    body_len = int(headers[b'content-length'])
                    await asyncio.wait_for(reader.readexactly(body_len), timeout=timeout)
                else:
                    body = await asyncio.wait_for(reader.read(), timeout=timeout)
                    body_len = len(body)
                    close = True
                if force_close:
                    close = True
                elapsed = time.perf_counter() - t0
                key = str(status)
                statuses[key] = statuses.get(key, 0) + 1
                if status == 200:
                    latencies.append(elapsed)
                    total_bytes += body_len
                if close:
                    writer.close()
                    try:
                        await writer.wait_closed()
                    except Exception:
                        pass
                    writer = reader = None
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                name = type(exc).__name__
                errors[name] = errors.get(name, 0) + 1
                if writer is not None:
                    try:
                        writer.close()
                    except Exception:
                        pass
                writer = reader = None
                await asyncio.sleep(0.02)
    finally:
        if writer is not None:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass
    return {'statuses': statuses, 'errors': errors, 'latencies': latencies, 'bytes': total_bytes}


async def run_stage(concurrency, duration, target_host, target_port, request_list, timeout,
                    ssl_context=None, server_hostname=None, force_close=False):
    loop = asyncio.get_running_loop()
    stop_event = asyncio.Event()
    started_mono = loop.time()
    started_epoch = time.time()
    cpu_before = resource.getrusage(resource.RUSAGE_SELF)
    deadline = started_mono + duration
    tasks = [
        asyncio.create_task(worker(
            i, stop_event, deadline, target_host, target_port, request_list, timeout,
            ssl_context=ssl_context, server_hostname=server_hostname, force_close=force_close,
        ))
        for i in range(concurrency)
    ]
    await asyncio.sleep(duration)
    stop_event.set()
    done, pending = await asyncio.wait(tasks, timeout=timeout + 2)
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)
    results = []
    for task in done:
        try:
            results.append(task.result())
        except Exception:
            pass
    elapsed = loop.time() - started_mono
    cpu_after = resource.getrusage(resource.RUSAGE_SELF)
    cpu_delta = (cpu_after.ru_utime - cpu_before.ru_utime) + (cpu_after.ru_stime - cpu_before.ru_stime)
    statuses, errors, lat_all, total_bytes = {}, {}, [], 0
    for r in results:
        for k, v in r['statuses'].items():
            statuses[k] = statuses.get(k, 0) + v
        for k, v in r['errors'].items():
            errors[k] = errors.get(k, 0) + v
        lat_all.extend(r['latencies'])
        total_bytes += r['bytes']
    lat_all.sort()
    total = sum(statuses.values()) + sum(errors.values())
    ok = statuses.get('200', 0)
    return {
        'concurrency': concurrency,
        'target_seconds': duration,
        'elapsed_s': round(elapsed, 2),
        'started_epoch': round(started_epoch, 3),
        'started_utc': datetime.fromtimestamp(started_epoch, timezone.utc).isoformat(),
        'requests': total,
        'ok': ok,
        'success_ratio': round(ok / total, 5) if total else 0,
        'rps': round(total / elapsed, 1) if elapsed > 0 else 0,
        'statuses': statuses,
        'errors': errors,
        'pending_workers_at_stop': len(pending),
        'avg_ms': round(sum(lat_all) / len(lat_all) * 1000.0, 2) if lat_all else None,
        'p50_ms': pct(lat_all, 0.50),
        'p95_ms': pct(lat_all, 0.95),
        'p99_ms': pct(lat_all, 0.99),
        'max_ms': round(lat_all[-1] * 1000.0, 2) if lat_all else None,
        'bytes_ok': total_bytes,
        'generator_cpu_s': round(cpu_delta, 2),
        'generator_cpu_onecore_pct': round(cpu_delta / elapsed * 100.0, 1) if elapsed > 0 else 0,
    }


def parse_url(url):
    from urllib.parse import urlsplit
    parts = urlsplit(url)
    if parts.scheme not in ('http', 'https'):
        raise ValueError('URL harus memakai http:// atau https://')
    if not parts.hostname:
        raise ValueError('URL harus memuat host')
    port = parts.port or (443 if parts.scheme == 'https' else 80)
    path = parts.path or '/'
    if parts.query:
        path += '?' + parts.query
    return parts.scheme, parts.hostname, port, path


def request_bytes(path, host, close):
    return (
        f'GET {path} HTTP/1.1\r\n'
        f'Host: {host}\r\n'
        f'User-Agent: {USER_AGENT}\r\n'
        'Accept: */*\r\n'
        f"Connection: {'close' if close else 'keep-alive'}\r\n\r\n"
    ).encode('ascii')


async def async_main(args):
    stages = parse_stages(args.stages)
    scheme, target_host, target_port, path = parse_url(args.url)
    paths = [path]
    if args.paths:
        paths = [item.strip() for item in args.paths.split(',') if item.strip()]
        if not paths or any(not item.startswith('/') for item in paths):
            raise ValueError('--paths harus berupa path yang diawali / dipisahkan koma')
    request_list = [request_bytes(item, args.host, args.connection_close) for item in paths]
    ssl_context = None
    if scheme == 'https':
        ssl_context = (ssl.create_default_context(cafile=args.cafile)
                       if args.cafile else ssl.create_default_context())
        if args.insecure:
            ssl_context.check_hostname = False
            ssl_context.verify_mode = ssl.CERT_NONE
    out = {
        'name': args.name,
        'target': args.url,
        'paths': paths,
        'site_host': args.host,
        'tls_verify': bool(ssl_context) and not args.insecure,
        'connection_mode': 'close' if args.connection_close else 'keep-alive',
        'generator': 'Python asyncio HTTP/HTTPS clients',
        'generator_cpu_count': __import__('os').cpu_count(),
        'start_at_requested': args.start_at,
        'started_utc': datetime.now(timezone.utc).isoformat(),
        'stages': [],
        'aborted': False,
        'abort_reason': None,
    }
    if args.start_at:
        delay = args.start_at - time.time()
        if delay > 0:
            print(f'{args.name}: waiting {delay:.1f}s for synchronized start', file=sys.stderr, flush=True)
            await asyncio.sleep(delay)
    out['aligned_start_utc'] = datetime.now(timezone.utc).isoformat()
    for concurrency, duration in stages:
        print(f'{args.name}: stage concurrency={concurrency} duration={duration}s ...', file=sys.stderr, flush=True)
        stage = await run_stage(concurrency, duration, target_host, target_port, request_list, args.timeout,
                                ssl_context=ssl_context, server_hostname=target_host,
                                force_close=args.connection_close)
        out['stages'].append(stage)
        print(
            f"{args.name}: ok={stage['ok']}/{stage['requests']} rps={stage['rps']} "
            f"p50={stage['p50_ms']}ms p95={stage['p95_ms']}ms p99={stage['p99_ms']}ms "
            f"errors={stage['errors']} gen_cpu={stage['generator_cpu_onecore_pct']}%",
            file=sys.stderr, flush=True,
        )
        bad_status = sum(v for k, v in stage['statuses'].items() if k != '200')
        failure_ratio = (bad_status + sum(stage['errors'].values())) / stage['requests'] if stage['requests'] else 1.0
        if stage['requests'] == 0 or failure_ratio > args.max_error_ratio:
            out['aborted'] = True
            out['abort_reason'] = f'failure ratio {failure_ratio:.4f} at concurrency {concurrency}'
            break
        if args.max_p95_ms and stage['p95_ms'] is not None and stage['p95_ms'] > args.max_p95_ms:
            out['aborted'] = True
            out['abort_reason'] = f"p95 {stage['p95_ms']}ms > {args.max_p95_ms}ms at concurrency {concurrency}"
            break
        if (concurrency, duration) != stages[-1]:
            await asyncio.sleep(args.gap)
    out['finished_utc'] = datetime.now(timezone.utc).isoformat()
    text = json.dumps(out, indent=2)
    if args.out:
        with open(args.out, 'w', encoding='utf-8') as fh:
            fh.write(text + '\n')
    print(text)
    if out['aborted']:
        print('LOAD_TEST_ABORTED: ' + str(out['abort_reason']), file=sys.stderr)
        return 1
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--url', required=True, help='target HTTP/HTTPS URL, e.g. https://host:18443/bench/')
    parser.add_argument('--host', default='selaras.example', help='HTTP Host header (default: selaras.example)')
    parser.add_argument('--paths', help='optional comma-separated request paths cycled round-robin, e.g. /,/app.css')
    parser.add_argument('--stages', default='10:15', help='comma-separated concurrency:seconds stages')
    parser.add_argument('--name', default='source', help='label stored in JSON output')
    parser.add_argument('--out', help='optional JSON result path (stdout still receives the JSON)')
    parser.add_argument('--start-at', type=float, default=0, help='Unix epoch to start all sources together')
    parser.add_argument('--timeout', type=float, default=5, help='per-operation timeout in seconds')
    parser.add_argument('--insecure', action='store_true', help='skip TLS certificate verification (test only)')
    parser.add_argument('--cafile', help='custom CA bundle for TLS verification')
    parser.add_argument('--connection-close', action='store_true',
                        help='open a new TCP/TLS connection per request instead of keep-alive')
    parser.add_argument('--gap', type=float, default=3, help='pause between stages in seconds')
    parser.add_argument('--max-error-ratio', type=float, default=0.01,
                        help='abort if non-200/errors exceed this ratio in a stage (default: 0.01)')
    parser.add_argument('--max-p95-ms', type=float, default=0,
                        help='abort if a stage p95 exceeds this value (0 disables; default: 0)')
    args = parser.parse_args()
    try:
        sys.exit(asyncio.run(async_main(args)))
    except (ValueError, KeyboardInterrupt) as exc:
        print(f'error: {exc}', file=sys.stderr)
        sys.exit(2)


if __name__ == '__main__':
    main()
