"""DipNet client path and DumbBot fallback; a local fake stands in for the model service."""
import copy
import json
import threading
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from diplomacy import Game
from cpu_bot.board import Board
from cpu_bot.client import run, validate_config
from cpu_bot.dipnet import check_orders, previous_movement
from tests.cpu.test_bot import VARIANT, byname, snapshot

OPENING = ['F BRE - MAO', 'A PAR - BUR', 'A MAR - SPA']


@contextmanager
def service(status, body):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
            self.send_response(status)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield 'http://127.0.0.1:%d' % server.server_port, seen
    finally:
        server.shutdown()
        server.server_close()


def dry_run(url):
    context, public = snapshot()
    context['files']['history'] = dict(url='cache/games/0/5/history.json', version='1')

    class Fake:
        url = 'http://webdip.local/api.php'
        def __init__(self, *args): pass
        def context(self, _): return copy.deepcopy(context)
        def public_file(self, file):
            if 'history' in file['url']:
                return {'phases': []}
            return public if 'game.json' in file['url'] else VARIANT

    config = dict(api_url=Fake.url, api_keys=dict(bot1='a' * 64), game_ids=[5], dipnet_url=url)
    lines = []
    return run(config, log=lines.append, client_class=Fake), '\n'.join(lines)


class DipNetTests(unittest.TestCase):
    def test_service_must_be_local(self):
        config = dict(api_url='http://webdip.local/api.php', api_keys={'bot1': 'a' * 64}, game_ids=[])
        validate_config(dict(config, dipnet_url='http://127.0.0.1:8765'))
        for url in ('http://192.168.1.5:8765', 'http://example.com', 'https://127.0.0.1:1', '', None):
            with self.subTest(url=url), self.assertRaises(ValueError):
                validate_config(dict(config, dipnet_url=url))

    def test_healthy_service_is_used(self):
        with service(200, {'orders': OPENING}) as (url, seen):
            code, output = dry_run(url)
        self.assertEqual(code, 0)
        self.assertIn('dry run (DipNet)', output)
        self.assertEqual(seen[0]['power'], 'FRANCE')
        self.assertIsNone(seen[0]['previous'])

    def test_bad_answers_fall_back_to_dumbbot(self):
        for status, body in ((500, {}), (200, {}), (200, {'orders': OPENING[:2]}),
                             (200, {'orders': ['A PAR - MOS'] + OPENING[:2]})):
            with self.subTest(status=status, body=body), service(status, body) as (url, _):
                code, output = dry_run(url)
                self.assertEqual(code, 0)
                self.assertIn('using DumbBot', output)
                self.assertIn('dry run (DumbBot)', output)

    def test_unreachable_service_falls_back(self):
        with service(200, {}) as (url, _):
            pass
        code, output = dry_run(url)
        self.assertEqual(code, 0)
        self.assertIn('dry run (DumbBot)', output)

    def test_orders_refused_by_the_server_fall_back_to_dumbbot(self):
        for refusal in ('dropped', 'http 400'):
            context, public = snapshot()
            context['files']['history'] = dict(url='cache/games/0/5/history.json', version='1')
            posts, ready, lines = [], [], []

            class Fake:
                url = 'http://webdip.local/api.php'
                def __init__(self, *args): pass
                def context(self, _):
                    result = copy.deepcopy(context)
                    if ready:
                        result['member']['orderStatus'] = ['Ready', 'Completed']
                    return result
                def public_file(self, file):
                    if 'history' in file['url']:
                        return {'phases': []}
                    return public if 'game.json' in file['url'] else VARIANT
                def request(self, url, private, payload):
                    posts.append(copy.deepcopy(payload))
                    if len(posts) == 1:
                        if refusal == 'http 400':
                            raise ValueError('HTTP request failed: 400')
                        return []
                    if payload['ready'] == 'Yes':
                        ready.append(True)
                    return payload['orders']

            with self.subTest(refusal=refusal), service(200, {'orders': OPENING}) as (url, _):
                config = dict(api_url=Fake.url, api_keys=dict(bot1='a' * 64), game_ids=[5], dipnet_url=url)
                self.assertEqual(run(config, submit=True, log=lines.append, client_class=Fake), 0)
                self.assertEqual([p['ready'] for p in posts], ['No', 'No', 'Yes'])
                self.assertIn('retrying with DumbBot', lines[0])
                self.assertIn('submitted (DumbBot)', lines[1])

    def test_service_redirect_is_not_followed(self):
        followed = []

        class Target(BaseHTTPRequestHandler):
            def do_GET(self):
                followed.append(self.path)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({'orders': OPENING}).encode())

            def log_message(self, *args):
                pass

        class Redirect(Target):
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                self.send_response(302)
                self.send_header('Location', 'http://127.0.0.1:%d/elsewhere' % target.server_port)
                self.end_headers()

        target = ThreadingHTTPServer(('127.0.0.1', 0), Target)
        server = ThreadingHTTPServer(('127.0.0.1', 0), Redirect)
        for each in (target, server):
            threading.Thread(target=each.serve_forever, daemon=True).start()
        try:
            code, output = dry_run('http://127.0.0.1:%d' % server.server_port)
        finally:
            for each in (target, server):
                each.shutdown()
                each.server_close()
        self.assertEqual(followed, [])
        self.assertIn('dry run (DumbBot)', output)

    def test_history_keeps_coasts_and_via(self):
        context, public = snapshot()
        board = Board(context, public, VARIANT)

        def unit(kind, terr):
            return dict(countryID=2, type=kind, terrID=byname(terr), retreating=False)

        def order(kind, terr, unit_type, to, source=None, via=False):
            return dict(countryID=2, terrID=byname(terr), unitType=unit_type, type=kind, viaConvoy=via,
                        toTerrID=byname(to), fromTerrID=byname(source) if source else None)

        history = {'phases': [dict(
            turn=0, phase='Diplomacy', centers=[],
            units=[unit('Fleet', 'Spain (South Coast)'), unit('Fleet', 'Mid-Atlantic Ocean'), unit('Army', 'Yorkshire')],
            orders=[order('Support hold', 'Mid-Atlantic Ocean', 'Fleet', 'Spain'),
                    order('Move', 'Yorkshire', 'Army', 'Holland', via=True),
                    order('Move', 'Spain (South Coast)', 'Fleet', 'Western Mediterranean', via='No')])]}
        orders = previous_movement(board, history, 1, 'Diplomacy')['orders']['FRANCE']
        self.assertEqual(orders, ['F MAO S F SPA/SC', 'A YOR - HOL VIA', 'F SPA/SC - WES'])

    def test_build_and_removal_counts(self):
        engine = Game()
        state = engine.get_state()
        state['name'] = 'W1901A'
        state['units']['FRANCE'] = ['A BUR']
        engine.set_state(state)
        check_orders(engine, 'FRANCE', ['A PAR B', 'WAIVE'])
        for orders in (['A PAR B'], ['A PAR B', 'F PAR B']):
            with self.assertRaises(ValueError):
                check_orders(engine, 'FRANCE', orders)

    def test_previous_movement_conversion(self):
        context, public = snapshot()
        board = Board(context, public, VARIANT)

        def order(kind, terr, to=None, source=None, unit='Army'):
            return dict(countryID=2, terrID=byname(terr), unitType=unit, type=kind, viaConvoy=False,
                        toTerrID=byname(to) if to else None, fromTerrID=byname(source) if source else None)

        history = {'phases': [dict(
            turn=0, phase='Diplomacy',
            units=[dict(countryID=2, type='Army', terrID=byname(n), retreating=False) for n in ('Paris', 'Marseilles')],
            centers=[dict(countryID=2, terrID=byname(n)) for n in ('Paris', 'Burgundy')],
            orders=[order('Move', 'Paris', 'Burgundy'), order('Support move', 'Marseilles', 'Burgundy', 'Paris')])]}
        previous = previous_movement(board, history, 1, 'Diplomacy')
        self.assertEqual(previous['name'], 'S1901M')
        self.assertEqual(previous['orders']['FRANCE'], ['A PAR - BUR', 'A MAR S A PAR - BUR'])
        self.assertEqual(previous['centers']['FRANCE'], ['PAR'])
        self.assertIsNone(previous_movement(board, history, 0, 'Diplomacy'))
        self.assertIsNotNone(previous_movement(board, history, 0, 'Retreats'))
