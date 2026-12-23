"""Serial side: talks to an AVR-3806 and keeps track of its state.

The receiver answers queries ("PW?") and also sends unsolicited events when
someone uses the remote or the front panel. A reader thread feeds both into
one state cache.
"""

import logging
import re
import threading
import time
from collections import deque

import serial

log = logging.getLogger(__name__)

SOURCES = ['PHONO', 'CD', 'TUNER', 'DVD', 'VDP', 'TV', 'DBS', 'VCR-1',
           'VCR-2', 'V.AUX', 'CDR/TAPE']

SURROUND_MODES = [
    'DIRECT', 'PURE DIRECT', 'STEREO', 'MULTI CH IN', 'MULTI CH DIRECT',
    'MULTI CH PURE D', 'DOLBY PRO LOGIC', 'DOLBY PL2', 'DOLBY PL2X',
    'DOLBY DIGITAL', 'DOLBY D EX', 'DTS NEO:6', 'DTS SURROUND',
    'DTS ES DSCRT6.1', 'DTS ES MTRX6.1', 'WIDE SCREEN', '5CH STEREO',
    '7CH STEREO', 'SUPER STADIUM', 'ROCK ARENA', 'JAZZ CLUB',
    'CLASSIC CONCERT', 'MONO MOVIE', 'MATRIX', 'VIDEO GAME', 'VIRTUAL']

# Names used by newer receivers -> AVR-3806 equivalent
SOURCE_ALIASES = {'SAT/CBL': 'DBS', 'SAT': 'DBS', 'DBS/SAT': 'DBS',
                  'AUX1': 'V.AUX', 'CDR': 'CDR/TAPE', 'CDR/TAPE1': 'CDR/TAPE'}
MODE_ALIASES = {'MCH STEREO': '7CH STEREO'}
# Pro Logic II variants: name -> (PSMODE parameter, suffix reported by MS?)
PL2_MODES = {'MOVIE': ('CINEMA', ' C'), 'CINEMA': ('CINEMA', ' C'),
             'MUSIC': ('MUSIC', ' M'), 'GAME': ('GAME', ' G')}

# The three USER MODE buttons: recall, or store the current settings
USER_MODE = re.compile(r'USER[123]( MEMORY)?')

ZONES = {2: 'Z2', 3: 'Z3'}

PREFIXES = {'PW', 'MV', 'CV', 'MU', 'SI', 'ZM', 'Z2', 'Z3', 'SR', 'SV', 'SD',
            'MS', 'PS', 'TF', 'TP', 'TM', 'SY'}


class ReceiverError(Exception):
    """The receiver can't be reached or doesn't answer."""


class UnsupportedCommand(ValueError):
    """The AVR-3806 has no equivalent for this command."""


def volume_to_db(value):
    """'80' -> 0.0, '795' -> -0.5, '99' (minimum) -> None"""
    if value == '99':
        return None
    return int(value.ljust(3, '0')) / 10.0 - 80


