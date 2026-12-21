#!/usr/bin/python
# -*- coding: utf-8 -*-

# Applies a private manifest of Markdown files on a Windows folder that the runner sees as /mnt/c (ADR-0048).
# The manifest lives outside the repository. Writes are in place: no chmod, chown, rename or temporary file,
# because the 9p mount refuses them.

from __future__ import annotations

import datetime
import os
import re

try:
    from ansible.module_utils.basic import AnsibleModule
except ImportError:
    AnsibleModule = None

try:
    import yaml
except ImportError:
    yaml = None


DOCUMENTATION = r'''
---
module: agent_docs_manifest
short_description: Apply a private manifest of whole Markdown files and literal edits
description:
  - Reads a YAML manifest kept outside the repository. Each entry either deploys a whole file to one or more
    Windows destinations, or applies exact literal replacements to existing files.
  - Every document is read and checked first. If any entry fails, nothing is written. A manifest with a repeated key is refused.
  - Only C(.md) files under the listed roots are changed. Check mode writes nothing and returns the diff.
  - A whole file is written exactly as its source, in UTF-8 without a byte-order mark and with the line endings named by C(eol). What the destination held before is not inspected; it goes to the backup.
  - An edit keeps the line endings and the byte-order mark of the file it changes.
options:
  manifest:
    description: Runner path of the manifest file.
    type: path
    required: true
  roots:
    description: Runner paths of the folders the module may write under.
    type: list
    elements: str
    required: true
  mount_prefix:
    description: Where the Windows drive letters are mounted in the runner.
    type: str
    default: /mnt
  backup_dir:
    description: Runner folder where originals are copied before a change. Not used in check mode.
    type: path
author:
  - 9dot5 (Rui Silva)
'''

EXAMPLES = r'''
- name: Apply the agent documents
  agent_docs_manifest:
    manifest: /mnt/c/Users/tester/kb/manifest.yml
    roots:
      - /mnt/c/Users/tester
    backup_dir: /mnt/c/ProgramData/9dot5dotA1/agent-docs/backups
'''

RETURN = r'''
changed:
  description: True if any document would be created or changed.
  returned: always
  type: bool
documents:
  description: One entry per document in manifest order.
  returned: always
  type: list
  elements: dict
  sample: [{path: 'C:\Users\tester\.claude\CLAUDE.md', status: created, changes: 0}]
diff:
  description: Before and after text (LF) for each created or changed document.
  returned: always
  type: list
  elements: dict
backup_path:
  description: Per-run backup folder, when a backup folder was created.
  returned: when a backup folder was created
  type: str
'''

MANIFEST_VERSION = 1
TOP_KEYS = {'version', 'files', 'edits'}
FILE_KEYS = {'src', 'eol', 'dest'}
EDIT_KEYS = {'paths', 'changes'}
CHANGE_KEYS = {'find', 'replace', 'count', 'why'}
EOLS = ('lf', 'crlf')
WIN_PATH = re.compile(r'^[A-Za-z]:\\')
UTF8_BOM = b'\xef\xbb\xbf'
NUL_MARK = '\x00'


class ManifestError(Exception):
    pass


def to_runner_path(win_path, mount_prefix):
    if not isinstance(win_path, str) or not WIN_PATH.match(win_path) or '/' in win_path or NUL_MARK in win_path:
        raise ManifestError(f'{win_path!r} is not an absolute Windows path')
    segments = win_path[3:].split('\\')
    if any(seg in ('', '.', '..') for seg in segments):
        raise ManifestError(f'{win_path!r} is not an absolute Windows path (empty, "." or ".." segment)')
    return mount_prefix.rstrip('/') + '/' + win_path[0].lower() + '/' + '/'.join(segments)


def is_under(path, roots):
    real = os.path.realpath(path)
    for root in roots:
        real_root = os.path.realpath(root)
        try:
            if os.path.commonpath([real, real_root]) == real_root:
                return True
        except ValueError:
            continue
    return False


def split_eol(text):
    if '\r' in text.replace('\r\n', ''):
        return text.replace('\r\n', '\n'), 'mixed'
    lf = text.count('\n')
    if lf == 0:
        return text, 'none'
    crlf = text.count('\r\n')
    if crlf == lf:
        return text.replace('\r\n', '\n'), 'crlf'
    if crlf == 0:
        return text, 'lf'
    return text.replace('\r\n', '\n'), 'mixed'


def _pending(text, find, replace):
    if replace != '' and find in replace:
        return text.replace(replace, NUL_MARK).count(find)
    return text.count(find)


