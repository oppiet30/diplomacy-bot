"""Ask the optional local DipNet service for orders; any problem raises so the caller can use DumbBot."""
import json
from http.client import HTTPException
from urllib.parse import urlsplit
from urllib.request import Request, ProxyHandler, build_opener
from .net import NoRedirect

# The weights are licensed for private use only, so the service must stay on this machine.
LOOPBACK = ('127.0.0.1', 'localhost')


def validate_url(value):
    url = urlsplit(value if isinstance(value, str) else '')
    if (url.scheme != 'http' or url.hostname not in LOOPBACK or url.username or url.password
            or url.path not in ('', '/') or url.query or url.fragment):
        raise ValueError('dipnet_url must be http://127.0.0.1:<port>')


def previous_movement(board, history, turn, phase):
    """The model also reads the last movement phase; returns it in engine notation, or None."""
    rows = [p for p in history['phases']
            if p['phase'] == 'Diplomacy' and p['orders']
            and (p['turn'] < turn if phase == 'Diplomacy' else p['turn'] <= turn)]
    if not rows:
        return None
    last = max(rows, key=lambda p: p['turn'])
    units = {power: [] for power in board.game.powers}
    centers = {power: [] for power in board.game.powers}
    orders = {power: [] for power in board.game.powers}
    occupants = {}  # by province, keeping the coast a fleet is on
    for row in last['units']:
        if not row['retreating']:
            letter, loc = row['type'][0], board.locations[row['terrID']]
            units[board.countries[row['countryID']]].append(letter + ' ' + loc)
            occupants[loc[:3]] = letter + ' ' + loc
    for row in last['centers']:
        # history.json lists ownership of every territory; the model expects supply centers only.
        if row['countryID'] and board.territories[row['terrID']]['supply']:
            centers[board.countries[row['countryID']]].append(board.locations[row['terrID']][:3])

    def unit_at(terr_id):
        loc = board.locations[terr_id]
        return occupants.get(loc[:3], 'A ' + loc)

    for row in last['orders']:
        if row['terrID'] is None or not row['unitType']:
            continue
        unit = row['unitType'][0] + ' ' + board.locations[row['terrID']]
        kind = row['type']
        if kind == 'Hold':
            order = unit + ' H'
        elif kind == 'Move':
            order = unit + ' - ' + board.locations[row['toTerrID']]
            if row.get('viaConvoy') in ('Yes', True):
                order += ' VIA'
        elif kind == 'Support hold':
            order = unit + ' S ' + unit_at(row['toTerrID'])
        elif kind in ('Support move', 'Convoy'):
            order = '{} {} {} - {}'.format(unit, 'C' if kind == 'Convoy' else 'S',
                                           unit_at(row['fromTerrID']), board.locations[row['toTerrID']])
        else:
            continue
        orders[board.countries[row['countryID']]].append(order)
    name = '{}{}M'.format('S' if last['turn'] % 2 == 0 else 'F', 1901 + last['turn'] // 2)
    return {'name': name, 'units': units, 'centers': centers, 'orders': orders}


def check_orders(game, power, orders):
    """Require a complete, legal order set according to this process's own engine."""
    if not isinstance(orders, list) or not all(isinstance(o, str) for o in orders):
        raise ValueError('DipNet returned no order list')
    possible = game.get_all_possible_orders()
    orderable = game.get_orderable_locations(power)
    legal = set().union(set(), *(possible[loc] for loc in orderable))
    if any(order not in legal and order != 'WAIVE' for order in orders):
        raise ValueError('DipNet returned an illegal order')
    locations = [order.split()[1][:3] for order in orders if order != 'WAIVE']
    if len(set(locations)) != len(locations):
        raise ValueError('DipNet ordered one location twice')
    state = game.powers[power]
    if game.phase_type == 'A':
        count = len(state.centers) - len(state.units)
        wanted = -count if count < 0 else min(count, len(orderable))
        suffix = ' D' if count < 0 else ' B'
        allowed = all(o.endswith(suffix) or (o == 'WAIVE' and count > 0) for o in orders)
    else:
        units = state.retreats if game.phase_type == 'R' else state.units
        wanted = len(units)
        allowed = 'WAIVE' not in orders and set(locations) == {unit[2:5] for unit in units}
    if len(orders) != wanted or not allowed:
        raise ValueError('DipNet returned an incomplete order set')
    return orders


def request_orders(url, game, power, previous, seed, timeout=20):
    state = game.get_state()
    body = {'state': {key: state[key] for key in ('name', 'units', 'centers', 'retreats')},
            'power': power, 'previous': previous, 'seed': seed}
    request = Request(url.rstrip('/') + '/orders', data=json.dumps(body).encode(),
                      headers={'Content-Type': 'application/json'})
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=timeout) as response:
            orders = json.load(response)['orders']
    except (OSError, HTTPException, ValueError, KeyError, TypeError):
        raise ValueError('DipNet service unavailable or returned an error') from None
    return check_orders(game, power, orders)
