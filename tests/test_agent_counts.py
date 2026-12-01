import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.response import addinfourl

spec = importlib.util.spec_from_file_location("widget_agents", Path(__file__).resolve().parents[1] / "plasmoid/contents/code/widget_agents.py")
agents = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agents)


class AgentCountsTests(unittest.TestCase):
    def setUp(self):
        sources = patch.object(agents, "agent_sources", return_value={"dashboard_origin": None, "include_vps": False})
        sources.start()
        self.addCleanup(sources.stop)
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.proc = Path(self.directory.name)
        runtime = patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(self.proc)})
        runtime.start()
        self.addCleanup(runtime.stop)
        self.roster_cache = self.proc / "ai-usage-pi-sessions.json.gz"
        self.process(10, 1, "konsole", tty=0)
        self.process(20, 10, "zsh")
        self.process(30, 20, "pi")

    def process(self, pid, parent, command, tty=34816, args=b"pi\0", env=b"", state="S"):
        path = self.proc / str(pid)
        (path / "fd").mkdir(parents=True, exist_ok=True)
        (path / "stat").write_text(f"{pid} ({command}) {state} {parent} {pid} {pid} {tty} " + "0 " * 14 + str(pid * 100))
        (path / "comm").write_text(command)
        (path / "cmdline").write_bytes(args)
        (path / "environ").write_bytes(env)
        (path / "fd/0").symlink_to("/dev/pts/1" if tty else "/dev/null")

    def session(self, pid=30, status="thinking", name="main"):
        return {"id": name, "name": name, "pid": pid, "status": status}

    def test_main_konsole_agent_and_runtime_chat_alias_count(self):
        self.assertTrue(agents.konsole_agent(30, self.proc))
        self.assertEqual(agents.count_agents([self.session(name="subagent-chat-123")], self.proc), {"working": 1, "idle": 0})

    def test_idle_and_user_questions_are_idle(self):
        for status in ("idle", "tool:ask_user", "tool:ask_user_question", "idle · custom label"):
            with self.subTest(status=status):
                self.assertEqual(agents.count_agents([self.session(status=status)], self.proc), {"working": 0, "idle": 1})

    def test_thinking_and_non_question_tools_are_working(self):
        for status in ("thinking", "tool:bash", "thinking · custom label"):
            self.assertEqual(agents.count_agents([self.session(status=status)], self.proc), {"working": 1, "idle": 0})

    def test_excludes_headless_orphan_dead_and_non_pi_processes(self):
        self.process(31, 20, "pi", tty=0)
        self.process(32, 1, "pi")
        self.process(33, 20, "node")
        self.process(34, 20, "pi", state="Z")
        self.process(35, 20, "pi", args=b"pi\0--mode\0rpc\0")
        self.assertEqual(agents.count_agents([self.session(pid) for pid in range(31, 37)], self.proc), {"working": 0, "idle": 0})

    def test_excludes_workers_even_with_inherited_terminal(self):
        self.process(31, 20, "pi", env=b"PI_SUBAGENT_RUN_ID=123\0")
        self.process(32, 30, "bash")
        self.process(33, 32, "pi")
        self.assertFalse(agents.konsole_agent(31, self.proc))
        self.assertFalse(agents.konsole_agent(33, self.proc))

    def test_excludes_dashboard_terminal_not_in_konsole(self):
        self.process(40, 1, "tmux: server", tty=0)
        self.process(41, 40, "pi")
        self.assertFalse(agents.konsole_agent(41, self.proc))

    def test_other_users_processes_are_not_local_agents(self):
        with patch.object(agents.os, 'getuid', return_value=os.getuid() + 1):
            self.assertFalse(agents.konsole_agent(30, self.proc))

    def test_repeated_roster_entries_count_once(self):
        self.assertEqual(agents.count_agents([self.session(), self.session()], self.proc), {"working": 1, "idle": 0})

    def test_unknown_or_missing_status_fails_visibly(self):
        for status in ("", "unknown"):
            with self.assertRaisesRegex(ValueError, "Unknown agent status"):
                agents.count_agents([self.session(status=status)], self.proc)

    def test_dashboard_failure_does_not_invent_zero_counts(self):
        with patch.object(agents, "pi_sessions", side_effect=OSError("dashboard unavailable")):
            self.assertEqual(agents.snapshot(self.proc), {"error": "Agent counts unavailable: dashboard unavailable"})

    def test_missing_pi_presence_names_the_session_and_source(self):
        with patch.object(agents, 'pi_sessions', return_value=[]):
            result = agents.snapshot(self.proc)
            self.assertEqual((result['working'], result['idle']), (0, 0))
            self.assertIn('Agent counts incomplete', result['error'])
            self.assertIn('pi PID 30: live presence missing', result['error'])
            self.assertIn(agents.PI_DASHBOARD_SESSIONS, result['error'])

    def test_missing_presence_preserves_other_live_counts(self):
        self.process(31, 20, 'pi')
        self.process(32, 20, 'pi')
        with patch.object(agents, 'pi_sessions', return_value=[self.session(31), self.session(32, 'idle')]):
            result = agents.snapshot(self.proc)
        self.assertEqual((result['working'], result['idle']), (1, 1))
        self.assertIn('pi PID 30: live presence missing', result['error'])
        self.assertNotIn('pi PID 31', result['error'])
        self.assertNotIn('pi PID 32', result['error'])

    def test_native_claude_busy_idle_waiting_and_shell_states(self):
        self.process(31, 20, "claude")
        for status, working in (("busy", 1), ("idle", 0), ("waiting", 0), ("shell", 1)):
            with self.subTest(status=status):
                self.assertEqual(agents.count_agents([self.session(31, status)], self.proc), {"working": working, "idle": 1 - working})

    def test_codex_profile_is_not_headless(self):
        self.process(31, 20, "codex", args=b"codex\0-p\0coding\0")
        self.assertTrue(agents.konsole_agent(31, self.proc))

    def test_native_headless_workers_and_daemons_are_excluded(self):
        for pid, command, args, parent in (
            (31, "claude", b"claude\0-p\0hello\0", 20),
            (32, "codex", b"codex\0exec\0hello\0", 20),
            (33, "codex", b"codex\0app-server\0", 20),
            (34, "claude", b"claude\0", 30),
            (35, "codex", b"codex\0", 30),
            (36, "claude", b"claude\0--agent-id\0worker\0", 20),
        ):
            self.process(pid, parent, command, args=args)
            self.assertFalse(agents.konsole_agent(pid, self.proc))

    def test_codex_hook_lifecycle_and_metadata_only(self):
        self.process(31, 20, "codex")
        state_dir = self.proc / "codex-state"
        with patch.object(agents, "codex_state_dir", return_value=state_dir):
            for event, tool, working in (
                ("SessionStart", None, 0), ("UserPromptSubmit", None, 1),
                ("PreToolUse", "Bash", 1), ("PermissionRequest", "Bash", 0),
                ("PostToolUse", "Bash", 1), ("PreToolUse", "request_user_input", 0),
                ("PreToolUse", "AskUserQuestion", 0), ("PostToolUse", "request_user_input", 1),
                ("Interrupt", None, 0), ("Stop", None, 0),
            ):
                with self.subTest(event=event, tool=tool):
                    agents.codex_hook({"hook_event_name": event, "session_id": "test", "tool_name": tool,
                                       "prompt": "DO NOT STORE", "tool_input": {"secret": "DO NOT STORE"}}, self.proc, 31)
                    raw = (state_dir / "31.json").read_text()
                    self.assertNotIn("DO NOT STORE", raw)
                    records = agents.native_sessions(state_dir, "codex", self.proc)
                    self.assertEqual(agents.count_agents(records, self.proc), {"working": working, "idle": 1 - working})
            agents.codex_hook({"hook_event_name": "SessionEnd"}, self.proc, 31)
            self.assertFalse((state_dir / "31.json").exists())

    def test_hook_resolves_main_parent_and_ignores_workers(self):
        self.process(31, 20, "codex")
        self.process(32, 31, "sh")
        self.process(33, 32, "python3")
        state_dir = self.proc / "codex-state"
        with patch.object(agents, "codex_state_dir", return_value=state_dir):
            agents.codex_hook({"hook_event_name": "SessionStart", "session_id": "test"}, self.proc, 33)
            self.assertTrue((state_dir / "31.json").exists())
            self.process(34, 31, "codex", args=b"codex\0exec\0hi\0")
            agents.codex_hook({"hook_event_name": "Stop", "session_id": "worker"}, self.proc, 34)
            self.assertFalse((state_dir / "34.json").exists())
            self.assertEqual(json.loads((state_dir / "31.json").read_text())["sessionId"], "test")

    def test_stale_pid_presence_cannot_count_reused_process(self):
        self.process(31, 20, "codex")
        record = {**self.session(31), "procStart": "old"}
        self.assertEqual(agents.count_agents([record], self.proc), {"working": 0, "idle": 0})

    def test_snapshot_combines_three_providers(self):
        self.process(31, 20, "claude")
        self.process(32, 20, "codex")
        claude_home = self.proc / "claude-home"
        (claude_home / "sessions").mkdir(parents=True)
        (claude_home / "sessions/31.json").write_text(json.dumps({"pid": 31, "sessionId": "claude-test", "kind": "interactive", "status": "waiting", "procStart": "3100"}))
        state_dir = self.proc / "codex-state"
        with patch.object(agents, "codex_state_dir", return_value=state_dir), patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(claude_home)}), patch.object(agents, "pi_sessions", return_value=[self.session()]):
            agents.codex_hook({"hook_event_name": "UserPromptSubmit", "session_id": "codex-test"}, self.proc, 32)
            self.assertEqual(agents.snapshot(self.proc), {"working": 2, "idle": 1})

    def test_missing_native_state_is_explicit_not_idle(self):
        self.process(31, 20, "codex")
        with patch.object(agents, "codex_state_dir", return_value=self.proc / "absent"), patch.object(agents, "pi_sessions", return_value=[self.session()]):
            self.assertIn("approve the AI Usage hook", agents.snapshot(self.proc)["error"])

    def test_install_preserves_existing_hooks_and_is_idempotent(self):
        home = self.proc / "codex-home"
        home.mkdir()
        path = home / "hooks.json"
        original = {"description": "existing", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "existing command"}]}]}}
        path.write_text(json.dumps(original))
        with patch.dict(os.environ, {"CODEX_HOME": str(home)}):
            agents.install_codex_hooks()
            installed = path.read_text()
            agents.install_codex_hooks()
            self.assertEqual(path.read_text(), installed)
        value = json.loads(installed)
        self.assertEqual(value["description"], "existing")
        self.assertEqual(value["hooks"]["Stop"][0], original["hooks"]["Stop"][0])
        self.assertEqual(set(value["hooks"]), set(agents.CODEX_EVENTS))
        backups = list(home.glob("*.bak"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(json.loads(backups[0].read_text()), original)

    def dashboard_snapshot(self, payload):
        self.roster_cache.unlink(missing_ok=True)
        with patch.object(agents, 'build_opener') as opener:
            opener.return_value.open.return_value.__enter__.return_value = addinfourl(io.BytesIO(gzip.compress(json.dumps(payload).encode())), {'Content-Encoding': 'gzip'}, '')
            return agents.snapshot(self.proc)

    def test_dashboard_lifecycle_questions_and_compaction(self):
        for status, tool, compacting, working in (
            ('active', None, False, 0), ('idle', None, False, 0),
            ('streaming', None, False, 1), ('streaming', 'bash', False, 1),
            ('streaming', 'ask_user', False, 0), ('streaming', 'ask_user_question', False, 0),
            ('idle', None, True, 1), ('streaming', 'ask_user', True, 1),
        ):
            with self.subTest(status=status, tool=tool, compacting=compacting):
                row = {**self.session(status=status), 'currentTool': tool, 'compacting': compacting, 'dataUnavailable': False}
                self.assertEqual(self.dashboard_snapshot({'success': True, 'data': [row]}), {'working': working, 'idle': 1 - working})

    def test_dashboard_invalid_unavailable_and_ended_state_fails_visibly(self):
        row = {**self.session(status='streaming'), 'dataUnavailable': False}
        for payload in (
            [], {'success': False, 'data': []}, {'success': True, 'data': {}},
            {'success': True, 'data': [None]},
            *({'success': True, 'data': [{**row, **changes}]} for changes in (
                {'status': 'unknown'}, {'dataUnavailable': True},
                {'dataUnavailable': None}, {'compacting': 'true'},
            )),
        ):
            with self.subTest(payload=payload):
                self.assertIn('Agent counts unavailable', self.dashboard_snapshot(payload)['error'])

    def test_ended_record_for_running_process_reports_incomplete_counts(self):
        row = {**self.session(status='ended'), 'dataUnavailable': False}
        result = self.dashboard_snapshot({'success': True, 'data': [row]})
        self.assertEqual((result['working'], result['idle']), (0, 0))
        self.assertIn('Agent counts incomplete', result['error'])

    def test_dashboard_read_only_http_counts_agents_without_intercom(self):
        self.process(31, 20, 'pi')
        self.process(32, 20, 'pi', env=b'PI_SUBAGENT_RUN_ID=worker\\0')
        self.process(33, 20, 'claude')
        rows = [{**self.session(pid, status), 'dataUnavailable': False} for pid, status in (
            (30, 'streaming'), (31, 'idle'), (32, 'streaming'), (33, 'unknown'), (999, 'streaming'),
        )]
        requests, compress = [], [True]

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append((self.command, self.path, self.headers.get('Accept-Encoding')))
                body = json.dumps({'success': True, 'data': rows}).encode()
                self.send_response(200)
                if compress[0]:
                    body = gzip.compress(body)
                    self.send_header('Content-Encoding', 'gzip')
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                url = f'http://127.0.0.1:{server.server_port}/api/sessions'
                with patch.object(agents, 'PI_DASHBOARD_SESSIONS', url), patch.dict(os.environ, {'http_proxy': 'http://127.0.0.1:1'}):
                    records = agents.pi_sessions(self.proc)
                    self.assertEqual(agents.count_agents(records, self.proc), {'working': 1, 'idle': 1})
                    self.assertEqual({r['pid'] for r in records}, {30, 31})
                    self.assertEqual(agents.pi_sessions(self.proc), records)
                    self.assertEqual(len(requests), 1, 'A fresh roster must be shared, not refetched')
                    os.utime(self.roster_cache, (0, 0))
                    compress[0] = False
                    with self.assertRaisesRegex(ValueError, 'not gzip-encoded'):
                        agents.pi_sessions(self.proc)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(requests, [('GET', '/api/sessions', 'gzip')] * 2)


    def remote_state(self, rows, error=None):
        result = __import__('subprocess').CompletedProcess([], 0, json.dumps({'data': [json.dumps({'agents': rows, 'remote_inventory_error': error})]}), '')
        return patch.object(agents.subprocess, 'run', return_value=result)

    def remote_row(self, identity='main', state='working'):
        return {'id': 'vps:' + identity, 'session_id': identity, 'machine': 'vps', 'state': state,
                'provenance': {'provider': 'pi', 'kind': 'interactive', 'live': True,
                               'identity_verified': True, 'tab_verified': True}}

    def test_relayed_local_identity_is_not_a_remote_pid_collision(self):
        rows = [{**self.session(status='streaming'), 'dataUnavailable': False},
                {**self.session(status='idle'), 'originDeviceId': 'laptop', 'dataUnavailable': False}]
        with patch.object(agents, 'agent_sources', return_value={'dashboard_origin': 'laptop', 'include_vps': False}), patch.object(agents, 'local_pi_identities', return_value={'main': 30}):
            self.assertEqual(self.dashboard_snapshot({'success': True, 'data': rows}), {'working': 0, 'idle': 1})

    def test_local_identity_metadata_rejects_reused_pids_and_ambiguous_sessions(self):
        directory = self.proc / 'agent/all-model/members';directory.mkdir(parents=True)
        record = directory / 'one.json';record.write_text(json.dumps({'pid': 30, 'session': 'main'}))
        with patch.dict(os.environ, {'PI_CODING_AGENT_DIR': str(self.proc / 'agent')}):
            self.assertEqual(agents.local_pi_identities(self.proc), {'main': 30})
            os.utime(record, (0, 0));self.assertEqual(agents.local_pi_identities(self.proc), {})
            record.write_text(json.dumps({'pid': 30, 'session': 'main'}))
            (directory / 'two.json').write_text(json.dumps({'pid': 30, 'session': 'different'}))
            with self.assertRaisesRegex(ValueError, 'Ambiguous'):
                agents.local_pi_identities(self.proc)

    def test_current_native_worker_marker_excludes_inherited_terminal(self):
        self.process(31, 20, 'pi', env=b'PI_SUBAGENT_PARENT_SESSION=parent.jsonl\0')
        self.assertFalse(agents.konsole_agent(31, self.proc))

    def test_both_machines_sum_without_pid_or_session_identity_collisions(self):
        with self.remote_state([{'id': 'main', 'state': 'working'}, self.remote_row(), self.remote_row('waiting', 'waiting_for_you')]) as run:
            self.assertEqual(agents.vps_counts(), {'working': 1, 'idle': 1})
            self.assertIn('--auto-start=no', run.call_args.args[0])
        with patch.object(agents, 'agent_sources', return_value={'dashboard_origin': 'laptop', 'include_vps': True}), patch.object(agents, 'pi_sessions', return_value=[self.session()]), patch.object(agents, 'vps_counts', return_value={'working': 2, 'idle': 3}):
            result = agents.snapshot(self.proc)
            self.assertEqual((result['working'], result['idle']), (3, 3))
            self.assertEqual(result['source_counts'], {'local': {'working': 1, 'idle': 0}, 'vps': {'working': 2, 'idle': 3}})

    def test_failed_vps_lookup_preserves_local_counts_and_visible_error(self):
        with patch.object(agents, 'agent_sources', return_value={'dashboard_origin': 'laptop', 'include_vps': True}), patch.object(agents, 'pi_sessions', return_value=[self.session()]), patch.object(agents, 'vps_counts', side_effect=ValueError('remote unavailable')):
            result = agents.snapshot(self.proc)
            self.assertEqual((result['working'], result['idle']), (1, 0))
            self.assertIn('VPS: remote unavailable', result['error'])
            self.assertNotIn('source_counts', result)

    def test_failed_local_lookup_preserves_verified_vps_counts(self):
        with patch.object(agents, 'agent_sources', return_value={'dashboard_origin': 'laptop', 'include_vps': True}), patch.object(agents, 'pi_sessions', side_effect=OSError('local unavailable')), patch.object(agents, 'vps_counts', return_value={'working': 2, 'idle': 3}):
            result = agents.snapshot(self.proc)
            self.assertEqual((result['working'], result['idle']), (2, 3))
            self.assertIsNone(result['source_counts']['local'])
            self.assertIn('Agent counts incomplete: local unavailable', result['error'])

    def test_unverified_duplicate_unknown_or_failed_remote_inventory_is_not_idle(self):
        row = self.remote_row()
        for rows, error in [([row, row], None), ([{**row, 'state': 'unknown'}], None),
                            ([{**row, 'provenance': {}}], None), ([row], 'offline')]:
            with self.subTest(rows=rows, error=error), self.remote_state(rows, error):
                with self.assertRaises(ValueError):agents.vps_counts()


if __name__ == "__main__":
    unittest.main()
