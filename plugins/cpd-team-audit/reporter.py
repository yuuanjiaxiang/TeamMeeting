#!/usr/bin/env python3
"""Read CPD workflow files and upload metadata only. Python 3.6+, no dependencies."""
import argparse
import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
import ssl
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler, HTTPSHandler

VERSION = 'cpd-0.1.0'
STAGES = ('word', 'develop', 'release')
STATUS = ('pending', 'running', 'question', 'done', 'failed')
ARTIFACTS = {'word': ('requirements.md', 'reviewed-requirements.md', 'review_report.md', 'wd2md-delivery.zip'),
             'develop': ('development.md',), 'release': ('release-plan.md', 'cpd-delivery.zip')}
SOURCE_REVISION = '1f310a4bbdce4402aa1182d2e31dca676e1740c5'


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')


def digest(value):
    return hashlib.sha256(value).hexdigest()


def stamp(seconds=None):
    return dt.datetime.fromtimestamp(time.time() if seconds is None else seconds, dt.timezone.utc).isoformat()


def number(value):
    return type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 10**13


def safe_path(root, path):
    path = Path(path)
    relative = path.relative_to(root)
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError('Symbolic links are not collected')
    path.resolve().relative_to(root.resolve())
    return path


def read_json(root, path):
    path = safe_path(root, path)
    if path.stat().st_size > 4 * 1024 * 1024:
        raise ValueError('State file exceeds 4 MiB')
    return json.loads(path.read_text(encoding='utf-8'))


def fingerprint(root, path, cache=None):
    path = safe_path(root, path)
    if not path.is_file():
        return None
    before = path.stat()
    if before.st_size > 64 * 1024 * 1024:
        raise ValueError('Artifact exceeds 64 MiB')
    signature = (before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
    cached = cache.get(str(path)) if cache is not None else None
    if cached and cached[0] == signature:
        return dict(cached[1])
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(128 * 1024), b''):
            value.update(chunk)
    after = path.stat()
    if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size):
        raise ValueError('Artifact is changing; retry next scan')
    info = dict(name=path.name, size=after.st_size, sha256=value.hexdigest())
    if cache is not None:
        cache[str(path)] = (signature, info)
    return info


