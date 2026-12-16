"""Run once for cron; private keys are never used when fetching public files."""
import hashlib
import json
import random
import re
from collections import Counter
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import Request, build_opener
from .board import Board
from .dipnet import previous_movement, request_orders, validate_url
from .net import NoRedirect
from .strategy import choose_orders


class Rejected(ValueError):
    """The server refused this order set; a different one may be accepted."""


class Client:
    def __init__(self, url, key):
        self.url, self.key = url, key
        self.opener = build_opener(NoRedirect())

    def request(self, url, private=False, payload=None):
        headers = {'Accept': 'application/json', 'User-Agent': 'CPU-DumbBot/1'}
        if private:
            headers['Authorization'] = 'Bearer ' + self.key
        body = None
        if payload is not None:
            body = json.dumps(payload).encode()
            headers['Content-Type'] = 'application/json'
        try:
            with self.opener.open(Request(url, data=body, headers=headers), timeout=15) as response:
                return json.load(response)
        except HTTPError as error:
            raise ValueError('HTTP request failed: ' + str(error.code)) from None
        except (URLError, HTTPException):
            raise ValueError('Cannot connect to webDiplomacy') from None

    def context(self, game_id):
        result = self.request(self.url + '?' + urlencode({'route': 'game/playercontext', 'gameID': game_id, 'orders': 1}), True)
        if result.get('schema') != 1 or result.get('game', {}).get('gameID') != game_id:
            raise ValueError('Unexpected API context')
        return result

    def public_file(self, file):
        path = file['url']
        if not re.fullmatch(r'(cache/games/[0-9/]+/(game|history)|variants/Classic/cache/variant)\.json', path):
            raise ValueError('Unexpected public file path')
        return self.request(urljoin(self.url, path) + '?' + urlencode({'v': file['version']}))


def validate_config(config):
    url = urlsplit(config.get('api_url', ''))
    if (url.scheme not in ('http', 'https') or not url.hostname or url.username or url.password
            or url.query or url.fragment or not url.path.endswith('/api.php')):
        raise ValueError('api_url must end in /api.php')
    keys = config.get('api_keys')
    if not isinstance(keys, dict) or not keys or any(not isinstance(k, str) or not re.fullmatch(r'[a-fA-F0-9]{64}', k) for k in keys.values()):
        raise ValueError('api_keys must contain 64-character hexadecimal keys')
    ids = config.get('game_ids')
    if not isinstance(ids, list) or any(type(i) is not int or i < 1 for i in ids):
        raise ValueError('game_ids must contain positive integers')
    if 'dipnet_url' in config:
        validate_url(config['dipnet_url'])
    return config


def playable(context):
    game, member = context['game'], context.get('member') or {}
    return (context.get('viewer', {}).get('isMember') and game.get('variantID') == 1
            and game.get('gameOver') == 'No' and game.get('pressType') == 'NoPress'
            and game.get('processStatus') == 'Not-processing'
            and game.get('phase') in ('Diplomacy', 'Retreats', 'Builds')
            and member.get('status') == 'Playing' and 'Ready' not in member.get('orderStatus', [])
            and 'None' not in member.get('orderStatus', [])
            and 'Pause' not in member.get('votes', []))


def orders_match(expected, saved):
    """Build/removal placeholders have no unit territory; Wait can expand to several rows."""
    def signature(row):
        kind = row['type']
        free = kind in ('Build Army', 'Build Fleet', 'Destroy', 'Wait')
        return (kind, 0 if free else (row.get('terrID') or 0), row.get('toTerrID') or 0,
                row.get('fromTerrID') or 0, row.get('viaConvoy') in ('Yes', True))
    wanted = Counter(signature(row) for row in expected)
    actual = Counter(signature(row) for row in saved)
    wait = ('Wait', 0, 0, 0, False)
    if wanted[wait] and actual[wait] >= wanted[wait]:
        actual[wait] = wanted[wait]
    return actual == wanted


def describe(error):
    """Unexpected errors can quote server data, so only their type is logged."""
    if isinstance(error, (ValueError, KeyError, TypeError, OSError)):
        return str(error)
    return 'unexpected ' + type(error).__name__


