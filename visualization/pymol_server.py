# Runs INSIDE PyMOL, started by HANA Restraint Studio:
#     pymol -q pymol_server.py        (environment: HRS_TOKEN, HRS_PORT_FILE)
#
# A small XML-RPC server on 127.0.0.1 (a free port chosen by the OS, written
# to HRS_PORT_FILE) through which the studio drives this PyMOL window.  Every
# request must carry HRS_TOKEN, and only the PyMOL commands listed in ALLOWED
# can be called - no arbitrary Python.  PyMOL's own XML-RPC server (pymol -R)
# works the same way (a daemon thread calling pymol.cmd); this one adds the
# token, a fixed port hand-over and batching, so one round trip applies a
# whole scene update.
#
# Written for any Python 3 PyMOL (Incentive PyMOL.app, pymol-open-source,
# POKY's bundled PyMOL); no third-party imports.
import os
import threading

try:
    from xmlrpc.server import SimpleXMLRPCServer, SimpleXMLRPCRequestHandler
except ImportError:      # pragma: no cover - Python 2 PyMOL
    from SimpleXMLRPCServer import SimpleXMLRPCServer, SimpleXMLRPCRequestHandler

from pymol import cmd

TOKEN = os.environ.get('HRS_TOKEN', '')
PORT_FILE = os.environ.get('HRS_PORT_FILE', '')

ALLOWED = {
    'load', 'read_pdbstr', 'delete', 'hide', 'show', 'color', 'set_color',
    'set', 'unset', 'distance', 'select', 'deselect', 'zoom', 'orient',
    'center', 'label', 'pseudoatom', 'get_names', 'count_atoms',
    'get_distance', 'bg_color', 'group', 'enable', 'disable', 'refresh',
    'png', 'rebuild', 'turn', 'reset', 'get_object_list', 'set_name',
    'get_chains', 'get_view', 'set_view', 'cartoon', 'spectrum',
    'get_color_index', 'get_setting_text', 'feedback', 'sync', 'viewport',
    'get_title', 'set_title', 'get_raw_distances',
}


class _Quiet(SimpleXMLRPCRequestHandler):
    def log_message(self, *args):
        pass


def _clean(value):
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if isinstance(value, dict):
        return dict((str(k), _clean(v)) for k, v in value.items())
    try:
        return float(value)
    except Exception:
        return str(value)


def _check(token):
    if not TOKEN or token != TOKEN:
        raise ValueError('HANA Restraint Studio: bad token')


def ping(token):
    _check(token)
    return 'pong'


def batch(token, calls):
    """Run [[name, args, kwargs], ...]; one result (or {'error': ...}) each."""
    _check(token)
    out = []
    for item in calls:
        name, args, kwargs = item[0], list(item[1] or []), dict(item[2] or {})
        if name not in ALLOWED:
            out.append({'error': 'command not allowed: %s' % name})
            continue
        try:
            out.append(_clean(getattr(cmd, name)(*args, **kwargs)))
        except Exception as exc:     # one failing command must not stop a scene
            out.append({'error': '%s: %s' % (name, exc)})
    return out


def measurement_count(token, name):
    """Number of measurements in a distance object (read-only), or -1."""
    _check(token)
    try:
        session = cmd.get_session(name, 1, 1, 0)
        for entry in session.get('names') or []:
            if entry and entry[0] == name and entry[4] == 4:     # cObjectMeasurement
                states = entry[5][2] or []
                return int(sum((st[0] // 2) for st in states if st))
        return 0
    except Exception:
        return -1


def _serve():
    server = SimpleXMLRPCServer(('127.0.0.1', 0), requestHandler=_Quiet,
                                allow_none=True, logRequests=False)
    server.register_function(ping, 'ping')
    server.register_function(batch, 'batch')
    server.register_function(measurement_count, 'measurement_count')
    port = server.server_address[1]
    if PORT_FILE:
        tmp = PORT_FILE + '.tmp'
        with open(tmp, 'w') as fh:
            fh.write(str(port))
        os.replace(tmp, PORT_FILE)
    thread = threading.Thread(target=server.serve_forever, name='hrs-xmlrpc')
    thread.daemon = True
    thread.start()
    print('HANA Restraint Studio connected to this PyMOL (127.0.0.1:%d)' % port)


_serve()