def normalized(platform, data_root, folder, cache=None):
    """Allowlist results; never serialize prompts, answers, commands, paths or raw errors/logs."""
    state = read_json(data_root, folder / 'state.json')
    nodes = state.get('stages')
    if not isinstance(nodes, dict) or set(nodes) != set(STAGES):
        raise ValueError('Unsupported CPD workflow state')
    output = dict(source='cpd-local', profile_id=folder.parent.name, workflow_id=folder.name,
                  baseline_commit='', tested_candidate='', delivery_commit='', stages=[])
    for target, key, pattern in [('baseline_commit', 'baseline', r'[a-f0-9]{40,64}'),
                                  ('tested_candidate', 'tested', r'[a-f0-9]{64}'),
                                  ('delivery_commit', 'deliveryCommit', r'[a-f0-9]{40,64}')]:
        value = state.get(key, '')
        if isinstance(value, str) and re.fullmatch(pattern, value):
            output[target] = value
    for name in STAGES:
        node = nodes[name]
        if not isinstance(node, dict) or node.get('status') not in STATUS:
            raise ValueError('Unsupported CPD stage status')
        attempts = node.get('attempts', [])
        if not isinstance(attempts, list) or len(attempts) > 10000:
            raise ValueError('Unsupported CPD attempts')
        item = dict(name=name, status=node['status'], skill='', skill_sha256='', attempts=len(attempts),
                    completed_attempts=0, failed_attempts=0, duration_ms=0, tokens=None,
                    started_at=None, ended_at=None, artifacts=[])
        starts, ends, tokens = [], [], []
        for attempt in attempts:
            if not isinstance(attempt, dict) or not number(attempt.get('started')) or attempt['started'] > 4102444800:
                raise ValueError('Invalid attempt timestamp')
            starts.append(attempt['started'])
            if number(attempt.get('ended')):
                if attempt['ended'] < attempt['started'] or attempt['ended'] > 4102444800:
                    raise ValueError('Attempt ends before start')
                ends.append(attempt['ended'])
                item['duration_ms'] += int(1000 * (attempt['ended'] - attempt['started']))
                item['completed_attempts'] += 1
            item['failed_attempts'] += int(attempt.get('status') == 'failed')
            if type(attempt.get('tokens')) is int and 0 <= attempt['tokens'] <= 10**13:
                tokens.append(attempt['tokens'])
        item['token_attempts'] = len(tokens)
        item['tokens'] = sum(tokens) if tokens else None
        item['started_at'] = stamp(min(starts)) if starts else None
        item['ended_at'] = stamp(max(ends)) if ends else None
        skill = node.get('skill', '')
        if isinstance(skill, str) and re.fullmatch(r'[a-z0-9][a-z0-9-]{0,79}', skill):
            item['skill'] = skill
            # Upstream skill_paths iterates uploaded then built-in: built-in wins on duplicate names.
            for root in (platform, data_root):
                manifest = root / 'skills' / skill / 'SKILL.md'
                info = fingerprint(root, manifest, cache)
                if info:
                    item['skill_sha256'] = info['sha256']
                    break
        for filename in ARTIFACTS[name]:
            info = fingerprint(data_root, folder / name / filename, cache)
            if info:
                item['artifacts'].append(info)
        output['stages'].append(item)
    # Detect state replacement during artifact hashing and retry rather than mix two revisions.
    if state != read_json(data_root, folder / 'state.json'):
        raise ValueError('Workflow is changing; retry next scan')
    return output


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Reporter:
    def __init__(self, config, cache=None):
        self.config = config
        self.platform = Path(config['platform_root']).resolve()
        self.data_root = Path(config.get('data_root', str(self.platform / 'data'))).resolve()
        account = os.environ.get('USERNAME') or os.environ.get('USER') or ''
        self.employee = account.strip().rsplit('\\', 1)[-1].lower()
        if not re.fullmatch(r'[a-z0-9][a-z0-9._-]{0,79}', self.employee):
            raise ValueError('USERNAME / USER must contain the system employee number')
        endpoint = config['endpoint'].rstrip('/')
        url = urlsplit(endpoint)
        if (url.scheme not in ('https', 'http') or not url.hostname or url.username or url.password
                or url.query or url.fragment or url.path != '/api/ai-audit'):
            raise ValueError('Invalid collector endpoint')
        if type(config.get('tlsRejectUnauthorized', True)) is not bool:
            raise ValueError('TLS option must be boolean')
        self.endpoint = endpoint
        binding = dict(platform=str(self.platform), data=str(self.data_root), employee=self.employee, endpoint=endpoint)
        key = digest(encoded(binding))[:24]
        cache = Path(cache) if cache else Path.home() / '.cpd-team-audit' / key
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(cache / 'queue.db'), timeout=15)
        try:
            os.chmod(str(cache / 'queue.db'), 0o600)
        except OSError:
            pass
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY,value TEXT NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS queue (sequence INTEGER PRIMARY KEY,event_id TEXT UNIQUE,payload TEXT NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS runs (key TEXT PRIMARY KEY,hash TEXT NOT NULL)')
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            old = self.get('binding')
            if old and old != binding:
                raise ValueError('Cache belongs to another employee or endpoint; original queue retained')
            self.put('binding', binding)
            if not self.get('device'):
                self.put('device', dict(id=secrets.token_hex(16), token=secrets.token_hex(32)))
        self.device = self.get('device')
        self.member = self.get('member')
        self.last_errors = 0
        self.file_cache = {}
        handlers = [NoRedirect()]
        if url.scheme == 'https':
            context = ssl.create_default_context()
            if config.get('tlsRejectUnauthorized') is False:
                context.check_hostname = False
                context.verify_mode = ssl.CERT_NONE
            handlers.append(HTTPSHandler(context=context))
        self.opener = build_opener(*handlers)

    def get(self, key):
        row = self.db.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, key, value):
        self.db.execute('INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)', (key, encoded(value).decode()))

    def post(self, suffix, body, enroll=False):
        headers = {'Content-Type': 'application/json', 'X-Team-Audit-Protocol': '2'}
        if not enroll:
            headers['Authorization'] = 'Bearer ' + self.device['token']
        request = Request(self.endpoint + '/api/' + suffix, encoded(body), headers=headers)
        with self.opener.open(request, timeout=10) as response:
            data = response.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise ValueError('Collector response too large')
        return json.loads(data.decode('utf-8'))

    def enroll(self):
        reply = self.post('enroll', dict(employee_id=self.employee, device_id=self.device['id'],
                                        device_token=self.device['token'], label='CPD local results'), True)
        member = str(reply.get('member_id', ''))
        if not reply.get('ok') or reply.get('employee_id') != self.employee or not member.isdigit():
            raise ValueError('Invalid employee registration acknowledgement')
        if self.member and self.member != member:
            raise ValueError('System identity changed; original queue retained')
        self.member = member
        with self.db:
            self.put('member', member)

    def emit(self, run, kind, data, timestamp=None):
        seq = (self.get('sequence') or 0) + 1
        self.put('sequence', seq)
        event = dict(schema_version=1, event_id=secrets.token_hex(16), client_id=self.device['id'],
                     member_id=self.member, task_id='CPD-' + run, run_id='cpd-' + run, time=timestamp or stamp(),
                     local_sequence=seq, type=kind, evidence='observed', data=data)
        self.db.execute('INSERT INTO queue VALUES(?,?,?)', (seq, event['event_id'], encoded(event).decode()))

    def scan(self):
        if not self.member:
            raise ValueError('Employee registration required before collection')
        workflows = safe_path(self.data_root, self.data_root / 'workflows')
        if not workflows.is_dir():
            raise ValueError('CPD data/workflows directory is missing')
        changed, errors = 0, 0
        # current.json is not used: archived runs remain reportable after upstream restart().
        for profile in sorted(workflows.iterdir()):
            if not re.fullmatch(r'\d{1,12}', profile.name):
                continue
            try:
                safe_path(self.data_root, profile)
                if not profile.is_dir():
                    continue
                for folder in sorted(profile.iterdir()):
                    if not re.fullmatch(r'[a-f0-9]{16}', folder.name):
                        continue
                    try:
                        snapshot = normalized(self.platform, self.data_root, folder, self.file_cache)
                        if not any(s['attempts'] or s['status'] != 'pending' for s in snapshot['stages']):
                            continue
                        key = profile.name + '-' + folder.name
                        value = digest(encoded(snapshot))
                        with self.db:
                            self.db.execute('BEGIN IMMEDIATE')
                            prior = self.db.execute('SELECT hash FROM runs WHERE key=?', (key,)).fetchone()
                            if prior and prior[0] == value:
                                continue
                            if not prior:
                                started = min((s['started_at'] for s in snapshot['stages'] if s['started_at']), default=stamp())
                                self.emit(key, 'task.started', dict(title='CPD environment ' + profile.name + ' / ' + folder.name,
                                          task_type='software', baseline_commit=snapshot['baseline_commit'],
                                          environment_id='cpd-profile-' + profile.name), started)
                            self.emit(key, 'cpd.workflow.snapshot', snapshot)
                            self.db.execute('INSERT OR REPLACE INTO runs VALUES(?,?)', (key, value))
                        changed += 1
                    except (ValueError, OSError, TypeError, KeyError):
                        errors += 1
            except (ValueError, OSError):
                errors += 1
        self.last_errors = errors
        if len(self.file_cache) > 10000:
            self.file_cache.clear()
        return dict(changed=changed, skipped=errors)

    def flush(self):
        rows, size = [], 0
        for row in self.db.execute('SELECT event_id,payload FROM queue ORDER BY sequence LIMIT 100'):
            size += len(row[1].encode('utf-8'))
            if size > 900000:
                break
            rows.append(row)
        if not rows:
            return 0
        reply = self.post('events', dict(events=[json.loads(row[1]) for row in rows]))
        accepted = reply.get('accepted_ids')
        if not isinstance(accepted, list) or any(not isinstance(v, str) for v in accepted):
            raise ValueError('Invalid acknowledgement; queue retained')
        accepted = set(accepted) & {row[0] for row in rows}
        with self.db:
            for value in accepted:
                self.db.execute('DELETE FROM queue WHERE event_id=?', (value,))
        return len(accepted)

    def cycle(self, register=True):
        registration_error = None
        if register:
            try:
                self.enroll()
            except (HTTPError, URLError, OSError) as error:
                registration_error = error
                # A known, bound identity may collect offline. Unknown identities cannot enqueue.
                if not self.member:
                    raise
        result = self.scan()
        if registration_error:
            raise registration_error
        sent = self.flush()
        pending = self.db.execute('SELECT COUNT(*) FROM queue').fetchone()[0]
        self.post('heartbeat', dict(pending=pending, version=VERSION,
                                   last_error='CPD_SOURCE_SKIPPED' if result['skipped'] else ''))
        return dict(result, sent=sent, pending=pending)