def apply_change(text, find, replace, count=1):
    find = find.replace('\r\n', '\n')
    replace = replace.replace('\r\n', '\n')
    for arg in (text, find, replace):
        if NUL_MARK in arg:
            raise ManifestError('text contains a NUL character')
    if find == '':
        raise ManifestError('the old text is empty')
    if find == replace:
        raise ManifestError('the old text and the new text are the same')

    insert = replace != '' and find in replace
    pending = _pending(text, find, replace)
    done = text.count(replace) if replace else 0

    if pending == count:
        if insert:
            new = replace.join(part.replace(find, replace) for part in text.split(replace))
        else:
            new = text.replace(find, replace)
        if _pending(new, find, replace) != 0:
            raise ManifestError('the new text still contains the old text after the change')
        return new, True
    if pending == 0:
        if replace == '' or done >= count:
            return text, False
        if done:
            raise ManifestError(f'expected at least {count} occurrence(s) of the new text, found {done}')
        raise ManifestError('neither the old nor the new text was found')
    raise ManifestError(f'expected {count} occurrence(s) of the old text, found {pending}')


def _where(where, key):
    return f'{where}.{key}' if where else key


def _require_keys(obj, allowed, where):
    if not isinstance(obj, dict):
        raise ManifestError(f'{where or "manifest"}: must be a mapping')
    unknown = sorted(str(k) for k in set(obj) - allowed)
    if unknown:
        raise ManifestError(f'{where or "manifest"}: unknown key(s): {", ".join(unknown)}')


def _require_str(value, where, allow_empty=False):
    if not isinstance(value, str):
        raise ManifestError(f'{where}: must be a string')
    if not allow_empty and value == '':
        raise ManifestError(f'{where}: must not be empty')
    return value


def _require_list(value, where, non_empty=True):
    if not isinstance(value, list):
        raise ManifestError(f'{where}: must be a list')
    if non_empty and not value:
        raise ManifestError(f'{where}: must not be an empty list')
    return value


def _check_src(src, where):
    _require_str(src, where)
    segments = src.split('/')
    if (src.startswith('/') or '\\' in src or re.match(r'^[A-Za-z]:', src)
            or any(seg in ('', '.', '..') for seg in segments)):
        raise ManifestError(f'{where}: {src!r} must be a relative POSIX path without ".." segments')
    return src


def _check_win_paths(values, where):
    _require_list(values, where)
    for i, value in enumerate(values):
        item = f'{where}[{i}]'
        _require_str(value, item)
        try:
            to_runner_path(value, '/')
        except ManifestError as e:
            raise ManifestError(f'{item}: {e}')
    return values


def validate_manifest(data):
    _require_keys(data, TOP_KEYS, '')
    if 'version' not in data:
        raise ManifestError('version: required, must be the integer 1')
    version = data['version']
    if type(version) is not int or version != MANIFEST_VERSION:
        raise ManifestError('version: must be the integer 1')

    files = []
    for i, entry in enumerate(_require_list(data.get('files', []), 'files', non_empty=False)):
        where = f'files[{i}]'
        _require_keys(entry, FILE_KEYS, where)
        if 'src' not in entry:
            raise ManifestError(f'{where}.src: required')
        src = _check_src(entry['src'], f'{where}.src')
        eol = entry.get('eol', 'lf')
        if eol not in EOLS:
            raise ManifestError(f'{where}.eol: must be lf or crlf')
        if 'dest' not in entry:
            raise ManifestError(f'{where}.dest: required')
        dest = _check_win_paths(entry['dest'], f'{where}.dest')
        files.append({'src': src, 'eol': eol, 'dest': dest})

    edits = []
    for i, entry in enumerate(_require_list(data.get('edits', []), 'edits', non_empty=False)):
        where = f'edits[{i}]'
        _require_keys(entry, EDIT_KEYS, where)
        if 'paths' not in entry:
            raise ManifestError(f'{where}.paths: required')
        paths = _check_win_paths(entry['paths'], f'{where}.paths')
        if 'changes' not in entry:
            raise ManifestError(f'{where}.changes: required')
        changes = []
        for j, change in enumerate(_require_list(entry['changes'], f'{where}.changes')):
            cwhere = f'{where}.changes[{j}]'
            _require_keys(change, CHANGE_KEYS, cwhere)
            if 'find' not in change:
                raise ManifestError(f'{cwhere}.find: required')
            if 'replace' not in change:
                raise ManifestError(f'{cwhere}.replace: required')
            find = _require_str(change['find'], f'{cwhere}.find')
            replace = _require_str(change['replace'], f'{cwhere}.replace', allow_empty=True)
            count = change.get('count', 1)
            if type(count) is not int or count < 1:
                raise ManifestError(f'{cwhere}.count: must be an integer of 1 or more')
            why = change.get('why', '')
            if not isinstance(why, str):
                raise ManifestError(f'{cwhere}.why: must be a string')
            changes.append({'find': find, 'replace': replace, 'count': count, 'why': why})
        edits.append({'paths': paths, 'changes': changes})

    return {'version': MANIFEST_VERSION, 'files': files, 'edits': edits}


