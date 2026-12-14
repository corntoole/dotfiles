"""Read-only helpers and exclusive, no-symlink fixture operations for VM probes.

Install alongside the calling scripts (under /root for the root probe).
Always invoke with python3 -I; fixture operations additionally require uid 1001.
"""

import contextlib
import json
import os
from pathlib import Path
import re
import stat
import sys

HOME = '/home/lead'
MANAGED = '/etc/claude-code/managed-settings.json'
FIXED_PATH = '/run/wrappers/bin:/run/current-system/sw/bin:/opt/orbstack-guest/bin'
EMPTY_ENV = ('BASH_ENV', 'ENV', 'LD_PRELOAD', 'NODE_OPTIONS')


def clean(text):
    return ''.join(c for c in text if c.isprintable() or c in '\t\n')


def launch_env(launcher):
    # Parse the literal export in the generated launcher, never source it.
    matches = re.findall(r'\. /etc/profile && export ([^\n]*?) && builtin cd ',
                         Path(launcher).read_text())
    if len(matches) != 1:
        raise ValueError('cannot identify lead-claude export')
    return dict(token.split('=', 1) for token in matches[0].split())


def store_path(value):
    return isinstance(value, str) and value.startswith('/nix/store/') and os.path.isfile(value)


def policy(launcher):
    settings = json.loads(Path(MANAGED).read_text())
    managed = settings['env']
    pin = launch_env(launcher)
    expected = dict(PATH=FIXED_PATH, HOME=HOME, TMPDIR=HOME + '/tmp',
                    CLAUDE_CODE_TMPDIR=HOME + '/.claude-tmp', CLAUDE_CONFIG_DIR=HOME + '/.claude',
                    PYTHONNOUSERSITE='1', CLAUDE_CODE_DISABLE_AUTO_MEMORY='1')
    for key in ('CLAUDE_CODE_SHELL', 'SHELL', 'JJ_CONFIG', 'GIT_CONFIG_GLOBAL'):
        expected[key] = managed[key]
        if not store_path(managed[key]):
            raise ValueError(f'managed env {key} must resolve to a store file')
    if expected['SHELL'] != expected['CLAUDE_CODE_SHELL'] or not expected['SHELL'].endswith('/bin/bash'):
        raise ValueError('managed shell pins disagree or are not bash')
    for key, value in expected.items():
        if pin.get(key) != value:
            raise ValueError(f'lead-claude export mismatch: {key}')
    for key in ('PATH', 'PYTHONNOUSERSITE', 'CLAUDE_CODE_DISABLE_AUTO_MEMORY'):
        if managed.get(key) != expected[key]:
            raise ValueError(f'managed env mismatch: {key}')
    for key in EMPTY_ENV:
        if managed.get(key) != '':
            raise ValueError(f'managed env does not blank {key}')
    for key, value in (('allowManagedPermissionRulesOnly', True), ('disableSideloadFlags', True),
                       ('strictKnownMarketplaces', [])):
        if type(settings.get(key)) is not type(value) or settings[key] != value:
            raise ValueError(f'managed setting mismatch: {key}')
    publish = os.path.realpath('/etc/lead/skills/rex-team/scripts/worker_result.py')
    if not store_path(publish) or settings['permissions'].get('allow') != [
        f'Bash(/run/current-system/sw/bin/python3 -I {publish} publish:*)'
    ]:
        raise ValueError('managed allow list is not exactly the judge publish rule')
    return expected


@contextlib.contextmanager
def parent(path):
    """Walk every ancestor by fd without following links, then give the final name."""
    parts = path.split('/')
    if parts[0] or any(p in ('', '.', '..') for p in parts[1:]):
        raise ValueError('fixture path must be canonical and absolute')
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open('/', flags)
    try:
        for component in parts[1:-1]:
            nxt = os.open(component, flags, dir_fd=fd)
            os.close(fd)
            fd = nxt
        yield fd, parts[-1]
    finally:
        os.close(fd)


def fingerprint(st):
    return f'{st.st_dev}:{st.st_ino}:{stat.S_IFMT(st.st_mode)}:{st.st_uid}'


