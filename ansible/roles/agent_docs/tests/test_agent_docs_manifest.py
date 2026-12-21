"""Unit tests for library/agent_docs_manifest.py. They run without Ansible installed."""

import importlib.util
import os
import tempfile
import unittest

_MODULE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'library', 'agent_docs_manifest.py')
_spec = importlib.util.spec_from_file_location('agent_docs_manifest', _MODULE_PATH)
m = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(m)


class ToRunnerPathTest(unittest.TestCase):
    def test_happy_path_with_space(self):
        self.assertEqual(m.to_runner_path(r'C:\Users\tester\a b.md', '/mnt'), '/mnt/c/Users/tester/a b.md')

    def test_lowercase_drive(self):
        self.assertEqual(m.to_runner_path(r'd:\x\y.md', '/mnt/'), '/mnt/d/x/y.md')

    def test_rejects_relative_path(self):
        with self.assertRaisesRegex(m.ManifestError, 'is not an absolute Windows path'):
            m.to_runner_path(r'Users\tester\a.md', '/mnt')

    def test_rejects_forward_slashes(self):
        with self.assertRaisesRegex(m.ManifestError, 'is not an absolute Windows path'):
            m.to_runner_path('C:/Users/tester/a.md', '/mnt')

    def test_rejects_dot_dot(self):
        with self.assertRaisesRegex(m.ManifestError, 'is not an absolute Windows path'):
            m.to_runner_path(r'C:\Users\..\Windows\a.md', '/mnt')

    def test_rejects_unc(self):
        with self.assertRaisesRegex(m.ManifestError, 'is not an absolute Windows path'):
            m.to_runner_path(r'\\server\share\x.md', '/mnt')

    def test_rejects_empty_segment(self):
        with self.assertRaisesRegex(m.ManifestError, 'is not an absolute Windows path'):
            m.to_runner_path(r'C:\a\\b.md', '/mnt')


class IsUnderTest(unittest.TestCase):
    def test_inside_equal_and_outside(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, 'root')
            os.makedirs(root)
            self.assertTrue(m.is_under(os.path.join(root, 'a', 'b.md'), [root]))
            self.assertTrue(m.is_under(root, [root]))
            self.assertFalse(m.is_under(os.path.join(tmp, 'rootx', 'b.md'), [root]))
            self.assertFalse(m.is_under(os.path.join(tmp, 'other.md'), [root]))


class SplitEolTest(unittest.TestCase):
    def test_lf(self):
        self.assertEqual(m.split_eol('a\nb\n'), ('a\nb\n', 'lf'))

    def test_crlf(self):
        self.assertEqual(m.split_eol('a\r\nb\r\n'), ('a\nb\n', 'crlf'))

    def test_mixed(self):
        self.assertEqual(m.split_eol('a\r\nb\n')[1], 'mixed')

    def test_none(self):
        self.assertEqual(m.split_eol('no break'), ('no break', 'none'))

    def test_lone_cr_is_mixed(self):
        self.assertEqual(m.split_eol('a\rb\r\n')[1], 'mixed')
        self.assertEqual(m.split_eol('a\rb')[1], 'mixed')


