import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

MODULE_PATH = Path(__file__).parents[1] / 'bin' / 'autoloop-route'
from importlib.machinery import SourceFileLoader
SPEC = importlib.util.spec_from_loader('autoloop_route', SourceFileLoader('autoloop_route', str(MODULE_PATH)))
route = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(route)


class RouterTests(unittest.TestCase):
    def test_categories_and_permission(self):
        for kind, model in [('extract', route.GPT), ('tag', route.GPT), ('long', route.CLAUDE), ('review', route.CLAUDE)]:
            self.assertEqual(route.decide(kind, True), model)
            self.assertEqual(route.decide(kind, False), route.DS)
        for kind in ('unknown', 'internal', '__bad__'):
            self.assertEqual(route.decide(kind, True), route.DS)

    def test_dry_run_does_not_read_stdin_registry_or_network(self):
        out = io.StringIO()
        with patch.object(route.sys, 'stdin', side_effect=AssertionError), \
             patch.object(route, 'complete', side_effect=AssertionError), redirect_stdout(out):
            self.assertEqual(route.main(['--kind', 'extract', '--allow-external', '--dry-run']), 0)
        self.assertEqual(json.loads(out.getvalue()), {'model': route.GPT, 'route': 'external-registry'})

    def test_registry_pins_exact_host_path_and_unique_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = Path(tmp) / 'models.json'
            row = {'id': route.GPT, 'url': route.ENDPOINT, 'apiKey': 'dummy'}
            reg.write_text(json.dumps({'models': [row]}))
            self.assertEqual(route.registry_key(route.GPT, reg), 'dummy')
            for rows in ([dict(row, url='https://evil.example/x')], [row, row], [dict(row, apiKey='')]):
                reg.write_text(json.dumps({'models': rows}))
                with self.assertRaises(route.RouteError):
                    route.registry_key(route.GPT, reg)

    def test_external_request_is_only_explicit_text_no_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = Path(tmp) / 'models.json'
            reg.write_text(json.dumps({'models': [{'id': route.GPT, 'url': route.ENDPOINT, 'apiKey': 'secret'}]}))
            captured = {}

            class Response:
                status = 200
                def read(self, limit):
                    return b'{"choices":[{"finish_reason":"stop","message":{"role":"assistant","content":"ok"}}]}'

            class Conn:
                def __init__(self, host, timeout): captured['host'] = host
                def request(self, method, path, body, headers):
                    captured.update(method=method, path=path, body=json.loads(body), headers=headers)
                def getresponse(self): return Response()
                def close(self): pass

            with patch.object(route, 'REGISTRY', reg), patch.object(route.http.client, 'HTTPSConnection', Conn):
                self.assertEqual(route.complete('extract', route.GPT, 'sole payload'), 'ok')
            self.assertEqual(captured['body']['messages'][1]['content'], 'sole payload')
            self.assertEqual(len(captured['body']['messages']), 2)
            self.assertNotIn('tools', captured['body'])
            self.assertEqual(captured['host'], 'catrouter.net')
            self.assertNotIn('secret', json.dumps(captured['body']))

    def test_refuses_incomplete_reply(self):
        class Response:
            status = 200
            def read(self, limit):
                return b'{"choices":[{"finish_reason":"tool_calls","message":{"role":"assistant","content":""}}]}'
        class Conn:
            def __init__(self, *args, **kwargs): pass
            def request(self, *args): pass
            def getresponse(self): return Response()
            def close(self): pass
        with patch.object(route, 'REGISTRY', Path('/nonexistent')), patch.object(route.http.client, 'HTTPConnection', Conn):
            with self.assertRaises(route.RouteError):
                route.complete('internal', route.DS, 'text')


if __name__ == '__main__':
    unittest.main()
