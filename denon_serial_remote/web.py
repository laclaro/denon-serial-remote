"""Web remote: a page whose buttons are defined in a TOML file."""

import fnmatch
import hashlib
import json
import logging
import re
import threading
from pathlib import Path

try:
    import tomllib
except ImportError:   # Python < 3.11
    import tomli as tomllib

from .receiver import UnsupportedCommand

log = logging.getLogger(__name__)

HERE = Path(__file__).parent
STATE_KEYS = {'power', 'source', 'surround', 'mute', 'user'}
NUMBER = (int, float)
# Inputs of the AVR-3806
INPUTS = ['PHONO', 'CD', 'TUNER', 'DVD', 'VDP', 'TV', 'DBS', 'VCR-1',
          'VCR-2', 'V.AUX', 'CDR/TAPE']


class ConfigError(ValueError):
    pass


def _get(table, where, spec):
    """Check a TOML table against {key: (type, default)}."""
    unknown = set(table) - set(spec)
    if unknown:
        raise ConfigError('{}: unknown setting "{}"'.format(
            where, sorted(unknown)[0]))
    result = {}
    for key, (kind, default) in spec.items():
        v = table.get(key, default)
        # bool is an int in Python, but "columns = true" is a mistake
        if not isinstance(v, kind) or (isinstance(v, bool) and kind != bool):
            raise ConfigError('{}: "{}" is missing or has the wrong type'
                              .format(where, key))
        result[key] = v
    return result


def _check_command(cmd, where):
    if not isinstance(cmd, str) or not re.fullmatch(r'[\x20-\x7e]{3,40}', cmd):
        raise ConfigError('{}: invalid command {!r}'.format(where, cmd))


def parse_config(text):
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(str(e))
    config = _get(data, 'top level', {'title': (str, ''),
                                      'receiver': (dict, {}),
                                      'color': (str, '#e0a030'),
                                      'section': (list, [])})
    r = _get(config['receiver'], 'receiver', {'model': (str, 'AVR-3806'),
                                              'inputs': (list, INPUTS),
                                              'zone3': (str, 'Z3')})
    if not all(isinstance(x, str) for x in r['inputs']):
        raise ConfigError('receiver: inputs must be a list of texts')
    if not re.fullmatch(r'Z[13]', r['zone3']):
        raise ConfigError('receiver: zone3 must be "Z3" or "Z1"')
    config['receiver'] = r
    config['title'] = config['title'] or 'Denon ' + r['model']
    sections = []
    for i, raw in enumerate(config.pop('section'), 1):
        where = 'section {}'.format(i)
        if not isinstance(raw, dict):
            raise ConfigError(where + ': use [[section]]')
        kind = raw.get('type', 'buttons')
        common = {'type': (str, 'buttons'), 'title': (str, '')}
        if kind == 'volume':
            s = _get(raw, where, {**common, 'min': (NUMBER, -70),
                                  'max': (NUMBER, -15), 'step': (NUMBER, 1)})
            if not -80 <= s['min'] < s['max'] <= 18:
                raise ConfigError(where + ': needs -80 <= min < max <= 18')
            if s['step'] < 0.5:
                raise ConfigError(where + ': step must be at least 0.5')
        elif kind == 'buttons':
            s = _get(raw, where, {**common, 'columns': (int, 3),
                                  'button': (list, [])})
            if not 1 <= s['columns'] <= 12:
                raise ConfigError(where + ': columns must be 1 to 12')
            s['button'] = [_button(b, '{}, button {}'.format(where, n), s)
                           for n, b in enumerate(s['button'], 1)]
        else:
            raise ConfigError('{}: unknown type "{}"'.format(where, kind))
        sections.append(s)
    config['sections'] = sections
    config['version'] = hashlib.sha256(text.encode()).hexdigest()[:12]
    return config