class ApplyChangeTest(unittest.TestCase):
    def test_simple_replace(self):
        self.assertEqual(m.apply_change('one old two', 'old', 'new'), ('one new two', True))

    def test_count_two_replaces_both(self):
        self.assertEqual(m.apply_change('a a', 'a', 'b', count=2), ('b b', True))

    def test_count_mismatch_error(self):
        with self.assertRaisesRegex(m.ManifestError, 'expected 1 occurrence\\(s\\) of the old text, found 2'):
            m.apply_change('a a', 'a', 'b')

    def test_drift_error(self):
        with self.assertRaisesRegex(m.ManifestError, 'neither the old nor the new text was found'):
            m.apply_change('abc', 'x', 'y')

    def test_already_applied_returns_false(self):
        self.assertEqual(m.apply_change('new text', 'old', 'new'), ('new text', False))

    def test_already_applied_needs_count_occurrences_of_new_text(self):
        with self.assertRaisesRegex(m.ManifestError, 'expected at least 2 occurrence\\(s\\) of the new text, found 1'):
            m.apply_change('b', 'a', 'b', count=2)
        self.assertEqual(m.apply_change('b b', 'a', 'b', count=2), ('b b', False))

    def test_insertion_applied_once_and_idempotent(self):
        text, applied = m.apply_change('x', 'x', 'xy')
        self.assertEqual((text, applied), ('xy', True))
        self.assertEqual(m.apply_change(text, 'x', 'xy'), ('xy', False))

    def test_insertion_with_one_applied_and_one_pending(self):
        self.assertEqual(m.apply_change('xy x', 'x', 'xy'), ('xy xy', True))

    def test_deletion_and_idempotence(self):
        text, applied = m.apply_change('a foo b', 'foo ', '')
        self.assertEqual((text, applied), ('a b', True))
        self.assertEqual(m.apply_change(text, 'foo ', ''), ('a b', False))

    def test_shrink_where_replace_is_substring_of_find(self):
        text, applied = m.apply_change('foo bar', 'foo bar', 'foo')
        self.assertEqual((text, applied), ('foo', True))
        self.assertEqual(m.apply_change(text, 'foo bar', 'foo'), ('foo', False))

    def test_non_idempotent_change_raises(self):
        with self.assertRaisesRegex(m.ManifestError, 'still contains the old text after the change'):
            m.apply_change('aaab', 'aab', 'ab')

    def test_windows_path_with_tab_round_trips_literally(self):
        find = 'C:\\IST\ttools'
        replace = 'C:\\tools'
        text = 'run ' + find + ' now'
        self.assertEqual(m.apply_change(text, find, replace), ('run C:\\tools now', True))

    def test_jinja_and_regex_text_is_literal(self):
        self.assertEqual(m.apply_change('a {{ x }} b', '{{ x }}', '{{ y }}'), ('a {{ y }} b', True))
        self.assertEqual(m.apply_change('a \\g<1> b', '\\g<1>', 'Z'), ('a Z b', True))


class ValidateManifestTest(unittest.TestCase):
    def test_minimal_valid(self):
        self.assertEqual(m.validate_manifest({'version': 1}), {'version': 1, 'files': [], 'edits': []})

    def test_unknown_top_level_key(self):
        with self.assertRaisesRegex(m.ManifestError, 'unknown key\\(s\\): foo'):
            m.validate_manifest({'version': 1, 'foo': 1})

    def test_unknown_key_in_change(self):
        data = {'version': 1, 'edits': [{'paths': [r'C:\a\b.md'],
                                         'changes': [{'find': 'a', 'replace': 'b', 'extra': 1}]}]}
        with self.assertRaisesRegex(m.ManifestError, 'edits\\[0\\]\\.changes\\[0\\]: unknown key\\(s\\): extra'):
            m.validate_manifest(data)

    def test_version_two(self):
        with self.assertRaisesRegex(m.ManifestError, 'version: must be the integer 1'):
            m.validate_manifest({'version': 2})

    def test_empty_paths(self):
        data = {'version': 1, 'edits': [{'paths': [], 'changes': [{'find': 'a', 'replace': 'b'}]}]}
        with self.assertRaisesRegex(m.ManifestError, 'edits\\[0\\]\\.paths: must not be an empty list'):
            m.validate_manifest(data)

    def test_count_zero(self):
        data = {'version': 1, 'edits': [{'paths': [r'C:\a\b.md'],
                                         'changes': [{'find': 'a', 'replace': 'b', 'count': 0}]}]}
        with self.assertRaisesRegex(m.ManifestError, 'count: must be an integer of 1 or more'):
            m.validate_manifest(data)

    def test_src_parent_segment(self):
        data = {'version': 1, 'files': [{'src': '../x.md', 'dest': [r'C:\a\x.md']}]}
        with self.assertRaisesRegex(m.ManifestError, 'files\\[0\\]\\.src'):
            m.validate_manifest(data)

    def test_eol_cr(self):
        data = {'version': 1, 'files': [{'src': 'x.md', 'eol': 'cr', 'dest': [r'C:\a\x.md']}]}
        with self.assertRaisesRegex(m.ManifestError, 'files\\[0\\]\\.eol: must be lf or crlf'):
            m.validate_manifest(data)


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)


def _read(path):
    with open(path, 'rb') as f:
        return f.read()


class PlanTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.mnt = os.path.join(self.tmp, 'mnt')
        self.kb = os.path.join(self.tmp, 'kb')
        self.roots = [os.path.join(self.mnt, 'c', 'Users', 'tester')]
        os.makedirs(os.path.join(self.mnt, 'c', 'Users', 'tester', 'docs'))
        os.makedirs(os.path.join(self.mnt, 'c', 'Users', 'tester', '.claude'))
        os.makedirs(self.kb)
        _write(os.path.join(self.kb, 'rules.md'), b'# Rules\n\nWrite in English.\n')

    def tearDown(self):
        self._tmp.cleanup()

    def doc(self, *parts):
        return os.path.join(self.mnt, 'c', 'Users', 'tester', *parts)

    def win(self, *parts):
        return '\\'.join(['C:', 'Users', 'tester'] + list(parts))

    def manifest(self, text):
        path = os.path.join(self.kb, 'manifest.yml')
        _write(path, text.encode('utf-8'))
        return path

    def plan(self, text):
        return m.plan(self.manifest(text), self.roots, self.mnt)

    def test_creates_new_file(self):
        docs = self.plan('version: 1\nfiles:\n  - src: rules.md\n    dest:\n      - ' + self.win('.claude', 'CLAUDE.md') + '\n')
        self.assertEqual(docs[0]['status'], 'created')
        self.assertIsNone(docs[0]['before'])
        self.assertEqual(docs[0]['before_text'], '')
        self.assertEqual(docs[0]['after'], b'# Rules\n\nWrite in English.\n')
        self.assertFalse(os.path.exists(self.doc('.claude', 'CLAUDE.md')))

    def test_unchanged_whole_file(self):
        _write(self.doc('.claude', 'CLAUDE.md'), b'# Rules\n\nWrite in English.\n')
        docs = self.plan('version: 1\nfiles:\n  - src: rules.md\n    dest:\n      - ' + self.win('.claude', 'CLAUDE.md') + '\n')
        self.assertEqual(docs[0]['status'], 'unchanged')

    def test_changed_whole_file_crlf(self):
        _write(self.doc('.claude', 'CLAUDE.md'), b'old\n')
        docs = self.plan('version: 1\nfiles:\n  - src: rules.md\n    eol: crlf\n    dest:\n      - '
                         + self.win('.claude', 'CLAUDE.md') + '\n')
        self.assertEqual(docs[0]['status'], 'changed')
        self.assertEqual(docs[0]['after'], b'# Rules\r\n\r\nWrite in English.\r\n')
        self.assertEqual(docs[0]['before_text'], 'old\n')
        self.assertNotIn('\r', docs[0]['after_text'])
        self.assertEqual(docs[0]['after_text'], '# Rules\n\nWrite in English.\n')

    def test_edit_on_crlf_file_keeps_crlf(self):
        _write(self.doc('docs', 'a.md'), b'alpha\r\nbeta\r\ngamma\r\n')
        docs = self.plan('version: 1\nedits:\n  - paths:\n      - ' + self.win('docs', 'a.md') + '\n'
                         '    changes:\n      - find: |-\n          beta\n          gamma\n'
                         '        replace: |-\n          BETA\n          GAMMA\n          DELTA\n')
        self.assertEqual(docs[0]['status'], 'changed')
        self.assertEqual(docs[0]['changes'], 1)
        self.assertEqual(docs[0]['after'], b'alpha\r\nBETA\r\nGAMMA\r\nDELTA\r\n')

    def test_edit_on_bom_file_keeps_bom(self):
        _write(self.doc('docs', 'b.md'), b'\xef\xbb\xbfHello old\n')
        docs = self.plan('version: 1\nedits:\n  - paths:\n      - ' + self.win('docs', 'b.md') + '\n'
                         '    changes:\n      - find: old\n        replace: new\n')
        self.assertEqual(docs[0]['after'], b'\xef\xbb\xbfHello new\n')

    def test_mixed_eol_raises_only_when_change_applies(self):
        _write(self.doc('docs', 'mixed.md'), b'a\r\nb\n')
        with self.assertRaisesRegex(m.ManifestError, 'has mixed line endings'):
            self.plan('version: 1\nedits:\n  - paths:\n      - ' + self.win('docs', 'mixed.md') + '\n'
                      '    changes:\n      - find: a\n        replace: A\n')

    def test_mixed_eol_already_applied_is_unchanged(self):
        _write(self.doc('docs', 'mixed2.md'), b'A\r\nb\n')
        docs = self.plan('version: 1\nedits:\n  - paths:\n      - ' + self.win('docs', 'mixed2.md') + '\n'
                         '    changes:\n      - find: a\n        replace: A\n')
        self.assertEqual(docs[0]['status'], 'unchanged')

    def test_path_outside_roots(self):
        with self.assertRaisesRegex(m.ManifestError, 'is outside the allowed folders'):
            self.plan('version: 1\nfiles:\n  - src: rules.md\n    dest:\n      - C:\\Windows\\x.md\n')

    def test_non_md_path(self):
        with self.assertRaisesRegex(m.ManifestError, 'only .md files are managed'):
            self.plan('version: 1\nfiles:\n  - src: rules.md\n    dest:\n      - ' + self.win('x.txt') + '\n')

    def test_duplicate_path_different_case(self):
        _write(self.doc('docs', 'A.md'), b'x\n')
        _write(self.doc('docs', 'a.md'), b'x\n')
        with self.assertRaisesRegex(m.ManifestError, 'is listed more than once'):
            self.plan('version: 1\nedits:\n  - paths:\n      - ' + self.win('docs', 'A.md') + '\n'
                      '      - ' + self.win('docs', 'a.md') + '\n'
                      '    changes:\n      - find: x\n        replace: y\n')

    def test_missing_parent_folder(self):
        with self.assertRaisesRegex(m.ManifestError, 'folder does not exist'):
            self.plan('version: 1\nfiles:\n  - src: rules.md\n    dest:\n      - ' + self.win('nope', 'x.md') + '\n')

    def test_missing_edit_target(self):
        with self.assertRaisesRegex(m.ManifestError, 'does not exist'):
            self.plan('version: 1\nedits:\n  - paths:\n      - ' + self.win('docs', 'missing.md') + '\n'
                      '    changes:\n      - find: x\n        replace: y\n')

    def test_invalid_utf8_target(self):
        _write(self.doc('docs', 'bad.md'), b'\xff\xfe bad\n')
        with self.assertRaisesRegex(m.ManifestError, 'is not valid UTF-8'):
            self.plan('version: 1\nedits:\n  - paths:\n      - ' + self.win('docs', 'bad.md') + '\n'
                      '    changes:\n      - find: bad\n        replace: good\n')

    def test_all_or_nothing(self):
        _write(self.doc('docs', 'one.md'), b'alpha\n')
        _write(self.doc('docs', 'two.md'), b'beta\n')
        before_one = _read(self.doc('docs', 'one.md'))
        before_two = _read(self.doc('docs', 'two.md'))
        with self.assertRaisesRegex(m.ManifestError, 'neither the old nor the new text was found'):
            self.plan('version: 1\nedits:\n'
                      '  - paths:\n      - ' + self.win('docs', 'one.md') + '\n'
                      '    changes:\n      - find: alpha\n        replace: ALPHA\n'
                      '  - paths:\n      - ' + self.win('docs', 'two.md') + '\n'
                      '    changes:\n      - find: gone\n        replace: new\n')
        self.assertEqual(_read(self.doc('docs', 'one.md')), before_one)
        self.assertEqual(_read(self.doc('docs', 'two.md')), before_two)

    def test_dependent_changes_are_refused(self):
        _write(self.doc('docs', 'dep.md'), b'WSL here\n')
        before = _read(self.doc('docs', 'dep.md'))
        with self.assertRaisesRegex(m.ManifestError, 'merge them into one change') as cm:
            self.plan('version: 1\nedits:\n  - paths:\n      - ' + self.win('docs', 'dep.md') + '\n'
                      '    changes:\n      - find: WSL\n        replace: Hyper-V\n'
                      '      - find: Hyper-V\n        replace: Podman VM\n')
        self.assertIn('undoes this one', str(cm.exception))
        self.assertEqual(_read(self.doc('docs', 'dep.md')), before)

    def test_later_change_brings_old_text_back_is_refused(self):
        _write(self.doc('docs', 'back.md'), b'a c\n')
        with self.assertRaisesRegex(m.ManifestError, 'brings the old text back'):
            self.plan('version: 1\nedits:\n  - paths:\n      - ' + self.win('docs', 'back.md') + '\n'
                      '    changes:\n      - find: a\n        replace: b\n'
                      '      - find: c\n        replace: a\n')

    def test_three_independent_changes_on_one_file(self):
        _write(self.doc('docs', 'three.md'), b'one two three\n')
        docs = self.plan('version: 1\nedits:\n  - paths:\n      - ' + self.win('docs', 'three.md') + '\n'
                         '    changes:\n      - find: one\n        replace: "1"\n'
                         '      - find: two\n        replace: "2"\n'
                         '      - find: three\n        replace: "3"\n')
        self.assertEqual(docs[0]['status'], 'changed')
        self.assertEqual(docs[0]['changes'], 3)
        self.assertEqual(docs[0]['after'], b'1 2 3\n')

    def test_duplicate_top_level_key_is_refused(self):
        with self.assertRaisesRegex(m.ManifestError, "manifest has the key 'edits' twice"):
            self.plan('version: 1\nedits: []\nedits: []\n')

    def test_duplicate_key_inside_change_is_refused(self):
        _write(self.doc('docs', 'dup.md'), b'x\n')
        with self.assertRaisesRegex(m.ManifestError, "manifest has the key 'find' twice"):
            self.plan('version: 1\nedits:\n  - paths:\n      - ' + self.win('docs', 'dup.md') + '\n'
                      '    changes:\n      - find: x\n        find: y\n        replace: z\n')

    def test_manifest_folder_is_never_a_target(self):
        kb = self.doc('kb')
        _write(os.path.join(kb, 'rules.md'), b'# Rules\n')
        _write(os.path.join(kb, 'x.md'), b'x\n')
        os.makedirs(os.path.join(kb, 'sub'))
        manifest = os.path.join(kb, 'manifest.yml')
        _write(manifest, ('version: 1\nedits:\n  - paths:\n      - ' + self.win('kb', 'x.md') + '\n'
                          '    changes:\n      - find: x\n        replace: y\n').encode('utf-8'))
        with self.assertRaisesRegex(m.ManifestError, 'is inside the manifest folder'):
            m.plan(manifest, self.roots, self.mnt)
        _write(manifest, ('version: 1\nfiles:\n  - src: rules.md\n    dest:\n      - ' + self.win('kb', 'sub', 'y.md')
                          + '\n').encode('utf-8'))
        with self.assertRaisesRegex(m.ManifestError, 'is inside the manifest folder'):
            m.plan(manifest, self.roots, self.mnt)

    def test_merge_key_shares_count_between_changes(self):
        _write(self.doc('docs', 'merge.md'), b'x y x y\n')
        docs = self.plan('version: 1\nedits:\n  - paths:\n      - ' + self.win('docs', 'merge.md') + '\n'
                         '    changes:\n'
                         '      - &base\n'
                         '        find: x\n'
                         '        replace: X\n'
                         '        count: 2\n'
                         '      - <<: *base\n'
                         '        find: y\n'
                         '        replace: Y\n')
        self.assertEqual(docs[0]['status'], 'changed')
        self.assertEqual(docs[0]['changes'], 2)
        self.assertEqual(docs[0]['after'], b'X Y X Y\n')

    def test_merge_key_does_not_allow_a_repeated_explicit_key(self):
        _write(self.doc('docs', 'merge2.md'), b'x y\n')
        with self.assertRaisesRegex(m.ManifestError, "manifest has the key 'find' twice"):
            self.plan('version: 1\nedits:\n  - paths:\n      - ' + self.win('docs', 'merge2.md') + '\n'
                      '    changes:\n'
                      '      - &base\n'
                      '        find: x\n'
                      '        replace: X\n'
                      '      - <<: *base\n'
                      '        find: y\n'
                      '        find: z\n'
                      '        replace: Y\n')


class ReserveRunDirTest(unittest.TestCase):
    def test_same_stamp_gets_a_new_folder_and_keeps_the_first_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            stamp = '20260101T000000Z'
            first = m._reserve_run_dir(tmp, stamp)
            with open(os.path.join(first, 'changes.txt'), 'wb') as f:
                f.write(b'changed\tC:\\Users\\tester\\a.md\n')
            second = m._reserve_run_dir(tmp, stamp)
            self.assertNotEqual(first, second)
            self.assertTrue(os.path.isdir(first))
            self.assertTrue(os.path.isdir(second))
            self.assertTrue(second.endswith(stamp + '-1'))
            self.assertEqual(_read(os.path.join(first, 'changes.txt')), b'changed\tC:\\Users\\tester\\a.md\n')


if __name__ == '__main__':
    unittest.main()