def dumbbot_orders(board, power, seed):
    random.seed(seed)
    return choose_orders(board.game, power)


def decide_orders(config, client, context, board, power, seed, warn):
    """DipNet when configured and healthy, otherwise DumbBot."""
    url = config.get('dipnet_url')
    if url:
        game = context['game']
        previous = None
        try:
            history = client.public_file(context['files']['history'])
            previous = previous_movement(board, history, game['turn'], game['phase'])
        except Exception:
            warn('move history unavailable; asking DipNet without it')
        try:
            return 'DipNet', request_orders(url, board.game, power, previous, seed % (2**31 - 2) + 1)
        except Exception as error:
            warn(f'{describe(error)}; using DumbBot')
    return 'DumbBot', dumbbot_orders(board, power, seed)


def send_orders(client, game, payload):
    """Save unready, check what the server kept, then mark ready."""
    def post(ready):
        try:
            return client.request(client.url + '?route=game/orders', True, dict(payload, ready=ready))
        except ValueError as error:
            if str(error) == 'HTTP request failed: 400':
                raise Rejected(str(error)) from None
            raise

    received = post('No')
    if not isinstance(received, list) or not orders_match(payload['orders'], received):
        raise Rejected('Server did not save the requested orders; left unready')
    post('Yes')
    saved = client.context(game['gameID'])
    if (saved['game']['turn'], saved['game']['phase']) == (game['turn'], game['phase']):
        if not {'Ready', 'Completed'}.issubset(saved['member']['orderStatus']):
            raise Rejected('Server did not confirm complete, ready orders')


def run(config, submit=False, log=print, client_class=Client):
    validate_config(config)
    errors = 0
    if not config['game_ids']:
        log('No game IDs configured; no orders sent.')
    for label, key in config['api_keys'].items():
        client = client_class(config['api_url'], key)
        for game_id in config['game_ids']:
            try:
                context = client.context(game_id)
                if not playable(context):
                    log(f'{label} game {game_id}: skipped')
                    continue
                game = context['game']
                slots = (context.get('orders') or {}).get('orders')
                if game['phase'] in ('Builds', 'Retreats') and slots == []:
                    log(f'{label} game {game_id}: skipped (no orders required)')
                    continue
                board = Board(context, client.public_file(context['files']['game']), client.public_file(context['files']['variant']))
                country = context['member']['countryID']
                power = board.countries[country]
                seed = int.from_bytes(hashlib.sha256(f'{game_id}:{country}:{game["turn"]}:{game["phase"]}'.encode()).digest(), 'big')
                source, orders = decide_orders(config, client, context, board, power, seed,
                                               lambda text: log(f'{label} game {game_id}: {text}'))

                def payload_for(orders):
                    # webDiplomacy caps builds at the number of free home centers.
                    # The engine can append WAIVE for additional unavailable builds.
                    if game['phase'] == 'Builds' and isinstance(slots, list):
                        orders = orders[:len(slots)]
                    payload = {k: game[k] for k in ('gameID', 'turn', 'phase')}
                    payload.update(countryID=country, ready='Yes', orders=[board.translate(o, country) for o in orders])
                    return orders, payload

                orders, payload = payload_for(orders)
                if submit:
                    # Recheck the snapshot before writing; the server also rejects stale turn/phase.
                    latest = client.context(game_id)
                    if not playable(latest) or any(latest['game'][k] != game[k] for k in ('turn', 'phase')):
                        raise ValueError('Game changed before submission; retry next run')
                    try:
                        send_orders(client, game, payload)
                    except Rejected as error:
                        if source != 'DipNet':
                            raise
                        log(f'{label} game {game_id}: {error}; retrying with DumbBot')
                        source = 'DumbBot'
                        orders, payload = payload_for(dumbbot_orders(board, power, seed))
                        send_orders(client, game, payload)
                    log(f'{label} game {game_id}: submitted ({source}) {orders}')
                else:
                    log(f'{label} game {game_id}: dry run ({source}) {json.dumps(payload)}')
            except Exception as error:
                errors += 1
                message = describe(error)
                for secret in config['api_keys'].values():
                    message = message.replace(secret, '[REDACTED]')
                log(f'{label} game {game_id}: ERROR {message}')
    return 1 if errors else 0