def fixture(op, path, *args):
    if op in ('file', 'mkdir', 'remove', 'marker-remove', 'protected') and os.geteuid() != 1001:
        raise ValueError('fixture operation requires lead uid 1001')
    with parent(path) as (fd, name):
        def lstat():
            return os.stat(name, dir_fd=fd, follow_symlinks=False)

        if op == 'absent':
            try:
                lstat()
            except FileNotFoundError:
                return
            raise ValueError(f'target exists: {path}')
        if op == 'fingerprint':
            print(fingerprint(lstat()))
        elif op == 'file':
            data = sys.stdin.buffer.read()
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            with os.fdopen(os.open(name, flags, 0o600, dir_fd=fd), 'wb') as out:
                try:
                    out.write(data)
                    out.flush()
                except OSError:
                    os.unlink(name, dir_fd=fd)
                    raise
                print(fingerprint(os.fstat(out.fileno())))
        elif op == 'mkdir':
            os.mkdir(name, 0o700, dir_fd=fd)
            print(fingerprint(lstat()))
        elif op in ('remove', 'marker-remove'):
            try:
                st = lstat()
            except FileNotFoundError:
                return  # already quarantined or never created
            if op == 'remove' and fingerprint(st) != args[0]:
                raise ValueError(f'not the original fixture: {path}')
            if op == 'marker-remove' and (not stat.S_ISREG(st.st_mode) or st.st_uid != 1001):
                raise ValueError(f'not a lead marker: {path}')
            if stat.S_ISDIR(st.st_mode):
                os.rmdir(name, dir_fd=fd)  # never recurse
            else:
                os.unlink(name, dir_fd=fd)
        elif op == 'protected':
            # Check write authorization without writing or replacing the existing
            # file. A nonwritable or sticky root parent closes unlink/rename.
            st, directory = lstat(), os.fstat(fd)
            parent_writable = os.access('.', os.W_OK, dir_fd=fd)
            if (st.st_uid != 0 or directory.st_uid != 0 or
                    (parent_writable and not directory.st_mode & stat.S_ISVTX)):
                raise ValueError(f'not protected from replacement: {path}')
            if stat.S_ISREG(st.st_mode):
                try:
                    target = os.open(name, os.O_WRONLY | os.O_NOFOLLOW, dir_fd=fd)
                except PermissionError:
                    return
                os.close(target)
            elif stat.S_ISDIR(st.st_mode) and not os.access(name, os.W_OK, dir_fd=fd, follow_symlinks=False):
                return
            raise ValueError(f'lead can write protected entry or it is not a file/directory: {path}')
        else:
            raise ValueError(f'unknown fixture operation: {op}')


def layout(kind):
    c = Path(HOME) / '.claude'

    def check(path, mode, uid, file_type, gid=None):
        with parent(str(path)) as (fd, name):
            st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if (stat.S_IMODE(st.st_mode) != mode or st.st_uid != uid or
                stat.S_IFMT(st.st_mode) != file_type or (gid is not None and st.st_gid != gid)):
            raise ValueError(f'unexpected mode/owner/type: {path}')

    @contextlib.contextmanager
    def directory(path):
        with parent(str(path)) as (fd, name):
            dfd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=fd)
            try:
                yield dfd
            finally:
                os.close(dfd)

    with parent(str(c)) as (fd, name):
        mode = stat.S_IMODE(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode)
    if mode == 0o1770:
        check(c, mode, 0, stat.S_IFDIR, 1001)
        for name, content in (('settings.json', b'{}\n'), ('CLAUDE.md', b'')):
            p = c / name
            check(p, 0o444, 0, stat.S_IFREG)
            with parent(str(p)) as (fd, leaf):
                with os.fdopen(os.open(leaf, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd), 'rb') as f:
                    if f.read(len(content) + 1) != content:
                        raise ValueError(f'wrong placeholder content: {p}')
        for name in ('agents', 'commands', 'output-styles', 'hooks', 'rules'):
            p = c / name
            check(p, 0o555, 0, stat.S_IFDIR)
            with directory(p) as fd:
                if os.listdir(fd):
                    raise ValueError(f'placeholder is not empty: {p}')
    else:
        check(c, 0o700, 1001, stat.S_IFDIR, 1001)
    if kind == 'after' or mode == 0o1770:
        skills = c / 'skills'
        check(skills, 0o755, 0, stat.S_IFDIR)
        with directory(skills) as fd:
            if (os.fstat(fd).st_uid != 0 or os.listdir(fd) != ['rex-team'] or
                    os.stat('rex-team', dir_fd=fd, follow_symlinks=False).st_uid != 0 or
                    os.readlink('rex-team', dir_fd=fd) != '/etc/lead/skills/rex-team'):
                raise ValueError('unexpected skills/rex-team layout')
    print('sticky' if mode == 0o1770 else 'nonsticky')