def _read_bytes(runner_path):
    with open(runner_path, 'rb') as f:
        return f.read()


def _decode(raw, where, path):
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError as e:
        raise ManifestError(f'{where}: {path} is not valid UTF-8 ({e.reason} at byte {e.start})')


def _check_target(path, where, roots, mount_prefix, seen, manifest_dir):
    if not path.lower().endswith('.md'):
        raise ManifestError(f'{where}: {path}: only .md files are managed')
    runner = to_runner_path(path, mount_prefix)
    if not is_under(runner, roots):
        raise ManifestError(f'{where}: {path} is outside the allowed folders')
    if is_under(runner, [manifest_dir]):
        raise ManifestError(f'{where}: {path} is inside the manifest folder; the manifest and its sources are never targets')
    key = path.lower()
    if key in seen:
        raise ManifestError(f'{where}: {path} is listed more than once in the manifest')
    seen.add(key)
    if os.path.exists(runner) and not os.path.isfile(runner):
        raise ManifestError(f'{where}: {path} is not a file')
    return runner


def _plan_file(entry, where, manifest_dir, roots, mount_prefix, seen):
    source = os.path.normpath(os.path.join(manifest_dir, entry['src']))
    if not os.path.isfile(source):
        raise ManifestError(f'{where}.src: source does not exist: {entry["src"]}')
    text = _decode(_read_bytes(source), f'{where}.src', entry['src'])
    if text.startswith('\ufeff'):
        text = text[1:]
    text = text.replace('\r\n', '\n')
    out_text = text.replace('\n', '\r\n') if entry['eol'] == 'crlf' else text
    after = out_text.encode('utf-8')

    planned = []
    for i, path in enumerate(entry['dest']):
        where_path = f'{where}.dest[{i}]'
        runner = _check_target(path, where_path, roots, mount_prefix, seen, manifest_dir)
        if not os.path.isdir(os.path.dirname(runner)):
            raise ManifestError(f'{where_path}: folder does not exist for {path}')
        before = _read_bytes(runner) if os.path.isfile(runner) else None
        if before is None:
            status = 'created'
        elif before == after:
            status = 'unchanged'
        else:
            status = 'changed'
        before_text = '' if before is None else before.decode('utf-8', errors='replace').replace('\r\n', '\n')
        planned.append({
            'path': path, 'runner_path': runner, 'status': status, 'changes': 0,
            'before': before, 'after': after,
            'before_text': before_text, 'after_text': text,
        })
    return planned


def _check_replay(changes, final_text, where, path):
    for j, change in enumerate(changes):
        try:
            _, changed = apply_change(final_text, change['find'], change['replace'], change['count'])
        except ManifestError as e:
            raise ManifestError(
                f'{where}.changes[{j}]: {path}: a later change of this entry undoes this one, so a second run '
                f'would fail ({e}); merge them into one change')
        if changed:
            raise ManifestError(
                f'{where}.changes[{j}]: {path}: a later change of this entry brings the old text back, so a second '
                f'run would change the file again; merge them into one change')


def _plan_edit(entry, where, manifest_dir, roots, mount_prefix, seen):
    planned = []
    for i, path in enumerate(entry['paths']):
        where_path = f'{where}.paths[{i}]'
        runner = _check_target(path, where_path, roots, mount_prefix, seen, manifest_dir)
        if not os.path.isfile(runner):
            raise ManifestError(f'{where_path}: {path} does not exist')
        raw = _read_bytes(runner)
        bom = raw.startswith(UTF8_BOM)
        body = _decode(raw[len(UTF8_BOM):] if bom else raw, where_path, path)
        original_lf, eol = split_eol(body)
        text = original_lf
        applied = 0
        for j, change in enumerate(entry['changes']):
            try:
                text, changed = apply_change(text, change['find'], change['replace'], change['count'])
            except ManifestError as e:
                raise ManifestError(f'{where}.changes[{j}]: {path}: {e}')
            applied += 1 if changed else 0
        if applied:
            _check_replay(entry['changes'], text, where, path)
        if applied and eol == 'mixed':
            raise ManifestError(f'{where_path}: {path} has mixed line endings; no change was written')
        if applied:
            out_text = text.replace('\n', '\r\n') if eol == 'crlf' else text
            after = (UTF8_BOM if bom else b'') + out_text.encode('utf-8')
            status = 'changed'
        else:
            after = raw
            status = 'unchanged'
        planned.append({
            'path': path, 'runner_path': runner, 'status': status, 'changes': applied,
            'before': raw, 'after': after,
            'before_text': original_lf, 'after_text': text,
        })
    return planned


