"""Docker boundaries using saved files and fake hc replies; no Docker daemon."""
import importlib.util
import json
import ssl
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from repo_compose import environment, prepared_environment
import repo_web_ports as web

spec = importlib.util.spec_from_file_location('docker_controller', Path(__file__).with_name('repo-docker.py'))
D = importlib.util.module_from_spec(spec)
spec.loader.exec_module(D)


class DockerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = self.root / 'compose.work.json'
        self.envfile = self.root / 'compose.env'
        (self.root / 'state.env').touch()
        self.values = {'COMPOSE_FILE': str(self.config), 'COMPOSE_ENV_FILES': str(self.envfile), 'COMPOSE_PROJECT_NAME': 'project'}
        self.ctx = dict(root=str(self.root), stream='demo', project='project', name='docker-project')
        self.row = dict(address='t1', state='live', cwd=str(self.root), name='docker-project', labels={
            'repo-tools.role': 'docker-start', 'repo-tools.stream': 'demo',
            'repo-tools.checkout': str(self.root), 'repo-docker.project': 'project'})

    def test_only_wholly_absent_generated_pair_is_unprepared(self):
        self.assertFalse(prepared_environment(self.values, self.root))
        self.config.write_text('{}')
        with self.assertRaisesRegex(RuntimeError, 'incomplete'):
            prepared_environment(self.values, self.root)
        self.envfile.touch()
        self.assertTrue(prepared_environment(self.values, self.root))

    def test_broken_symlink_is_damage_not_empty_state(self):
        self.config.symlink_to(self.root / 'missing')
        with self.assertRaisesRegex(RuntimeError, 'incomplete'):
            prepared_environment(self.values, self.root)

    def test_custom_missing_config_is_left_for_compose_to_report(self):
        self.values['COMPOSE_FILE'] = 'custom.yml'
        self.assertTrue(prepared_environment(self.values, self.root))
        del self.values['COMPOSE_PROJECT_NAME']
        with self.assertRaisesRegex(RuntimeError, 'valid saved'):
            prepared_environment(self.values, self.root)

    def test_environment_filters_foreign_and_invalid_values(self):
        with patch.dict('os.environ', {'COMPOSE_FILE': 'foreign', 'PATH': 'preserved'}, clear=True):
            result = environment({'COMPOSE_PROJECT_NAME': 'ours', 'COMPOSE_FILE': None, 'PATH': 'injected'})
        self.assertEqual(result, {'PATH': 'preserved', 'COMPOSE_PROJECT_NAME': 'ours'})

    def test_start_reuses_live_operation_without_launch(self):
        with patch.object(D, 'latest', return_value=self.row), patch.object(D, 'hc', return_value={'text': 'building'}) as hc:
            result = D.start(self.ctx)
        self.assertEqual(result['state'], 'running')
        self.assertEqual(result['terminal'], 't1')
        self.assertEqual([call.args[0] for call in hc.call_args_list], ['read'])

    def test_lost_launch_response_adopts_verified_operation_once(self):
        with patch.object(D, 'latest', side_effect=[None, self.row]), \
             patch.object(D, 'hc', side_effect=[subprocess.TimeoutExpired('hc', 12), {'text': 'building'}]) as hc:
            result = D.start(self.ctx)
        self.assertEqual(result['terminal'], 't1')
        self.assertEqual([call.args[0] for call in hc.call_args_list], ['run', 'read'])
        argv = hc.call_args_list[0].args
        self.assertNotIn('--keep', argv)
        self.assertEqual(argv[-2:], ('_herdr-start', 'demo'))

    def test_unconfirmed_launch_does_not_replay_old_finished_operation(self):
        old = dict(self.row, state='finished', exit_code=0)
        with patch.object(D, 'latest', side_effect=[old, old]), \
             patch.object(D, 'hc', side_effect=RuntimeError('uncertain')) as hc:
            with self.assertRaisesRegex(RuntimeError, 'uncertain'):
                D.start(self.ctx)
        self.assertEqual(hc.call_count, 1)

    def test_foreign_checkout_cannot_own_startup(self):
        foreign = dict(self.row, cwd=str(self.root / 'other'))
        with patch.object(D, 'hc', side_effect=[{'terminals': [foreign]}, foreign]):
            with self.assertRaisesRegex(RuntimeError, 'different command'):
                D.latest(self.ctx)
        foreign = dict(self.row, labels=dict(self.row['labels'], **{'repo-tools.checkout': '/other'}))
        self.assertFalse(D.belongs(foreign, self.ctx))

    def test_launch_reply_is_verified_before_adoption(self):
        foreign = dict(self.row, cwd='/other')
        with patch.object(D, 'latest', return_value=None), \
             patch.object(D, 'hc', side_effect=[{'address': 't1'}, foreign]):
            with self.assertRaisesRegex(RuntimeError, 'identity'):
                D.start(self.ctx)

    def test_snapshot_requires_numeric_zero_and_survives_read_failure(self):
        for code, expected in [(0, 'succeeded'), (1, 'failed'), (None, 'failed'), (False, 'failed')]:
            with self.subTest(code=code), patch.object(D, 'hc', side_effect=RuntimeError('offline')):
                result = D.snapshot(self.ctx, dict(self.row, state='finished', exit_code=code))
            self.assertEqual(result['state'], expected)
            self.assertIn('unavailable', result['output'])

    def test_inspection_failure_is_not_an_empty_stack(self):
        self.config.write_text('{}')
        self.envfile.touch()
        replies = [str(self.root), 'codex/demo', json.dumps(self.values), RuntimeError('daemon unavailable')]
        with patch.object(D.O, 'run', side_effect=replies) as run:
            with self.assertRaisesRegex(RuntimeError, 'daemon unavailable'):
                D.O.inspect('demo', status_only=True)
        self.assertEqual(run.call_args.args[0], ['docker', 'compose', 'ps', '--all', '--format', 'json'])

    def test_unprepared_inspection_never_contacts_docker(self):
        with patch.object(D.O, 'run', side_effect=[str(self.root), 'codex/demo', json.dumps(self.values)]) as run:
            result = D.O.inspect('demo', metrics=True)
        self.assertEqual(result['state'], 'unprepared')
        self.assertEqual(run.call_count, 3)
        self.assertEqual(result['services'], [])

    def test_inspector_preserves_protocols_by_service_and_published_binding(self):
        self.envfile.touch()
        self.config.write_text(json.dumps(dict(name="project", services={
            "web": {"environment": {"TOKEN": "private-value"}, "ports": [
                dict(target=5174, published="6874", app_protocol="https"),
                dict(target=5174, published="6875", app_protocol="http"),
                dict(target=8080, published="7777", app_protocol="grpc"),
                dict(target=9000, published="9900", app_protocol="https"),
            ]},
            "other": {"ports": [dict(target=5174, published="6874", app_protocol="http")]},
        })))
        service = dict(Service="web", State="running", Project="project", Publishers=[
            dict(PublishedPort=6874, TargetPort=5174, Protocol="tcp", URL="0.0.0.0"),
            dict(PublishedPort=6874, TargetPort=5174, Protocol="tcp", URL="::"),
            dict(PublishedPort=6875, TargetPort=5174, Protocol="tcp"),
            dict(PublishedPort=7777, TargetPort=8080, Protocol="tcp"),
            dict(PublishedPort=9900, TargetPort=9000, Protocol="tcp"),
            dict(PublishedPort=6874, TargetPort=5174, Protocol="udp"),
            dict(PublishedPort=6874, TargetPort=5174, AppProtocol="http"),
        ])
        replies = [str(self.root), "codex/demo", json.dumps(self.values), json.dumps(service)]
        with patch.object(D.O, "run", side_effect=replies):
            snapshot = D.O.inspect("demo", status_only=True, metrics=True)
        self.assertNotIn("private-value", json.dumps(snapshot))
        self.assertEqual([p.get("AppProtocol") for p in snapshot["services"][0]["Publishers"]],
                         ["https","https","http","grpc","https",None,"http"])

    def test_dynamic_per_port_and_per_refresh_with_dual_stack(self):
        self.config.write_text('{"services":{"web":{"environment":{"DEV_HTTPS_AUTO":"true"}}}}')
        self.envfile.touch()
        row = dict(Service="web", Project="project", State="running", Publishers=[
            dict(TargetPort=5174, PublishedPort=6874, URL="0.0.0.0"),
            dict(TargetPort=5174, PublishedPort=6874, URL="::"),
            dict(TargetPort=4321, PublishedPort=4721, URL="::"),
        ])
        replies = [str(self.root),"codex/demo",json.dumps(self.values),json.dumps(row)]
        with patch.object(D.O, "run", side_effect=replies * 3), \
             patch.object(web, "local_engine", return_value=True), \
             patch.object(web, "web_protocol", side_effect=["https", "http", "http", None]) as detect:
            D.O.inspect("demo", status_only=True)
            detect.assert_not_called()
            for expected in (["https", "https", "http"], ["http", "http", None]):
                result = D.O.inspect("demo", status_only=True, metrics=True)
                ports = result["services"][0]["Publishers"]
                self.assertEqual([p.get("AppProtocol") for p in ports], expected)
            self.assertEqual([x.args[:2] for x in detect.call_args_list],
                             [("127.0.0.1", 6874), ("::1", 4721)] * 2)

    def test_no_connections_to_other_hosts_non_web_or_unpublished_ports(self):
        self.config.write_text("{}")
        port = dict(TargetPort=5173, PublishedPort=6123, Protocol="tcp")
        service = dict(Service="app", Project="project", State="running", Publishers=[port])
        skip = [dict(port, **change) for change in (
            dict(URL="example.org"), dict(URL="127.0.0.1"), dict(URL="::1"), dict(Protocol="udp"),
            dict(TargetPort=5432), dict(TargetPort=6379), dict(PublishedPort=0),
            dict(PublishedPort=65536), dict(app_protocol="grpc"), dict(AppProtocol="https"),
        )]
        run = MagicMock(return_value="ssh://remote")
        with patch.object(web, "web_protocol") as detect:
            web.resolve_ports([dict(service, Publishers=skip), dict(service, State="exited"),
                               dict(service, Project="another")], self.root, self.values, run)
            run.assert_not_called()
            web.resolve_ports([service], self.root, self.values, run)
            web.resolve_ports([service], self.root, dict(self.values, DOCKER_HOST="tcp://other"), run)
            run.assert_called_once()
            detect.assert_not_called()

    def test_legacy_model_honors_target_and_binding_and_is_optional(self):
        values = dict(self.values, COMPOSE_FILE="compose.yml", DOCKER_HOST="ssh://elsewhere")
        mapping = dict(target=8080, published="6200", host_ip="127.0.0.1", app_protocol="https")
        spec = dict(services=dict(web=dict(ports=[mapping, dict(mapping, host_ip="::1", app_protocol="http")])))
        bindings = [dict(TargetPort=8080, PublishedPort=6200, URL=address) for address in ("127.0.0.1", "::1")]
        row = dict(Service="web", State="running", Publishers=bindings)
        run = MagicMock(side_effect=[RuntimeError("sensitive detail"), json.dumps(spec)])
        web.resolve_ports([row], self.root, values, run)
        self.assertNotIn("AppProtocol", bindings[0])
        web.resolve_ports([row], self.root, values, run)
        self.assertEqual([p["AppProtocol"] for p in bindings], ["https","http"])

    def test_tls_detection_requires_no_http_requests_or_certificate_bypass(self):
        with patch.object(web.socket, "create_connection") as connect, \
             patch.object(web.ssl, "SSLContext") as context:
            tls = context.return_value.wrap_socket
            wrong_version = ssl.SSLError()
            wrong_version.reason = "WRONG_VERSION_NUMBER"
            tls.side_effect = [MagicMock(), ssl.SSLCertVerificationError(), wrong_version, ssl.SSLError(), TimeoutError()]
            for expected in ("https", "https", "http", None, None):
                self.assertEqual(web.web_protocol("127.0.0.1", 6874, 0.2), expected)
            context.assert_called_with(ssl.PROTOCOL_TLS_CLIENT)
            connect.return_value.__enter__.return_value.sendall.assert_not_called()

    def test_unresponsive_services_have_one_shared_budget(self):
        self.config.write_text("{}")
        bindings = [dict(TargetPort=5173, PublishedPort=number) for number in (6873,6874,6875)]
        row = dict(Service="web", State="running", Publishers=bindings)
        with patch.object(web.time, "monotonic", side_effect=[0,0,0.7,0.81]), \
             patch.object(web, "web_protocol", return_value=None) as detect:
            web.resolve_ports([row], self.root, dict(self.values, DOCKER_HOST="unix:///local"), None)
        self.assertEqual(detect.call_count, 2)
        self.assertAlmostEqual(detect.call_args.args[-1], 0.1)
        self.assertTrue(all("AppProtocol" not in p for p in bindings))