def db_to_volume(db):
    if not -80 <= db <= 18:
        raise UnsupportedCommand('volume must be between -80 and 18 dB')
    tenths = int(round((db + 80) * 2)) * 5
    return '{:02d}'.format(tenths // 10) + ('5' if tenths % 10 else '')


class Receiver:
    REPLY_TIMEOUT = 1.0
    COMMAND_GAP = 0.05    # pause between two commands
    SETTLE = 0.2          # wait for a change to take effect / extra lines
    USER_SETTLE = 1.0     # a user mode changes input and surround mode
    WAKEUP = 2.0          # commands are ignored right after power on
    MAX_AGE = 10.0        # re-query state older than this

    def __init__(self, port):
        self.port = port
        self._serial = None
        self._lock = threading.RLock()       # one conversation at a time
        self._cond = threading.Condition()   # guards _lines and _state
        self._lines = deque(maxlen=200)      # (sequence number, line)
        self._seq = 0
        self._state = {}
        self._refreshed = None
        self._next_send = 0.0

    # -- connection ---------------------------------------------------------

    def _connect(self):
        if self._serial is not None:
            return
        try:
            self._serial = serial.Serial(self.port, 9600, timeout=0.2,
                                         write_timeout=2)
        except (serial.SerialException, OSError) as e:
            raise ReceiverError('cannot open {}: {}'.format(self.port, e))
        with self._cond:
            self._state = {}
        self._refreshed = None
        threading.Thread(target=self._read_loop, args=(self._serial,),
                         daemon=True).start()

    def close(self):
        self._disconnect(self._serial)

    def _disconnect(self, port):
        # Only drop the connection that failed, not a newer one.
        if port is not None and self._serial is port:
            self._serial = None
            port.close()

    def _read_loop(self, port):
        buf = b''
        while self._serial is port:
            try:
                buf += port.read(port.in_waiting or 1)
            except Exception as e:  # pyserial raises various types on unplug
                if self._serial is port:
                    log.warning('serial port lost: %s', e)
                    self._disconnect(port)
                return
            *lines, buf = buf.split(b'\r')
            for raw in lines:
                line = raw.decode('ascii', 'replace').strip()
                if line:
                    self._handle(line)

    def _handle(self, line):
        log.debug('< %s', line)
        prefix, value = line[:2], line[2:]
        key = None
        if line.startswith('MSUSER'):   # not a surround mode; 0 = none active
            key, value = 'USER', line[6:].strip()
        elif prefix in ('Z2', 'Z3'):
            if value in ('MUON', 'MUOFF'):
                prefix, value = prefix + 'mute', value[2:]
                key = prefix
            else:
                key = prefix + ('power' if value in ('ON', 'OFF') else
                                'volume' if value.isdigit() else 'source')
        elif prefix == 'MV':
            key = 'MV' if value.isdigit() else None
        elif prefix in ('PW', 'ZM', 'MU', 'SI', 'MS'):
            key = prefix
        with self._cond:
            if key:
                self._state[key] = value
            self._seq += 1
            self._lines.append((self._seq, line))
            self._cond.notify_all()

    # -- raw protocol -------------------------------------------------------

    def _send(self, cmd):
        self._connect()
        time.sleep(max(0.0, self._next_send - time.monotonic()))
        log.debug('> %s', cmd)
        port = self._serial
        try:
            if port is None:
                raise OSError('port closed')
            port.write(cmd.encode('ascii') + b'\r')
        except (serial.SerialException, OSError) as e:
            self._disconnect(port)
            raise ReceiverError('serial write failed: {}'.format(e))
        self._next_send = time.monotonic() + self.COMMAND_GAP

    def _query(self, cmd):
        """Send e.g. 'MV?' and return the matching reply lines."""
        prefix = cmd[:2]
        with self._cond:
            start = self._seq

        def replies():
            return [l for n, l in self._lines
                    if n > start and l.startswith(prefix)
                    and not l.startswith('MSUSER')]

        self._send(cmd)
        with self._cond:
            self._cond.wait_for(replies, self.REPLY_TIMEOUT)
        if prefix in ('Z2', 'Z3'):   # answered with several lines
            time.sleep(self.SETTLE)
        with self._cond:
            return replies()

    def _powered(self):
        if not self._query('PW?'):
            raise ReceiverError('no reply from receiver on ' + self.port)
        with self._cond:
            return self._state.get('PW') == 'ON'

    # -- public -------------------------------------------------------------

    def state(self):
        """Return a dict describing the receiver, refreshing it if stale."""
        with self._lock:
            now = time.monotonic()
            if (self._serial is None or self._refreshed is None
                    or now - self._refreshed > self.MAX_AGE):
                if self._powered():
                    for q in ('ZM?', 'MV?', 'MU?', 'SI?', 'MS?', 'Z2?', 'Z3?'):
                        if not self._query(q):
                            log.warning('no reply to %s', q)
                self._refreshed = time.monotonic()
        with self._cond:
            s = dict(self._state)
        on = s.get('PW') == 'ON'
        zones = {1: {'power': on and s.get('ZM', 'ON') == 'ON',
                     'source': s.get('SI', ''),
                     'volume': volume_to_db(s.get('MV', '99')),
                     'mute': s.get('MU') == 'ON'}}
        for number, z in ZONES.items():
            source = s.get(z + 'source', '')
            zones[number] = {'power': on and s.get(z + 'power') == 'ON',
                             'source': source,
                             'volume': volume_to_db(s.get(z + 'volume', '99')),
                             'mute': s.get(z + 'mute') == 'ON'}
        # The receiver only announces user mode changes, so this is '' until
        # the first change after connecting.
        return {'power': on, 'surround': s.get('MS', ''),
                'user': s.get('USER', ''), 'zones': zones}

    def command(self, cmd):
        """Run a command in the syntax of newer receivers.

        Returns the reply lines if it was a query, otherwise [].
        """
        cmd = cmd.strip()
        if not re.fullmatch(r'[\x20-\x7e]{3,40}', cmd):
            raise UnsupportedCommand('malformed command')
        prefix, arg = cmd[:2], cmd[2:].strip()
        if prefix not in PREFIXES:
            raise UnsupportedCommand('not supported by AVR-3806: ' + cmd)

        with self._lock:
            if arg.endswith('?'):
                return self._query(cmd)
            if prefix == 'PW':
                self._set_power(arg)
                return []
            if not self._powered():
                raise UnsupportedCommand('receiver is in standby')
            if prefix == 'MS':
                self._set_mode(arg)
            elif prefix == 'PS' and re.match(r'MODE *:', arg):
                self._set_pl2(arg.split(':', 1)[1].strip())
            else:
                if prefix == 'SI':
                    arg = self._source(arg)
                elif prefix in ('Z2', 'Z3'):
                    if not re.fullmatch(
                            r'UP|DOWN|ON|OFF|MUON|MUOFF|SOURCE|\d{2}', arg):
                        arg = self._source(arg)
                self._send(prefix + arg)
                time.sleep(self.SETTLE)
                if prefix in ('MV', 'MU', 'SI', 'ZM', 'Z2', 'Z3'):
                    self._query(prefix + '?')
                if prefix == 'SI':   # each input remembers its own mode
                    self._query('MS?')
        return []

    def set_zone_power(self, zone, on):
        with self._lock:
            if zone == 1 and not on:
                # Full standby, unless that would cut off another zone.
                others = self.state()['zones']
                if others[2]['power'] or others[3]['power']:
                    self.command('ZMOFF')
                else:
                    self._set_power('STANDBY')
                return
            if on:
                self._set_power('ON')
            elif not self._powered():
                return
            prefix = 'ZM' if zone == 1 else ZONES[zone]
            self.command(prefix + ('ON' if on else 'OFF'))

    def set_volume(self, zone, db):
        if zone == 1:
            self.command('MV' + db_to_volume(db))
        else:   # zones: whole dB, from -70 up
            self.command(ZONES[zone] + db_to_volume(max(-70, round(db))))

    def set_mute(self, zone, on):
        prefix = '' if zone == 1 else ZONES[zone]
        self.command(prefix + ('MUON' if on else 'MUOFF'))

    # -- helpers (called with the lock held) --------------------------------

    @staticmethod
    def _source(name):
        name = SOURCE_ALIASES.get(name.upper(), name.upper())
        if name not in SOURCES:
            raise UnsupportedCommand('unknown source: ' + name)
        return name

    def _set_power(self, arg):
        if arg not in ('ON', 'STANDBY'):
            raise UnsupportedCommand('unknown power command: ' + arg)
        if self._powered() == (arg == 'ON'):
            return
        self._send('PW' + arg)
        self._refreshed = None
        if arg == 'ON':
            self._next_send = time.monotonic() + self.WAKEUP
        else:
            time.sleep(self.SETTLE)
        if self._powered() != (arg == 'ON'):
            raise ReceiverError('receiver did not switch to ' + arg)

    def _set_mode(self, mode):
        mode = MODE_ALIASES.get(mode.upper(), mode.upper())
        if USER_MODE.fullmatch(mode):
            self._send('MS' + mode)
            time.sleep(self.USER_SETTLE)
            self._query('SI?')
            self._query('MS?')
            return
        if mode not in PL2_MODES and mode not in SURROUND_MODES:
            raise UnsupportedCommand('unknown surround mode: ' + mode)
        self._send('MS' + ('DOLBY PL2' if mode in PL2_MODES else mode))
        time.sleep(self.SETTLE)
        if mode in PL2_MODES:
            self._set_pl2(PL2_MODES[mode][0])
        else:
            self._query('MS?')

    def _set_pl2(self, param):
        self._send('PSMODE:' + param)
        time.sleep(self.SETTLE)
        self._query('MS?')
        suffix = dict(PL2_MODES.values()).get(param, '')
        with self._cond:
            mode = self._state.get('MS', '')
        if not mode.endswith(suffix):
            log.warning('asked for %s, receiver reports %r', param, mode)
