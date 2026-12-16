"""End-to-end check: play games against a running service through the bot's own request and validation code.

Run on the host from the repository root:  .venv/bin/python -m dipnet_service.check [games]
"""
import collections
import sys
from diplomacy import Game
from cpu_bot.dipnet import request_orders

URL = 'http://127.0.0.1:8765'


def movement(game, orders):
    state = game.get_state()
    return {'name': state['name'], 'units': state['units'], 'centers': state['centers'], 'orders': orders}


def main(games):
    phases, failures, calls = collections.Counter(), [], 0
    for number in range(games):
        game, previous = Game(), None
        while not game.is_game_done and int(game.get_current_phase()[1:5]) <= 1920:
            kind, chosen = game.phase_type, {}
            phases[kind] += 1
            for power in sorted(game.powers):
                if not game.get_orderable_locations(power):
                    continue
                try:
                    chosen[power] = request_orders(URL, game, power, previous, 1000 * number + len(power))
                    calls += 1
                except ValueError as error:
                    failures.append('game {} {} {}: {}'.format(number, game.get_current_phase(), power, error))
            if kind == 'M':
                previous = movement(game, {p: chosen.get(p, []) for p in game.powers})
            for power, orders in chosen.items():
                game.set_orders(power, orders)
            game.process()
        print('game {} reached {}'.format(number, game.get_current_phase()), flush=True)
    print('phases {} calls {} failures {}'.format(dict(phases), calls, len(failures)))
    for text in failures[:20]:
        print('  ' + text)
    return 1 if failures or not calls else 0


if __name__ == '__main__':
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 2))
