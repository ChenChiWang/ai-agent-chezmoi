#!/usr/bin/env python3
"""Real local Git histories/remotes; all mutations inside disposable fixtures."""
import contextlib
import errno
import io
import hashlib
import importlib.util
from types import SimpleNamespace
from unittest.mock import patch
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
ENGINE = REPO / 'examples/chezmoi/.chezmoitemplates/ai/shared/scripts/sync.sh'
# 原生 Windows（#15 W6）：暫存根與子程序環境來自平台層；sh 由 Git Bash 提供
import sys
sys.dont_write_bytecode = True  # 載入引擎模組時不可在範本目錄留下 __pycache__，chezmoi 會把 .pyc 當 template
_spec = importlib.util.spec_from_file_location('write_test_api', ENGINE.with_name('scan-secrets.py'))
API = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(API)
WINDOWS = API.WINDOWS
SH = shutil.which('sh') or 'sh'


def remove_tree(path):
    # Windows 的 git 物件是唯讀檔，rmtree 直接刪會 PermissionError：先解除唯讀再刪
    def retry(func, name, _exc):
        os.chmod(name, stat.S_IWRITE)
        func(name)
    shutil.rmtree(path, onerror=retry)


def loosen(path, write=False):
    """讓檔案不再私有（POSIX 是 chmod 666／664，Windows 給 Everyone 讀或寫）；引擎兩邊都必須看得到。"""
    if WINDOWS:
        subprocess.run(['icacls', str(path), '/grant', '*S-1-1-0:' + ('W' if write else 'R')], check=True, capture_output=True)
    else:
        path.chmod(0o664 if write else 0o666)


def tighten(path):
    if WINDOWS:
        subprocess.run(['icacls', str(path), '/remove:g', '*S-1-1-0'], check=True, capture_output=True)
    else:
        path.chmod(0o644)
REL = '.chezmoitemplates/ai/shared/instructions.md'
# 範本只附帶引擎自己的 skill；測試需要的其他 skill 來自這個目錄，疊在範本上
FIXTURE_SKILLS = REPO / 'tests/fixtures/skills'
# 夾具的 Git 不做背景維護：commit、fetch、push 之後的自動維護會短暫留下
# .git/objects/maintenance.lock，比對完整狀態的測試會因此時好時壞（#26）
QUIET_GIT = dict(GIT_CONFIG_COUNT='3', GIT_CONFIG_KEY_0='maintenance.auto', GIT_CONFIG_VALUE_0='false',
                 GIT_CONFIG_KEY_1='gc.auto', GIT_CONFIG_VALUE_1='0',
                 GIT_CONFIG_KEY_2='receive.autogc', GIT_CONFIG_VALUE_2='false')


class WriteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='ai-write-test-', dir=str(API.temporary_root()))
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.src = self.root / 'source 中文 space'
        self.dst = self.root / 'destination 中文 space'
        if getattr(self, 'nested_layout', False):
            self.src = self.dst / '.local/share/chezmoi'
        self.remote = self.root / 'remote.git'
        self.home = self.root / 'home'
        self.home.mkdir()
        self.dst.mkdir()
        self.env = dict(API.child_environment(self.home, os.environ['PATH']),
                        GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL='/dev/null',
                        GIT_TERMINAL_PROMPT='0', GIT_AUTHOR_NAME='Fixture', GIT_AUTHOR_EMAIL='fixture@example.test',
                        GIT_COMMITTER_NAME='Fixture', GIT_COMMITTER_EMAIL='fixture@example.test', **QUIET_GIT)
        shutil.copytree(REPO / 'examples/chezmoi', self.src)
        if getattr(self, 'fixture_skills', True):
            shutil.copytree(FIXTURE_SKILLS, self.src, dirs_exist_ok=True)
        self.git(self.src, 'init', '-b', 'main')
        self.git(self.src, 'add', '.')
        self.git(self.src, 'commit', '-qm', 'fixture baseline')
        self.git(self.root, 'init', '--bare', str(self.remote))
        self.git(self.src, 'push', str(self.remote), 'main')
        self.scanner = self.root / 'scanner'
        self.scanner.write_text('''#!/usr/bin/env python3
import json, pathlib, sys
root, report = map(pathlib.Path, sys.argv[1:])
secret = any(b'SYNTHETIC_TEST_SECRET' in p.read_bytes() for p in root.rglob('*') if p.is_file())
findings = [{'file': 'source/.chezmoitemplates/ai/shared/instructions.md', 'rule': 'generic-api-key', 'line': 1}] if secret else []
report.write_text(json.dumps(dict(schema=1,status='secret' if secret else 'clean',findings=findings)))
print('UNTRUSTED_TOOL_OUTPUT')
sys.exit(10 if secret else 0)
''')
        self.scanner.chmod(0o755)
        self.planfile = self.root / 'plan.json'
        self.apply()

    def run_cmd(self, cmd, expected=0):
        result = subprocess.run([str(v) for v in cmd], env=self.env, cwd=self.root,
                                capture_output=True, timeout=120)
        self.assertEqual(result.returncode, expected, result.stdout.decode(errors='replace') + result.stderr.decode(errors='replace'))
        return result.stdout

    def git(self, cwd, *args):
        return self.run_cmd(['git', '-C', cwd, *args]).decode().strip()

    def apply(self):
        config = self.root / 'config.toml'
        config.write_text('umask = 0o022\n')  # 與文件建議的本機設定一致，部署權限不受 shell umask 影響
        self.run_cmd(['chezmoi', '--config', config, '--source', self.src, '--destination', self.dst,
                      '--cache', self.root / 'cache', '--persistent-state', self.root / 'state.db',
                      '--no-tty', 'apply', '--force'])

    def call(self, command, expected=0, extra=()):
        args = [SH, ENGINE, command, '--source', self.src, '--destination', self.dst,
                '--remote', self.remote, '--branch', 'main', '--plan', self.planfile,
                '--scanner', self.scanner, '--author-name', 'Fixture', '--author-email', 'fixture@example.test']
        result = self.run_cmd(args + list(extra), expected)
        self.assertNotIn(b'UNTRUSTED_TOOL_OUTPUT', result)
        self.assertNotIn(b'SYNTHETIC_TEST_SECRET', result)
        return result

    def plan(self, operation='push', expected=0):
        result = self.call('plan', expected, ['--operation', operation])
        if expected == 0:
            self.token = hashlib.sha256(self.planfile.read_bytes()).hexdigest()
            self.assertIn(self.token.encode(), result)
        return result

    def execute(self, operation='push', expected=0):
        return self.call(operation, expected, ['--approve', self.token])

    def edit(self, text='\nFixture shared edit.\n'):
        with (self.src / REL).open('a') as f:
            f.write(text)

    def state(self):
        out = {}
        for label, root in [('source', self.src), ('destination', self.dst), ('remote', self.remote)]:
            for p in root.rglob('*'):
                if p.is_file():
                    out[label + '/' + p.relative_to(root).as_posix()] = (p.read_bytes(), p.stat().st_mode)
        return out

    def incoming(self, text='\nIncoming shared edit.\n', path=REL):
        other = self.root / 'other'
        if not other.exists():
            self.git(self.root, 'clone', '-b', 'main', str(self.remote), str(other))
        with (other / path).open('a') as f:
            f.write(text)
        self.git(other, 'add', path)
        self.git(other, 'commit', '-qm', 'fixture incoming')
        self.git(other, 'push', str(self.remote), 'main')
        return other

    @unittest.skipIf(WINDOWS, 'a shell script named git is not found by CreateProcess on Windows')
    def test_history_reads_each_tree_and_blob_once(self):
        # 走歷史時，同一個 commit 的樹與同一個 blob 在一次執行裡只向 Git 讀一次（#68）
        config = self.write_config()
        for number in range(3):
            self.incoming('\nIncoming edit %d.\n' % number)
        calls = self.root / 'git-calls'
        bindir = self.root / 'git-shim'
        bindir.mkdir()
        shim = bindir / 'git'
        shim.write_text('#!/bin/sh\nprintf \'%s\\n\' "$*" >> ' + shlex.quote(str(calls))
                        + '\nexec ' + shlex.quote(shutil.which('git', path=self.env['PATH'])) + ' "$@"\n')
        shim.chmod(0o755)
        self.env['PATH'] = str(bindir) + os.pathsep + self.env['PATH']
        self.raw(['plan', '--operation', 'in', '--config', config])
        lines = calls.read_text().splitlines()
        trees = [line.rsplit(' ', 1)[1] for line in lines if ' ls-tree -rz ' in line]
        blobs = [line.rsplit(' ', 1)[1] for line in lines if ' cat-file blob ' in line]
        sizes = [line.rsplit(' ', 1)[1] for line in lines if ' cat-file -s ' in line]
        # 三個 commit 加上 HEAD：每個 commit 的樹各讀一次
        self.assertEqual(len(trees), 4)
        self.assertEqual(sorted(trees), sorted(set(trees)))
        self.assertGreater(len(blobs), 10)
        self.assertEqual(sorted(blobs), sorted(set(blobs)))
        # 每個 blob 在讀內容之前都先檢查過大小
        self.assertEqual(sizes, blobs)

    def test_push_plan_read_only_and_scoped_commit(self):
        self.edit()
        (self.src / 'unrelated.txt').write_text('untracked stays local')
        before = self.state()
        self.plan()
        self.assertEqual(before, self.state())
        self.execute()
        self.assertEqual(self.git(self.src, 'rev-parse', 'HEAD'), self.git(self.remote, 'rev-parse', 'main'))
        self.assertEqual(self.git(self.src, 'diff-tree', '--no-commit-id', '--name-only', '-r', 'HEAD'), REL)
        self.assertEqual(self.git(self.src, 'diff', '--cached', '--name-only'), '')
        self.assertTrue((self.src / 'unrelated.txt').exists())

    def test_incoming_and_render_matches_chezmoi(self):
        self.incoming()
        self.plan('in')
        self.execute('in')
        before = {str(p.relative_to(self.dst)): (p.read_bytes(), p.stat().st_mode) for p in self.dst.rglob('*') if p.is_file()}
        self.apply()
        after = {str(p.relative_to(self.dst)): (p.read_bytes(), p.stat().st_mode) for p in self.dst.rglob('*') if p.is_file()}
        self.assertEqual(before, after)
        self.assertEqual(self.git(self.src, 'status', '--porcelain'), '')
        self.assertIn('Incoming shared edit.', (self.dst / '.codex/AGENTS.md').read_text(encoding='utf-8'))

    def test_local_in_preserves_source_and_index(self):
        self.edit()
        original = (self.src / '.git/index').read_bytes()
        head = self.git(self.src, 'rev-parse', 'HEAD')
        self.plan('in')
        self.execute('in')
        self.assertEqual(original, (self.src / '.git/index').read_bytes())
        self.assertEqual(head, self.git(self.src, 'rev-parse', 'HEAD'))
        self.assertIn('Fixture shared edit.', (self.dst / '.claude/CLAUDE.md').read_text(encoding='utf-8'))

    def test_no_changes_no_commit(self):
        before = self.state()
        self.plan()
        self.assertIn(b'NO_CHANGES', self.execute())
        self.assertEqual(before, self.state())

    @unittest.skipIf(WINDOWS, 'mode bits do not exist on Windows; ACLs are covered in test-scanner.py')
    def test_looser_modes_are_planned_and_tightened_stricter_kept(self):
        # 比標準寬鬆的權限（umask 002 的 664、手動的 777）列在 plan 裡並收回 644/755；
        # 比標準嚴格的 600 保留不動
        claude = self.dst / '.claude/CLAUDE.md'
        engine = self.dst / '.config/ai-agent/bin/sync.sh'
        settings = self.dst / '.claude/settings.json'
        claude.chmod(0o664)
        engine.chmod(0o777)
        settings.chmod(0o600)
        result = self.plan()
        self.assertIn(b'TARGET: .claude/CLAUDE.md sha256=', result)
        self.assertIn(b'mode=664->644', result)
        self.assertIn(b'mode=777->755', result)
        self.assertNotIn(b'.claude/settings.json', result)
        self.assertIn(b'OK: generated outputs applied; nothing to publish', self.execute())
        self.assertEqual(claude.stat().st_mode & 0o777, 0o644)
        self.assertEqual(engine.stat().st_mode & 0o777, 0o755)
        self.assertEqual(settings.stat().st_mode & 0o777, 0o600)
        before = self.state()
        self.planfile.unlink()
        self.assertNotIn(b'TARGET:', self.plan('in'))
        self.assertIn(b'NO_CHANGES', self.execute('in'))
        self.assertEqual(before, self.state())
        # in 寫入 source 時同一套規則：寬鬆的 source 檔收回 644
        self.planfile.unlink()
        (self.src / REL).chmod(0o664)
        self.incoming()
        self.assertIn(REL.encode() + b' before=', self.plan('in'))
        self.execute('in')
        self.assertEqual((self.src / REL).stat().st_mode & 0o777, 0o644)
        self.assertEqual(settings.stat().st_mode & 0o777, 0o600)

    @unittest.skipIf(WINDOWS, 'chmod has no effect on Windows; the executable bit comes from Git there by definition')
    def test_executable_bit_follows_git_not_the_filesystem(self):
        # 執行位元以 HEAD 為準（#31）：檔案系統的位元不一致時（Windows 的 stat 對所有檔案回報 666，
        # 或 POSIX 上手動 chmod），commit 保留 git 的模式，執行時把 source 檔案收回成 git 的值
        script = '.chezmoitemplates/ai/shared/scripts/sync-write.py'
        (self.src / script).chmod(0o644)
        (self.src / REL).chmod(0o755)
        self.edit()
        result = self.plan()
        self.assertIn(('SOURCE: %s before=' % script).encode(), result)
        self.assertIn(b' mode=0o755\n', result)
        self.assertIn(('SOURCE: %s before=' % REL).encode(), result)
        self.assertIn(b'OK: approved commit pushed', self.execute())
        self.assertEqual(self.git(self.src, 'diff-tree', '--no-commit-id', '--name-only', '-r', 'HEAD'), REL)
        self.assertEqual((self.head_modes()[script], self.head_modes()[REL]), ('100755', '100644'))
        self.assertEqual((self.src / script).stat().st_mode & 0o777, 0o755)
        self.assertEqual((self.src / REL).stat().st_mode & 0o777, 0o644)
        self.assertEqual(self.git(self.src, 'status', '--porcelain'), '')
        self.assertIn('NO_CHANGES', self.skill_status())
        # 只有執行位元不一致、沒有內容變更：plan 列出，執行時收回，沒有 commit
        head = self.git(self.src, 'rev-parse', 'HEAD')
        (self.src / script).chmod(0o644)
        self.assertIn('SOURCE: %s before=' % script, self.replan())
        self.assertIn(b'OK: generated outputs applied; nothing to publish', self.execute())
        self.assertEqual(self.git(self.src, 'rev-parse', 'HEAD'), head)
        self.assertEqual((self.src / script).stat().st_mode & 0o777, 0o755)
        # 新增的 skill 檔案在檔案系統上是 755：commit 仍為 100644
        self.add_skill(self.src)
        for rel in self.skill_paths(self.SKILL):
            (self.src / rel).chmod(0o755)
        self.assertIn('SKILL_ADDED: ' + self.SKILL, self.replan())
        self.execute()
        modes = self.head_modes()
        for rel in self.skill_paths(self.SKILL):
            self.assertEqual(modes[rel], '100644')
            self.assertEqual((self.src / rel).stat().st_mode & 0o777, 0o644)
        self.assertEqual(self.git(self.src, 'status', '--porcelain'), '')

    def head_modes(self):
        return {line.split('\t')[1]: line.split()[0]
                for line in self.git(self.src, 'ls-tree', '-r', 'HEAD').splitlines()}

    def test_stale_source_destination_index_branch_remote(self):
        self.edit()
        self.plan()
        original = (self.src / REL).read_bytes()
        self.edit('additional change\n')
        self.execute(expected=68)
        (self.src / REL).write_bytes(original)
        target = self.dst / '.claude/CLAUDE.md'
        old = target.read_bytes()
        target.write_bytes(old + b'local drift\n')
        self.execute(expected=2)
        target.write_bytes(old)
        self.git(self.src, 'add', REL)
        self.execute(expected=66)
        self.git(self.src, 'reset', '-q', 'HEAD', '--', REL)
        self.git(self.src, 'checkout', '-b', 'other')
        self.execute(expected=66)
        self.git(self.src, 'checkout', 'main')
        self.incoming()
        self.execute(expected=66)

    def test_staged_unrelated_preserved(self):
        (self.src / 'unrelated').write_text('unrelated')
        self.git(self.src, 'add', 'unrelated')
        before = self.state()
        self.plan(expected=66)
        self.assertEqual(before, self.state())

    def test_local_drift_and_dirty_incoming_blocked(self):
        self.incoming()
        self.edit()
        self.plan('in', expected=66)
        self.git(self.src, 'checkout', '--', REL)
        with (self.dst / '.codex/AGENTS.md').open('a') as f:
            f.write('manual edit')
        self.plan('in', expected=2)

    def test_secret_current_and_removed_history(self):
        self.edit('SYNTHETIC_TEST_SECRET\n')
        self.plan(expected=67)
        self.git(self.src, 'add', REL)
        self.git(self.src, 'commit', '-qm', 'fixture secret')
        self.git(self.src, 'checkout', 'HEAD~1', '--', REL)
        self.git(self.src, 'commit', '-qm', 'fixture removed')
        before = self.state()
        self.plan(expected=67)
        self.assertEqual(before, self.state())

    def test_unrelated_outbound_history(self):
        (self.src / 'unknown').write_text('ordinary content')
        self.git(self.src, 'add', 'unknown')
        self.git(self.src, 'commit', '-qm', 'unknown outbound')
        self.plan(expected=66)

    def test_commit_message_secret(self):
        self.edit()
        self.git(self.src, 'add', REL)
        self.git(self.src, 'commit', '-qm', 'SYNTHETIC_TEST_SECRET')
        self.plan(expected=67)

    def test_scanner_failure_and_changed_scanner(self):
        self.scanner.write_text('#!/bin/sh\nexit 0\n')
        self.plan(expected=70)

    def test_lock_and_recovery_journal(self):
        lock = self.src / '.git/ai-agent-sync.lock'
        lock.mkdir()
        self.plan(expected=73)
        self.assertTrue(lock.exists())
        lock.rmdir()
        (self.src / '.git/ai-agent-sync-transaction').mkdir()
        self.plan(expected=66)

    @unittest.skipIf(WINDOWS, 'creating symlinks needs a privilege on Windows; junctions are covered in test-scanner.py')
    def test_symlink_and_missing_destination(self):
        target = self.dst / '.codex/AGENTS.md'
        target.unlink()
        target.symlink_to(self.src / REL)
        self.plan(expected=65)
        target.unlink()
        self.plan(expected=70)

    def test_plan_tamper_and_expiry(self):
        self.plan()
        value = json.loads(self.planfile.read_bytes())
        value['created'] = 1
        self.planfile.write_text(json.dumps(value))
        self.execute(expected=68)
        self.token = hashlib.sha256(self.planfile.read_bytes()).hexdigest()
        self.execute(expected=68)

    def test_push_failure_retains_local_commit_and_retry(self):
        self.edit()
        self.plan()
        hook = self.remote / 'hooks/pre-receive'
        hook.write_text('#!/bin/sh\nexit 1\n')
        hook.chmod(0o755)
        before = self.git(self.src, 'rev-parse', 'HEAD')
        self.execute(expected=71)
        after = self.git(self.src, 'rev-parse', 'HEAD')
        self.assertNotEqual(before, after)
        self.assertEqual(self.git(self.src, 'diff', '--cached', '--name-only'), '')
        hook.unlink()
        self.planfile.unlink()
        self.plan()
        self.execute()
        self.assertEqual(after, self.git(self.remote, 'rev-parse', 'main'))

    def test_network_failure_no_source_mutation(self):
        remove_tree(self.remote)
        self.remote.mkdir()
        before = self.state()
        self.plan(expected=71)
        self.assertEqual(before, self.state())

    def test_incoming_unrelated_history(self):
        self.incoming(path='unknown')
        self.plan('in', expected=66)

    def test_source_hooks_and_filters_not_executed(self):
        marker = self.root / 'executed'
        hook = self.src / '.git/hooks/reference-transaction'
        hook.write_text('#!/bin/sh\ntouch "' + str(marker) + '"\n')
        hook.chmod(0o755)
        self.git(self.src, 'config', 'filter.bad.clean', 'touch ' + str(marker))
        self.git(self.src, 'config', 'core.fsmonitor', str(hook))
        (self.src / '.git/info/attributes').write_text('* filter=bad\n')
        self.edit()
        self.plan()
        self.execute()
        self.assertFalse(marker.exists())

    def engine_instance(self, operation='in'):
        spec = importlib.util.spec_from_file_location('write_engine', ENGINE.with_name('sync-write.py'))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        root = self.root / 'engine-work'
        root.mkdir()
        args = SimpleNamespace(source=str(self.src), destination=str(self.dst), remote=str(self.remote),
                               branch='main', scanner=str(self.scanner), operation=operation,
                               message='fixture sync', author_name='Fixture', author_email='fixture@example.test')
        return module, module.Engine(args, root)

    def test_apply_failure_rolls_back_files_index_head(self):
        self.incoming()
        module, engine = self.engine_instance()
        engine.build()
        before = self.state()
        original = module.atomic
        failed = False
        def injected(path, value):
            nonlocal failed
            if path == self.dst / '.codex/AGENTS.md' and not failed:
                failed = True
                raise OSError('injected failure')
            return original(path, value)
        with patch.object(module, 'atomic', side_effect=injected):
            with self.assertRaises(OSError):
                engine.execute()
        # Transferred immutable Git objects may remain; all mutable state restored.
        after = self.state()
        for key, value in before.items():
            self.assertEqual(after[key], value, key)
        self.assertFalse((self.src / '.git/ai-agent-sync-transaction').exists())
        self.assertFalse((self.src / '.git/index.lock').exists())

    def test_ref_failure_rolls_back(self):
        self.incoming()
        module, engine = self.engine_instance()
        engine.build()
        before = self.state()
        original = engine.source_git
        def injected(*args, **kwargs):
            if args[0] == 'update-ref':
                raise module.Block(70, 'GIT_ERROR')
            return original(*args, **kwargs)
        with patch.object(engine, 'source_git', side_effect=injected):
            with self.assertRaises(module.Block):
                engine.execute()
        after = self.state()
        for key, value in before.items():
            self.assertEqual(after[key], value, key)

    def test_concurrent_remote_change_refuses_push(self):
        self.edit()
        module, engine = self.engine_instance('push')
        engine.build()
        self.incoming('\nConcurrent remote edit.\n')
        remote = self.git(self.remote, 'rev-parse', 'main')
        with self.assertRaises(module.Block) as caught:
            engine.execute()
        self.assertEqual(caught.exception.code, 71)
        self.assertEqual(self.git(self.remote, 'rev-parse', 'main'), remote)

    def test_concurrent_edit_during_backup_preserved(self):
        self.incoming()
        module, engine = self.engine_instance()
        engine.build()
        original = module.atomic
        target = self.src / REL
        edited = target.read_bytes() + b'concurrent edit\n'
        before = self.state()

        def inject(path, value):
            if path.name == 'old-0':
                target.write_bytes(edited)
            return original(path, value)

        with patch.object(module, 'atomic', side_effect=inject):
            with self.assertRaises(module.Block) as caught:
                engine.execute()
        self.assertEqual(caught.exception.code, 68)
        after = self.state()
        for key, value in before.items():
            self.assertEqual(after[key], (edited, value[1]) if key.endswith('/' + REL) else value, key)
        self.assertFalse((engine.gd / 'ai-agent-sync-transaction').exists())
        self.assertFalse((engine.gd / 'index.lock').exists())

    def test_concurrent_source_edit_before_transaction(self):
        self.edit()
        module, engine = self.engine_instance('push')
        engine.build()
        self.edit('\nConcurrent source edit.\n')
        before = self.state()
        with self.assertRaises(module.Block) as caught:
            engine.execute()
        self.assertEqual(caught.exception.code, 68)
        after = self.state()
        for key, value in before.items():
            self.assertEqual(after[key], value, key)

    def test_real_scanner_write_and_historical_secret(self):
        import random
        self.assertIsNotNone(shutil.which('gitleaks'), 'Gitleaks 8.30.1 required; do not skip')
        self.scanner = ENGINE.with_name('scan-secrets.py')
        self.edit()
        self.plan()
        self.execute()
        self.planfile.unlink()
        rng = random.Random(8245)
        secret = 'gh' + 'p_' + ''.join(rng.choices('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789', k=36))
        self.edit('\n' + secret + '\n')
        result = self.plan(expected=67)
        self.assertNotIn(secret.encode(), result)
        self.git(self.src, 'add', REL)
        self.git(self.src, 'commit', '-qm', 'fixture synthetic secret')
        self.git(self.src, 'checkout', 'HEAD~1', '--', REL)
        self.git(self.src, 'commit', '-qm', 'fixture removed secret')
        result = self.plan(expected=67)
        self.assertNotIn(secret.encode(), result)

    def test_rendered_engine_plan_has_no_destination_writes(self):
        global ENGINE
        previous = ENGINE
        ENGINE = self.dst / '.config/ai-agent/bin/sync.sh'
        try:
            before = self.state()
            self.plan('in')
            self.assertEqual(before, self.state())
            self.execute('in')
            self.assertEqual(before, self.state())
        finally:
            ENGINE = previous

    @unittest.skipIf(WINDOWS, 'creating symlinks needs a privilege on Windows')
    def test_canonical_source_lock_and_local_remote_spaces(self):
        alias = self.root / 'alias'
        alias.symlink_to(self.src, target_is_directory=True)
        real_source = self.src
        self.src = alias
        lock = real_source / '.git/ai-agent-sync.lock'
        lock.mkdir()
        self.plan(expected=73)
        lock.rmdir()
        moved = self.root / 'remote 中文 space.git'
        self.remote.rename(moved)
        self.remote = moved
        self.plan()
        self.execute()

    def test_rollback_preserves_concurrent_edit_and_journal(self):
        self.incoming()
        module, engine = self.engine_instance()
        engine.build()
        original = module.atomic
        def injected(path, value):
            if path == self.dst / '.codex/AGENTS.md':
                (self.dst / '.claude/CLAUDE.md').write_text('concurrent user edit')
                raise OSError('injected failure')
            return original(path, value)
        with patch.object(module, 'atomic', side_effect=injected):
            with self.assertRaises(module.Block) as caught:
                engine.execute()
        self.assertEqual(caught.exception.code, 72)
        self.assertEqual((self.dst / '.claude/CLAUDE.md').read_text(encoding='utf-8'), 'concurrent user edit')
        self.assertTrue((self.src / '.git/ai-agent-sync-transaction/manifest.json').is_file())

    def diagnostic_failure(self, fault):
        self.incoming()
        module, engine = self.engine_instance()
        engine.build()
        before = self.state()
        head = self.git(self.src, 'rev-parse', 'HEAD')
        original_atomic, original_remove = module.atomic, module.shutil.rmtree
        original_mkdir = Path.mkdir
        secret = 'FAKE_PRIVATE_PAYLOAD_do_not_print'
        journal = self.src / '.git/ai-agent-sync-transaction'
        source_lock = self.src / '.git/ai-agent-sync.lock'
        written = []

        def atomic_failure(path, value):
            if path == self.dst / '.codex/AGENTS.md':
                raise OSError(errno.EIO, secret, '/private/' + secret)
            if (fault == 'rollback' and path == self.dst / '.claude/CLAUDE.md'
                    and path in written):
                raise PermissionError(errno.EACCES, secret)
            result = original_atomic(path, value)
            written.append(path)
            return result

        def mkdir_failure(path, *args, **kwargs):
            if fault == 'before' and path == source_lock:
                raise PermissionError(errno.EPERM, secret, '/private/' + secret)
            return original_mkdir(path, *args, **kwargs)

        def cleanup_failure(path, *args, **kwargs):
            if fault == 'cleanup' and path == journal:
                raise PermissionError(errno.EACCES, secret)
            return original_remove(path, *args, **kwargs)

        def execute_locked():
            module.diagnostics.transaction_started = False
            module.diagnostics.rollback = dict(attempted=False, result='not_attempted')
            with module.lock(self.src):
                engine.execute()
            return 0

        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(module, 'main', side_effect=execute_locked), \
                patch.object(module, 'atomic', side_effect=atomic_failure), \
                patch.object(Path, 'mkdir', new=mkdir_failure), \
                patch.object(module.shutil, 'rmtree', side_effect=cleanup_failure), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = module.cli()
        self.assertEqual(code, 72 if fault == 'rollback' else 70)
        output = stdout.getvalue() + stderr.getvalue()
        self.assertNotIn(secret, output)
        self.assertNotIn(str(self.root), output)
        self.assertTrue(stderr.getvalue().startswith('DIAGNOSTIC: '))
        diagnostic = json.loads(stderr.getvalue().removeprefix('DIAGNOSTIC: '))
        self.assertEqual(diagnostic['operation'], 'source_lock' if fault == 'before' else 'apply_files')
        self.assertEqual(diagnostic['phase'], 'coordination' if fault == 'before' else 'transaction')
        self.assertEqual(diagnostic['errno'], errno.EPERM if fault == 'before' else errno.EIO)
        self.assertEqual(diagnostic['exception_type'], 'PermissionError' if fault == 'before' else 'OSError')
        self.assertEqual(diagnostic['location']['file'], 'sync-write.py')
        self.assertIsInstance(diagnostic['location']['line'], int)
        self.assertEqual(diagnostic['transaction_started'], fault != 'before')
        self.assertEqual(diagnostic['rollback'], dict(attempted=fault != 'before',
                         result='not_attempted' if fault == 'before' else
                         'failed' if fault == 'rollback' else 'succeeded'))
        self.assertEqual(self.git(self.src, 'rev-parse', 'HEAD'), head)
        self.assertFalse(source_lock.exists())
        self.assertFalse((self.src / '.git/index.lock').exists())
        self.assertEqual(journal.exists(), fault in ('rollback', 'cleanup'))
        after = self.state()
        for key, value in before.items():
            if fault == 'rollback' and key == 'destination/.claude/CLAUDE.md':
                self.assertNotEqual(after[key], value)
            else:
                self.assertEqual(after[key], value, key)
        if fault == 'before':
            self.assertEqual(before, after)
        else:
            self.assertIn(self.dst / '.claude/CLAUDE.md', written)
        if fault in ('rollback', 'cleanup'):
            self.assertTrue(any(e.get('errno') == errno.EACCES for e in diagnostic['secondary_errors']))
        if fault == 'cleanup':
            self.assertEqual(diagnostic['cleanup']['operations']['remove_journal']['result'], 'failed')
        return diagnostic

    def test_diagnostic_before_write(self):
        self.diagnostic_failure('before')

    def test_diagnostic_after_write_rollback_succeeds(self):
        self.diagnostic_failure('after')

    def test_diagnostic_rollback_failure_preserves_first(self):
        self.diagnostic_failure('rollback')

    def test_diagnostic_cleanup_failure_preserves_first(self):
        self.diagnostic_failure('cleanup')

    def test_existing_coordination_metadata_refused(self):
        # 僅在本測試自行建立的臨時 fixture 檢查拒絕與原樣保留（含 status 與 check）。
        for name in ('ai-agent-cohort.json', 'ai-agent-cohort.lock', 'ai-agent-launch-readers'):
            with self.subTest(name=name):
                path = self.src / '.git' / name
                path.write_text('existing coordination evidence')
                before = self.state()
                output = self.plan(expected=73)
                self.assertIn(b'BLOCKED_UNSUPPORTED_COORDINATION', output)
                self.assertEqual(before, self.state())
                self.assertFalse(self.planfile.exists())
                self.assertFalse((self.src / '.git/ai-agent-sync.lock').exists())
                self.raw(['status', '--source', self.src, '--destination', self.dst, '--scanner', self.scanner], expected=73)
                self.raw(['check', '--source', self.src, '--destination', self.dst, '--remote', self.remote,
                          '--branch', 'main', '--scanner', self.scanner], expected=73)
                path.unlink()

    def test_new_shared_skill_removed_secret_in_outbound_history(self):
        rel = '.chezmoitemplates/ai/shared/skills/sample-alpha/SKILL.md'
        original = (self.src / rel).read_bytes()
        (self.src / rel).write_bytes(original + b'\nSYNTHETIC_TEST_SECRET\n')
        self.git(self.src, 'add', rel)
        self.git(self.src, 'commit', '-qm', 'fixture skill secret')
        (self.src / rel).write_bytes(original)
        self.git(self.src, 'add', rel)
        self.git(self.src, 'commit', '-qm', 'fixture remove skill secret')
        before = self.state()
        self.plan(expected=67)
        self.assertEqual(before, self.state())

    # ---- 本地參數檔（B）、plan 路徑規則（D2）、例外標籤（D3） ----

    def write_config(self, **extra):
        values = dict(source=str(self.src), destination=str(self.dst), remote=str(self.remote),
                      branch='main', plan_dir=str(self.root / 'plans'), scanner=str(self.scanner),
                      author_name='Fixture', author_email='fixture@example.test')
        values.update(extra)
        config = self.root / 'sync.local.json'
        config.write_text(json.dumps(values))
        API.protect(config)  # POSIX 是 chmod 600；Windows 設私有 ACL，runner 的暫存目錄不會自動私有
        return config

    def raw(self, args, expected=0):
        result = subprocess.run([SH, str(ENGINE), *[str(a) for a in args]], env=self.env, cwd=self.root,
                                capture_output=True, timeout=120)
        output = result.stdout.decode(errors='replace') + result.stderr.decode(errors='replace')
        self.assertEqual(result.returncode, expected, output)
        self.assertNotIn('Traceback', output)
        self.assertNotIn('SYNTHETIC_TEST_SECRET', output)
        return output

    def test_config_supplies_roots_plan_dir_and_locates_plan_by_id(self):
        config = self.write_config()
        self.incoming()
        output = self.raw(['plan', '--operation', 'in', '--config', config])
        plan_file = Path([l for l in output.splitlines() if l.startswith('PLAN_FILE: ')][0][len('PLAN_FILE: '):])
        plan_id = [l for l in output.splitlines() if l.startswith('PLAN_ID: ')][0][len('PLAN_ID: '):]
        self.assertEqual(plan_file.parent, self.root / 'plans')
        if WINDOWS:
            self.assertTrue(API.private_directory_report(self.root / 'plans')[0])
        else:
            self.assertEqual((self.root / 'plans').stat().st_mode & 0o777, 0o700)
        self.assertEqual(hashlib.sha256(plan_file.read_bytes()).hexdigest(), plan_id)
        self.raw(['in', '--config', config, '--approve', plan_id])
        self.assertIn('Incoming shared edit.', (self.dst / '.claude/CLAUDE.md').read_text(encoding='utf-8'))
        self.assertIn('PLAN_NOT_FOUND', self.raw(['in', '--config', config, '--approve', '0' * 64], expected=66))

    def test_config_status_and_command_line_override(self):
        config = self.write_config()
        self.assertIn('NO_CHANGES', self.raw(['status', '--config', config]))
        # 命令列優先於參數檔：改指到不存在的分支必須被引擎拒絕。
        self.raw(['plan', '--operation', 'in', '--config', config, '--branch', 'other'], expected=66)
        self.raw(['status', '--config', config, '--profile', 'claude', '--profile', 'claude'], expected=64)

    def test_config_validation(self):
        config = self.write_config(unexpected='value')
        self.assertIn('INVALID_CONFIG', self.raw(['plan', '--operation', 'in', '--config', config], expected=78))
        self.assertIn('INVALID_CONFIG', self.raw(['status', '--config', config], expected=78))
        config = self.write_config()
        loosen(config)
        self.raw(['status', '--config', config], expected=78)
        config = self.write_config(writer='someone')
        self.raw(['status', '--config', config], expected=78)
        config = self.write_config(plan_dir='relative/plans')
        self.raw(['status', '--config', config], expected=78)
        self.raw(['status', '--config', 'relative.json'], expected=64)

    @unittest.skipIf(WINDOWS, 'the /tmp directory alias is a POSIX scenario')
    def test_plan_path_alias_and_deployment_regions(self):
        # 透過 /tmp 這類目錄別名指定 plan 必須可用；部署區域與 source 內部仍被拒絕。
        alias = Path('/tmp') / self.root.name / 'alias-plan.json'
        self.assertTrue(alias.parent.is_dir())
        self.planfile = alias
        self.plan('in')
        self.assertTrue(alias.exists())
        for blocked in (self.dst / '.claude/plan.json', self.dst / '.config/ai-agent/plan.json', self.src / 'plan.json'):
            self.planfile = blocked
            self.assertIn('INVALID_PLAN_PATH', self.call('plan', 65, ['--operation', 'in']).decode())
            self.assertFalse(blocked.exists())
        self.planfile = self.dst / 'plan-in-home.json'
        self.plan('in')
        self.execute('in')

    def test_malformed_plan_document_is_labelled(self):
        self.plan()
        self.planfile.write_bytes(b'[]')
        self.token = hashlib.sha256(self.planfile.read_bytes()).hexdigest()
        output = self.raw(['push', '--source', self.src, '--destination', self.dst, '--remote', self.remote,
                           '--branch', 'main', '--plan', self.planfile, '--scanner', self.scanner,
                           '--approve', self.token], expected=65)
        self.assertIn('INVALID_PLAN', output)
        self.assertIn('DIAGNOSTIC: ', output)

    # ---- check（D1）、auto_in（C）、writer 角色（E） ----

    def test_check_reports_remote_state_and_daily_cache(self):
        config = self.write_config()
        self.assertIn('REMOTE: UP_TO_DATE', self.raw(['check', '--config', config]))
        self.assertIn('CHECKED_TODAY', self.raw(['check', '--config', config]))
        self.assertTrue((self.root / 'plans/last-check.json').is_file())
        self.incoming()
        self.assertIn('REMOTE: BEHIND 1', self.raw(['check', '--config', config, '--force']))
        output = self.raw(['plan', '--operation', 'in', '--config', config])
        plan_id = [l for l in output.splitlines() if l.startswith('PLAN_ID: ')][0][len('PLAN_ID: '):]
        self.raw(['in', '--config', config, '--approve', plan_id])
        self.assertIn('REMOTE: UP_TO_DATE', self.raw(['check', '--config', config, '--force']))
        self.edit()
        self.git(self.src, 'add', REL)
        self.git(self.src, 'commit', '-qm', 'local ahead')
        self.assertIn('REMOTE: AHEAD 1', self.raw(['check', '--config', config, '--force']))
        self.incoming('\nSecond incoming edit.\n')
        self.assertIn('REMOTE: DIVERGED', self.raw(['check', '--config', config, '--force']))
        self.assertEqual(self.git(self.src, 'status', '--porcelain'), '')

    def test_check_skipped_inside_network_disabled_sandbox(self):
        config = self.write_config()
        env = dict(self.env, CODEX_SANDBOX_NETWORK_DISABLED='1')
        remove_tree(self.remote)  # 若真的嘗試連線會失敗；CHECK_SKIPPED 必須在連線前回傳。
        result = subprocess.run([SH, str(ENGINE), 'check', '--config', str(config), '--agent', 'codex'],
                                env=env, cwd=self.root, capture_output=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(b'CHECK_SKIPPED', result.stdout)
        self.assertFalse((self.root / 'plans/last-check.json').exists())
        # 今日快取存在時仍優先回 CHECKED_TODAY；非今日快取則附上舊結果與日期。
        (self.root / 'plans').mkdir(exist_ok=True)
        (self.root / 'plans/last-check.json').write_text(json.dumps(dict(checked=86400 * 2, result='UP_TO_DATE')))
        result = subprocess.run([SH, str(ENGINE), 'check', '--config', str(config), '--agent', 'codex'],
                                env=env, cwd=self.root, capture_output=True, timeout=120)
        self.assertEqual(result.returncode, 0)
        self.assertIn(b'CHECK_SKIPPED', result.stdout)
        self.assertIn(b'previous result from 1970-01-0', result.stdout)

    def test_doctor_reports_layout_and_config(self):
        config = self.write_config()
        result = subprocess.run([SH, str(ENGINE), 'doctor', '--config', str(config)], env=self.env, cwd=self.root,
                                capture_output=True, timeout=120, text=True)
        self.assertIn('OK   config:', result.stdout); self.assertIn('OK   source:', result.stdout)
        self.assertIn('OK   targets:', result.stdout); self.assertIn('OK   remote: local path', result.stdout)
        self.assertIn('OK   plan_dir:', result.stdout) if (self.root / 'plans').exists() else self.assertIn('FAIL plan_dir:', result.stdout)
        self.assertIn('DOCTOR:', result.stdout)
        self.assertIn('OK   chezmoi_umask: not applicable' if WINDOWS else 'WARN chezmoi_umask: not set', result.stdout)
        self.assertIn('OK   permissions:', result.stdout)
        # 設定 chezmoi 的 umask 後轉為 OK；部署檔變成 group 可寫入則 permissions 回報 WARN
        chezmoi_config = self.home / '.config/chezmoi/chezmoi.toml'
        chezmoi_config.parent.mkdir(parents=True)
        chezmoi_config.write_text('umask = 0o022\n')
        loosen(self.dst / '.claude/CLAUDE.md', write=True)
        result = subprocess.run([SH, str(ENGINE), 'doctor', '--config', str(config)], env=self.env, cwd=self.root,
                                capture_output=True, timeout=120, text=True)
        self.assertIn('OK   chezmoi_umask: not applicable' if WINDOWS else 'OK   chezmoi_umask: 022', result.stdout)
        self.assertIn('WARN permissions: 1 group/other writable: .claude/CLAUDE.md', result.stdout)
        self.assertIn('OK   settings: read-only sync commands pre-allowed; in/push prompt', result.stdout)
        tighten(self.dst / '.claude/CLAUDE.md')
        # 涵蓋全部子指令的 :* 規則會讓 in/push 不經確認就執行，必須回報
        settings = self.dst / '.claude/settings.json'
        original = settings.read_bytes()
        settings.write_text(json.dumps({'permissions': {'allow': ['Bash(sh ~/.config/ai-agent/bin/sync.sh:*)']}}))
        result = subprocess.run([SH, str(ENGINE), 'doctor', '--config', str(config)], env=self.env, cwd=self.root,
                                capture_output=True, timeout=120, text=True)
        self.assertIn('WARN settings: permissions.allow lets Bash(sh ~/.config/ai-agent/bin/sync.sh:*) run in/push without a prompt', result.stdout)
        settings.write_bytes(original)
        (self.dst / '.codex/AGENTS.md').unlink()
        result = subprocess.run([SH, str(ENGINE), 'doctor', '--config', str(config)], env=self.env, cwd=self.root,
                                capture_output=True, timeout=120, text=True)
        self.assertEqual(result.returncode, 1); self.assertIn('FAIL targets:', result.stdout)
        result = subprocess.run([SH, str(ENGINE), 'doctor', '--config', str(self.write_config(writer='nobody'))], env=self.env,
                                cwd=self.root, capture_output=True, timeout=120, text=True)
        self.assertEqual(result.returncode, 78); self.assertIn('INVALID_CONFIG', result.stdout)
        result = subprocess.run([SH, str(ENGINE), 'doctor'], env=self.env, cwd=self.root, capture_output=True, timeout=120, text=True)
        self.assertIn('WARN config: no --config', result.stdout)

    def test_check_explicit_options_and_network_failure(self):
        base = ['check', '--source', self.src, '--destination', self.dst, '--remote', self.remote,
                '--branch', 'main', '--scanner', self.scanner]
        self.assertIn('REMOTE: UP_TO_DATE', self.raw(base))
        self.raw(base + ['--plan', self.planfile], expected=64)
        remove_tree(self.remote)
        self.remote.mkdir()
        self.assertIn('NETWORK_ERROR', self.raw(base, expected=71))

    def test_check_cache_invalidates_on_head_branch_and_remote_changes(self):
        config = self.write_config()
        self.assertIn('REMOTE: UP_TO_DATE', self.raw(['check', '--config', config]))
        cache_path = self.root / 'plans/last-check.json'
        cached = json.loads(cache_path.read_text(encoding='utf-8'))
        self.assertEqual(cached['branch'], 'main')
        self.assertEqual(cached['remote_id'], hashlib.sha256(str(self.remote.resolve()).encode()).hexdigest())
        self.assertNotIn('remote', cached)
        # 遠端推進後，套用 in 會讓本地 HEAD 改變；之後不帶 --force 的 check 必須重探而非回報舊的 BEHIND 1
        self.incoming()
        self.assertIn('REMOTE: BEHIND 1', self.raw(['check', '--config', config, '--force']))
        output = self.raw(['plan', '--operation', 'in', '--config', config])
        plan_id = [l for l in output.splitlines() if l.startswith('PLAN_ID: ')][0][len('PLAN_ID: '):]
        self.raw(['in', '--config', config, '--approve', plan_id])
        refreshed = self.raw(['check', '--config', config])
        self.assertNotIn('CHECKED_TODAY', refreshed)
        self.assertIn('REMOTE: UP_TO_DATE', refreshed)
        # 本地新增 commit 後，HEAD 改變亦須讓今日快取失效
        self.edit('\nLocal commit invalidating cache.\n')
        self.git(self.src, 'add', REL)
        self.git(self.src, 'commit', '-qm', 'local ahead for cache check')
        ahead = self.raw(['check', '--config', config])
        self.assertNotIn('CHECKED_TODAY', ahead)
        self.assertIn('REMOTE: AHEAD 1', ahead)
        # 沙箱內無網路且本地 HEAD 已偏離快取時，回報 CHECK_SKIPPED，不得拿舊 HEAD 的結果當今日結果
        self.edit('\nSecond local commit in sandbox.\n')
        self.git(self.src, 'add', REL)
        self.git(self.src, 'commit', '-qm', 'second local commit')
        env = dict(self.env, CODEX_SANDBOX_NETWORK_DISABLED='1')
        sandbox = subprocess.run([SH, str(ENGINE), 'check', '--config', str(config), '--agent', 'codex'],
                                 env=env, cwd=self.root, capture_output=True, timeout=120)
        self.assertEqual(sandbox.returncode, 0, sandbox.stdout + sandbox.stderr)
        self.assertIn(b'CHECK_SKIPPED', sandbox.stdout)
        self.assertNotIn(b'CHECKED_TODAY', sandbox.stdout)
        self.assertNotIn(b'previous result', sandbox.stdout)
        # 換成不同 remote 時，共用同一個 plan_dir 的快取也必須失效
        other_remote = self.root / 'other-remote.git'
        self.run_cmd(['git', 'clone', '--bare', '-q', self.src, other_remote])
        other_config = self.write_config(remote=str(other_remote))
        switched = self.raw(['check', '--config', other_config])
        self.assertNotIn('CHECKED_TODAY', switched)
        self.assertIn('REMOTE: UP_TO_DATE', switched)
        # 快取裡記錄的 branch 不同時，也必須重新探測
        doc = json.loads(cache_path.read_text(encoding='utf-8'))
        doc['branch'] = 'other-branch'
        cache_path.write_text(json.dumps(doc), encoding='utf-8')
        branch_changed = self.raw(['check', '--config', other_config])
        self.assertNotIn('CHECKED_TODAY', branch_changed)
        self.assertIn('REMOTE: UP_TO_DATE', branch_changed)

    def test_plan_dir_boundary_enforced_by_check_plan_and_doctor(self):
        for bad_dir in (self.src / 'forbidden-plans', self.dst / '.claude/forbidden-plans'):
            config = self.write_config(plan_dir=str(bad_dir))
            self.assertIn('INVALID_PLAN_PATH', self.raw(['check', '--config', config], expected=65))
            self.assertFalse(bad_dir.exists())
            self.assertIn('INVALID_PLAN_PATH', self.raw(['plan', '--operation', 'in', '--config', config], expected=65))
            self.assertFalse(bad_dir.exists())
            doc = subprocess.run([SH, str(ENGINE), 'doctor', '--config', str(config)], env=self.env, cwd=self.root,
                                 capture_output=True, timeout=120, text=True, encoding='utf-8')
            self.assertEqual(doc.returncode, 1, doc.stdout)
            self.assertIn('FAIL plan_dir:', doc.stdout)
            self.assertIn('inside the source or a deployment region', doc.stdout)
        if not WINDOWS:
            real_plans = self.root / 'real-plans'
            real_plans.mkdir(mode=0o700)
            link_plans = self.root / 'link-plans'
            link_plans.symlink_to(real_plans, target_is_directory=True)
            config = self.write_config(plan_dir=str(link_plans))
            self.assertIn('BLOCKED_SYMLINK', self.raw(['check', '--config', config], expected=65))
            self.assertIn('BLOCKED_SYMLINK', self.raw(['plan', '--operation', 'in', '--config', config], expected=65))
            doc = subprocess.run([SH, str(ENGINE), 'doctor', '--config', str(config)], env=self.env, cwd=self.root,
                                 capture_output=True, timeout=120, text=True, encoding='utf-8')
            self.assertEqual(doc.returncode, 1, doc.stdout)
            self.assertIn('FAIL plan_dir:', doc.stdout)
            self.assertIn('symlink', doc.stdout)

    def test_unrelated_remote_history_reports_diverged_and_non_fast_forward(self):
        orphan_remote = self.root / 'orphan-remote.git'
        orphan_work = self.root / 'orphan-work'
        self.run_cmd(['git', 'init', '--bare', '-b', 'main', '-q', orphan_remote])
        self.run_cmd(['git', 'init', '-b', 'main', '-q', orphan_work])
        self.git(orphan_work, 'config', 'user.name', 'Test Author')
        self.git(orphan_work, 'config', 'user.email', 'test@example.invalid')
        (orphan_work / 'README.md').write_text('unrelated\n', encoding='utf-8')
        self.git(orphan_work, 'add', 'README.md')
        self.git(orphan_work, 'commit', '-qm', 'unrelated root commit')
        self.git(orphan_work, 'push', '-q', orphan_remote, 'main')
        base = ['--source', self.src, '--destination', self.dst, '--remote', orphan_remote,
                '--branch', 'main', '--scanner', self.scanner]
        self.assertIn('REMOTE: DIVERGED', self.raw(['check'] + base))
        self.assertIn('BLOCKED_NON_FAST_FORWARD',
                      self.raw(['plan', '--operation', 'in', '--plan', self.root / 'orphan-in.json'] + base, expected=66))
        self.assertIn('BLOCKED_NON_FAST_FORWARD',
                      self.raw(['plan', '--operation', 'push', '--plan', self.root / 'orphan-push.json'] + base, expected=66))

    def test_doctor_utf8_settings_and_blocking_markers(self):
        config = self.write_config()
        settings = self.dst / '.claude/settings.json'
        original = settings.read_bytes()
        migration_journal = self.src / '.git/ai-agent-migration-transaction'
        cohort_marker = self.src / '.git/ai-agent-cohort.json'
        try:
            payload = json.loads(original.decode('utf-8'))
            payload['statusLine'] = '狀態 ✓'
            settings.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
            migration_journal.mkdir(mode=0o700)
            cohort_marker.write_text('{}', encoding='utf-8')
            doc = subprocess.run([SH, str(ENGINE), 'doctor', '--config', str(config)], env=self.env, cwd=self.root,
                                 capture_output=True, timeout=120, text=True, encoding='utf-8')
            self.assertIn('OK   settings: read-only sync commands pre-allowed; in/push prompt', doc.stdout)
            self.assertIn('WARN source_state: migration recovery journal present', doc.stdout)
            self.assertIn('WARN source_state: archived coordination marker ai-agent-cohort.json present', doc.stdout)
        finally:
            settings.write_bytes(original)
            if migration_journal.exists():
                remove_tree(migration_journal)
            if cohort_marker.exists():
                cohort_marker.unlink()

    def test_plan_lookup_finds_a_new_plan_among_many_old_ones(self):
        # plan 從不清除：累積的舊檔（in 的檔名排在 push 之前）不能讓剛建立的 plan 找不到（#59）
        config = self.write_config()
        plans = self.root / 'plans'
        plans.mkdir()
        for index in range(1000):
            (plans / ('sync-plan-in-20000101T000000Z-%08x.json' % index)).write_bytes(b'{}')
        for index in range(3):
            (plans / ('sync-plan-push-20000101T000000Z-%08x.json' % index)).write_bytes(b'{}')
        # 讀不了的項目（這裡是同樣命名的目錄，排在最新的位置）只略過，不擋住其他 plan
        (plans / 'sync-plan-push-99991231T235959Z-00000000.json').mkdir()
        self.edit()
        output = self.raw(['plan', '--operation', 'push', '--config', config])
        plan_id = [l for l in output.splitlines() if l.startswith('PLAN_ID: ')][0][len('PLAN_ID: '):]
        self.assertIn('OK: approved commit pushed', self.raw(['push', '--config', config, '--approve', plan_id]))
        self.assertIn('PLAN_NOT_FOUND', self.raw(['push', '--config', config, '--approve', '0' * 64], expected=66))

    def test_unparseable_plan_document_is_labelled(self):
        # 語法錯誤或不是 UTF-8 的 plan 檔與結構錯誤的一樣回 INVALID_PLAN，不是 IO_ERROR（#59）
        self.plan()
        for content in (b'{"created": 1, "plan": ', b'\xff\xfe not text', b''):
            with self.subTest(content=content):
                self.planfile.write_bytes(content)
                token = hashlib.sha256(content).hexdigest()
                before = self.state()
                output = self.raw(['push', '--source', self.src, '--destination', self.dst, '--remote', self.remote,
                                   '--branch', 'main', '--plan', self.planfile, '--scanner', self.scanner,
                                   '--approve', token], expected=65)
                self.assertIn('INVALID_PLAN', output)
                self.assertIn('DIAGNOSTIC: ', output)
                self.assertNotIn('IO_ERROR', output)
                self.assertEqual(before, self.state())

    def test_check_replaces_a_corrupt_cache(self):
        # 損壞的 last-check.json 等同沒有快取：照常探測並覆寫，不需要使用者加 --force（#59）
        config = self.write_config()
        cache = self.root / 'plans/last-check.json'
        cache.parent.mkdir()
        for content in (b'{"checked": ', b'\xff\xfe', b'[]', b'null'):
            with self.subTest(content=content):
                cache.write_bytes(content)
                output = self.raw(['check', '--config', config])
                self.assertIn('REMOTE: UP_TO_DATE', output)
                self.assertNotIn('CHECKED_TODAY', output)
                self.assertEqual(json.loads(cache.read_bytes())['result'], 'UP_TO_DATE')
                self.assertIn('CHECKED_TODAY', self.raw(['check', '--config', config]))

    @unittest.skipIf(WINDOWS, 'the ssh and ssh-keygen stand-ins are POSIX shell scripts')
    def test_doctor_probes_the_port_of_the_remote(self):
        # known_hosts 的查詢與連線探測要用 remote 的 port；沒有 port 時指令不變（#59）
        tools = self.root / 'ssh-tools'
        tools.mkdir()
        log = self.root / 'ssh-calls.log'
        for name in ('ssh', 'ssh-keygen'):
            tool = tools / name
            tool.write_text('#!/bin/sh\nprintf \'%s %s\\n\' ' + name + ' "$*" >> "' + str(log) + '"\nexit 1\n')
            tool.chmod(0o755)
        env = dict(self.env, PATH=str(tools) + os.pathsep + self.env['PATH'])

        def doctor(remote):
            log.write_text('')
            config = self.write_config(remote=remote)
            result = subprocess.run([SH, str(ENGINE), 'doctor', '--config', str(config)], env=env, cwd=self.root,
                                    capture_output=True, timeout=120, text=True)
            return result.stdout, log.read_text().splitlines()

        known = str(self.home / '.ssh/known_hosts')
        options = ('-F /dev/null -o BatchMode=yes -o ConnectTimeout=5 -o StrictHostKeyChecking=yes '
                   '-o UpdateHostKeys=no -o UserKnownHostsFile=' + known)
        output, calls = doctor('ssh://git@example.test:2222/owner/repo.git')
        self.assertEqual(calls, ['ssh-keygen -F [example.test]:2222 -f ' + known,
                                 'ssh ' + options + ' -p 2222 -T git@example.test'])
        self.assertIn('FAIL known_hosts: [example.test]:2222 missing', output)
        self.assertIn('ssh-keyscan -p 2222 example.test >> ~/.ssh/known_hosts', output)
        for remote in ('ssh://git@example.test/owner/repo.git', 'git@example.test:owner/repo.git',
                       'ssh://git@example.test:22/owner/repo.git'):
            with self.subTest(remote=remote):
                output, calls = doctor(remote)
                self.assertEqual(calls, ['ssh-keygen -F example.test -f ' + known,
                                         'ssh ' + options + ' -T git@example.test'])
                self.assertIn('FAIL known_hosts: example.test missing', output)
                self.assertIn('ssh-keyscan example.test >> ~/.ssh/known_hosts', output)
        output, calls = doctor('ssh://git@example.test:99999/owner/repo.git')
        self.assertEqual(calls, [])
        self.assertIn('FAIL remote: ssh://git@example.test:99999/owner/repo.git has an invalid port', output)

    def auto_plan(self, config):
        output = self.raw(['plan', '--operation', 'in', '--config', config])
        lines = output.splitlines()
        return (Path([l for l in lines if l.startswith('PLAN_FILE: ')][0][len('PLAN_FILE: '):]),
                [l for l in lines if l.startswith('PLAN_ID: ')][0][len('PLAN_ID: '):])

    def test_auto_in_shared_text_only(self):
        config = self.write_config(auto_in=True)
        self.incoming()
        plan_file, plan_id = self.auto_plan(config)
        self.assertIn('AUTO_IN', self.raw(['in', '--config', config, '--plan', plan_file]))
        self.assertIn('Incoming shared edit.', (self.dst / '.codex/AGENTS.md').read_text(encoding='utf-8'))
        # 腳本變更不得自動套用：回報 PENDING_APPROVAL 與 PLAN_ID，狀態不變；明確核准後才套用。
        self.incoming('\n# incoming script comment\n', path='.chezmoitemplates/ai/shared/scripts/sync.sh')
        plan_file, plan_id = self.auto_plan(config)
        before = self.state()
        output = self.raw(['in', '--config', config, '--plan', plan_file], expected=77)
        self.assertIn('PENDING_APPROVAL', output)
        self.assertIn('PLAN_ID: ' + plan_id, output)
        self.assertEqual(before, self.state())
        self.assertFalse((self.src / '.git/ai-agent-sync.lock').exists())
        self.raw(['in', '--config', config, '--approve', plan_id])
        self.assertIn('incoming script comment', (self.dst / '.config/ai-agent/bin/sync.sh').read_text(encoding='utf-8'))
        # 沒有 auto_in 時，缺 --approve 仍是用法錯誤；push 永遠沒有自動模式。
        config = self.write_config()
        self.incoming('\nThird incoming edit.\n')
        plan_file, plan_id = self.auto_plan(config)
        self.raw(['in', '--config', config, '--plan', plan_file], expected=64)
        config = self.write_config(auto_in=True)
        self.raw(['push', '--config', config, '--plan', plan_file], expected=64)

    def test_scp_style_remote_is_normalized(self):
        module, engine = self.engine_instance()
        self.assertEqual(engine.remote_url('git@github.com:user/repo.git'), 'ssh://git@github.com/user/repo.git')
        self.assertEqual(engine.remote_url('ssh://git@github.com/user/repo.git'), 'ssh://git@github.com/user/repo.git')
        for bad in ('git@github.com:/abs/path', 'user@host:a:b', 'http://github.com/user/repo.git', 'github.com:user/repo'):
            with self.assertRaises(module.Block):
                engine.remote_url(bad)

    def test_remote_identity_and_git_environment_have_one_definition(self):
        # check 的快取用 remote_identity 比對，plan 記錄的是 Engine.remote_url：兩者必須是同一個正規化（#61）
        module, engine = self.engine_instance()
        for value in ('git@github.com:user/repo.git', 'ssh://git@github.com/user/repo.git',
                      'ssh://git@example.test:2222/user/repo.git', 'https://example.test/user/repo.git',
                      str(self.remote)):
            with self.subTest(value=value):
                self.assertEqual(module.remote_identity(value), module.digest(engine.remote_url(value).encode()))
        # 隔離的 Git 環境只有一份：唯讀的呼叫多一個 GIT_OPTIONAL_LOCKS，其餘與引擎自己的環境相同
        pinned = dict(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL='/dev/null', GIT_NO_REPLACE_OBJECTS='1',
                      GIT_NO_LAZY_FETCH='1', GIT_ALLOW_PROTOCOL='', GIT_PROTOCOL_FROM_USER='0', GIT_TERMINAL_PROMPT='0')
        base = module.git_environment(self.home, 'PATH-VALUE')
        self.assertEqual(base, dict(API.child_environment(self.home, 'PATH-VALUE'), **pinned))
        self.assertEqual(module.git_environment(self.home, 'PATH-VALUE', read_only=True),
                         dict(base, GIT_OPTIONAL_LOCKS='0'))
        self.assertEqual(engine.env, module.git_environment(engine.tmp / 'home', os.environ.get('PATH', os.defpath)))

    def test_message_and_identity_taken_from_plan(self):
        config = self.write_config()
        self.edit()
        output = self.raw(['plan', '--operation', 'push', '--config', config, '--message', 'feat: fixture message'])
        plan_id = [l for l in output.splitlines() if l.startswith('PLAN_ID: ')][0][len('PLAN_ID: '):]
        # 不重複帶 --message 也能執行；帶了不同訊息才算不同 plan。
        self.raw(['push', '--config', config, '--approve', plan_id, '--message', 'other'], expected=68)
        self.raw(['push', '--config', config, '--approve', plan_id])
        self.assertEqual(self.git(self.src, 'log', '-1', '--format=%s'), 'feat: fixture message')
        self.assertEqual(self.git(self.src, 'log', '-1', '--format=%an'), 'Fixture')

    def test_writer_role(self):
        config = self.write_config(writer='claude')
        self.assertIn('NOT_WRITER', self.raw(['in', '--config', config, '--agent', 'codex', '--approve', '0' * 64], expected=77))
        self.assertIn('NOT_WRITER', self.raw(['push', '--config', config, '--agent', 'codex', '--approve', '0' * 64], expected=77))
        self.raw(['status', '--config', config, '--agent', 'codex'])
        self.raw(['check', '--config', config, '--agent', 'codex'])
        self.raw(['plan', '--operation', 'in', '--config', config, '--agent', 'codex'])
        self.incoming()
        plan_file, plan_id = self.auto_plan(config)
        self.raw(['in', '--config', config, '--agent', 'claude', '--approve', plan_id])
        self.incoming('\nSecond incoming edit.\n')
        plan_file, plan_id = self.auto_plan(config)
        self.raw(['in', '--config', config, '--approve', plan_id])  # 無 --agent 的人工呼叫不受角色限制
        # 清單：兩個 agent 都可；none：帶 --agent 一律拒絕、人工仍可；any／省略：不檢查；無效值：78。
        self.incoming('\nThird incoming edit.\n')
        config = self.write_config(writer=['claude', 'codex'])
        plan_file, plan_id = self.auto_plan(config)
        self.raw(['in', '--config', config, '--agent', 'codex', '--approve', plan_id])
        self.incoming('\nFourth incoming edit.\n')
        config = self.write_config(writer='none')
        plan_file, plan_id = self.auto_plan(config)
        for agent in ('claude', 'codex'):
            self.assertIn('NOT_WRITER', self.raw(['in', '--config', config, '--agent', agent, '--approve', plan_id], expected=77))
        self.raw(['in', '--config', config, '--approve', plan_id])
        self.incoming('\nFifth incoming edit.\n')
        config = self.write_config(writer='any')
        plan_file, plan_id = self.auto_plan(config)
        self.raw(['in', '--config', config, '--agent', 'codex', '--approve', plan_id])
        for bad in (['claude', 'claude'], ['gemini'], [], 'all'):
            self.raw(['status', '--config', self.write_config(writer=bad)], expected=78)
        self.assertEqual(API.load_config(str(self.write_config(writer=['claude', 'codex'])))['writer'], ['claude', 'codex'])

    # ---- 第三個產品 agy（#50 第一階段）：角色、profile 子集檢查與完整 push/in 迴圈 ----

    def populate_agy_fixture(self, root):
        """在夾具 source 補上 agy 的 adapter 與包裝檔（不動公版範本）。"""
        adapter = root / '.chezmoitemplates/ai/adapters/agy.md'
        adapter.write_bytes(b'\n## Antigravity\n\nFixture adapter for agy.\n')
        rules = root / 'dot_gemini/GEMINI.md.tmpl'
        rules.parent.mkdir(parents=True, exist_ok=True)
        rules.write_bytes(API.wrapper('dot_gemini/GEMINI.md.tmpl'))
        skills = API.source_skills(root, 'claude-codex')
        for skill in skills:
            rel = 'dot_gemini/skills/%s/SKILL.md.tmpl' % skill
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(API.wrapper(rel))
        return skills

    def test_agy_writer_role_and_not_writer(self):
        config = self.write_config(writer='claude')
        self.assertIn('NOT_WRITER', self.raw(['push', '--config', config, '--agent', 'agy', '--approve', '0' * 64], expected=77))
        self.assertIn('NOT_WRITER', self.raw(['in', '--config', config, '--agent', 'agy', '--approve', '0' * 64], expected=77))
        self.raw(['status', '--config', config, '--agent', 'agy'])
        self.raw(['check', '--config', config, '--agent', 'agy'])
        self.raw(['plan', '--operation', 'in', '--config', config, '--agent', 'agy'])
        # writer 接受單一 "agy" 或含 "agy" 的清單
        self.incoming()
        config = self.write_config(writer=['claude', 'agy'])
        _, plan_id = self.auto_plan(config)
        self.raw(['in', '--config', config, '--agent', 'agy', '--approve', plan_id])
        self.incoming('\nAgy writer edit.\n')
        config = self.write_config(writer='agy')
        _, plan_id = self.auto_plan(config)
        self.assertIn('NOT_WRITER', self.raw(['push', '--config', config, '--agent', 'claude', '--approve', plan_id], expected=77))
        self.raw(['in', '--config', config, '--agent', 'agy', '--approve', plan_id])

    def test_repository_profile_subset_and_agy_home_isolation(self):
        # profile 的產品不是 repository_profile 的子集時，status 與 plan 都要拒絕
        for profile, repo_profile in (('agy', 'claude-codex'), ('claude-agy', 'claude-codex'), ('codex-agy', 'claude-codex')):
            self.assertIn('USAGE: invalid repository profile',
                          self.raw(['status', '--source', self.src, '--destination', self.dst, '--scanner', self.scanner,
                                    '--profile', profile, '--repository-profile', repo_profile], expected=64))
            self.planfile.unlink(missing_ok=True)
            out = self.call('plan', 65, ['--operation', 'in', '--profile', profile, '--repository-profile', repo_profile])
            self.assertIn(b'INVALID_REPOSITORY_PROFILE', out)
        # 補上 agy 檔案並部署，確認 agy-only profile 不會檢查 Claude/Codex 的環境變數與 AGENTS.override.md
        self.populate_agy_fixture(self.src)
        self.git(self.src, 'add', '.')
        self.git(self.src, 'commit', '-qm', 'fixture add agy')
        self.git(self.src, 'push', str(self.remote), 'main')
        self.apply()
        override = self.dst / '.codex/AGENTS.override.md'
        override.write_text('codex override present\n', encoding='utf-8')
        env = dict(self.env, CODEX_HOME=str(self.root / 'other-codex'), CLAUDE_CONFIG_DIR=str(self.root / 'other-claude'))
        for cmd in (
            [SH, str(ENGINE), 'status', '--source', str(self.src), '--destination', str(self.dst),
             '--scanner', str(self.scanner), '--profile', 'agy', '--repository-profile', 'claude-codex-agy'],
            [SH, str(ENGINE), 'plan', '--operation', 'in', '--source', str(self.src), '--destination', str(self.dst),
             '--remote', str(self.remote), '--branch', 'main', '--plan', str(self.root / 'agy-plan.json'),
             '--scanner', str(self.scanner), '--profile', 'agy', '--repository-profile', 'claude-codex-agy'],
        ):
            run = subprocess.run(cmd, env=env, cwd=self.root, capture_output=True, timeout=120, text=True)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        # claude-agy 檢查 CLAUDE_CONFIG_DIR 但不檢查 CODEX_HOME 與 AGENTS.override.md
        run = subprocess.run([SH, str(ENGINE), 'status', '--source', str(self.src), '--destination', str(self.dst),
                              '--scanner', str(self.scanner), '--profile', 'claude-agy', '--repository-profile', 'claude-codex-agy'],
                             env=env, cwd=self.root, capture_output=True, timeout=120, text=True)
        self.assertEqual(run.returncode, 65)
        self.assertIn('UNSUPPORTED_HOME: custom CLAUDE_CONFIG_DIR', run.stdout)
        env_no_claude = dict(self.env, CODEX_HOME=str(self.root / 'other-codex'))
        run = subprocess.run([SH, str(ENGINE), 'status', '--source', str(self.src), '--destination', str(self.dst),
                              '--scanner', str(self.scanner), '--profile', 'claude-agy', '--repository-profile', 'claude-codex-agy'],
                             env=env_no_claude, cwd=self.root, capture_output=True, timeout=120, text=True)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_agy_full_loop_push_and_incoming_on_second_clone(self):
        skills = self.populate_agy_fixture(self.src)
        self.git(self.src, 'add', '.')
        self.git(self.src, 'commit', '-qm', 'fixture add agy baseline')
        self.git(self.src, 'push', str(self.remote), 'main')
        self.apply()
        # 準備第二份 clone 與對應的部署目錄，從同一份 baseline 起步
        clone_src, clone_dst = self.root / 'clone-src', self.root / 'clone-dst'
        clone_dst.mkdir()
        self.git(self.root, 'clone', '-b', 'main', str(self.remote), str(clone_src))
        clone_cfg = self.root / 'clone-chezmoi.toml'
        clone_cfg.write_text('umask = 0o022\n', encoding='utf-8')
        self.run_cmd(['chezmoi', '--config', clone_cfg, '--source', clone_src, '--destination', clone_dst,
                      '--cache', self.root / 'clone-cache', '--persistent-state', self.root / 'clone-state.db',
                      '--no-tty', 'apply', '--force'])
        profile_args = ['--profile', 'claude-codex-agy']
        self.assertIn('NO_CHANGES', self.raw(['status', '--source', self.src, '--destination', self.dst,
                                              '--scanner', self.scanner, *profile_args]))
        # 同時修改共用規則、agy adapter 與其中一個 skill，在第一台機器 status -> plan push -> push
        self.edit('\nShared edit for three products.\n')
        agy_adapter = self.src / '.chezmoitemplates/ai/adapters/agy.md'
        agy_adapter.write_bytes(agy_adapter.read_bytes() + b'\nAdapter edit for agy.\n')
        sample_skill = self.src / '.chezmoitemplates/ai/shared/skills/sample-alpha/SKILL.md'
        sample_skill.write_bytes(sample_skill.read_bytes() + b'\nSkill edit for agy.\n')
        drift_out = self.raw(['status', '--source', self.src, '--destination', self.dst,
                              '--scanner', self.scanner, *profile_args], expected=2)
        self.assertIn('TARGET: .gemini/GEMINI.md changed', drift_out)
        self.assertIn('TARGET: .gemini/skills/sample-alpha/SKILL.md changed', drift_out)
        push_plan = self.root / 'agy-push-plan.json'
        self.run_cmd([SH, ENGINE, 'plan', '--operation', 'push', '--source', self.src, '--destination', self.dst,
                      '--remote', self.remote, '--branch', 'main', '--plan', push_plan, '--scanner', self.scanner,
                      '--author-name', 'Fixture', '--author-email', 'fixture@example.test', *profile_args])
        push_id = hashlib.sha256(push_plan.read_bytes()).hexdigest()
        self.run_cmd([SH, ENGINE, 'push', '--source', self.src, '--destination', self.dst,
                      '--remote', self.remote, '--branch', 'main', '--plan', push_plan, '--scanner', self.scanner,
                      '--author-name', 'Fixture', '--author-email', 'fixture@example.test', '--approve', push_id,
                      *profile_args])
        self.assertIn('NO_CHANGES', self.raw(['status', '--source', self.src, '--destination', self.dst,
                                              '--scanner', self.scanner, *profile_args]))
        # 在第二份 clone 跑 plan --operation in -> in -> status (NO_CHANGES)，逐位元組比對 .gemini/ 輸出
        in_plan = self.root / 'agy-in-plan.json'
        self.run_cmd([SH, ENGINE, 'plan', '--operation', 'in', '--source', clone_src, '--destination', clone_dst,
                      '--remote', self.remote, '--branch', 'main', '--plan', in_plan, '--scanner', self.scanner,
                      *profile_args])
        in_id = hashlib.sha256(in_plan.read_bytes()).hexdigest()
        self.run_cmd([SH, ENGINE, 'in', '--source', clone_src, '--destination', clone_dst,
                      '--remote', self.remote, '--branch', 'main', '--plan', in_plan, '--scanner', self.scanner,
                      '--approve', in_id, *profile_args])
        self.assertIn('NO_CHANGES', self.raw(['status', '--source', clone_src, '--destination', clone_dst,
                                              '--scanner', self.scanner, *profile_args]))
        expected_gemini = (API.BANNER + API.decode_shared((self.src / REL).read_bytes()) + b'\n'
                           + API.decode_shared(agy_adapter.read_bytes()))
        self.assertEqual((self.dst / '.gemini/GEMINI.md').read_bytes(), expected_gemini)
        self.assertEqual((clone_dst / '.gemini/GEMINI.md').read_bytes(), expected_gemini)
        for skill in skills:
            expected_skill = API.decode_shared(
                (self.src / ('.chezmoitemplates/ai/shared/skills/%s/SKILL.md' % skill)).read_bytes())
            self.assertEqual((self.dst / ('.gemini/skills/%s/SKILL.md' % skill)).read_bytes(), expected_skill)
            self.assertEqual((clone_dst / ('.gemini/skills/%s/SKILL.md' % skill)).read_bytes(), expected_skill)
        # adapters/agy.md 屬於共用純文字，第二台機器開 auto_in 可以不帶 --approve 自動套用
        agy_adapter.write_bytes(agy_adapter.read_bytes() + b'\nAuto-in agy adapter edit.\n')
        auto_push_plan = self.root / 'agy-auto-push.json'
        self.run_cmd([SH, ENGINE, 'plan', '--operation', 'push', '--source', self.src, '--destination', self.dst,
                      '--remote', self.remote, '--branch', 'main', '--plan', auto_push_plan, '--scanner', self.scanner,
                      '--author-name', 'Fixture', '--author-email', 'fixture@example.test', *profile_args])
        self.run_cmd([SH, ENGINE, 'push', '--source', self.src, '--destination', self.dst,
                      '--remote', self.remote, '--branch', 'main', '--plan', auto_push_plan, '--scanner', self.scanner,
                      '--author-name', 'Fixture', '--author-email', 'fixture@example.test',
                      '--approve', hashlib.sha256(auto_push_plan.read_bytes()).hexdigest(), *profile_args])
        clone_config = self.root / 'clone-sync.local.json'
        clone_config.write_text(json.dumps(dict(
            source=str(clone_src), destination=str(clone_dst), remote=str(self.remote), branch='main',
            profile='claude-codex-agy', plan_dir=str(self.root / 'clone-plans'), scanner=str(self.scanner),
            auto_in=True,
        )), encoding='utf-8')
        API.protect(clone_config)
        auto_plan_file, _ = self.auto_plan(clone_config)
        self.assertIn('AUTO_IN', self.raw(['in', '--config', clone_config, '--plan', auto_plan_file]))
        self.assertEqual((clone_dst / '.gemini/GEMINI.md').read_bytes(), (self.dst / '.gemini/GEMINI.md').read_bytes())
        # agy 孤兒包裝檔（沒有對應 skill）必須被拒絕
        orphan = self.src / 'dot_gemini/skills/orphan-agy/SKILL.md.tmpl'
        orphan.parent.mkdir(parents=True)
        orphan.write_bytes(API.wrapper('dot_gemini/skills/orphan-agy/SKILL.md.tmpl'))
        self.assertIn('INVALID_LAYOUT', self.raw(['status', '--source', self.src, '--destination', self.dst,
                                                  '--scanner', self.scanner, *profile_args], expected=65))
        shutil.rmtree(orphan.parent)
        # 缺少 agy 包裝檔的新 skill 也要被拒絕
        self.add_skill(self.src, 'sample-agy-missing')
        self.assertIn('BLOCKED_LAYOUT', self.raw(['plan', '--operation', 'push', '--source', self.src,
                                                  '--destination', self.dst, '--remote', self.remote, '--branch', 'main',
                                                  '--plan', self.root / 'missing-wrapper-plan.json',
                                                  '--scanner', self.scanner, *profile_args], expected=65))
        self.remove_skill(self.src, 'sample-agy-missing')

    # ---- 快照的產品集合（snapshot_profile）：擴充允許、縮減與半套拒絕、無 agy 行為 ----

    def snapshot_roots(self, *pairs):
        out = {}
        for label, root in pairs:
            for p in root.rglob('*'):
                if p.is_file():
                    out[label + '/' + p.relative_to(root).as_posix()] = (p.read_bytes(), p.stat().st_mode)
        return out

    def remove_agy_sources(self, root):
        adapter = root / '.chezmoitemplates/ai/adapters/agy.md'
        if adapter.exists():
            adapter.unlink()
        if (root / 'dot_gemini').exists():
            shutil.rmtree(root / 'dot_gemini')

    def test_snapshot_product_expansion_push_and_incoming(self):
        # 第二份 clone 停在還沒有 agy 的 claude-codex HEAD 與部署目標
        clone_src, clone_dst = self.root / 'expand-clone-src', self.root / 'expand-clone-dst'
        clone_dst.mkdir()
        self.git(self.root, 'clone', '-b', 'main', str(self.remote), str(clone_src))
        clone_cfg = self.root / 'expand-clone-chezmoi.toml'
        clone_cfg.write_text('umask = 0o022\n', encoding='utf-8')
        self.run_cmd(['chezmoi', '--config', clone_cfg, '--source', clone_src, '--destination', clone_dst,
                      '--cache', self.root / 'expand-clone-cache',
                      '--persistent-state', self.root / 'expand-clone-state.db',
                      '--no-tty', 'apply', '--force'])
        self.assertFalse((clone_dst / '.gemini').exists())
        # 第一台：HEAD 沒有 agy，工作目錄加上 agy；plan push 與 push 成功，並列出新來源與 .gemini 目標
        skills = self.populate_agy_fixture(self.src)
        push_plan = self.root / 'expand-push-plan.json'
        push_out = self.run_cmd([SH, ENGINE, 'plan', '--operation', 'push',
                                 '--source', self.src, '--destination', self.dst,
                                 '--remote', self.remote, '--branch', 'main',
                                 '--profile', 'claude-codex-agy', '--plan', push_plan, '--scanner', self.scanner,
                                 '--author-name', 'Fixture', '--author-email', 'fixture@example.test'])
        self.assertIn(b'SOURCE: .chezmoitemplates/ai/adapters/agy.md before=absent', push_out)
        self.assertIn(b'SOURCE: dot_gemini/GEMINI.md.tmpl before=absent', push_out)
        self.assertIn(b'TARGET: .gemini/GEMINI.md ', push_out)
        self.assertIn(b' created', push_out)
        for skill in skills:
            self.assertIn(('SOURCE: dot_gemini/skills/%s/SKILL.md.tmpl before=absent' % skill).encode(), push_out)
            self.assertIn(('TARGET: .gemini/skills/%s/SKILL.md ' % skill).encode(), push_out)
        push_id = hashlib.sha256(push_plan.read_bytes()).hexdigest()
        self.run_cmd([SH, ENGINE, 'push', '--source', self.src, '--destination', self.dst,
                      '--remote', self.remote, '--branch', 'main',
                      '--profile', 'claude-codex-agy', '--plan', push_plan, '--scanner', self.scanner,
                      '--author-name', 'Fixture', '--author-email', 'fixture@example.test', '--approve', push_id])
        self.assertIn('NO_CHANGES', self.raw(['status', '--source', self.src, '--destination', self.dst,
                                              '--profile', 'claude-codex-agy', '--scanner', self.scanner]))
        # 第二台以 claude-codex-agy 接收該 commit，並產生相同的 .gemini 目標
        in_plan = self.root / 'expand-in-plan.json'
        in_out = self.run_cmd([SH, ENGINE, 'plan', '--operation', 'in',
                               '--source', clone_src, '--destination', clone_dst,
                               '--remote', self.remote, '--branch', 'main',
                               '--profile', 'claude-codex-agy', '--plan', in_plan, '--scanner', self.scanner])
        self.assertIn(b'SOURCE: .chezmoitemplates/ai/adapters/agy.md before=absent', in_out)
        self.assertIn(b'TARGET: .gemini/GEMINI.md ', in_out)
        in_id = hashlib.sha256(in_plan.read_bytes()).hexdigest()
        self.run_cmd([SH, ENGINE, 'in', '--source', clone_src, '--destination', clone_dst,
                      '--remote', self.remote, '--branch', 'main',
                      '--profile', 'claude-codex-agy', '--plan', in_plan, '--scanner', self.scanner,
                      '--approve', in_id])
        self.assertIn('NO_CHANGES', self.raw(['status', '--source', clone_src, '--destination', clone_dst,
                                              '--profile', 'claude-codex-agy', '--scanner', self.scanner]))
        self.assertEqual((clone_dst / '.gemini/GEMINI.md').read_bytes(), (self.dst / '.gemini/GEMINI.md').read_bytes())
        for skill in skills:
            self.assertEqual((clone_dst / ('.gemini/skills/%s/SKILL.md' % skill)).read_bytes(),
                             (self.dst / ('.gemini/skills/%s/SKILL.md' % skill)).read_bytes())

    def test_snapshot_product_shrinking_and_local_removal_refused(self):
        self.populate_agy_fixture(self.src)
        self.git(self.src, 'add', '.')
        self.git(self.src, 'commit', '-qm', 'fixture add agy')
        self.git(self.src, 'push', str(self.remote), 'main')
        self.apply()
        # 第二台機器：profile=claude-codex、repository_profile=claude-codex-agy，沒有 .gemini 目標
        narrow_src, narrow_dst = self.root / 'narrow-src', self.root / 'narrow-dst'
        narrow_dst.mkdir()
        self.git(self.root, 'clone', '-b', 'main', str(self.remote), str(narrow_src))
        narrow_cfg = self.root / 'narrow-chezmoi.toml'
        narrow_cfg.write_text('umask = 0o022\n', encoding='utf-8')
        self.run_cmd(['chezmoi', '--config', narrow_cfg, '--source', narrow_src, '--destination', narrow_dst,
                      '--cache', self.root / 'narrow-cache', '--persistent-state', self.root / 'narrow-state.db',
                      '--no-tty', 'apply', '--force'])
        shutil.rmtree(narrow_dst / '.gemini')
        self.assertIn('NO_CHANGES', self.raw(['status', '--source', narrow_src, '--destination', narrow_dst,
                                              '--profile', 'claude-codex', '--repository-profile', 'claude-codex-agy',
                                              '--scanner', self.scanner]))
        # 本機工作目錄拿掉整個 agy 產品時（HEAD 仍有 agy），push 必須拒絕且不動任何檔案
        self.remove_agy_sources(self.src)
        before_local = self.state()
        local_plan = self.root / 'local-remove-plan.json'
        out = self.run_cmd([SH, ENGINE, 'plan', '--operation', 'push',
                            '--source', self.src, '--destination', self.dst,
                            '--remote', self.remote, '--branch', 'main',
                            '--profile', 'claude-codex-agy', '--plan', local_plan, '--scanner', self.scanner,
                            '--author-name', 'Fixture', '--author-email', 'fixture@example.test'], expected=65)
        self.assertIn(b'BLOCKED_LAYOUT', out)
        self.assertFalse(local_plan.exists())
        self.assertEqual(before_local, self.state())
        self.populate_agy_fixture(self.src)
        # 遠端新增一個移除全部 agy 來源的 commit：兩種 profile 設定都要拒絕（BLOCKED_LAYOUT），且不動狀態
        self.publish_from_other(self.remove_agy_sources, 'fixture drop agy')
        before_full = self.state()
        full_plan = self.root / 'shrink-full-plan.json'
        out_full = self.run_cmd([SH, ENGINE, 'plan', '--operation', 'in',
                                 '--source', self.src, '--destination', self.dst,
                                 '--remote', self.remote, '--branch', 'main',
                                 '--profile', 'claude-codex-agy', '--plan', full_plan, '--scanner', self.scanner],
                                expected=65)
        self.assertIn(b'BLOCKED_LAYOUT', out_full)
        self.assertFalse(full_plan.exists())
        self.assertEqual(before_full, self.state())
        before_narrow = self.snapshot_roots(('source', narrow_src), ('destination', narrow_dst), ('remote', self.remote))
        narrow_plan = self.root / 'shrink-narrow-plan.json'
        out_narrow = self.run_cmd([SH, ENGINE, 'plan', '--operation', 'in',
                                   '--source', narrow_src, '--destination', narrow_dst,
                                   '--remote', self.remote, '--branch', 'main',
                                   '--profile', 'claude-codex', '--repository-profile', 'claude-codex-agy',
                                   '--plan', narrow_plan, '--scanner', self.scanner], expected=65)
        self.assertIn(b'BLOCKED_LAYOUT', out_narrow)
        self.assertFalse(narrow_plan.exists())
        self.assertEqual(before_narrow,
                         self.snapshot_roots(('source', narrow_src), ('destination', narrow_dst), ('remote', self.remote)))

    def test_snapshot_partial_product_refused_in_working_tree_and_commit(self):
        # 工作目錄只有 adapters/agy.md、沒有 dot_gemini/GEMINI.md.tmpl：BLOCKED_LAYOUT
        adapter = self.src / '.chezmoitemplates/ai/adapters/agy.md'
        adapter.write_bytes(b'\n## Antigravity\n\nPartial fixture adapter.\n')
        before_wt = self.state()
        for extra in (['--profile', 'claude-codex-agy'],
                      ['--profile', 'claude-codex', '--repository-profile', 'claude-codex-agy']):
            plan = self.root / ('partial-wt-%d.json' % len(extra))
            out = self.run_cmd([SH, ENGINE, 'plan', '--operation', 'push',
                                '--source', self.src, '--destination', self.dst,
                                '--remote', self.remote, '--branch', 'main',
                                '--plan', plan, '--scanner', self.scanner,
                                '--author-name', 'Fixture', '--author-email', 'fixture@example.test', *extra],
                               expected=65)
            self.assertIn(b'BLOCKED_LAYOUT', out)
            self.assertFalse(plan.exists())
        self.assertEqual(before_wt, self.state())
        adapter.unlink()
        # 遠端 commit 只有 adapters/agy.md、沒有 dot_gemini/GEMINI.md.tmpl：BLOCKED_LAYOUT
        def add_partial(root):
            (root / '.chezmoitemplates/ai/adapters/agy.md').write_bytes(b'\n## Antigravity\n\nPartial commit.\n')
        self.publish_from_other(add_partial, 'fixture partial agy')
        before_commit = self.state()
        for extra in (['--profile', 'claude-codex-agy'],
                      ['--profile', 'claude-codex', '--repository-profile', 'claude-codex-agy']):
            plan = self.root / ('partial-commit-%d.json' % len(extra))
            out = self.run_cmd([SH, ENGINE, 'plan', '--operation', 'in',
                                '--source', self.src, '--destination', self.dst,
                                '--remote', self.remote, '--branch', 'main',
                                '--plan', plan, '--scanner', self.scanner, *extra], expected=65)
            self.assertIn(b'BLOCKED_LAYOUT', out)
            self.assertFalse(plan.exists())
        self.assertEqual(before_commit, self.state())

    def make_claude_only_repo(self, prefix='claude-only'):
        """建立只含 Claude 產品的乾淨 repo、遠端與部署目標，供無 agy 與 Codex 擴充測試共用。"""
        c_src = self.root / (prefix + '-src')
        c_dst = self.root / (prefix + '-dst')
        c_remote = self.root / (prefix + '.git')
        c_src.mkdir()
        c_dst.mkdir()
        for rel in API.mapping('claude')[0]:
            dest = c_src / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / 'examples/chezmoi' / rel, dest)
        self.git(c_src, 'init', '-b', 'main')
        self.git(c_src, 'add', '.')
        self.git(c_src, 'commit', '-qm', 'claude-only baseline')
        self.git(self.root, 'init', '--bare', str(c_remote))
        self.git(c_src, 'push', str(c_remote), 'main')
        c_cfg = self.root / (prefix + '-cm.toml')
        c_cfg.write_text('umask = 0o022\n', encoding='utf-8')
        self.run_cmd(['chezmoi', '--config', c_cfg, '--source', c_src, '--destination', c_dst,
                      '--cache', self.root / (prefix + '-cache'),
                      '--persistent-state', self.root / (prefix + '-state.db'),
                      '--no-tty', 'apply', '--force'])
        return c_src, c_dst, c_remote

    def test_claude_codex_without_agy_missing_codex_snapshots_refused(self):
        # 遠端 commit 拿掉全部 Codex 來源（profile 與 repository_profile 皆為預設 claude-codex）：
        # 與 29f3563 相同，回傳 BLOCKED_LAYOUT（exit 65）且不動狀態
        def remove_codex(root):
            (root / '.chezmoitemplates/ai/adapters/codex.md').unlink()
            shutil.rmtree(root / 'dot_codex')
            shutil.rmtree(root / 'dot_agents')
        self.publish_from_other(remove_codex, 'fixture drop codex')
        before = self.state()
        out = self.call('plan', 65, ['--operation', 'in'])
        self.assertIn(b'BLOCKED_LAYOUT', out)
        self.assertFalse(self.planfile.exists())
        self.assertEqual(before, self.state())
        # HEAD 與工作目錄都缺少全部 Codex 來源（claude-only repo，以 claude-codex 執行）：
        # 同樣拒絕（BLOCKED_LAYOUT，exit 65；29f3563 在 state() 階段因缺檔回 IO_ERROR，exit 70）
        c_src, c_dst, c_remote = self.make_claude_only_repo()
        before_c = self.snapshot_roots(('source', c_src), ('destination', c_dst), ('remote', c_remote))
        for op in ('in', 'push'):
            plan = self.root / ('claude-only-%s.json' % op)
            out_c = self.run_cmd([SH, ENGINE, 'plan', '--operation', op,
                                  '--source', c_src, '--destination', c_dst,
                                  '--remote', c_remote, '--branch', 'main',
                                  '--profile', 'claude-codex', '--plan', plan, '--scanner', self.scanner,
                                  '--author-name', 'Fixture', '--author-email', 'fixture@example.test'], expected=65)
            self.assertIn(b'BLOCKED_LAYOUT', out_c)
            self.assertFalse(plan.exists())
        self.assertEqual(before_c, self.snapshot_roots(('source', c_src), ('destination', c_dst), ('remote', c_remote)))

    def test_claude_only_codex_expansion_push_and_incoming(self):
        # 產品集合規則適用於所有產品：Claude-only 來源加入完整 Codex 產品後，可直接以 push 發布並由第二台接收
        c_src, c_dst, c_remote = self.make_claude_only_repo('codex-expand')
        before_dst = self.snapshot_roots(('destination', c_dst))
        # 在 push 前從同一個遠端建立第二份 clone（仍在 Claude-only）
        clone_src, clone_dst = self.root / 'codex-expand-clone-src', self.root / 'codex-expand-clone-dst'
        clone_dst.mkdir()
        self.git(self.root, 'clone', '-b', 'main', str(c_remote), str(clone_src))
        clone_cfg = self.root / 'codex-expand-clone-cm.toml'
        clone_cfg.write_text('umask = 0o022\n', encoding='utf-8')
        self.run_cmd(['chezmoi', '--config', clone_cfg, '--source', clone_src, '--destination', clone_dst,
                      '--cache', self.root / 'codex-expand-clone-cache',
                      '--persistent-state', self.root / 'codex-expand-clone-state.db',
                      '--no-tty', 'apply', '--force'])
        self.assertFalse((clone_dst / '.codex').exists())
        self.assertFalse((clone_dst / '.agents').exists())
        # 在工作目錄加入完整 Codex 產品（不 commit）
        codex_sources = [p for p in API.mapping('claude-codex')[0] if p not in API.mapping('claude')[0]]
        for rel in codex_sources:
            dest = c_src / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / 'examples/chezmoi' / rel, dest)
        # status（--profile claude-codex）回報未 commit 的 Codex 來源與缺少的 Codex 目標（DRIFT，exit 2）
        status_out = self.raw(['status', '--source', c_src, '--destination', c_dst,
                               '--profile', 'claude-codex', '--scanner', self.scanner], expected=2)
        self.assertEqual(status_out.splitlines(), [
            'SOURCE: .chezmoitemplates/ai/adapters/codex.md staged=clean working=changed',
            'SOURCE: dot_codex/AGENTS.md.tmpl staged=clean working=changed',
            'SOURCE: dot_agents/skills/dotfiles-sync/SKILL.md.tmpl staged=clean working=changed',
            'TARGET: .codex/AGENTS.md missing',
            'TARGET: .agents/skills/dotfiles-sync/SKILL.md missing',
            'DRIFT: generated files differ; no changes applied',
        ])
        # plan --operation push 與 push 發布擴充並部署 Codex 目標
        push_plan = self.root / 'codex-expand-push.json'
        push_out = self.run_cmd([SH, ENGINE, 'plan', '--operation', 'push',
                                 '--source', c_src, '--destination', c_dst,
                                 '--remote', c_remote, '--branch', 'main',
                                 '--profile', 'claude-codex', '--plan', push_plan, '--scanner', self.scanner,
                                 '--author-name', 'Fixture', '--author-email', 'fixture@example.test'])
        for rel in codex_sources:
            self.assertIn(('SOURCE: %s before=absent' % rel).encode(), push_out)
        self.assertIn(b'TARGET: .codex/AGENTS.md sha256=', push_out)
        self.assertIn(b'TARGET: .agents/skills/dotfiles-sync/SKILL.md sha256=', push_out)
        self.assertEqual(push_out.count(b' created'), 2)
        push_id = hashlib.sha256(push_plan.read_bytes()).hexdigest()
        self.run_cmd([SH, ENGINE, 'push', '--source', c_src, '--destination', c_dst,
                      '--remote', c_remote, '--branch', 'main',
                      '--profile', 'claude-codex', '--plan', push_plan, '--scanner', self.scanner,
                      '--author-name', 'Fixture', '--author-email', 'fixture@example.test', '--approve', push_id])
        self.assertIn('NO_CHANGES', self.raw(['status', '--source', c_src, '--destination', c_dst,
                                              '--profile', 'claude-codex', '--scanner', self.scanner]))
        expected_agents = (API.BANNER + API.decode_shared((c_src / REL).read_bytes()) + b'\n'
                           + API.decode_shared((c_src / '.chezmoitemplates/ai/adapters/codex.md').read_bytes()))
        expected_skill = API.decode_shared((c_src / '.chezmoitemplates/ai/shared/skills/dotfiles-sync/SKILL.md').read_bytes())
        self.assertEqual((c_dst / '.codex/AGENTS.md').read_bytes(), expected_agents)
        self.assertEqual((c_dst / '.agents/skills/dotfiles-sync/SKILL.md').read_bytes(), expected_skill)
        after_dst = self.snapshot_roots(('destination', c_dst))
        for key, value in before_dst.items():
            if key.startswith('destination/.claude/'):
                self.assertEqual(after_dst[key], value, key)
        # 第二份 clone 停在 --profile claude（未設 repository_profile）：拒絕且不寫任何檔案
        before_clone = self.snapshot_roots(('source', clone_src), ('destination', clone_dst), ('remote', c_remote))
        blocked_plan = self.root / 'codex-expand-blocked.json'
        blocked_out = self.run_cmd([SH, ENGINE, 'plan', '--operation', 'in',
                                    '--source', clone_src, '--destination', clone_dst,
                                    '--remote', c_remote, '--branch', 'main',
                                    '--profile', 'claude', '--plan', blocked_plan, '--scanner', self.scanner],
                                   expected=66)
        self.assertIn(b'BLOCKED_OUT_OF_SCOPE_HISTORY', blocked_out)
        self.assertFalse(blocked_plan.exists())
        self.assertEqual(before_clone,
                         self.snapshot_roots(('source', clone_src), ('destination', clone_dst), ('remote', c_remote)))
        # 同一份第二 clone 改用 --profile claude-codex：接收 commit、結束於 NO_CHANGES 且 Codex 目標相同
        in_plan = self.root / 'codex-expand-in.json'
        self.run_cmd([SH, ENGINE, 'plan', '--operation', 'in',
                      '--source', clone_src, '--destination', clone_dst,
                      '--remote', c_remote, '--branch', 'main',
                      '--profile', 'claude-codex', '--plan', in_plan, '--scanner', self.scanner])
        in_id = hashlib.sha256(in_plan.read_bytes()).hexdigest()
        self.run_cmd([SH, ENGINE, 'in', '--source', clone_src, '--destination', clone_dst,
                      '--remote', c_remote, '--branch', 'main',
                      '--profile', 'claude-codex', '--plan', in_plan, '--scanner', self.scanner,
                      '--approve', in_id])
        self.assertIn('NO_CHANGES', self.raw(['status', '--source', clone_src, '--destination', clone_dst,
                                              '--profile', 'claude-codex', '--scanner', self.scanner]))
        self.assertEqual((clone_dst / '.codex/AGENTS.md').read_bytes(), expected_agents)
        self.assertEqual((clone_dst / '.agents/skills/dotfiles-sync/SKILL.md').read_bytes(), expected_skill)

    def test_status_absent_and_partial_product_under_repository_profile(self):
        # 1. profile=claude-codex、repository_profile=claude-codex-agy，source 完全沒有 agy 檔案：
        #    status 回 NO_CHANGES（exit 0）且不動任何檔案；doctor 也回報 source/targets OK
        before = self.state()
        out = self.raw(['status', '--source', self.src, '--destination', self.dst,
                        '--profile', 'claude-codex', '--repository-profile', 'claude-codex-agy',
                        '--scanner', self.scanner])
        self.assertIn('NO_CHANGES', out)
        self.assertEqual(before, self.state())
        cfg = self.write_config(profile='claude-codex', repository_profile='claude-codex-agy')
        before_doc = self.state()
        doc_ok = subprocess.run([SH, str(ENGINE), 'doctor', '--config', str(cfg)], env=self.env, cwd=self.root,
                                capture_output=True, timeout=120, text=True)
        self.assertEqual(before_doc, self.state())
        self.assertIn('OK   source:', doc_ok.stdout)
        self.assertIn('OK   targets:', doc_ok.stdout)
        self.assertNotIn('FAIL source:', doc_ok.stdout)
        self.assertNotIn('FAIL targets:', doc_ok.stdout)
        # 2. 相同參數、source 只有部分 agy 檔案（僅有 adapters/agy.md）：必須拒絕且不動任何檔案
        adapter = self.src / '.chezmoitemplates/ai/adapters/agy.md'
        adapter.write_bytes(b'\n## Antigravity\n\nPartial fixture adapter.\n')
        before_partial = self.state()
        out_partial = self.raw(['status', '--source', self.src, '--destination', self.dst,
                                '--profile', 'claude-codex', '--repository-profile', 'claude-codex-agy',
                                '--scanner', self.scanner], expected=65)
        self.assertIn('INVALID_SOURCE: missing or unreadable: dot_gemini/GEMINI.md.tmpl', out_partial)
        self.assertEqual(before_partial, self.state())
        before_doc_partial = self.state()
        doc_partial = subprocess.run([SH, str(ENGINE), 'doctor', '--config', str(cfg)], env=self.env, cwd=self.root,
                                     capture_output=True, timeout=120, text=True)
        self.assertEqual(before_doc_partial, self.state())
        self.assertEqual(doc_partial.returncode, 1)
        self.assertIn('FAIL source:', doc_partial.stdout)
        adapter.unlink()
        # 3. 相同規則適用於每個產品：profile=claude、repository_profile=claude-codex 的 Claude-only source
        c_src, c_dst, c_remote = self.make_claude_only_repo('status-claude-only')
        before_c = self.snapshot_roots(('source', c_src), ('destination', c_dst), ('remote', c_remote))
        out_c = self.raw(['status', '--source', c_src, '--destination', c_dst,
                          '--profile', 'claude', '--repository-profile', 'claude-codex',
                          '--scanner', self.scanner])
        self.assertIn('NO_CHANGES', out_c)
        self.assertEqual(before_c, self.snapshot_roots(('source', c_src), ('destination', c_dst), ('remote', c_remote)))

    def test_status_repository_profile_agy_transition_and_local_removal(self):
        # 4. 完整過渡流程：本地還在 claude-codex（無 agy）、遠端已有 enable-agy 轉換 commit；
        #    收進前 status 正常、plan in 與核准 in 成功、收進後 status 為 NO_CHANGES 且不建立 .gemini 目標
        self.publish_from_other(self.populate_agy_fixture, 'fixture enable agy')
        profile_args = ['--profile', 'claude-codex', '--repository-profile', 'claude-codex-agy']
        before = self.state()
        out_before = self.raw(['status', '--source', self.src, '--destination', self.dst,
                               '--scanner', self.scanner, *profile_args])
        self.assertIn('NO_CHANGES', out_before)
        self.assertEqual(before, self.state())
        in_plan = self.root / 'status-transition-in.json'
        self.run_cmd([SH, ENGINE, 'plan', '--operation', 'in',
                      '--source', self.src, '--destination', self.dst,
                      '--remote', self.remote, '--branch', 'main',
                      '--plan', in_plan, '--scanner', self.scanner, *profile_args])
        self.assertEqual(before, self.state())
        in_id = hashlib.sha256(in_plan.read_bytes()).hexdigest()
        self.run_cmd([SH, ENGINE, 'in',
                      '--source', self.src, '--destination', self.dst,
                      '--remote', self.remote, '--branch', 'main',
                      '--plan', in_plan, '--scanner', self.scanner, '--approve', in_id, *profile_args])
        out_after = self.raw(['status', '--source', self.src, '--destination', self.dst,
                              '--scanner', self.scanner, *profile_args])
        self.assertIn('NO_CHANGES', out_after)
        self.assertFalse((self.dst / '.gemini').exists())
        self.assertTrue((self.src / '.chezmoitemplates/ai/adapters/agy.md').is_file())
        # HEAD 已有 agy 時，工作目錄刪掉全部 agy 檔案（無論是否已 stage）屬於本地移除，status 仍須拒絕
        self.remove_agy_sources(self.src)
        before_rm = self.state()
        out_rm = self.raw(['status', '--source', self.src, '--destination', self.dst,
                           '--scanner', self.scanner, *profile_args], expected=65)
        self.assertIn('INVALID_SOURCE: missing or unreadable: .chezmoitemplates/ai/adapters/agy.md', out_rm)
        self.assertEqual(before_rm, self.state())
        self.git(self.src, 'add', '-A')
        before_staged_rm = self.state()
        out_staged_rm = self.raw(['status', '--source', self.src, '--destination', self.dst,
                                  '--scanner', self.scanner, *profile_args], expected=65)
        self.assertIn('INVALID_SOURCE: missing or unreadable: .chezmoitemplates/ai/adapters/agy.md', out_staged_rm)
        self.assertEqual(before_staged_rm, self.state())

    def test_status_refuses_index_only_product_wrapper(self):
        # 缺陷 1：HEAD 與工作目錄是完整的 Claude source，但 index 額外存有一個新 skill 與它的 agy 包裝檔
        # （兩者皆不在工作目錄）；status 必須保留 agy 並拒絕，不得略過 agy 而回報 NO_CHANGES
        c_src, c_dst, c_remote = self.make_claude_only_repo('status-index-only-agy')
        shared = c_src / '.chezmoitemplates/ai/shared/skills/sample-new/SKILL.md'
        wrapper = c_src / 'dot_gemini/skills/sample-new/SKILL.md.tmpl'
        shared.parent.mkdir(parents=True)
        shared.write_bytes(b'---\nname: sample-new\ndescription: Fixture skill.\n---\n\nBody.\n')
        wrapper.parent.mkdir(parents=True)
        wrapper.write_bytes(API.wrapper('dot_gemini/skills/sample-new/SKILL.md.tmpl'))
        self.git(c_src, 'add', '.chezmoitemplates/ai/shared/skills/sample-new/SKILL.md',
                 'dot_gemini/skills/sample-new/SKILL.md.tmpl')
        shutil.rmtree(shared.parent)
        shutil.rmtree(c_src / 'dot_gemini')
        before = self.snapshot_roots(('source', c_src), ('destination', c_dst), ('remote', c_remote))
        out = self.raw(['status', '--source', c_src, '--destination', c_dst,
                        '--profile', 'claude', '--repository-profile', 'claude-agy',
                        '--scanner', self.scanner], expected=65)
        self.assertIn('INVALID_SOURCE: missing or unreadable: .chezmoitemplates/ai/adapters/agy.md', out)
        self.assertEqual(before, self.snapshot_roots(('source', c_src), ('destination', c_dst), ('remote', c_remote)))

    def test_doctor_git_env_cannot_redirect_source_profile_check(self):
        # 缺陷 2：HEAD 有 agy、工作目錄與 index 已移除全部 agy 檔案；呼叫端設 GIT_DIR 指向另一個
        # Claude-only repo 時，doctor 不可被導向而略過 agy 並印出 OK source
        decoy_src, _, _ = self.make_claude_only_repo('doctor-git-dir-decoy')
        self.populate_agy_fixture(self.src)
        self.git(self.src, 'add', '.')
        self.git(self.src, 'commit', '-qm', 'fixture add agy')
        self.git(self.src, 'push', str(self.remote), 'main')
        self.apply()
        self.remove_agy_sources(self.src)
        self.git(self.src, 'add', '-A')
        cfg = self.write_config(profile='claude-codex', repository_profile='claude-codex-agy')
        before = self.state()
        before_decoy = self.snapshot_roots(('decoy', decoy_src))
        env = dict(self.env, GIT_DIR=str(decoy_src / '.git'))
        doc = subprocess.run([SH, str(ENGINE), 'doctor', '--config', str(cfg)], env=env, cwd=self.root,
                             capture_output=True, timeout=120, text=True)
        self.assertEqual(before, self.state())
        self.assertEqual(before_decoy, self.snapshot_roots(('decoy', decoy_src)))
        self.assertEqual(doc.returncode, 1)
        self.assertIn('FAIL source:', doc.stdout)
        self.assertNotIn('OK   source:', doc.stdout)

    def test_doctor_and_status_agree_on_head_only_product_wrapper(self):
        # 缺陷 3：HEAD 含有 sample-old 與其 agy 包裝檔（無其他 agy 檔案），工作目錄與 index 皆已移除；
        # doctor 與 status 都必須保留 agy 且不得回報成功
        c_src, c_dst, c_remote = self.make_claude_only_repo('head-only-agy-wrapper')
        shared = c_src / '.chezmoitemplates/ai/shared/skills/sample-old/SKILL.md'
        c_wrap = c_src / 'dot_claude/skills/sample-old/SKILL.md.tmpl'
        g_wrap = c_src / 'dot_gemini/skills/sample-old/SKILL.md.tmpl'
        shared.parent.mkdir(parents=True)
        shared.write_bytes(b'---\nname: sample-old\ndescription: Fixture skill.\n---\n\nOld.\n')
        c_wrap.parent.mkdir(parents=True)
        c_wrap.write_bytes(API.wrapper('dot_claude/skills/sample-old/SKILL.md.tmpl'))
        g_wrap.parent.mkdir(parents=True)
        g_wrap.write_bytes(API.wrapper('dot_gemini/skills/sample-old/SKILL.md.tmpl'))
        self.git(c_src, 'add', '-A')
        self.git(c_src, 'commit', '-qm', 'fixture head-only agy wrapper')
        shutil.rmtree(shared.parent)
        shutil.rmtree(c_wrap.parent)
        shutil.rmtree(c_src / 'dot_gemini')
        self.git(c_src, 'add', '-A')
        cfg = self.root / 'head-only-agy-config.json'
        cfg.write_text(json.dumps(dict(
            source=str(c_src), destination=str(c_dst), remote=str(c_remote), branch='main',
            profile='claude', repository_profile='claude-agy',
            plan_dir=str(self.root / 'head-only-plans'), scanner=str(self.scanner),
        )), encoding='utf-8')
        API.protect(cfg)
        before = self.snapshot_roots(('source', c_src), ('destination', c_dst), ('remote', c_remote))
        out = self.raw(['status', '--source', c_src, '--destination', c_dst,
                        '--profile', 'claude', '--repository-profile', 'claude-agy',
                        '--scanner', self.scanner], expected=65)
        self.assertIn('INVALID_SOURCE: missing or unreadable: .chezmoitemplates/ai/adapters/agy.md', out)
        self.assertEqual(before, self.snapshot_roots(('source', c_src), ('destination', c_dst), ('remote', c_remote)))
        doc = subprocess.run([SH, str(ENGINE), 'doctor', '--config', str(cfg)], env=self.env, cwd=self.root,
                             capture_output=True, timeout=120, text=True)
        self.assertEqual(before, self.snapshot_roots(('source', c_src), ('destination', c_dst), ('remote', c_remote)))
        self.assertEqual(doc.returncode, 1)
        self.assertIn('FAIL source:', doc.stdout)
        self.assertNotIn('OK   source:', doc.stdout)

    def test_status_64_skills_replaced_locally_does_not_hit_limit(self):
        # 缺陷 4：HEAD 有 64 個 skill（上限），工作目錄移除其中一個並新增另一個（各自 64 個、聯集 65 個）；
        # status 不得因聯集超過 64 而以 IO_ERROR（exit 70）結束，應如常回報移除與新增的 skill（DRIFT，exit 2）
        existing = len(API.source_skills(self.src, 'claude-codex'))
        for index in range(1, API.SKILL_LIMIT - existing + 1):
            self.add_skill(self.src, 'sample-%02d' % index)
        self.assertEqual(len(API.source_skills(self.src, 'claude-codex')), API.SKILL_LIMIT)
        self.git(self.src, 'add', '.')
        self.git(self.src, 'commit', '-qm', 'fixture 64 skills')
        self.apply()
        removed = 'sample-%02d' % (API.SKILL_LIMIT - existing)
        added = 'sample-%02d' % (API.SKILL_LIMIT - existing + 1)
        self.remove_skill(self.src, removed)
        self.add_skill(self.src, added)
        before = self.state()
        out = self.skill_status(expected=2)
        self.assertEqual(before, self.state())
        self.assertIn('SOURCE: .chezmoitemplates/ai/shared/skills/%s/SKILL.md staged=clean working=removed' % removed, out)
        self.assertIn('TARGET: .claude/skills/%s/SKILL.md orphan' % removed, out)
        self.assertIn('TARGET: .agents/skills/%s/SKILL.md orphan' % removed, out)
        self.assertIn('SOURCE: .chezmoitemplates/ai/shared/skills/%s/SKILL.md staged=clean working=changed' % added, out)
        self.assertIn('TARGET: .claude/skills/%s/SKILL.md missing' % added, out)
        self.assertIn('TARGET: .agents/skills/%s/SKILL.md missing' % added, out)
        self.assertIn('DRIFT: generated files differ; no changes applied', out)


    # ---- skill 集合由 source 的目錄決定：新增、移除、碰撞與收編 ----

    SKILL = 'sample-notes'

    def skill_paths(self, name):
        return ['.chezmoitemplates/ai/shared/skills/%s/SKILL.md' % name,
                'dot_claude/skills/%s/SKILL.md.tmpl' % name, 'dot_agents/skills/%s/SKILL.md.tmpl' % name]

    def skill_targets(self, name):
        return [self.dst / home / 'skills' / name / 'SKILL.md' for home in ('.claude', '.agents')]

    def add_skill(self, root, name=SKILL):
        body = ('---\nname: %s\ndescription: Fixture skill.\n---\n\nFixture body.\n' % name).encode()
        wrapper = ('{' * 2 + ' template "ai/shared/skills/%s/SKILL.md" . -' % name + '}' * 2 + '\n').encode()
        for rel, content in zip(self.skill_paths(name), (body, wrapper, wrapper)):
            (root / rel).parent.mkdir(parents=True)
            (root / rel).write_bytes(content)
        return body

    def remove_skill(self, root, name):
        for rel in self.skill_paths(name):
            shutil.rmtree((root / rel).parent)

    def publish_from_other(self, change, message):
        other = self.root / 'other'
        if not other.exists():
            self.git(self.root, 'clone', '-b', 'main', str(self.remote), str(other))
        change(other)
        self.git(other, 'add', '-A')
        self.git(other, 'commit', '-qm', message)
        self.git(other, 'push', str(self.remote), 'main')
        return other

    def replan(self, operation='push', expected=0):
        self.planfile.unlink(missing_ok=True)
        return self.plan(operation, expected).decode()

    def skill_status(self, expected=0):
        return self.raw(['status', '--source', self.src, '--destination', self.dst, '--scanner', self.scanner], expected)

    def test_skill_added_locally_is_published_and_deployed(self):
        body = self.add_skill(self.src)
        output = self.skill_status(expected=2)
        self.assertIn('SOURCE: %s staged=clean working=changed' % self.skill_paths(self.SKILL)[0], output)
        self.assertIn('TARGET: .agents/skills/%s/SKILL.md missing' % self.SKILL, output)
        before = self.state()
        output = self.replan()
        self.assertEqual(before, self.state())
        self.assertIn('SKILL_ADDED: ' + self.SKILL, output)
        self.assertNotIn('SKILL_REMOVED', output)
        for rel in self.skill_paths(self.SKILL):
            self.assertIn('SOURCE: %s before=absent after=' % rel, output)
        self.assertIn('TARGET: .claude/skills/%s/SKILL.md sha256=%s created' % (self.SKILL, hashlib.sha256(body).hexdigest()), output)
        self.execute()
        self.assertEqual(self.git(self.src, 'rev-parse', 'HEAD'), self.git(self.remote, 'rev-parse', 'main'))
        self.assertEqual(sorted(self.git(self.src, 'diff-tree', '--no-commit-id', '--name-only', '-r', 'HEAD').splitlines()),
                         sorted(self.skill_paths(self.SKILL)))
        self.assertEqual(self.git(self.src, 'status', '--porcelain'), '')
        for target in self.skill_targets(self.SKILL):
            self.assertEqual(target.read_bytes(), body)
            if not WINDOWS:
                self.assertEqual(target.stat().st_mode & 0o777, 0o644)
        self.assertIn('NO_CHANGES', self.skill_status())
        # 真正的 chezmoi 對同一份 source 產生的結果必須一樣
        deployed = {str(p.relative_to(self.dst)): (p.read_bytes(), p.stat().st_mode) for p in self.dst.rglob('*') if p.is_file()}
        self.apply()
        self.assertEqual(deployed, {str(p.relative_to(self.dst)): (p.read_bytes(), p.stat().st_mode)
                                    for p in self.dst.rglob('*') if p.is_file()})
        # 之後修改內容是一般的共用文字變更
        with (self.src / self.skill_paths(self.SKILL)[0]).open('a') as f:
            f.write('\nLater edit.\n')
        output = self.replan()
        self.assertNotIn('SKILL_', output)
        self.execute()
        self.assertIn('Later edit.', self.skill_targets(self.SKILL)[1].read_text(encoding='utf-8'))

    def test_skill_added_remotely_is_received(self):
        bodies = []
        self.publish_from_other(lambda root: bodies.append(self.add_skill(root)), 'fixture add skill')
        before = self.state()
        output = self.replan('in')
        self.assertEqual(before, self.state())
        self.assertIn('SKILL_ADDED: ' + self.SKILL, output)
        self.assertIn('SOURCE: %s before=absent after=' % self.skill_paths(self.SKILL)[2], output)
        self.assertIn('TARGET: .agents/skills/%s/SKILL.md sha256=' % self.SKILL, output)
        self.execute('in')
        self.assertEqual(self.git(self.src, 'rev-parse', 'HEAD'), self.git(self.remote, 'rev-parse', 'main'))
        self.assertEqual(self.git(self.src, 'status', '--porcelain'), '')
        for target in self.skill_targets(self.SKILL):
            self.assertEqual(target.read_bytes(), bodies[0])
        self.assertIn('NO_CHANGES', self.skill_status())

    def test_push_replaces_skill_at_limit(self):
        existing = len(API.source_skills(self.src, 'claude-codex'))
        for index in range(API.SKILL_LIMIT - existing):
            self.add_skill(self.src, 'sample-%02d' % index)
        self.git(self.src, 'add', '.')
        self.git(self.src, 'commit', '-qm', 'fixture at limit')
        self.git(self.src, 'push', str(self.remote), 'main')
        self.apply()
        self.remove_skill(self.src, 'sample-00')
        self.add_skill(self.src)
        output = self.replan()
        self.assertIn('SKILL_REMOVED: sample-00', output)
        self.assertIn('SKILL_ADDED: ' + self.SKILL, output)
        self.execute()
        self.assertFalse(any(p.exists() for p in self.skill_targets('sample-00')))
        self.assertTrue(all(p.is_file() for p in self.skill_targets(self.SKILL)))
        self.assertEqual(self.git(self.src, 'rev-parse', 'HEAD'), self.git(self.remote, 'rev-parse', 'main'))

    def test_push_already_committed_skill_removal(self):
        self.remove_skill(self.src, 'sample-alpha')
        self.git(self.src, 'add', '-A')
        self.git(self.src, 'commit', '-qm', 'fixture remove')
        head = self.git(self.src, 'rev-parse', 'HEAD')
        first, second = self.skill_targets('sample-alpha')
        saved = first.read_bytes()
        first.write_text('user edit')
        before = self.state()
        self.assertIn('DRIFT', self.replan(expected=2))
        self.assertEqual(before, self.state())
        first.write_bytes(saved)
        second.unlink()
        output = self.replan()
        self.assertIn('SKILL_REMOVED: sample-alpha', output)
        self.assertIn('TARGET: .claude/skills/sample-alpha/SKILL.md removed', output)
        self.execute()
        self.assertFalse(first.exists())
        self.assertFalse(second.exists())
        self.assertEqual(head, self.git(self.remote, 'rev-parse', 'main'))
        self.assertIn('NO_CHANGES', self.skill_status())

    def test_skill_removed_locally_and_remotely(self):
        self.remove_skill(self.src, 'sample-alpha')
        output = self.skill_status(expected=2)
        self.assertIn('SOURCE: %s staged=clean working=removed' % self.skill_paths('sample-alpha')[0], output)
        self.assertIn('TARGET: .claude/skills/sample-alpha/SKILL.md orphan', output)
        output = self.replan()
        self.assertIn('SKILL_REMOVED: sample-alpha', output)
        self.assertIn('SOURCE: %s before=' % self.skill_paths('sample-alpha')[1], output)
        self.assertIn('TARGET: .agents/skills/sample-alpha/SKILL.md removed', output)
        self.execute()
        self.assertEqual(self.git(self.src, 'rev-parse', 'HEAD'), self.git(self.remote, 'rev-parse', 'main'))
        self.assertEqual(self.git(self.src, 'ls-tree', '-r', '--name-only', 'HEAD', '--', *self.skill_paths('sample-alpha')), '')
        for target in self.skill_targets('sample-alpha'):
            self.assertFalse(target.parent.exists())
        self.assertTrue(self.skill_targets('sample-beta')[0].exists())
        self.assertIn('NO_CHANGES', self.skill_status())
        # 另一台機器移除另一個 skill；目錄裡有使用者自己的檔案時，只移除產生的檔案
        note = self.skill_targets('sample-beta')[0].parent / 'notes.txt'
        note.write_text('kept')
        self.publish_from_other(lambda root: self.remove_skill(root, 'sample-beta'), 'fixture remove skill')
        self.assertIn('SKILL_REMOVED: sample-beta', self.replan('in'))
        self.execute('in')
        self.assertFalse((self.src / self.skill_paths('sample-beta')[0]).exists())
        self.assertEqual(self.git(self.src, 'status', '--porcelain'), '')
        self.assertFalse(self.skill_targets('sample-beta')[0].exists())
        self.assertEqual(note.read_text(encoding='utf-8'), 'kept')
        self.assertFalse(self.skill_targets('sample-beta')[1].parent.exists())

    def test_skill_removal_keeps_a_modified_target(self):
        target = self.skill_targets('sample-alpha')[0]
        target.write_text('edited by the user')
        self.remove_skill(self.src, 'sample-alpha')
        before = self.state()
        self.assertIn('DRIFT', self.replan(expected=2))
        self.assertEqual(before, self.state())
        self.assertEqual(target.read_text(encoding='utf-8'), 'edited by the user')

    def test_skill_target_adopted_when_identical_blocked_when_different(self):
        body = self.add_skill(self.src)
        claude, agents = self.skill_targets(self.SKILL)
        claude.parent.mkdir(parents=True)
        claude.write_bytes(b'an unmanaged skill with the same name')
        before = self.state()
        output = self.replan(expected=66)
        self.assertIn('BLOCKED_TARGET_COLLISION: .claude/skills/%s/SKILL.md' % self.SKILL, output)
        self.assertEqual(before, self.state())
        claude.write_bytes(body)
        claude.chmod(0o644)
        output = self.replan()
        self.assertNotIn('TARGET: .claude/skills/' + self.SKILL, output)
        self.assertIn('TARGET: .agents/skills/%s/SKILL.md sha256=' % self.SKILL, output)
        self.execute()
        self.assertEqual((claude.read_bytes(), agents.read_bytes()), (body, body))
        self.assertIn('NO_CHANGES', self.skill_status())

    def test_skill_set_validation(self):
        clean = self.state()
        def attempt(prepare, expected, label, undo):
            prepare()
            before = self.state()
            self.assertIn(label, self.replan(expected=expected))
            self.assertEqual(before, self.state())
            undo()
            self.assertEqual(clean, self.state())
        wrappers = [self.src / rel for rel in self.skill_paths(self.SKILL)[1:]]
        def remove_added(name=self.SKILL):
            for rel in self.skill_paths(name):
                shutil.rmtree((self.src / rel).parent, ignore_errors=True)
        # 名稱不合法
        attempt(lambda: self.add_skill(self.src, 'Bad_Name'), 65, 'INVALID_LAYOUT', lambda: remove_added('Bad_Name'))
        # 缺少包裝檔
        attempt(lambda: (self.add_skill(self.src), wrappers[1].unlink()), 65, 'BLOCKED_LAYOUT', remove_added)
        # 包裝檔內容不是固定的那一行
        attempt(lambda: (self.add_skill(self.src), wrappers[0].write_text('{' * 2 + ' .chezmoi.homeDir ' + '}' * 2)),
                65, 'UNSUPPORTED_TEMPLATE', remove_added)
        # 只有包裝檔、沒有 skill 本體
        def orphan():
            wrappers[0].parent.mkdir(parents=True)
            wrappers[0].write_text('orphan')
        attempt(orphan, 65, 'INVALID_LAYOUT', remove_added)
        # 遠端的 commit 新增了 skill 但沒有包裝檔
        def incomplete(root):
            self.add_skill(root)
            shutil.rmtree((root / self.skill_paths(self.SKILL)[2]).parent)
        self.publish_from_other(incomplete, 'fixture incomplete skill')
        before = self.state()
        self.assertIn('BLOCKED_LAYOUT', self.replan('in', expected=65))
        self.assertEqual(before, self.state())

    def test_skill_added_then_removed_in_incoming_history(self):
        self.publish_from_other(lambda root: self.add_skill(root), 'fixture add skill')
        self.publish_from_other(lambda root: self.remove_skill(root, self.SKILL), 'fixture remove skill')
        self.publish_from_other(lambda root: (root / REL).write_text((root / REL).read_text(encoding='utf-8') + '\nAfter both.\n'), 'fixture edit')
        output = self.replan('in')
        self.assertIn('COMMITS: 3', output)
        self.assertNotIn('SKILL_', output)
        self.execute('in')
        self.assertEqual(self.git(self.src, 'rev-parse', 'HEAD'), self.git(self.remote, 'rev-parse', 'main'))
        self.assertIn('After both.', (self.dst / '.claude/CLAUDE.md').read_text(encoding='utf-8'))
        for target in self.skill_targets(self.SKILL):
            self.assertFalse(target.parent.exists())
        # 範圍外的路徑仍然被擋下，即使它放在 skill 的目錄裡
        def extra(root):
            (root / '.chezmoitemplates/ai/shared/skills/sample-alpha/extra.md').write_text('out of scope')
        self.publish_from_other(extra, 'fixture extra file')
        self.assertIn('BLOCKED_OUT_OF_SCOPE_HISTORY', self.replan('in', expected=66))

    def test_auto_in_never_applies_a_skill_set_change(self):
        config = self.write_config(auto_in=True)
        self.publish_from_other(lambda root: self.add_skill(root), 'fixture add skill')
        plan_file, plan_id = self.auto_plan(config)
        before = self.state()
        output = self.raw(['in', '--config', config, '--plan', plan_file], expected=77)
        self.assertIn('PENDING_APPROVAL', output)
        self.assertEqual(before, self.state())
        self.assertFalse(self.skill_targets(self.SKILL)[0].exists())
        self.raw(['in', '--config', config, '--approve', plan_id])
        self.assertTrue(self.skill_targets(self.SKILL)[0].exists())
        # 集合不變、只改新 skill 的內容：屬於共用文字，自動套用
        def edit(root):
            with (root / self.skill_paths(self.SKILL)[0]).open('a') as f:
                f.write('\nIncoming skill edit.\n')
        self.publish_from_other(edit, 'fixture edit skill')
        plan_file, plan_id = self.auto_plan(config)
        self.assertIn('AUTO_IN', self.raw(['in', '--config', config, '--plan', plan_file]))
        self.assertIn('Incoming skill edit.', self.skill_targets(self.SKILL)[1].read_text(encoding='utf-8'))
        self.publish_from_other(lambda root: self.remove_skill(root, self.SKILL), 'fixture remove skill')
        plan_file, plan_id = self.auto_plan(config)
        self.assertIn('PENDING_APPROVAL', self.raw(['in', '--config', config, '--plan', plan_file], expected=77))
        self.assertTrue(self.skill_targets(self.SKILL)[0].exists())

    def test_doctor_reports_the_skill_set(self):
        config = self.write_config()
        def doctor():
            return subprocess.run([SH, str(ENGINE), 'doctor', '--config', str(config)], env=self.env, cwd=self.root,
                                  capture_output=True, timeout=120, text=True)
        fixtures = 'sample-alpha, sample-beta, sample-braces'
        self.assertIn('OK   skills: 4 in the source, beyond the template: ' + fixtures + '\n', doctor().stdout)
        # 新增但還沒部署：集合有效，缺的是部署目標
        self.add_skill(self.src)
        result = doctor()
        self.assertIn('OK   skills: 5 in the source, beyond the template: ' + fixtures + ', ' + self.SKILL + '\n', result.stdout)
        self.assertIn('OK   source:', result.stdout)
        self.assertIn('FAIL targets:', result.stdout)
        self.assertEqual(result.returncode, 1)
        self.replan()
        self.execute()
        result = doctor()
        self.assertIn('OK   targets:', result.stdout)
        for item in ('skills', 'source', 'targets'):
            self.assertNotIn('FAIL ' + item, result.stdout)
        # 少了包裝檔：集合有效，source 不完整
        (self.src / self.skill_paths(self.SKILL)[2]).unlink()
        result = doctor()
        self.assertIn('OK   skills: 5', result.stdout)
        self.assertIn('FAIL source:', result.stdout)
        # 名稱不合法：集合本身無效
        self.add_skill(self.src, 'Bad_Name')
        result = doctor()
        self.assertIn('FAIL skills: the skill set of the source is invalid', result.stdout)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn('Traceback', result.stdout + result.stderr)

    def test_skill_set_change_rolls_back_created_and_removed_files(self):
        def change(root):
            self.add_skill(root)
            self.remove_skill(root, 'sample-alpha')
        self.publish_from_other(change, 'fixture add and remove')
        module, engine = self.engine_instance()
        engine.build()
        before = self.state()
        original = module.atomic
        def injected(path, value):
            # 在來源檔案寫到一半時失敗：目標的建立與移除都已經發生，必須全部復原
            if path == self.src / self.skill_paths(self.SKILL)[2]:
                raise OSError('injected failure')
            return original(path, value)
        with patch.object(module, 'atomic', side_effect=injected):
            with self.assertRaises(OSError):
                engine.execute()
        # Transferred immutable Git objects may remain; nothing else may be left behind.
        after = self.state()
        for key, value in before.items():
            self.assertEqual(after[key], value, key)
        self.assertEqual([key for key in after if key not in before and '/.git/objects/' not in key], [])
        for target in self.skill_targets(self.SKILL):
            self.assertFalse(target.parent.exists())
        for rel in self.skill_paths(self.SKILL):
            self.assertFalse((self.src / rel).parent.exists())
        self.assertTrue(all(target.exists() for target in self.skill_targets('sample-alpha')))
        self.assertFalse((self.src / '.git/ai-agent-sync-transaction').exists())
        self.assertFalse((self.src / '.git/index.lock').exists())



