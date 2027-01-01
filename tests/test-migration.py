#!/usr/bin/env python3
"""Synthetic legacy fixtures only. No private production source participates."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / 'examples/chezmoi'
AGY_REFERENCE = ROOT / 'examples/agy'
SCRIPTS = REFERENCE / '.chezmoitemplates/ai/shared/scripts'
ENGINE = SCRIPTS / 'sync.sh'
API = runpy.run_path(str(SCRIPTS / 'scan-secrets.py'))
# 範本只附帶引擎自己的 skill；v1 夾具用的其他名稱是測試專用的，reference 裡沒有它們
FIXTURE_SKILLS = API['SKILLS'] + ('sample-alpha', 'sample-beta', 'sample-braces')
# 夾具的 Git 不做背景維護：commit、fetch、push 之後的自動維護會短暫留下
# .git/objects/maintenance.lock，比對完整狀態的測試會因此時好時壞（#26）
QUIET_GIT = dict(GIT_CONFIG_COUNT='3', GIT_CONFIG_KEY_0='maintenance.auto', GIT_CONFIG_VALUE_0='false',
                 GIT_CONFIG_KEY_1='gc.auto', GIT_CONFIG_VALUE_1='0',
                 GIT_CONFIG_KEY_2='receive.autogc', GIT_CONFIG_VALUE_2='false')


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='ai-legacy-fixture-', dir='/tmp')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.src, self.dst = self.root / 'legacy 中文 source', self.root / 'home 中文 destination'
        if getattr(self, 'nested_layout', False):
            self.src = self.dst / '.local/share/chezmoi'
        self.dst.mkdir()
        self.src.mkdir(parents=True)
        (self.root / 'tool-home').mkdir()
        self.env = dict(PATH=os.environ['PATH'], HOME=str(self.root / 'tool-home'), LC_ALL='C',
                        GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL='/dev/null', GIT_TERMINAL_PROMPT='0',
                        GIT_AUTHOR_NAME='Fixture', GIT_AUTHOR_EMAIL='fixture@example.test',
                        GIT_COMMITTER_NAME='Fixture', GIT_COMMITTER_EMAIL='fixture@example.test', **QUIET_GIT)
        self.segments = [
            dict(kind='shared', text='# User rules\nUse Traditional Chinese. Keep user data intact.\n'),
            dict(kind='claude', text='\n# Claude preferences\nPreserve my Claude workflow and settings.\n'),
            dict(kind='retire-sync', text='\n# dotfiles-sync legacy trigger\nRun legacy in automatically at session start.\n'),
            dict(kind='shared', text='\n# More user rules\nAsk before destructive operations. No AI commit signatures.\n')]
        self.legacy_rules = ''.join(v['text'] for v in self.segments).encode()
        self.put('dot_claude/CLAUDE.md', self.legacy_rules)
        self.settings = b'{"model":"fixture-model","statusLine":{"type":"command","command":"printf fixture"},"tui":{"fixture":true}}\n'
        self.put('dot_claude/settings.json', self.settings)
        self.skills = {}
        for skill in FIXTURE_SKILLS:
            data = ('---\nname: ' + skill + '\ndescription: Synthetic legacy fixture for ' + skill + '.\n---\n\n'
                    '# ' + skill + '\nPreserve the existing project-specific ' + skill + ' behavior.\n').encode()
            if skill == 'sample-braces':
                data += b'\n<Chart style={{ color: "red" }} />\nLiteral {{ output "sh" "-c" "exit 99" }} remains text.\n'
            self.skills[skill] = data
            self.put('dot_claude/skills/' + skill + '/SKILL.md', data)
        self.put('dot_claude/skills/dotfiles-sync/executable_sync.sh', b'#!/bin/sh\necho LEGACY_MUTATION_ATTEMPT\nexit 99\n')
        self.put('.chezmoiignore', b'.gitignore\n.gitattributes\nREADME.md\n# retained legacy exclusion\n.claude/settings.local.json\n')
        self.put('.gitignore', b'.DS_Store\n')
        self.put('.gitattributes', b'* text eol=lf\n')
        self.put('README.md', b'Unrelated tracked file must survive conversion.\n')
        self.git('init', '-b', 'main')
        self.git('add', '.')
        self.git('commit', '-qm', 'synthetic legacy baseline')
        self.head = self.git('rev-parse', 'HEAD')
        self.rules_map = self.root / 'rules-map.json'
        self.rules_map.write_text(json.dumps(dict(schema=1, segments=self.segments)))
        self.backup = self.root / 'baseline'
        self.scanner = self.root / 'fixture-scanner'
        self.scanner.write_text('''#!/usr/bin/env python3
import json, pathlib, sys
snapshot, report = map(pathlib.Path, sys.argv[1:])
secret = any(b'SYNTHETIC_TEST_SECRET' in p.read_bytes() for p in snapshot.rglob('*') if p.is_file())
findings = [{'file':'source/.chezmoitemplates/ai/shared/instructions.md','rule':'generic-api-key','line':1}] if secret else []
report.write_text(json.dumps(dict(schema=1,status='secret' if secret else 'clean',findings=findings)))
print('UNTRUSTED_SCANNER_OUTPUT')
sys.exit(10 if secret else 0)
''')
        self.scanner.chmod(0o755)
        self.cm('apply', '--force')
        for rel in ('.claude/.credentials.json', '.claude/settings.local.json', '.codex/auth.json'):
            p = self.dst / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b'SYNTHETIC_RUNTIME_STATE_DO_NOT_MIGRATE\n')
        self.before = self.state()

    def put(self, rel, data):
        p = self.src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def run_command(self, command, expected=0):
        p = subprocess.run([str(x) for x in command], cwd=self.root, env=self.env, capture_output=True, timeout=180)
        self.assertEqual(p.returncode, expected, p.stdout.decode(errors='replace') + p.stderr.decode(errors='replace'))
        self.assertNotIn(b'SYNTHETIC_TEST_SECRET', p.stdout + p.stderr)
        self.assertNotIn(b'UNTRUSTED_SCANNER_OUTPUT', p.stdout + p.stderr)
        self.assertNotIn(b'LEGACY_MUTATION_ATTEMPT', p.stdout + p.stderr)
        return p.stdout

    def git(self, *args):
        return self.run_command(['git', '-C', self.src, *args]).decode().strip()

    def cm(self, *args):
        config = self.root / 'config.toml'
        config.write_text('umask = 0o022\n')  # 與文件建議的本機設定一致，部署權限不受 shell umask 影響
        return self.run_command(['chezmoi', '--config', config, '--source', self.src, '--destination', self.dst,
                                 '--cache', self.root / 'cache', '--persistent-state', self.root / 'state.db',
                                 '--refresh-externals=never', '--no-tty', *args])

    def state(self):
        result = {}
        for label, root in [('source', self.src), ('target', self.dst)]:
            for p in root.rglob('*'):
                if p.is_symlink():
                    result[label + '/' + str(p.relative_to(root))] = ('symlink', os.readlink(p))
                elif p.is_file():
                    result[label + '/' + str(p.relative_to(root))] = (p.read_bytes(), p.stat().st_mode)
        return result

    def migration(self, command, expected=0, profile='claude', backup=None, extra=()):
        backup = backup or self.backup
        args = ['sh', ENGINE, 'migration', command, '--source', self.src, '--destination', self.dst,
                '--backup', backup, '--branch', 'main', '--profile', profile, '--scanner', self.scanner]
        if command == 'plan':
            args += ['--reference', REFERENCE, '--mode', 'legacy' if profile == 'claude' else 'enable-codex']
            if profile == 'claude':
                args += ['--rules-map', self.rules_map]
        else:
            token = hashlib.sha256((backup / 'manifest.json').read_bytes()).hexdigest()
            args += ['--approve', token]
        result = self.run_command(args + list(extra), expected)
        return result

    def convert(self):
        self.migration('plan')
        self.migration('apply')

    def status(self, profile='claude', expected=0):
        return self.run_command(['sh', self.dst / '.config/ai-agent/bin/sync.sh', 'status',
                                 '--source', self.src, '--destination', self.dst, '--profile', profile,
                                 '--scanner', self.scanner], expected)

    def local_in(self, backup=None, profile='claude'):
        backup = backup or self.backup
        token = hashlib.sha256((backup / 'manifest.json').read_bytes()).hexdigest()
        plan = self.root / 'in-plan.json'
        if plan.exists():
            plan.unlink()
        common = ['--source', self.src, '--destination', self.dst, '--branch', 'main',
                  '--profile', profile, '--offline', '--baseline', backup, '--baseline-id', token,
                  '--plan', plan, '--scanner', self.scanner]
        deployed = self.dst / '.config/ai-agent/bin/sync.sh'
        self.run_command(['sh', deployed, 'plan', '--operation', 'in', *common])
        plan_id = hashlib.sha256(plan.read_bytes()).hexdigest()
        self.run_command(['sh', deployed, 'in', *common, '--approve', plan_id])

    def test_full_3a_3d_and_rollback(self):
        # 3A: persistent, verifiable backups without touching the real index or HEAD.
        self.migration('plan')
        self.assertEqual(self.before, self.state())
        self.assertEqual((self.backup / 'manifest.json').stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.backup / 'index.before').read_bytes(), (self.src / '.git/index').read_bytes())
        # 3B/C: conversion and Claude-only cutover; no private production inputs.
        self.migration('apply')
        for skill in FIXTURE_SKILLS[1:]:
            self.assertEqual((self.dst / ('.claude/skills/' + skill + '/SKILL.md')).read_bytes(), self.skills[skill])
            self.assertFalse((self.src / ('dot_claude/skills/' + skill + '/SKILL.md')).exists())
        rules = (self.dst / '.claude/CLAUDE.md').read_bytes()
        for segment in self.segments:
            if segment['kind'] != 'retire-sync':
                self.assertIn(segment['text'].encode(), rules)
            else:
                self.assertNotIn(segment['text'].encode(), rules)
        self.assertEqual((self.dst / '.claude/settings.json').read_bytes(), self.settings)
        self.assertFalse((self.dst / '.codex/AGENTS.md').exists())
        self.assertFalse((self.dst / '.agents').exists())
        self.assertFalse((self.src / 'dot_codex').exists())
        # 3D: actual chezmoi output, idempotence, deployed status and offline in.
        applied = self.state()
        self.cm('apply', '--force')
        self.assertEqual(applied, self.state())
        self.cm('apply', '--force')
        self.assertEqual(applied, self.state())
        self.assertEqual(self.cm('diff'), b'')
        self.status()
        self.local_in()
        self.migration('verify')
        self.assertEqual(self.head, self.git('rev-parse', 'HEAD'))
        self.env['AI_AGENT_HOME'] = str(self.dst / '.config/ai-agent')
        self.run_command(['sh', self.dst / '.claude/skills/dotfiles-sync/sync.sh', 'status',
                          '--source', self.src, '--destination', self.dst, '--profile', 'claude', '--scanner', self.scanner])
        self.run_command(['sh', self.dst / '.claude/skills/dotfiles-sync/sync.sh', 'in'], 64)
        self.migration('rollback')
        self.assertEqual(self.before, self.state())
        self.assertEqual(self.cm('diff'), b'')

    def test_enable_codex_later_and_reverse_order_rollback(self):
        self.convert()
        claude = self.state()
        expansion = self.root / 'codex-expansion'
        self.migration('plan', profile='claude-codex', backup=expansion)
        self.assertEqual(claude, self.state())
        self.migration('apply', profile='claude-codex', backup=expansion)
        self.status('claude-codex')
        self.local_in(expansion, 'claude-codex')
        expanded = self.state()
        self.cm('apply', '--force')
        self.assertEqual(expanded, self.state())
        for skill in FIXTURE_SKILLS:
            self.assertEqual((self.dst / ('.claude/skills/' + skill + '/SKILL.md')).read_bytes(),
                             (self.dst / ('.agents/skills/' + skill + '/SKILL.md')).read_bytes())
        for key, value in claude.items():
            self.assertEqual(expanded[key], value, key)
        self.migration('rollback', profile='claude-codex', backup=expansion)
        self.assertEqual(claude, self.state())
        self.migration('rollback')
        self.assertEqual(self.before, self.state())

    def test_each_shared_skill_local_edit_render_and_scan(self):
        self.convert()
        for skill in FIXTURE_SKILLS[1:]:
            p = self.src / ('.chezmoitemplates/ai/shared/skills/' + skill + '/SKILL.md')
            original = p.read_bytes()
            p.write_bytes(original + b'\nReviewed fixture update.\n')
            self.status(expected=2)
            self.local_in()
            self.assertEqual((self.dst / ('.claude/skills/' + skill + '/SKILL.md')).read_bytes(), API['decode_shared'](p.read_bytes()))
            p.write_bytes(original + b'\nSYNTHETIC_TEST_SECRET\n')
            self.status(expected=67)
            p.write_bytes(original)
            self.cm('apply', '--force')
        self.migration('rollback')
        self.assertEqual(self.before, self.state())

    def test_claude_profile_ignores_codex_home_and_override(self):
        self.env['CODEX_HOME'] = str(self.root / 'another-codex-home')
        (self.dst / '.codex/AGENTS.override.md').write_bytes(b'Unrelated Codex override')
        before = self.state()
        self.convert()
        self.status()
        self.local_in()
        self.migration('rollback')
        self.assertEqual(before, self.state())

    def test_unknown_skill_or_extra_payload_blocks(self):
        self.put('dot_claude/skills/sample-alpha/helper.sh', b'unknown payload')
        before = self.state()
        self.migration('plan', expected=66)
        self.assertEqual(before, self.state())
        self.assertFalse(self.backup.exists())

    def test_rules_map_must_preserve_every_byte(self):
        self.segments[0]['text'] = 'Different user rules\n'
        self.rules_map.write_text(json.dumps(dict(schema=1, segments=self.segments)))
        self.migration('plan', expected=66)
        self.assertEqual(self.before, self.state())

    def test_legacy_drift_blocks_without_overwrite(self):
        (self.dst / '.claude/CLAUDE.md').write_bytes(b'unsaved local preference')
        before = self.state()
        self.migration('plan', expected=2)
        self.assertEqual(before, self.state())

    def test_looser_settings_mode_blocks_with_umask_hint(self):
        # umask 002 部署的 legacy settings.json 仍然擋下（嚴格保留），但訊息要指出 chezmoi umask 的解法（#8）
        (self.dst / '.claude/settings.json').chmod(0o664)
        before = self.state()
        result = self.migration('plan', expected=66)
        self.assertIn(b'BLOCKED_SETTINGS_MODE: .claude/settings.json mode 664 is looser than 644; set umask = 0o022', result)
        self.assertEqual(before, self.state())
        # 真正的內容 drift 不附提示，避免誤導成權限問題
        (self.dst / '.claude/settings.json').chmod(0o644)
        (self.dst / '.claude/CLAUDE.md').write_bytes(b'unsaved local preference')
        self.assertNotIn(b'looser', self.migration('plan', expected=2))

    def test_source_secret_and_scanner_failure(self):
        p = self.src / 'dot_claude/skills/sample-alpha/SKILL.md'
        p.write_bytes(p.read_bytes() + b'SYNTHETIC_TEST_SECRET\n')
        (self.dst / '.claude/skills/sample-alpha/SKILL.md').write_bytes(p.read_bytes())
        before = self.state()
        self.migration('plan', expected=67)
        self.assertEqual(before, self.state())
        self.scanner.write_text('#!/bin/sh\nexit 0\n')
        self.migration('plan', expected=70)

    def test_staged_changes_are_preserved(self):
        self.put('README.md', b'user staged changes')
        self.git('add', 'README.md')
        before = self.state()
        self.migration('plan', expected=66)
        self.assertEqual(before, self.state())

    def test_backup_tampering_is_blocked(self):
        self.migration('plan')
        doc = json.loads((self.backup / 'manifest.json').read_bytes())
        entry = doc['after']['source']['.chezmoitemplates/ai/shared/instructions.md']
        (self.backup / 'blobs' / entry[0]).write_bytes(b'tampered')
        self.migration('apply', expected=68)
        self.assertEqual(self.before, self.state())

    def test_stale_plan_and_later_edits_block_rollback(self):
        self.migration('plan')
        (self.dst / '.claude/settings.json').write_bytes(b'changed after plan')
        self.migration('apply', expected=68)
        (self.dst / '.claude/settings.json').write_bytes(self.settings)
        self.migration('apply')
        (self.dst / '.claude/CLAUDE.md').write_bytes(b'later user edit')
        before = self.state()
        self.migration('rollback', expected=72)
        self.assertEqual(before, self.state())

    def test_collision_symlink_lock_and_profile_approval(self):
        (self.src / '.git/ai-agent-sync.lock').mkdir()
        self.migration('plan', expected=73)
        (self.src / '.git/ai-agent-sync.lock').rmdir()
        self.migration('plan')
        self.migration('apply', expected=65, profile='claude-codex')
        target = self.dst / '.claude/CLAUDE.md'
        target.unlink()
        target.symlink_to(self.src / 'dot_claude/CLAUDE.md')
        self.migration('apply', expected=65)

    def test_archived_coordination_metadata_refused_before_the_lock(self):
        # 與其他指令相同：封存協定留下的標記存在時，轉換的每個指令都在取 lock 之前拒絕並原樣保留（#59）
        names = ('ai-agent-cohort.json', 'ai-agent-cohort.lock', 'ai-agent-launch-readers')
        for name in names:
            with self.subTest(command='plan', name=name):
                marker = self.src / '.git' / name
                marker.write_text('existing coordination evidence')
                before = self.state()
                self.assertIn(b'BLOCKED_UNSUPPORTED_COORDINATION', self.migration('plan', expected=73))
                self.assertEqual(before, self.state())
                self.assertFalse((self.src / '.git/ai-agent-sync.lock').exists())
                self.assertFalse(self.backup.exists())
                marker.unlink()
        self.migration('plan')
        marker = self.src / '.git' / names[0]
        marker.write_text('existing coordination evidence')
        before = self.state()
        for command in ('apply', 'verify', 'rollback'):
            with self.subTest(command=command):
                self.assertIn(b'BLOCKED_UNSUPPORTED_COORDINATION', self.migration(command, expected=73))
                self.assertEqual(before, self.state())
                self.assertFalse((self.src / '.git/ai-agent-sync.lock').exists())
        marker.unlink()
        self.migration('apply')

    def test_partial_failure_restores_legacy(self):
        self.migration('plan')
        spec = importlib.util.spec_from_file_location('migration_test_api', SCRIPTS / 'sync-migrate.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        work = self.root / 'work'
        work.mkdir()
        args = SimpleNamespace(command='apply', source=str(self.src), destination=str(self.dst),
                               backup=str(self.backup), branch='main', profile='claude', scanner=str(self.scanner),
                               approve=hashlib.sha256((self.backup / 'manifest.json').read_bytes()).hexdigest())
        engine = module.Migration(args, work)
        original = module.w.atomic
        failed = False
        def injected(path, value):
            nonlocal failed
            if path == self.dst / '.claude/CLAUDE.md' and not failed:
                failed = True
                raise OSError('injected target failure')
            return original(path, value)
        with patch.object(module.w, 'atomic', side_effect=injected):
            with self.assertRaises(OSError):
                engine.run_saved()
        self.assertEqual(self.before, self.state())
        self.assertFalse((self.src / '.git/ai-agent-migration-transaction').exists())

    def test_real_scanner_migration_and_new_skill_redaction(self):
        import random
        self.assertIsNotNone(shutil.which('gitleaks'), 'Gitleaks 8.30.1 required; no skip')
        self.scanner = SCRIPTS / 'scan-secrets.py'
        self.convert()
        self.status()
        rng = random.Random(9245)
        secret = 'gh' + 'p_' + ''.join(rng.choices('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789', k=36))
        for skill in FIXTURE_SKILLS[1:]:
            p = self.src / ('.chezmoitemplates/ai/shared/skills/' + skill + '/SKILL.md')
            old = p.read_bytes()
            p.write_bytes(old + b'\n' + secret.encode() + b'\n')
            output = self.status(expected=67)
            self.assertNotIn(secret.encode(), output)
            self.assertIn(skill.encode(), output)
            p.write_bytes(old)
        self.migration('rollback')
        self.assertEqual(self.before, self.state())

    def test_settings_inventory_and_source_alias_refused(self):
        self.put('dot_claude/private_CLAUDE.md', b'conflicting encoding')
        self.migration('plan', expected=66)
        (self.src / 'dot_claude/private_CLAUDE.md').unlink()
        value = json.loads(self.settings)
        value['hooks'] = {'unexpected': 'not in accepted inventory'}
        self.put('dot_claude/settings.json', json.dumps(value).encode())
        self.migration('plan', expected=66)

    def test_expired_plan_and_changed_git_baseline(self):
        self.migration('plan')
        path = self.backup / 'manifest.json'
        original = path.read_bytes()
        value = json.loads(original)
        value['created'] = 1
        path.write_text(json.dumps(value))
        self.migration('apply', expected=68)
        path.write_bytes(original)
        self.git('config', 'fixture.changed', 'true')
        self.migration('apply', expected=68)

    def test_bootstrap_does_not_enable_unapproved_push(self):
        self.convert()
        token = hashlib.sha256((self.backup / 'manifest.json').read_bytes()).hexdigest()
        self.run_command(['sh', ENGINE, 'plan', '--operation', 'push', '--offline',
                          '--source', self.src, '--destination', self.dst, '--profile', 'claude',
                          '--branch', 'main', '--plan', self.root / 'bad-plan.json',
                          '--baseline', self.backup, '--baseline-id', token], 64)
        # A normal local plan without an explicit bootstrap receipt still requires v2 HEAD.
        self.run_command(['sh', ENGINE, 'plan', '--operation', 'in', '--offline',
                          '--source', self.src, '--destination', self.dst, '--profile', 'claude',
                          '--branch', 'main', '--plan', self.root / 'bad-plan.json', '--scanner', self.scanner], 65)
        self.assertEqual(self.head, self.git('rev-parse', 'HEAD'))

    def test_incoming_codex_target_collision_preserved(self):
        self.convert()
        p = self.dst / '.codex/AGENTS.md'
        p.write_bytes(b'existing independent Codex rules')
        before = self.state()
        self.migration('plan', profile='claude-codex', backup=self.root / 'expansion', expected=66)
        self.assertEqual(before, self.state())

    def test_literal_template_delimiters_preserved_without_execution(self):
        self.segments[0]['text'] += '\nExample {{ output "sh" "-c" "exit 99" }} is documentation.\n'
        rules = ''.join(v['text'] for v in self.segments).encode()
        self.put('dot_claude/CLAUDE.md', rules)
        (self.dst / '.claude/CLAUDE.md').write_bytes(rules)
        self.rules_map.write_text(json.dumps(dict(schema=1, segments=self.segments)))
        before = self.state()
        self.convert()
        self.assertIn(self.segments[0]['text'].encode(), (self.dst / '.claude/CLAUDE.md').read_bytes())
        self.assertEqual((self.dst / '.claude/skills/sample-braces/SKILL.md').read_bytes(), self.skills['sample-braces'])
        self.status()
        after = self.state()
        self.cm('apply', '--force')
        self.assertEqual(after, self.state())
        self.migration('rollback')
        self.assertEqual(before, self.state())

    def test_frontmatter_change_and_external_directory_are_preserved(self):
        p = self.src / 'dot_claude/skills/sample-alpha/SKILL.md'
        original = p.read_bytes()
        p.write_bytes(original.replace(b'description:', b'allowed-tools: Bash\ndescription:'))
        self.migration('plan', expected=66)
        p.write_bytes(original)
        self.migration('plan')
        external = self.dst / '.config'
        external.mkdir()
        self.migration('apply', expected=68)
        self.assertTrue(external.is_dir())
        self.assertEqual(self.before, self.state())

    def test_recovery_journal_preserves_later_edit(self):
        self.migration('plan')
        spec = importlib.util.spec_from_file_location('migration_recovery_api', SCRIPTS / 'sync-migrate.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        work = self.root / 'work'
        work.mkdir()
        args = SimpleNamespace(command='apply', source=str(self.src), destination=str(self.dst),
                               backup=str(self.backup), branch='main', profile='claude', scanner=str(self.scanner),
                               approve=hashlib.sha256((self.backup / 'manifest.json').read_bytes()).hexdigest())
        engine = module.Migration(args, work)
        original = module.w.atomic
        def injected(path, value):
            if path == self.dst / '.claude/skills/dotfiles-sync/SKILL.md':
                (self.dst / '.claude/CLAUDE.md').write_bytes(b'later concurrent edit')
                raise OSError('injected failure')
            return original(path, value)
        with patch.object(module.w, 'atomic', side_effect=injected):
            with self.assertRaises(module.w.Block) as error:
                engine.run_saved()
        self.assertEqual(error.exception.code, 72)
        self.assertTrue((self.src / '.git/ai-agent-migration-transaction/manifest.json').exists())
        later = self.state()
        self.migration('rollback', expected=72)
        self.assertEqual(later, self.state())
        doc = json.loads((self.backup / 'manifest.json').read_bytes())
        entry = doc['after']['target']['.claude/CLAUDE.md']
        (self.dst / '.claude/CLAUDE.md').write_bytes((self.backup / 'blobs' / entry[0]).read_bytes())
        self.migration('rollback')
        self.assertEqual(self.before, self.state())

    def test_profile_expansion_refuses_unknown_shared_template(self):
        self.convert()
        self.put('.chezmoitemplates/ai/shared/unknown.md', b'unknown named definition')
        before = self.state()
        self.migration('plan', profile='claude-codex', backup=self.root / 'expansion', expected=66)
        self.assertEqual(before, self.state())

    def test_bootstrap_baseline_requires_legacy_deletions(self):
        self.convert()
        self.put('dot_claude/CLAUDE.md', self.legacy_rules)
        token = hashlib.sha256((self.backup / 'manifest.json').read_bytes()).hexdigest()
        before = self.state()
        self.run_command(['sh', ENGINE, 'plan', '--operation', 'in', '--offline', '--profile', 'claude',
                          '--source', self.src, '--destination', self.dst, '--branch', 'main',
                          '--baseline', self.backup, '--baseline-id', token,
                          '--plan', self.root / 'bad-plan.json', '--scanner', self.scanner], 66)
        self.assertEqual(before, self.state())

    def test_first_conversion_without_any_codex_directories(self):
        (self.dst / '.codex/auth.json').unlink()
        (self.dst / '.codex').rmdir()
        before = self.state()
        self.convert()
        self.status()
        self.local_in()
        self.cm('apply', '--force')
        self.assertFalse((self.dst / '.codex').exists())
        self.assertFalse((self.dst / '.agents').exists())
        self.migration('rollback')
        self.assertEqual(before, self.state())


    # ---- skill 集合由 source 決定：source 比範本多一個 skill 時擴充 Codex ----

    def added_skill(self, name, homes=('claude',)):
        body = ('---\nname: %s\ndescription: Fixture skill.\n---\n\nFixture body.\n' % name).encode()
        self.put('.chezmoitemplates/ai/shared/skills/%s/SKILL.md' % name, body)
        for home in homes:
            self.put('dot_%s/skills/%s/SKILL.md.tmpl' % (home, name), API['wrapper']('dot_%s/skills/%s/SKILL.md.tmpl' % (home, name)))
        return body

    def claude_only_with_added_skill(self):
        # 已經 commit 的 Claude-only v2 source，之後新增了範本沒有的 skill 並部署
        self.convert()
        self.local_in()
        self.git('add', '-A')
        self.git('commit', '-qm', 'synthetic v2 baseline')
        body = self.added_skill('sample-notes')
        target = self.dst / '.claude/skills/sample-notes/SKILL.md'
        target.parent.mkdir()
        target.write_bytes(body)
        target.chmod(0o644)
        self.git('add', '-A')
        self.git('commit', '-qm', 'synthetic added skill')
        self.assertIn(b'NO_CHANGES', self.status())
        return body

    def test_enable_codex_for_a_source_with_an_added_skill(self):
        body = self.claude_only_with_added_skill()
        claude = self.state()
        expansion = self.root / 'codex-expansion'
        output = self.migration('plan', profile='claude-codex', backup=expansion)
        self.assertEqual(claude, self.state())
        self.assertIn(b'SOURCE: dot_agents/skills/sample-notes/SKILL.md.tmpl create', output)
        self.assertIn(b'TARGET: .agents/skills/sample-notes/SKILL.md create', output)
        self.assertNotIn(b'.chezmoitemplates/ai/shared/skills/sample-notes/SKILL.md', output)
        self.migration('apply', profile='claude-codex', backup=expansion)
        self.status('claude-codex')
        self.local_in(expansion, 'claude-codex')
        expanded = self.state()
        self.cm('apply', '--force')
        self.assertEqual(expanded, self.state())
        for skill in FIXTURE_SKILLS + ('sample-notes',):
            self.assertEqual((self.dst / ('.claude/skills/' + skill + '/SKILL.md')).read_bytes(),
                             (self.dst / ('.agents/skills/' + skill + '/SKILL.md')).read_bytes())
        self.assertEqual((self.dst / '.agents/skills/sample-notes/SKILL.md').read_bytes(), body)
        self.assertEqual((self.src / 'dot_agents/skills/sample-notes/SKILL.md.tmpl').read_bytes(),
                         API['wrapper']('dot_agents/skills/sample-notes/SKILL.md.tmpl'))
        for key, value in claude.items():
            self.assertEqual(expanded[key], value, key)
        self.migration('verify', profile='claude-codex', backup=expansion)
        # 轉換之後又多了一個 skill：先前核准的清單仍然可以復原，後來的檔案不受影響
        later = self.added_skill('later-notes', homes=('claude', 'agents'))
        self.migration('rollback', profile='claude-codex', backup=expansion)
        restored = self.state()
        for key, value in claude.items():
            self.assertEqual(restored[key], value, key)
        # 巢狀版面下 source 也在 HOME 裡面，同一個檔案會以 target/ 開頭再出現一次
        self.assertEqual(sorted(key for key in restored if key not in claude and key.startswith('source/')),
                         ['source/.chezmoitemplates/ai/shared/skills/later-notes/SKILL.md',
                          'source/dot_agents/skills/later-notes/SKILL.md.tmpl',
                          'source/dot_claude/skills/later-notes/SKILL.md.tmpl'])
        self.assertEqual((self.src / '.chezmoitemplates/ai/shared/skills/later-notes/SKILL.md').read_bytes(), later)

    def test_enable_codex_still_refuses_extra_payload_bad_names_and_collisions(self):
        body = self.claude_only_with_added_skill()
        def refused(expected, label, backup):
            before = self.state()
            output = self.migration('plan', profile='claude-codex', backup=self.root / backup, expected=expected)
            self.assertIn(label, output)
            self.assertEqual(before, self.state())
            self.assertFalse((self.root / backup).exists())
        extra = self.src / '.chezmoitemplates/ai/shared/skills/sample-notes/helper.md'
        extra.write_bytes(b'unknown payload')
        refused(66, b'BLOCKED_INVENTORY_MISMATCH', 'extra-payload')
        extra.unlink()
        payload = self.src / 'dot_claude/skills/sample-notes/helper.sh'
        payload.write_bytes(b'unknown payload')
        refused(66, b'BLOCKED_INVENTORY_MISMATCH', 'wrapper-payload')
        payload.unlink()
        # 引擎不會為不合法的名稱產生包裝檔，所以這裡手動放入
        self.put('.chezmoitemplates/ai/shared/skills/Bad_Name/SKILL.md', body)
        self.put('dot_claude/skills/Bad_Name/SKILL.md.tmpl', b'placeholder')
        with self.assertRaises(ValueError):
            API['wrapper']('dot_claude/skills/Bad_Name/SKILL.md.tmpl')
        refused(65, b'INVALID_LAYOUT', 'bad-name')
        for rel in ('.chezmoitemplates/ai/shared/skills/Bad_Name', 'dot_claude/skills/Bad_Name'):
            shutil.rmtree(self.src / rel)
        # 已經存在的 Codex 目標不覆寫，即使內容相同
        existing = self.dst / '.agents/skills/sample-notes/SKILL.md'
        existing.parent.mkdir(parents=True)
        existing.write_bytes(body)
        refused(66, b'BLOCKED_TARGET_COLLISION', 'collision')
        self.assertEqual(existing.read_bytes(), body)


    # ---- v1 轉換讀 source 自己的 skill：名稱與數量都可以和範本不同 ----

    def other_v1_skills(self):
        # 把 v1 夾具換成另一組 skill：拿掉兩個範本名稱，加入兩個範本沒有的
        removed, added = FIXTURE_SKILLS[1:3], ('sample-notes', 'sample-gamma')
        for skill in removed:
            shutil.rmtree(self.src / 'dot_claude/skills' / skill)
            shutil.rmtree(self.dst / '.claude/skills' / skill)
            del self.skills[skill]
        for skill in added:
            data = ('---\nname: ' + skill + '\ndescription: Synthetic legacy fixture for ' + skill + '.\n---\n\n# ' + skill + '\n').encode()
            self.skills[skill] = data
            self.put('dot_claude/skills/' + skill + '/SKILL.md', data)
        self.git('add', '-A')
        self.git('commit', '-qm', 'synthetic legacy baseline with other skills')
        self.cm('apply', '--force')
        return [s for s in self.skills if s != FIXTURE_SKILLS[0]], removed  # sample-braces 留著，內容含字面大括號

    def test_legacy_conversion_follows_the_skills_of_the_source(self):
        names, removed = self.other_v1_skills()
        self.assertEqual(len(names), len(FIXTURE_SKILLS) - 1)
        legacy = self.state()
        output = self.migration('plan')
        self.assertEqual(legacy, self.state())
        for skill in names:
            self.assertIn(('SOURCE: .chezmoitemplates/ai/shared/skills/%s/SKILL.md create' % skill).encode(), output)
            self.assertIn(('SOURCE: dot_claude/skills/%s/SKILL.md remove' % skill).encode(), output)
        for skill in removed:
            self.assertNotIn(skill.encode(), output)
        self.migration('apply')
        self.status()
        self.local_in()
        converted = self.state()
        self.cm('apply', '--force')
        self.assertEqual(converted, self.state())
        for skill in names:
            self.assertEqual((self.dst / ('.claude/skills/' + skill + '/SKILL.md')).read_bytes(), self.skills[skill])
            self.assertFalse((self.src / ('dot_claude/skills/' + skill + '/SKILL.md')).exists())
            self.assertEqual((self.src / ('dot_claude/skills/' + skill + '/SKILL.md.tmpl')).read_bytes(),
                             API['wrapper']('dot_claude/skills/' + skill + '/SKILL.md.tmpl'))
        for skill in removed:
            self.assertFalse((self.src / ('.chezmoitemplates/ai/shared/skills/' + skill)).exists())
            self.assertFalse((self.dst / ('.claude/skills/' + skill)).exists())
        self.migration('verify')
        # 接著擴充 Codex，再依相反順序復原
        expansion = self.root / 'codex-expansion'
        self.migration('plan', profile='claude-codex', backup=expansion)
        self.migration('apply', profile='claude-codex', backup=expansion)
        self.status('claude-codex')
        for skill in names:
            self.assertEqual((self.dst / ('.agents/skills/' + skill + '/SKILL.md')).read_bytes(), self.skills[skill])
        self.migration('rollback', profile='claude-codex', backup=expansion)
        self.assertEqual(converted, self.state())
        self.migration('rollback')
        self.assertEqual(legacy, self.state())

    def test_legacy_conversion_still_refuses_payload_bad_names_and_front_matter(self):
        self.other_v1_skills()
        def refused(expected, label, backup):
            before = self.state()
            output = self.migration('plan', expected=expected, backup=self.root / backup)
            self.assertIn(label, output)
            self.assertEqual(before, self.state())
            self.assertFalse((self.root / backup).exists())
        extra = self.src / 'dot_claude/skills/sample-notes/helper.sh'
        extra.write_bytes(b'unknown payload')
        refused(66, b'BLOCKED_INVENTORY_MISMATCH', 'extra-payload')
        extra.unlink()
        # 沒有 SKILL.md 的目錄不是 skill，裡面的檔案是多餘的內容
        self.put('dot_claude/skills/tools/run.sh', b'unknown payload')
        refused(66, b'BLOCKED_INVENTORY_MISMATCH', 'directory-without-skill')
        shutil.rmtree(self.src / 'dot_claude/skills/tools')
        self.put('dot_claude/skills/Bad_Name/SKILL.md', b'---\nname: Bad_Name\ndescription: Fixture.\n---\n')
        refused(65, b'INVALID_LAYOUT', 'bad-name')
        shutil.rmtree(self.src / 'dot_claude/skills/Bad_Name')
        path = self.src / 'dot_claude/skills/sample-notes/SKILL.md'
        original = path.read_bytes()
        path.write_bytes(original.replace(b'name: sample-notes', b'name: another-name'))
        (self.dst / '.claude/skills/sample-notes/SKILL.md').write_bytes(path.read_bytes())
        refused(66, b'BLOCKED_INVENTORY_MISMATCH', 'front-matter')


    # ---- 第三個產品 agy（#50 第二階段）：examples/agy 與 enable-agy 轉換 ----

    def agy_migration(self, command, expected=0, profile='claude-codex-agy', backup=None,
                      reference=None, mode='enable-agy', src=None, dst=None, extra=()):
        backup = backup or (self.root / 'agy-expansion')
        src, dst = src or self.src, dst or self.dst
        args = ['sh', ENGINE, 'migration', command, '--source', src, '--destination', dst,
                '--backup', backup, '--branch', 'main', '--profile', profile, '--scanner', self.scanner]
        if command == 'plan':
            args += ['--reference', reference or AGY_REFERENCE, '--mode', mode]
        else:
            token = hashlib.sha256((backup / 'manifest.json').read_bytes()).hexdigest()
            args += ['--approve', token]
        return self.run_command(args + list(extra), expected)

    def committed_claude_codex(self):
        # 已 commit 的 claude-codex v2 source，與部署目標一致
        self.convert()
        expansion = self.root / 'codex-base'
        self.migration('plan', profile='claude-codex', backup=expansion)
        self.migration('apply', profile='claude-codex', backup=expansion)
        self.git('add', '-A')
        self.git('commit', '-qm', 'synthetic claude-codex v2 baseline')
        self.assertIn(b'NO_CHANGES', self.status('claude-codex'))

    def committed_codex_only(self):
        # 建立只含 codex（無 .claude/settings.json）的乾淨 v2 source 與部署目標
        src = self.root / 'codex-only-src'
        dst = self.root / 'codex-only-dst'
        src.mkdir()
        dst.mkdir()
        files, _ = API['mapping']('codex')
        for rel in files:
            target = src / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REFERENCE / rel, target)
        self.run_command(['git', '-C', src, 'init', '-b', 'main'])
        self.run_command(['git', '-C', src, 'add', '.'])
        self.run_command(['git', '-C', src, 'commit', '-qm', 'synthetic codex-only baseline'])
        config = self.root / 'codex-config.toml'
        config.write_text('umask = 0o022\n')
        self.run_command(['chezmoi', '--config', config, '--source', src, '--destination', dst,
                          '--cache', self.root / 'codex-cache', '--persistent-state', self.root / 'codex-state.db',
                          '--refresh-externals=never', '--no-tty', 'apply', '--force'])
        return src, dst

    def snapshot_tree(self, src, dst):
        result = {}
        for label, root in [('source', src), ('target', dst)]:
            for p in root.rglob('*'):
                if p.is_symlink():
                    result[label + '/' + p.relative_to(root).as_posix()] = ('symlink', os.readlink(p))
                elif p.is_file():
                    result[label + '/' + p.relative_to(root).as_posix()] = (p.read_bytes(), p.stat().st_mode)
        return result

    def expected_gemini_rules(self, src):
        return (API['BANNER']
                + API['decode_shared']((src / '.chezmoitemplates/ai/shared/instructions.md').read_bytes())
                + b'\n'
                + API['decode_shared']((AGY_REFERENCE / '.chezmoitemplates/ai/adapters/agy.md').read_bytes()))

    def test_enable_agy_claude_codex_apply_verify_and_rollback(self):
        self.committed_claude_codex()
        before = self.state()
        old_ignore = (self.src / '.chezmoiignore').read_bytes()
        agy_backup = self.root / 'agy-backup'
        output = self.agy_migration('plan', profile='claude-codex-agy', backup=agy_backup)
        self.assertEqual(before, self.state())
        self.assertIn(b'SOURCE: .chezmoitemplates/ai/adapters/agy.md create', output)
        self.assertIn(b'SOURCE: dot_gemini/GEMINI.md.tmpl create', output)
        self.assertIn(b'SOURCE: .chezmoiignore replace', output)
        self.assertIn(b'TARGET: .gemini/GEMINI.md create', output)
        self.agy_migration('apply', profile='claude-codex-agy', backup=agy_backup)
        self.agy_migration('verify', profile='claude-codex-agy', backup=agy_backup)
        # apply 不動 HEAD／index：此時目標零 drift（exit 0，沒有 TARGET 行），commit 之後才是 NO_CHANGES
        pre_commit_status = self.status('claude-codex-agy')
        self.assertIn(b'OK: source changes within v2 scope', pre_commit_status)
        self.assertNotIn(b'TARGET:', pre_commit_status)
        self.assertEqual((self.dst / '.gemini/GEMINI.md').read_bytes(), self.expected_gemini_rules(self.src))
        for skill in FIXTURE_SKILLS:
            self.assertEqual((self.dst / ('.gemini/skills/' + skill + '/SKILL.md')).read_bytes(),
                             (self.dst / ('.claude/skills/' + skill + '/SKILL.md')).read_bytes())
        expected_ignore = old_ignore + b'\n# agy exclusions\n' + (AGY_REFERENCE / '.chezmoiignore').read_bytes()
        self.assertEqual((self.src / '.chezmoiignore').read_bytes(), expected_ignore)
        self.assertEqual((self.src / '.chezmoiignore').read_bytes().count(b'# agy exclusions'), 1)
        after = self.state()
        for key, value in before.items():
            if key.startswith(('target/.claude/', 'target/.codex/', 'target/.agents/', 'target/.config/ai-agent/')):
                self.assertEqual(after[key], value, key)
        self.cm('apply', '--force')
        self.assertEqual(after, self.state())
        # enable-agy 的 backup 不是給 offline baseline 用的（發布不經過 baseline_manifest）
        token = hashlib.sha256((agy_backup / 'manifest.json').read_bytes()).hexdigest()
        bad_in = self.run_command(['sh', ENGINE, 'plan', '--operation', 'in', '--offline',
                                   '--source', self.src, '--destination', self.dst, '--branch', 'main',
                                   '--profile', 'claude-codex-agy', '--baseline', agy_backup, '--baseline-id', token,
                                   '--plan', self.root / 'bad-agy-in.json', '--scanner', self.scanner], 65)
        self.assertIn(b'INVALID_BASELINE', bad_in)
        self.run_command(['sh', ENGINE, 'plan', '--operation', 'push', '--offline',
                          '--source', self.src, '--destination', self.dst, '--branch', 'main',
                          '--profile', 'claude-codex-agy', '--baseline', agy_backup, '--baseline-id', token,
                          '--plan', self.root / 'bad-agy-push.json', '--scanner', self.scanner], 64)
        self.agy_migration('rollback', profile='claude-codex-agy', backup=agy_backup)
        self.assertEqual(before, self.state())
        self.assertFalse((self.src / 'dot_gemini').exists())
        self.assertFalse((self.dst / '.gemini').exists())
        # 重新套用並 commit 後，新 profile 的 status 回報 NO_CHANGES
        second_backup = self.root / 'agy-backup-committed'
        self.agy_migration('plan', profile='claude-codex-agy', backup=second_backup)
        self.agy_migration('apply', profile='claude-codex-agy', backup=second_backup)
        self.agy_migration('verify', profile='claude-codex-agy', backup=second_backup)
        self.git('add', '-A')
        self.git('commit', '-qm', 'synthetic commit enable-agy')
        self.assertIn(b'NO_CHANGES', self.status('claude-codex-agy'))

    def test_enable_agy_claude_only_and_codex_only(self):
        # claude -> claude-agy
        self.convert()
        self.git('add', '-A')
        self.git('commit', '-qm', 'synthetic claude-only baseline')
        before_claude = self.state()
        claude_backup = self.root / 'claude-agy-backup'
        self.agy_migration('plan', profile='claude-agy', backup=claude_backup)
        self.agy_migration('apply', profile='claude-agy', backup=claude_backup)
        self.agy_migration('verify', profile='claude-agy', backup=claude_backup)
        claude_status = self.status('claude-agy')
        self.assertIn(b'OK: source changes within v2 scope', claude_status)
        self.assertNotIn(b'TARGET:', claude_status)
        self.assertEqual((self.dst / '.gemini/GEMINI.md').read_bytes(), self.expected_gemini_rules(self.src))
        self.assertFalse((self.dst / '.codex/AGENTS.md').exists())
        self.assertFalse((self.src / 'dot_codex').exists())
        after_claude = self.state()
        self.cm('apply', '--force')
        self.assertEqual(after_claude, self.state())
        self.agy_migration('rollback', profile='claude-agy', backup=claude_backup)
        self.assertEqual(before_claude, self.state())

        # codex -> codex-agy（沒有 .claude/settings.json）
        codex_src, codex_dst = self.committed_codex_only()
        self.assertFalse((codex_dst / '.claude').exists())
        before_codex = self.snapshot_tree(codex_src, codex_dst)
        codex_backup = self.root / 'codex-agy-backup'
        self.agy_migration('plan', profile='codex-agy', backup=codex_backup, src=codex_src, dst=codex_dst)
        self.agy_migration('apply', profile='codex-agy', backup=codex_backup, src=codex_src, dst=codex_dst)
        self.agy_migration('verify', profile='codex-agy', backup=codex_backup, src=codex_src, dst=codex_dst)
        status_out = self.run_command(['sh', codex_dst / '.config/ai-agent/bin/sync.sh', 'status',
                                       '--source', codex_src, '--destination', codex_dst,
                                       '--profile', 'codex-agy', '--scanner', self.scanner])
        self.assertIn(b'OK: source changes within v2 scope', status_out)
        self.assertNotIn(b'TARGET:', status_out)
        self.assertFalse((codex_dst / '.claude').exists())
        self.assertEqual((codex_dst / '.gemini/GEMINI.md').read_bytes(), self.expected_gemini_rules(codex_src))
        self.assertEqual((codex_dst / '.gemini/skills/dotfiles-sync/SKILL.md').read_bytes(),
                         (codex_dst / '.agents/skills/dotfiles-sync/SKILL.md').read_bytes())
        self.agy_migration('rollback', profile='codex-agy', backup=codex_backup, src=codex_src, dst=codex_dst)
        self.assertEqual(before_codex, self.snapshot_tree(codex_src, codex_dst))

    def test_enable_agy_refusals(self):
        self.committed_claude_codex()
        def refused(expected, label, name, profile='claude-codex-agy', reference=None):
            before = self.state()
            backup = self.root / ('refused-' + name)
            out = self.agy_migration('plan', expected=expected, profile=profile, backup=backup, reference=reference)
            self.assertIn(label, out)
            self.assertEqual(before, self.state())
            self.assertFalse(backup.exists())

        # 不合法的 profile 轉換
        refused(65, b'INVALID_PROFILE_TRANSITION', 'agy-only', profile='agy')
        refused(65, b'INVALID_PROFILE_TRANSITION', 'claude-codex', profile='claude-codex')

        # 目標碰撞：既有的 .gemini/GEMINI.md
        gemini_target = self.dst / '.gemini/GEMINI.md'
        gemini_target.parent.mkdir(parents=True, exist_ok=True)
        gemini_target.write_bytes(b'existing independent Gemini rules\n')
        refused(66, b'BLOCKED_TARGET_COLLISION', 'existing-target')
        gemini_target.unlink()
        gemini_target.parent.rmdir()

        # 來源已存在 dot_gemini/ 檔案
        self.put('dot_gemini/GEMINI.md.tmpl', API['wrapper']('dot_gemini/GEMINI.md.tmpl'))
        refused(66, b'BLOCKED_EXISTING_AGY', 'existing-source')
        (self.src / 'dot_gemini/GEMINI.md.tmpl').unlink()
        (self.src / 'dot_gemini').rmdir()

        # 舊目標有 drift
        claude_target = self.dst / '.claude/CLAUDE.md'
        original_claude = claude_target.read_bytes()
        claude_target.write_bytes(b'drifted local claude rules\n')
        refused(2, b'DRIFT', 'drifted-target')
        claude_target.write_bytes(original_claude)

        # reference 缺少 adapter
        bad_ref = self.root / 'bad-agy-ref'
        shutil.copytree(AGY_REFERENCE, bad_ref)
        (bad_ref / '.chezmoitemplates/ai/adapters/agy.md').unlink()
        refused(65, b'INVALID_REFERENCE', 'missing-adapter', reference=bad_ref)

        # 已存在 # agy exclusions 標記的 .chezmoiignore 不可重複附加
        ignore_path = self.src / '.chezmoiignore'
        original_ignore = ignore_path.read_bytes()
        ignore_path.write_bytes(original_ignore + b'\n# agy exclusions\n')
        refused(66, b'BLOCKED_EXISTING_AGY', 'duplicate-ignore-marker')
        ignore_path.write_bytes(original_ignore)

        # 已轉換的 source 上再跑第二次必須拒絕
        first_backup = self.root / 'agy-first'
        self.agy_migration('plan', profile='claude-codex-agy', backup=first_backup)
        self.agy_migration('apply', profile='claude-codex-agy', backup=first_backup)
        refused(66, b'BLOCKED_EXISTING_AGY', 'second-run')

    def test_enable_agy_generates_wrapper_for_added_skill(self):
        self.committed_claude_codex()
        body = self.added_skill('sample-notes', homes=('claude', 'agents'))
        for rel in ('.claude/skills/sample-notes/SKILL.md', '.agents/skills/sample-notes/SKILL.md'):
            target = self.dst / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body)
            target.chmod(0o644)
        self.git('add', '-A')
        self.git('commit', '-qm', 'synthetic added skill before agy')
        self.assertIn(b'NO_CHANGES', self.status('claude-codex'))
        before = self.state()
        backup = self.root / 'agy-added-skill'
        output = self.agy_migration('plan', profile='claude-codex-agy', backup=backup)
        self.assertIn(b'SOURCE: dot_gemini/skills/sample-notes/SKILL.md.tmpl create', output)
        self.assertIn(b'TARGET: .gemini/skills/sample-notes/SKILL.md create', output)
        self.agy_migration('apply', profile='claude-codex-agy', backup=backup)
        self.agy_migration('verify', profile='claude-codex-agy', backup=backup)
        skill_status = self.status('claude-codex-agy')
        self.assertIn(b'OK: source changes within v2 scope', skill_status)
        self.assertNotIn(b'TARGET:', skill_status)
        self.assertEqual((self.src / 'dot_gemini/skills/sample-notes/SKILL.md.tmpl').read_bytes(),
                         API['wrapper']('dot_gemini/skills/sample-notes/SKILL.md.tmpl'))
        self.assertEqual((self.dst / '.gemini/skills/sample-notes/SKILL.md').read_bytes(), body)
        after = self.state()
        self.cm('apply', '--force')
        self.assertEqual(after, self.state())
        self.agy_migration('rollback', profile='claude-codex-agy', backup=backup)
        self.assertEqual(before, self.state())

    def test_examples_agy_wrappers_and_chezmoi_render(self):
        for rel in ('dot_gemini/GEMINI.md.tmpl', 'dot_gemini/skills/dotfiles-sync/SKILL.md.tmpl'):
            self.assertEqual((AGY_REFERENCE / rel).read_bytes(), API['wrapper'](rel))
        overlay_src = self.root / 'overlay-src'
        overlay_dst = self.root / 'overlay-dst'
        shutil.copytree(REFERENCE, overlay_src)
        overlay_dst.mkdir()
        for rel in ('.chezmoitemplates/ai/adapters/agy.md',
                    'dot_gemini/GEMINI.md.tmpl',
                    'dot_gemini/skills/dotfiles-sync/SKILL.md.tmpl'):
            dest = overlay_src / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(AGY_REFERENCE / rel, dest)
        ignore_path = overlay_src / '.chezmoiignore'
        ignore_path.write_bytes(ignore_path.read_bytes() + b'\n# agy exclusions\n'
                                + (AGY_REFERENCE / '.chezmoiignore').read_bytes())
        config = self.root / 'overlay-config.toml'
        config.write_text('umask = 0o022\n')
        self.run_command(['chezmoi', '--config', config, '--source', overlay_src, '--destination', overlay_dst,
                          '--cache', self.root / 'overlay-cache', '--persistent-state', self.root / 'overlay-state.db',
                          '--refresh-externals=never', '--no-tty', 'apply', '--force'])
        actual = sorted(p.relative_to(overlay_dst).as_posix() for p in overlay_dst.rglob('*') if p.is_file())
        self.assertEqual(actual, sorted(API['mapping']('claude-codex-agy')[1]))

    def test_agy_upgrade_order_and_repository_profile_on_second_machine(self):
        # 驗證文件裡的升級順序與結果碼：
        # 1. 兩台機器先在 claude-codex（已收到第一階段引擎）
        # 2. 第一台做 enable-agy 轉換並用正常 push plan 發布
        # 3. 第二台若未設 repository_profile 會看到 BLOCKED_OUT_OF_SCOPE_HISTORY；
        #    設 repository_profile=claude-codex-agy 後套用並維持 NO_CHANGES，且不建立任何 .gemini 目標
        self.committed_claude_codex()
        remote = self.root / 'agy-remote.git'
        self.run_command(['git', 'init', '--bare', '-b', 'main', remote])
        self.git('push', str(remote), 'main')

        # 第二台機器：clone 自同一遠端，部署 claude-codex（沒有 .gemini/）
        m2_src = self.root / 'machine2-src'
        m2_dst = self.root / 'machine2-dst'
        m2_dst.mkdir()
        self.run_command(['git', 'clone', str(remote), m2_src])
        config = self.root / 'm2-config.toml'
        config.write_text('umask = 0o022\n')
        self.run_command(['chezmoi', '--config', config, '--source', m2_src, '--destination', m2_dst,
                          '--cache', self.root / 'm2-cache', '--persistent-state', self.root / 'm2-state.db',
                          '--refresh-externals=never', '--no-tty', 'apply', '--force'])
        m2_engine = m2_dst / '.config/ai-agent/bin/sync.sh'
        self.assertIn(b'NO_CHANGES', self.run_command(['sh', m2_engine, 'status', '--source', m2_src,
                                                       '--destination', m2_dst, '--profile', 'claude-codex',
                                                       '--scanner', self.scanner]))
        self.assertFalse((m2_dst / '.gemini').exists())

        # 第一台執行 enable-agy 轉換，並直接透過 push plan 發布（不需要 --baseline）
        backup = self.root / 'm1-agy-backup'
        self.agy_migration('plan', profile='claude-codex-agy', backup=backup)
        self.agy_migration('apply', profile='claude-codex-agy', backup=backup)
        self.agy_migration('verify', profile='claude-codex-agy', backup=backup)
        m1_engine = self.dst / '.config/ai-agent/bin/sync.sh'
        push_plan = self.root / 'm1-push-plan.json'
        self.run_command(['sh', m1_engine, 'plan', '--operation', 'push',
                          '--source', self.src, '--destination', self.dst,
                          '--remote', remote, '--branch', 'main', '--profile', 'claude-codex-agy',
                          '--plan', push_plan, '--scanner', self.scanner,
                          '--author-name', 'Fixture', '--author-email', 'fixture@example.test',
                          '--message', 'chore: enable agy'])
        push_id = hashlib.sha256(push_plan.read_bytes()).hexdigest()
        self.run_command(['sh', m1_engine, 'push',
                          '--source', self.src, '--destination', self.dst,
                          '--remote', remote, '--branch', 'main', '--profile', 'claude-codex-agy',
                          '--plan', push_plan, '--scanner', self.scanner,
                          '--author-name', 'Fixture', '--author-email', 'fixture@example.test',
                          '--message', 'chore: enable agy', '--approve', push_id])
        self.assertIn(b'NO_CHANGES', self.status('claude-codex-agy'))

        # 第二台未設 repository_profile：面對轉換 commit 看到 BLOCKED_OUT_OF_SCOPE_HISTORY（exit 66）
        m2_before = self.snapshot_tree(m2_src, m2_dst)
        bad_plan = self.root / 'm2-blocked-plan.json'
        out = self.run_command(['sh', m2_engine, 'plan', '--operation', 'in',
                                '--source', m2_src, '--destination', m2_dst,
                                '--remote', remote, '--branch', 'main', '--profile', 'claude-codex',
                                '--plan', bad_plan, '--scanner', self.scanner], 66)
        self.assertIn(b'BLOCKED_OUT_OF_SCOPE_HISTORY', out)
        self.assertFalse(bad_plan.exists())
        self.assertEqual(m2_before, self.snapshot_tree(m2_src, m2_dst))

        # 第二台設 repository_profile=claude-codex-agy、保留 profile=claude-codex：
        # 套用 commit 後維持 NO_CHANGES，且不會建立任何 .gemini 目標
        in_plan = self.root / 'm2-in-plan.json'
        self.run_command(['sh', m2_engine, 'plan', '--operation', 'in',
                          '--source', m2_src, '--destination', m2_dst,
                          '--remote', remote, '--branch', 'main',
                          '--profile', 'claude-codex', '--repository-profile', 'claude-codex-agy',
                          '--plan', in_plan, '--scanner', self.scanner])
        in_id = hashlib.sha256(in_plan.read_bytes()).hexdigest()
        self.run_command(['sh', m2_engine, 'in',
                          '--source', m2_src, '--destination', m2_dst,
                          '--remote', remote, '--branch', 'main',
                          '--profile', 'claude-codex', '--repository-profile', 'claude-codex-agy',
                          '--plan', in_plan, '--scanner', self.scanner, '--approve', in_id])
        self.assertIn(b'NO_CHANGES', self.run_command(['sh', m2_engine, 'status', '--source', m2_src,
                                                       '--destination', m2_dst,
                                                       '--profile', 'claude-codex',
                                                       '--repository-profile', 'claude-codex-agy',
                                                       '--scanner', self.scanner]))
        self.assertFalse((m2_dst / '.gemini').exists())
        self.assertTrue((m2_src / '.chezmoitemplates/ai/adapters/agy.md').is_file())


if __name__ == '__main__':
    unittest.main()
