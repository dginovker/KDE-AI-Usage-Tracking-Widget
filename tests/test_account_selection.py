import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from test_reset_info import snapshot


class AccountSelectionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.config = self.root / 'ai-usage/accounts.json'
        self.config.parent.mkdir()
        self.entries = [{'email': email, 'home': str(self.root / email)} for email in ['a@example.com', 'b@example.com']]
        self.config.write_text(json.dumps({'claude': self.entries, 'codex': self.entries}))
        for target, value in [('CACHE', self.root / 'cache'), ('HISTORY_CACHE', self.root / 'history.json'),
                              ('ERROR_CACHE', self.root / 'errors.json'), ('LOOKUP_LOG', self.root / 'lookups.jsonl')]:
            p = patch.object(snapshot, target, value)
            p.start(); self.addCleanup(p.stop)
        p = patch.dict(os.environ, {'XDG_CONFIG_HOME': str(self.root)})
        p.start(); self.addCleanup(p.stop)
        p = patch('sys.argv', ['widget'])
        p.start(); self.addCleanup(p.stop)

    def select(self, email, lookup=None):
        lookup = lookup if lookup is not None else Mock(side_effect=lambda **kwargs: snapshot.blank_provider())
        with patch('sys.argv', ['widget', '--claude-account=' + email]):
            return snapshot.account_provider('claude', lookup)

    def test_initial_default_and_explicit_selection_use_exact_store(self):
        lookup = Mock(side_effect=lambda **kwargs: snapshot.blank_provider())
        first = self.select('', lookup)
        second = self.select('b@example.com', lookup)
        self.assertEqual(first['account'], 'a@example.com')
        self.assertEqual(second['accounts'], ['a@example.com', 'b@example.com'])
        self.assertEqual(second['_account'], 'b@example.com')
        self.assertEqual(lookup.call_args.kwargs, {'home': self.root / 'b@example.com', 'email': 'b@example.com'})
        self.assertNotEqual(lookup.call_args_list[0], lookup.call_args_list[1])

    def test_unknown_selection_does_not_use_another_login(self):
        lookup = Mock()
        data = self.select('missing@example.com', lookup)
        lookup.assert_not_called()
        self.assertFalse(data['available'])
        self.assertIn('missing@example.com is not configured', data['error'])
        self.assertEqual(data['accounts'], ['a@example.com', 'b@example.com'])

    def test_unconfigured_native_mode_and_missing_explicit_account(self):
        self.config.unlink()
        lookup = Mock(return_value={'native': True})
        self.assertEqual(self.select('', lookup), {'native': True})
        lookup.reset_mock()
        self.assertIn('not configured', self.select('a@example.com', lookup)['error'])
        lookup.assert_not_called()

    def test_invalid_registry_is_an_explicit_error(self):
        for config in ['broken', '[]', '{"claude": []}', json.dumps({'claude': self.entries * 2}),
                       '{"claude": [{"email": "a@example.com", "home": "relative"}]}',
                       '{"claude": [{"email": "a@example.com"}]}']:
            with self.subTest(config=config):
                self.config.write_text(config)
                lookup = Mock()
                self.assertFalse(self.select('', lookup)['available'])
                lookup.assert_not_called()

    def test_claude_verifies_live_identity_before_quota(self):
        usage = {'five_hour': {'utilization': 20}, 'seven_day': {'utilization': 40}, 'limits': []}
        with patch.object(snapshot, 'claude_token', return_value='test-token'), patch.object(snapshot, 'http') as http:
            http.side_effect = [{'account': {'email': 'a@example.com'}}, usage]
            data = snapshot.claude(self.root, 'a@example.com')
            self.assertTrue(data['available'])
            self.assertEqual(data['account'], 'a@example.com')
            self.assertEqual(data['current']['used'], 20)
            self.assertTrue(http.call_args_list[0].args[0].endswith('/profile'))
            http.reset_mock()
            http.side_effect = [{'account': {'email': 'wrong@example.com'}}]
            data = snapshot.claude(self.root, 'a@example.com')
            self.assertFalse(data['available'])
            self.assertIn('signed in as wrong@example.com', data['error'])
            self.assertEqual(http.call_count, 1)

    def test_claude_revalidates_identity_after_refresh(self):
        from urllib.error import HTTPError
        expired = HTTPError('https://example.com/usage', 401, 'expired', {}, None)
        self.addCleanup(expired.close)
        with patch.object(snapshot, 'claude_token', side_effect=['old-test', 'new-test']), patch.object(snapshot, 'http') as http:
            http.side_effect = [{'account': {'email': 'a@example.com'}}, expired,
                                {'account': {'email': 'wrong@example.com'}}]
            data = snapshot.claude(self.root, 'a@example.com')
        self.assertFalse(data['available'])
        self.assertIn('signed in as wrong@example.com', data['error'])
        self.assertEqual(http.call_count, 3)
        self.assertTrue(http.call_args.args[0].endswith('/profile'))

    def test_claude_expired_refresh_token_requires_sign_in_without_request(self):
        stale = int(time.time() * 1000) - 60000
        snapshot.save(self.root / '.credentials.json', {'claudeAiOauth': {'accessToken': 'old', 'refreshToken': 'old', 'expiresAt': stale, 'refreshTokenExpiresAt': stale, 'scopes': []}})
        with patch.object(snapshot, 'http') as http:
            data = snapshot.claude(self.root, 'a@example.com')
        http.assert_not_called()
        self.assertIn('Claude: sign in required: refresh token expired today', data['error'])

    def test_claude_unwritable_credentials_do_not_spend_refresh_token(self):
        stale = int(time.time() * 1000) - 60000
        snapshot.save(self.root / '.credentials.json', {'claudeAiOauth': {'accessToken': 'old', 'refreshToken': 'old', 'expiresAt': stale, 'scopes': []}})
        with patch.object(snapshot, 'http') as http, patch.object(snapshot, 'save', side_effect=OSError(28, 'No space left on device')):
            data = snapshot.claude(self.root, 'a@example.com')
        http.assert_not_called()
        self.assertIn('credentials not writable, refresh skipped to keep login', data['error'])

    def test_codex_uses_selected_home_and_checks_account_before_limits(self):
        binary = self.root / 'codex'
        binary.write_text('''#!/usr/bin/env python3
import json, os, sys
for line in sys.stdin:
    req = json.loads(line)
    if 'id' not in req: continue
    with open(sys.argv[0] + '.log', 'a') as f: f.write(json.dumps([req['method'], os.environ['CODEX_HOME']]) + '\\n')
    if req['method'] == 'account/read': result = {'account': {'email': 'a@example.com'}}
    elif req['method'] == 'initialize': result = {}
    else: result = {'rateLimits': {}, 'rateLimitResetCredits': {'availableCount': 0}}
    sys.stdout.write(json.dumps({'method': 'account/updated', 'params': {}}) + '\\n' + json.dumps({'id': req['id'], 'result': result}) + '\\n')
    sys.stdout.flush()
''')
        binary.chmod(0o755)
        home = self.root / 'a@example.com'
        result, issue = snapshot.codex_attempt(str(binary), time.monotonic() + 5, {'availableCount': 0}, home, 'a@example.com')
        self.assertIsNone(issue)
        log = Path(str(binary) + '.log')
        calls = [json.loads(line) for line in log.read_text().splitlines()]
        self.assertEqual([row[0] for row in calls], ['initialize', 'account/read', 'account/rateLimits/read'])
        self.assertTrue(all(row[1] == str(home) for row in calls))
        log.unlink()
        result, issue = snapshot.codex_attempt(str(binary), time.monotonic() + 5, None, home, 'b@example.com')
        self.assertIsNone(result)
        self.assertIn('expected b@example.com, signed in as a@example.com', issue['reason'])
        self.assertNotIn('account/rateLimits/read', log.read_text())

    def test_selected_codex_never_substitutes_cached_or_transcript_quota(self):
        home = self.root / 'a@example.com'; home.mkdir()
        (home / 'auth.json').write_text(json.dumps({'tokens': {'account_id': 'test-account'}}))
        cache = snapshot.CACHE / 'accounts/a%40example.com/codex-usage.json'
        snapshot.save(cache, {'account': 'test-account', 'windows': {'10080': {'used_percent': 99}}, 'observed_at': time.time()})
        issue = {'stage': 'account identity', 'reason': 'wrong account', 'message': '', 'stderr': '', 'timeout': False}
        with patch.object(snapshot, 'codex_attempt', return_value=(None, issue)), patch.object(snapshot, 'codex_local_usage') as local:
            data = snapshot.codex_usage(home, 'a@example.com')
        local.assert_not_called()
        self.assertFalse(data['available'])
        self.assertIsNone(data['weekly']['used'])
        self.assertIn('wrong account', data['error'])

    def test_codex_cache_files_are_separate_for_each_selection(self):
        for email, used in [('a@example.com', 10), ('b@example.com', 60)]:
            home = self.root / email; home.mkdir()
            (home / 'auth.json').write_text(json.dumps({'tokens': {'account_id': email}}))
            result = {'rateLimits': {'weekly': {'windowDurationMins': 10080, 'usedPercent': used, 'resetsAt': 4102444800}}}
            with patch.object(snapshot, 'codex_attempt', return_value=(result, None)), patch.object(snapshot, 'track_codex_reset', return_value=''):
                self.assertEqual(snapshot.codex_usage(home, email)['weekly']['used'], used)
        for email, used in [('a@example.com', 10), ('b@example.com', 60)]:
            cache = snapshot.CACHE / 'accounts' / snapshot.parse.quote(email, safe='') / 'codex-usage.json'
            self.assertEqual(snapshot.load(cache)['windows']['10080']['usedPercent'], used)

    def test_switching_back_preserves_each_accounts_history(self):
        history = {}
        for email, used in [('a@example.com', 10), ('b@example.com', 60), ('a@example.com', 20)]:
            data = snapshot.blank_provider({'_account': email})
            data.update(current={'used': used, 'reset': 4102440000}, weekly={'used': used / 2, 'reset': 4102444800})
            snapshot.update_history({'claude': data}, history)
        self.assertEqual([row['current_used'] for row in history['claude:a@example.com']], [10, 20])
        self.assertEqual([row['current_used'] for row in history['claude:b@example.com']], [60])

    def test_error_history_and_failure_counts_are_account_separated(self):
        a = {'claude': {'account': 'a@example.com', 'error': 'Oct 30 17:00 - Claude: a failed'}}
        b = {'claude': {'account': 'b@example.com', 'available': True}}
        snapshot.error_history(a, ['claude'], snapshot.log_lookups(a, ['claude']))
        rates = snapshot.log_lookups(b, ['claude'])
        self.assertEqual(rates, {'claude': (0, 1)})
        self.assertEqual(snapshot.error_history(b, ['claude'], rates), [])
        rates = snapshot.log_lookups(a, ['claude'])
        self.assertEqual(rates, {'claude': (2, 2)})
        self.assertIn('a failed', snapshot.error_history(a, ['claude'], rates)[0])

    def test_widget_selection_persists_clears_previous_quota_and_passes_exact_flags(self):
        source = (Path(__file__).parents[1] / 'plasmoid/contents/ui/main.qml').read_text()
        functions = source[source.index('    function quote('):source.index('    function stopwatch(')]
        script = '''
const assert = require('node:assert/strict');
const Plasmoid = {configuration: {claudeAccount: 'a@example.com', codexAccount: 'c@example.com'}};
let loading = false, snapshot = {claude: {accounts: ['a@example.com', 'b@example.com'], weekly: {used: 90}}, errors: ['old error']};
let activeSource = '', requestedAccounts = '', refreshStarted = 0, clock = 0;
const providers = ['claude', 'codex'], helperPath = '/tmp/widget.py', calls = [];
const executable = {connectSource: value => calls.push(value)};
let piAccount = 'a@example.com', piSource = '';
const piCalls = [], piExecutable = {connectSource: value => piCalls.push(value)};
function provider(name) { return snapshot[name] || {}; }
''' + functions + '''
selectAccount('claude', 'b@example.com');
assert.match(piCalls[0], /pi-anthropic-account" use 'b@example.com' # /);
assert.equal(Plasmoid.configuration.claudeAccount, 'b@example.com');
assert.equal(Plasmoid.configuration.codexAccount, 'c@example.com');
assert.equal(snapshot.claude.weekly, undefined);
assert.deepEqual(snapshot.claude.accounts, ['a@example.com', 'b@example.com']);
assert.deepEqual(snapshot.errors, []);
assert.equal(loading, true);
assert.match(calls[0], /--claude-account='b@example.com'/);
assert.match(calls[0], /--codex-account='c@example.com'/);
selectAccount('claude', 'a@example.com');
assert.equal(calls.length, 1);
assert.equal(Plasmoid.configuration.claudeAccount, 'a@example.com');
assert.equal(snapshot.claude.account, 'a@example.com');
loading = false;
refreshData();
assert.equal(calls.length, 2);
assert.match(calls[1], /--claude-account='a@example.com'/);
'''
        subprocess.run(['node', '-e', script], check=True, capture_output=True, text=True)

    def test_rapid_switches_coalesce_without_applying_previous_accounts(self):
        source = (Path(__file__).parents[1] / 'plasmoid/contents/ui/main.qml').read_text()
        functions = source[source.index('    function quote('):source.index('    function stopwatch(')]
        handler = source.split('id: executable;', 1)[1].split('onNewData: function(sourceName, data) {', 1)[1].split('\n    P5Support.DataSource {', 1)[0].rsplit('\n    }', 1)[0]
        script = '''
const assert = require('node:assert/strict');
const Plasmoid = {configuration: {claudeAccount: 'a@example.com', codexAccount: 'c@example.com'}};
let loading = false, activeSource = '', requestedAccounts = '', refreshStarted = 0, clock = 0;
let snapshot = {claude: {accounts: ['a@example.com', 'b@example.com'], weekly: {used: 90}},
    codex: {accounts: ['c@example.com', 'd@example.com'], weekly: {used: 80}}};
const providers = ['claude', 'codex'], helperPath = '/tmp/widget.py', calls = [];
const executable = {connectSource: source => calls.push(source)};
let piAccount = '', piSource = '';
const piExecutable = {connectSource() {}};
const Qt = {formatTime: () => '17:00'};
function i18n(text) { return text; }
function provider(name) { return snapshot[name] || {}; }
function disconnectSource() {}
''' + functions + '''
const root = {get activeSource() { return activeSource; }, set activeSource(value) { activeSource = value; },
    get loading() { return loading; }, set loading(value) { loading = value; },
    get requestedAccounts() { return requestedAccounts; },
    get snapshot() { return snapshot; }, set snapshot(value) { snapshot = value; },
    selectionKey, refreshData, accountName, provider};
function receive(sourceName, data) {
''' + handler + '''
refreshData();
const old = activeSource;
selectAccount('claude', 'b@example.com');
selectAccount('codex', 'd@example.com');
selectAccount('claude', 'a@example.com');
assert.equal(calls.length, 1);
assert.equal(snapshot.claude.weekly, undefined);
assert.equal(snapshot.codex.weekly, undefined);
receive(old, {stdout: JSON.stringify({claude: {account: 'a@example.com', weekly: {used: 99}}, codex: {account: 'c@example.com'}})});
assert.equal(calls.length, 2);
assert.match(activeSource, /--claude-account='a@example.com'/);
assert.match(activeSource, /--codex-account='d@example.com'/);
assert.equal(snapshot.claude.weekly, undefined);
assert.equal(snapshot.codex.weekly, undefined);
assert.equal(loading, true);
const fresh = activeSource;
receive(old, {stdout: JSON.stringify({claude: {account: 'wrong@example.com'}})});
assert.equal(activeSource, fresh);
receive(fresh, {stdout: JSON.stringify({claude: {account: 'a@example.com', weekly: {used: 10}}, codex: {account: 'd@example.com', weekly: {used: 20}}})});
assert.equal(loading, false);
assert.equal(snapshot.claude.weekly.used, 10);
assert.equal(snapshot.codex.weekly.used, 20);
'''
        subprocess.run(['node', '-e', script], check=True, capture_output=True, text=True)

    def test_widget_discards_old_response_and_persists_initial_choices(self):
        source = (Path(__file__).parents[1] / 'plasmoid/contents/ui/main.qml').read_text()
        handler = source.split('id: executable;', 1)[1].split('onNewData: function(sourceName, data) {', 1)[1].split('\n    P5Support.DataSource {', 1)[0]
        handler = handler.rsplit('\n    }', 1)[0]
        script = '''
const assert = require('node:assert/strict');
const Plasmoid = {configuration: {claudeAccount: '', codexAccount: 'saved@example.com'}};
let refreshes = 0;
const key = () => JSON.stringify([Plasmoid.configuration.claudeAccount, Plasmoid.configuration.codexAccount]);
const root = {activeSource: 'fresh', requestedAccounts: key(), loading: true, snapshot: {},
    accountName: n => Plasmoid.configuration[n + 'Account'], selectionKey: key,
    refreshData: () => { refreshes++; }, provider: n => root.snapshot[n] || {}};
const Qt = {formatTime: () => '17:00'};
function disconnectSource() {}
function i18n(text) { return text; }
function receive(sourceName, data) {
''' + handler + '''
receive('stale', {stdout: JSON.stringify({claude: {account: 'wrong@example.com'}})});
assert.deepEqual(root.snapshot, {});
assert.equal(root.loading, true);
const payload = {claude: {accounts: ['a@example.com', 'b@example.com'], account: 'a@example.com'},
    codex: {accounts: ['saved@example.com'], account: 'saved@example.com'}};
receive('fresh', {stdout: JSON.stringify(payload)});
assert.equal(root.loading, false);
assert.equal(Plasmoid.configuration.claudeAccount, 'a@example.com');
assert.equal(Plasmoid.configuration.codexAccount, 'saved@example.com');
assert.equal(root.lastError, '');
root.activeSource = 'again';
root.requestedAccounts = key();
receive('again', {stdout: '{broken'});
assert.match(root.lastError, /Could not parse/);
const previous = root.snapshot;
root.activeSource = 'old-account';
root.requestedAccounts = key();
Plasmoid.configuration.claudeAccount = 'b@example.com';
receive('old-account', {stdout: JSON.stringify(payload)});
assert.equal(root.snapshot, previous);
assert.equal(Plasmoid.configuration.claudeAccount, 'b@example.com');
assert.equal(refreshes, 1);
root.activeSource = 'new-account';
root.requestedAccounts = key();
const newest = {claude: {account: 'b@example.com', weekly: {used: 12}}};
receive('new-account', {stdout: JSON.stringify(newest)});
assert.equal(root.snapshot.claude.account, 'b@example.com');
assert.equal(root.snapshot.claude.weekly.used, 12);
'''
        subprocess.run(['node', '-e', script], check=True, capture_output=True, text=True)


if __name__ == '__main__':
    unittest.main()