def _load_manifest(text):
    class UniqueKeyLoader(yaml.SafeLoader):
        def construct_mapping(self, node, deep=False):
            if isinstance(node, yaml.MappingNode):
                seen = set()
                for key_node, _ in node.value:
                    if key_node.tag == 'tag:yaml.org,2002:merge':
                        continue
                    key = self.construct_object(key_node, deep=True)
                    try:
                        hash(key)
                    except TypeError:
                        continue
                    if key in seen:
                        raise ManifestError(f'manifest has the key {key!r} twice (line {key_node.start_mark.line + 1})')
                    seen.add(key)
            return super().construct_mapping(node, deep=deep)

    return yaml.load(text, Loader=UniqueKeyLoader)


def plan(manifest_path, roots, mount_prefix):
    if not os.path.isfile(manifest_path):
        raise ManifestError(f'manifest does not exist: {manifest_path}')
    try:
        with open(manifest_path, 'r', encoding='utf-8') as f:
            loaded = _load_manifest(f.read())
    except (UnicodeDecodeError, yaml.YAMLError) as e:
        raise ManifestError(f'manifest is not valid YAML: {e}')
    data = validate_manifest(loaded)
    manifest_dir = os.path.dirname(os.path.abspath(manifest_path))

    seen = set()
    docs = []
    for i, entry in enumerate(data['files']):
        docs.extend(_plan_file(entry, f'files[{i}]', manifest_dir, roots, mount_prefix, seen))
    for i, entry in enumerate(data['edits']):
        docs.extend(_plan_edit(entry, f'edits[{i}]', manifest_dir, roots, mount_prefix, seen))
    return docs


def _write_file(runner, after):
    with open(runner, 'wb') as f:
        f.write(after)
        f.flush()
    with open(runner, 'rb') as f:
        return f.read() == after


def _reserve_run_dir(backup_dir, stamp):
    os.makedirs(backup_dir, exist_ok=True)
    for n in range(100):
        candidate = os.path.join(backup_dir, stamp if n == 0 else f'{stamp}-{n}')
        try:
            os.mkdir(candidate)
        except FileExistsError:
            continue
        return candidate
    raise OSError(f'no free backup folder for {stamp} in {backup_dir}')


def _backup(runner, path, run_dir):
    segments = path[3:].split('\\')
    target = os.path.join(run_dir, path[0].lower(), *segments)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(runner, 'rb') as src, open(target, 'wb') as dst:
        dst.write(src.read())


def main():
    module = AnsibleModule(
        argument_spec=dict(
            manifest=dict(type='path', required=True),
            roots=dict(type='list', elements='str', required=True),
            mount_prefix=dict(type='str', default='/mnt'),
            backup_dir=dict(type='path'),
        ),
        supports_check_mode=True,
    )
    if yaml is None:
        module.fail_json(msg='PyYAML is not installed on the runner; it is required by agent_docs_manifest.')

    try:
        docs = plan(module.params['manifest'], module.params['roots'], module.params['mount_prefix'])
    except (ManifestError, OSError) as e:
        module.fail_json(msg=str(e))

    changed_docs = [d for d in docs if d['status'] != 'unchanged']
    result = dict(
        changed=bool(changed_docs),
        documents=[dict(path=d['path'], status=d['status'], changes=d['changes']) for d in docs],
        diff=[dict(before_header=d['path'], after_header=d['path'],
                   before=d['before_text'], after=d['after_text']) for d in changed_docs],
    )

    if changed_docs and not module.check_mode and module.params['backup_dir']:
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        try:
            run_dir = _reserve_run_dir(module.params['backup_dir'], stamp)
            with open(os.path.join(run_dir, 'changes.txt'), 'wb') as f:
                for d in changed_docs:
                    f.write(f"{d['status']}\t{d['path']}\n".encode('utf-8'))
        except OSError as e:
            module.fail_json(msg=f'could not create the backup folder: {e}')
        result['backup_path'] = run_dir

    if not module.check_mode:
        for d in changed_docs:
            try:
                if d['before'] is not None and 'backup_path' in result:
                    _backup(d['runner_path'], d['path'], run_dir)
                if not _write_file(d['runner_path'], d['after']):
                    module.fail_json(msg=f'{d["path"]}: the bytes read back differ from the bytes written', **result)
            except OSError as e:
                module.fail_json(msg=f'{d["path"]}: {e}', **result)

    module.exit_json(**result)


if __name__ == '__main__':
    main()
