"""Safe reads and writes of the user's files, for install.sh and uninstall.sh."""
import json
import os
import re
import shutil
import sys
import tempfile
import time


def names(command, filename):
    """Whether a command mentions this exact file name (`iterm-title.sh` isn't `term-title.sh`)."""
    return re.search(r'(?<![\w.-])%s(?![\w.-])' % re.escape(filename), command) is not None


def load_settings(path):
    """Parse settings.json, or exit without touching it if it isn't what we can edit."""
    try:
        with open(path, encoding='utf-8') as f:
            cfg = json.load(f)
    except FileNotFoundError:
        return {}
    except ValueError:
        sys.exit("✗ %s is not valid JSON. Nothing was changed; fix it and re-run." % path)
    if isinstance(cfg, dict):
        for key in ('hooks', 'statusLine'):
            if cfg.get(key, 0) is None:
                del cfg[key]
        hooks = cfg.get('hooks', {})
        if (isinstance(hooks, dict) and isinstance(cfg.get('statusLine', {}), dict)
                and all(isinstance(groups, list) for groups in hooks.values())
                and all(isinstance(g, dict) and isinstance(g.get('hooks', []), list)
                        and all(isinstance(h, dict) for h in g.get('hooks', []))
                        for groups in hooks.values() for g in groups)):
            return cfg
    sys.exit("✗ %s doesn't have the structure Claude Code expects. "
             "Nothing was changed; fix it and re-run." % path)


def backup(path):
    """Copy to <path>.bak.<timestamp>, never over an earlier backup."""
    base = target = path + time.strftime('.bak.%Y%m%d%H%M%S')
    n = 1
    while os.path.lexists(target):
        target = '%s.%d' % (base, n)
        n += 1
    shutil.copy2(path, target)


def write(path, data):
    """Replace a file in one step, so a failure (full disk) can't leave it truncated."""
    path = os.path.realpath(path)   # keep symlinked dotfiles symlinked
    if not os.path.exists(path):
        with open(path, 'wb') as f:
            f.write(data)
        return
    # Replacing only needs a writable folder, so honor a read-only file explicitly.
    if not os.access(path, os.W_OK):
        sys.exit("✗ %s is read-only. It was not changed." % path)
    owner = os.stat(path)
    fd, temp = tempfile.mkstemp(prefix='.terminal-signals.', dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
        try:
            made = os.stat(temp)
            if (made.st_uid, made.st_gid) != (owner.st_uid, owner.st_gid):
                os.chown(temp, owner.st_uid, owner.st_gid)
            shutil.copymode(path, temp)
            os.replace(temp, path)
            return
        except OSError:
            pass
    except BaseException:
        os.unlink(temp)
        raise
    # A group the user isn't in (common on macOS) or a bind mount: callers made a backup.
    os.unlink(temp)
    with open(path, 'wb') as f:
        f.write(data)


def write_settings(path, cfg):
    write(path, (json.dumps(cfg, indent=2, ensure_ascii=False) + '\n').encode('utf-8'))


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from strings(v)


def unquote(text):
    return re.sub(r'["\'\\]', '', text)


def expand(text):
    """Spell the paths in a command the way the install dir is spelled."""
    home = os.path.expanduser('~')
    config = os.environ.get('CLAUDE_CONFIG_DIR') or home + '/.claude'
    text = re.sub(r'\$HOME\b|\$\{HOME\}|(?<![\w./~-])~(?=/)', lambda _: home, text)
    text = re.sub(r'\$CLAUDE_CONFIG_DIR\b|\$\{CLAUDE_CONFIG_DIR(:?-[^}]*)?\}', lambda _: config, text)
    return re.sub(r'/{2,}', '/', unquote(text))   # last: HOME may have an apostrophe too


def references(path, folders, filenames):
    """Commands in settings.json, or lines of .zshrc, that use one of these files."""
    try:
        with open(path, encoding='utf-8', errors='surrogateescape') as f:
            text = f.read()
    except FileNotFoundError:
        return []
    candidates = [ln for ln in text.split('\n') if not ln.lstrip().startswith('#')]
    if path.endswith('.json'):
        try:
            cfg = json.loads(text)
            if isinstance(cfg, dict):
                cfg.pop('permissions', None)   # a rule about a file doesn't run it
            candidates = list(strings(cfg))
        except ValueError:
            pass
    found = []
    for candidate in candidates:
        full = expand(candidate).lower()   # macOS paths ignore case
        in_folder = any(re.search(r'(?<![\w./-])%s(?![\w.-])' % re.escape(unquote(d).lower()), full)
                        for d in folders)
        if in_folder and any(names(full, n) for n in filenames):
            found.append(candidate.strip())
    return found


if __name__ == '__main__':
    action, args = sys.argv[1], sys.argv[2:]
    if action == 'check':
        load_settings(args[0])
    elif action == 'backup':
        backup(args[0])
    elif action == 'references':
        # references <install dir> <--dir as typed> <newline-separated names> <file>...
        folder, as_given, filenames = args[:3]
        folders = {folder, os.path.realpath(folder), os.path.normpath(as_given)} - {'.', '..'}
        for path in dict.fromkeys(args[3:]):
            for line in references(path, folders, filenames.split()):
                print('    %s: %s' % (path, line))