def _button(raw, where, section):
    if not isinstance(raw, dict):
        raise ConfigError(where + ': use [[section.button]]')
    b = _get(raw, where, {'label': (str, None), 'icon': (str, ''),
                          'commands': (list, None), 'active': (dict, {}),
                          'commands_active': (list, []),
                          'color': (str, ''), 'span': (int, 1),
                          'confirm': (bool, False)})
    where += ' ("{}")'.format(b['label'])
    if not b['commands']:
        raise ConfigError(where + ': commands is empty')
    if b['commands_active'] and not b['active']:
        raise ConfigError(where + ': commands_active needs "active"')
    for cmd in b['commands'] + b['commands_active']:
        _check_command(cmd, where)
    for key, pattern in b['active'].items():
        if key not in STATE_KEYS or not isinstance(pattern, str):
            raise ConfigError('{}: "active" takes {} with a text value'.format(
                where, ', '.join(sorted(STATE_KEYS))))
    if not 1 <= b['span'] <= section['columns']:
        raise ConfigError(where + ': span must fit into columns')
    return b


class WebRemote:
    def __init__(self, receiver, path):
        self.receiver = receiver
        self.path = Path(path)
        self.error = ''
        self._lock = threading.Lock()
        self._text = self.path.read_text('utf-8')
        self._load(self._text)

    def _load(self, text):
        self._config = parse_config(text)
        self.receiver.zones = {2: 'Z2', 3: self._config['receiver']['zone3']}

    def config(self):
        """Return the config, reloaded if the file changed."""
        with self._lock:
            try:
                text = self.path.read_text('utf-8')
                if text != self._text:
                    self._load(text)
                    self._text = text
                    self.error = ''
                    log.info('reloaded %s', self.path)
            except (OSError, ValueError) as e:
                error = '{}: {}'.format(self.path.name, e)
                if error != self.error:
                    log.error('%s', error)
                self.error = error
                # Load again next time, even if the old text comes back
                self._text = None
            return self._config

    def handle(self, method, path, body):
        """Return (content type, bytes), or None if the path isn't ours."""
        if (method, path) == ('GET', '/'):
            return 'text/html', (HERE / 'remote.html').read_bytes()
        if (method, path) == ('GET', '/api/config'):
            return self._json(self.config())
        if (method, path) == ('GET', '/api/state'):
            return self._json(self.state())
        if (method, path) == ('POST', '/api/press'):
            self.press(self._body(body))
            return self._json(self.state())
        if (method, path) == ('POST', '/api/volume'):
            self.volume(self._body(body))
            return self._json(self.state())
        return None

    @staticmethod
    def _json(data):
        return 'application/json', json.dumps(data).encode()

    def _body(self, body):
        """Return (request, the section it refers to)."""
        config = self.config()
        try:
            request = json.loads(body)
            if request['version'] != config['version']:
                raise UnsupportedCommand('The layout has changed, try again')
            index = request['section']
            if index < 0:
                raise IndexError
            return request, config['sections'][index]
        except (ValueError, KeyError, IndexError, TypeError) as e:
            if isinstance(e, UnsupportedCommand):
                raise
            raise UnsupportedCommand('malformed request')

    def press(self, parsed):
        request, section = parsed
        try:
            index = request['button']
            if index < 0:
                raise IndexError
            button = section['button'][index]
        except (KeyError, IndexError, TypeError):
            raise UnsupportedCommand('no such button')
        # The page says whether the button was highlighted. Going by what the
        # user saw, a double tap or an outdated page can't do the opposite.
        toggle = request.get('active') is True and button['commands_active']
        for cmd in toggle or button['commands']:
            self.receiver.command(cmd)

    def volume(self, parsed):
        request, section = parsed
        db = request.get('db')
        if section['type'] != 'volume' or type(db) not in NUMBER:
            raise UnsupportedCommand('malformed request')
        self.receiver.set_volume(1, max(section['min'],
                                        min(section['max'], db)))

    def state(self):
        config = self.config()
        s = self.receiver.state()
        main = s['zones'][1]
        now = {'power': 'on' if main['power'] else 'standby',
               'source': main['source'], 'surround': s['surround'],
               'user': s['user'],
               'mute': 'on' if main['mute'] else 'off'}

        def active(button):
            rules = button['active']
            if not rules or (not main['power'] and set(rules) != {'power'}):
                return False
            return all(fnmatch.fnmatchcase(now[k].upper(), v.upper())
                       for k, v in rules.items())

        return {**now, 'volume': main['volume'], 'version': config['version'],
                'error': self.error,
                'active': [[active(b) for b in sec.get('button', [])]
                           for sec in config['sections']]}