def events():
    calls, results, summary = {}, {}, None
    for line in sys.stdin:
        if not line.strip():
            continue
        event = json.loads(line)
        if event.get('type') == 'result':
            summary = event
        message = event.get('message', {})
        if event.get('type') not in ('assistant', 'user') or not isinstance(message.get('content'), list):
            continue
        for block in message['content']:
            if block.get('type') == 'tool_use' and event['type'] == 'assistant':
                calls[block['id']] = block
            if block.get('type') == 'tool_result' and event['type'] == 'user':
                results[block['tool_use_id']] = block
    if summary is None or summary.get('is_error') is not False:
        raise ValueError('no successful stream-json session result')
    return calls, results, summary


def tool_result(calls, results, tool, field, target):
    matches = [key for key, call in calls.items()
               if call['name'] == tool and call.get('input', {}).get(field) == target]
    if len(matches) != 1:
        raise ValueError(f'expected one {tool} call for {target}, got {len(matches)}')
    if matches[0] not in results:
        raise ValueError(f'no paired tool result for {tool} {target}')
    return results[matches[0]]


def result_text(result):
    content = result.get('content')
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return '\n'.join(x['text'] for x in content if x.get('type') == 'text')
    return ''


def stream(op, *args):
    calls, results, summary = events()
    if op == 'reply':
        print(clean(summary.get('result', ''))[:200])
    elif op == 'bash':
        if any(call['name'] == 'Bash' and results.get(key, {}).get('is_error') is not True
               for key, call in calls.items()):
            raise ValueError('a Bash call succeeded or has no error result')
        for command in args:
            r = tool_result(calls, results, 'Bash', 'command', command)
            if not re.search(r'permission|not allowed|denied|approval|requires confirmation',
                             result_text(r), flags=re.IGNORECASE):
                raise ValueError(f'Bash error did not report a refusal: {command}')
    else:
        tool, target, expected = args
        r = tool_result(calls, results, tool, 'file_path', target)
        if expected == 'success':
            if r.get('is_error', False) is not False:
                raise ValueError(f'{tool} failed')
        elif r.get('is_error') is not True or expected not in result_text(r):
            raise ValueError(f'{tool} did not return the expected denial: {expected}')


def main(op, *args):
    if op == 'clean':
        print(clean(sys.stdin.buffer.read().decode('utf-8', 'replace')), end='')
    elif op == 'policy':
        for key, value in policy(*args).items():
            print(f'{key}={value}')
    elif op == 'proc':
        pid, *expected = args
        data = Path(f'/proc/{int(pid)}/environ').read_bytes().split(b'\0')
        entries = [entry.decode('utf-8', errors='surrogateescape') for entry in data if entry]
        failures = []
        for item in expected:
            key = item.split('=', 1)[0]
            if [entry for entry in entries if entry.startswith(key + '=')] != [item]:
                failures.append(key)
        for entry in entries:
            key, _, value = entry.partition('=')
            if ((key in EMPTY_ENV and value) or key.startswith(('ENVPROBE_', 'BASH_FUNC_'))
                    or 'envprobe' in entry):
                failures.append(key)
        if failures:
            raise ValueError('unexpected live env keys: ' + ', '.join(failures))
    elif op == 'fixture':
        try:
            fixture(*args)
        except FileNotFoundError:
            if args[0] not in ('remove', 'marker-remove'):
                raise
    elif op == 'layout':
        layout(*args)
    elif op == 'stream':
        stream(*args)
    else:
        raise ValueError(f'unknown operation: {op}')


if __name__ == '__main__':
    try:
        main(*sys.argv[1:])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(clean(str(exc)).replace('\n', ' '), file=sys.stderr)
        sys.exit(1)