class TemplateOnlyTests(WriteTests):
    """The template as a new user gets it: the engine's own skill and nothing else."""
    fixture_skills = False

    def test_template_has_one_skill_and_syncs(self):
        self.assertEqual(sorted(p.name for p in (self.src / '.chezmoitemplates/ai/shared/skills').iterdir()), ['dotfiles-sync'])
        self.assertEqual(sorted(p.name for p in (self.dst / '.claude/skills').iterdir()), ['dotfiles-sync'])
        self.assertEqual(sorted(p.name for p in (self.dst / '.agents/skills').iterdir()), ['dotfiles-sync'])
        self.assertIn('NO_CHANGES', self.skill_status())
        result = subprocess.run([SH, str(ENGINE), 'doctor', '--config', str(self.write_config())], env=self.env,
                                cwd=self.root, capture_output=True, timeout=120, text=True)
        self.assertIn('OK   skills: 1 in the source\n', result.stdout)
        self.assertIn('24/24 mapped files present', result.stdout)
        self.assertIn('OK   targets: 11/11 deployed', result.stdout)
        # 發布一次修改，再接收一次修改
        self.edit()
        self.replan()
        self.execute()
        self.assertEqual(self.git(self.src, 'rev-parse', 'HEAD'), self.git(self.remote, 'rev-parse', 'main'))
        self.incoming()
        self.replan('in')
        self.execute('in')
        self.assertIn('Incoming shared edit.', (self.dst / '.codex/AGENTS.md').read_text(encoding='utf-8'))
        self.assertIn('NO_CHANGES', self.skill_status())

    def test_first_skill_of_a_new_user(self):
        body = self.add_skill(self.src)
        output = self.replan()
        self.assertIn('SKILL_ADDED: ' + self.SKILL, output)
        self.execute()
        for target in self.skill_targets(self.SKILL):
            self.assertEqual(target.read_bytes(), body)
        self.assertIn('NO_CHANGES', self.skill_status())
        deployed = {str(p.relative_to(self.dst)): (p.read_bytes(), p.stat().st_mode) for p in self.dst.rglob('*') if p.is_file()}
        self.apply()
        self.assertEqual(deployed, {str(p.relative_to(self.dst)): (p.read_bytes(), p.stat().st_mode)
                                    for p in self.dst.rglob('*') if p.is_file()})


# 這個類別只跑上面兩個測試，不重跑繼承來的全部情境
for name in dir(WriteTests):
    if name.startswith('test_'):
        setattr(TemplateOnlyTests, name, None)


if __name__ == '__main__':
    unittest.main()
