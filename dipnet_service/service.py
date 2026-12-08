"""DipNet SL order service (Python 3.7 / TensorFlow 1.13, runs only inside the container).

Uses the DipNet / diplomacy_research project by Philip Paquette et al. The trained weights are not part of
this repository: they are mounted at run time and may only be used under the author's permission.
"""
import json
import logging
from http.server import BaseHTTPRequestHandler, HTTPServer
import numpy as np
import tensorflow as tf
import tensorflow.contrib.rnn  # noqa: F401  (registers LSTMBlockCell)
import tensorflow.contrib.seq2seq  # noqa: F401  (registers GatherTree)
from diplomacy import Game
from diplomacy_research.models.state_space import extract_state_proto, extract_possible_orders_proto, \
    get_orderable_locs_for_powers, ix_to_order
from diplomacy_research.players.benchmarks.sl_neurips2019.dataset_builder import BaseDatasetBuilder
from diplomacy_research.proto.diplomacy_proto.game_pb2 import PhaseHistory as PhaseHistoryProto
from diplomacy_research.utils.proto import dict_to_proto

SAMPLE_DECODER = 2
TEMPERATURE = 0.1     # Same default as the original DipNetSLPlayer
MAX_BODY = 100000
LOGGER = logging.getLogger('dipnet_service')


class Model:
    def __init__(self, path):
        tf.load_op_library('/opt/dipnet/seeded_random.so')
        self.session = tf.Session(graph=tf.Graph())
        with self.session.graph.as_default():
            meta = tf.saved_model.loader.load(self.session, ['serve'], path)
        signature = meta.signature_def['policy_evaluate']
        graph = self.session.graph
        self.inputs = {k: graph.get_tensor_by_name(v.name) for k, v in signature.inputs.items()}
        self.tokens = graph.get_tensor_by_name(signature.outputs['000_selected_tokens'].name)

    def orders(self, request):
        game = Game()
        game.set_state(request['state'])
        power = request['power']
        state = extract_state_proto(game)
        _, locs_by_power = get_orderable_locs_for_powers(state, list(game.powers))
        locs = locs_by_power[power]
        if not locs:
            return []

        history = []
        previous = request.get('previous')
        if previous:
            phase_state = {'name': previous['name'], 'map': game.map.name,
                           'units': previous['units'], 'centers': previous['centers']}
            history = [dict_to_proto({'name': previous['name'], 'state': phase_state,
                                      'orders': previous['orders']}, PhaseHistoryProto)]

        item = BaseDatasetBuilder.get_feedable_item(locs, state, power, history,
                                                    extract_possible_orders_proto(game),
                                                    player_seed=int(request['seed']), temperature=TEMPERATURE)
        length = item['decoder_lengths']
        if not length:
            return []
        item.update(request_id=power, draw_target=0., value_target=0., decoder_type=SAMPLE_DECODER,
                    board_alignments=np.concatenate(item['board_alignments']),
                    candidates=np.concatenate(item['candidates']))
        feed = {tensor: item[name] if tensor.shape.ndims == 0 else np.array([item[name]])
                for name, tensor in self.inputs.items()}
        tokens = self.session.run(self.tokens, feed_dict=feed)[0]
        return [ix_to_order(int(token)) for token in tokens[:length]]


class Handler(BaseHTTPRequestHandler):
    timeout = 10
    model = None

    def do_POST(self):
        try:
            size = int(self.headers.get('Content-Length', 0))
            if self.path != '/orders' or not 0 < size <= MAX_BODY:
                self.reply(404, {'error': 'not found'})
                return
            self.reply(200, {'orders': self.model.orders(json.loads(self.rfile.read(size).decode()))})
        except Exception:  # pylint: disable=broad-except
            LOGGER.exception('Request failed')
            self.reply(500, {'error': 'could not compute orders'})

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main():
    logging.basicConfig(level=logging.INFO)
    Handler.model = Model('/model')
    # Listens on all container interfaces; `docker run` must publish it on the host's 127.0.0.1 only.
    print('Model loaded; serving on port 8765', flush=True)
    HTTPServer(('0.0.0.0', 8765), Handler).serve_forever()


if __name__ == '__main__':
    main()