def main():
    parser = argparse.ArgumentParser(description='Read-only CPD local result reporter')
    parser.add_argument('--config', default=str(Path(__file__).with_name('connection.json')))
    parser.add_argument('--configure', metavar='PLATFORM_ROOT')
    parser.add_argument('--data-dir', help='Actual CPD_DATA_DIR if the platform uses a custom data directory')
    parser.add_argument('--cache')
    parser.add_argument('--watch', action='store_true')
    parser.add_argument('--interval', type=int, default=10)
    args = parser.parse_args()
    path = Path(args.config)
    config = json.loads(path.read_text(encoding='utf-8'))
    if config.get('schema_version') != 1 or config.get('collector') != 'cpd-local':
        raise ValueError('Use a CPD local results connection file')
    if args.configure:
        root = Path(args.configure).resolve()
        if not (root / 'workflow_runtime.py').is_file():
            raise ValueError('Select the CPD platform installation directory')
        config['platform_root'] = str(root)
        config['data_root'] = str(Path(args.data_dir).resolve() if args.data_dir else root / 'data')
        temporary = path.with_suffix('.tmp')
        temporary.write_bytes(encoded(config))
        os.replace(str(temporary), str(path))
    reporter = Reporter(config, args.cache)
    registered_until = 0
    try:
        while True:
            try:
                result = reporter.cycle(register=time.monotonic() >= registered_until)
                registered_until = time.monotonic() + 3600
                print(json.dumps(result, ensure_ascii=False), flush=True)
            except (HTTPError, URLError, OSError, ValueError) as error:
                # Never log a URL, exception body, employee number or source content.
                label = 'HTTP_' + str(error.code) if isinstance(error, HTTPError) else type(error).__name__
                print('CPD collector: ' + label + '; queue retained; check connection/system employee ID/source directory', file=sys.stderr, flush=True)
                if not args.watch:
                    return 1
            if not args.watch:
                return 0
            time.sleep(max(2, args.interval))
    finally:
        reporter.db.close()


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError):
        print('CPD configuration invalid; select platform directory and check connection.json / USERNAME / USER', file=sys.stderr)
        sys.exit(1)
