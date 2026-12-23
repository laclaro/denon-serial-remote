"""Simulated receiver on a pseudo terminal, after Denon's protocol documents.

Run "python3 -m tests.fake_receiver" to try the server without hardware.
"""

import os
import pty
import re
import threading
import tty


class FakeReceiver:
    def __init__(self):
        self.master, self._slave = pty.openpty()
        tty.setraw(self.master)
        tty.setraw(self._slave)
        self.port = os.ttyname(self._slave)
        self.received = []
        self.silent = False
        self.ignore = False   # answer queries only
        self.user = {n: ('CD', 'STEREO') for n in '123'}
        self.s = {'PW': 'STANDBY', 'ZM': 'ON', 'MV': '40', 'MU': 'OFF',
                  'SI': 'CD', 'MS': 'STEREO'}
        self.zones = {z: {'source': 'SOURCE', 'volume': '30', 'power': 'OFF',
                          'mute': 'OFF'}
                      for z in ('Z1', 'Z2', 'Z3')}
        threading.Thread(target=self._loop, daemon=True).start()

    def emit(self, *lines):
        os.write(self.master, ''.join(l + '\r' for l in lines).encode())

    def _loop(self):
        buf = b''
        while True:
            buf += os.read(self.master, 100)
            *cmds, buf = buf.split(b'\r')
            for c in cmds:
                self.received.append(c.decode())
                if not self.silent:
                    self._run(c.decode())

    def _run(self, c):
        key, arg = c[:2], c[2:]
        if key != 'PW' and self.s['PW'] != 'ON':
            return
        if self.ignore and arg != '?':
            return
        if key in self.zones:
            z = self.zones[key]
            if arg.startswith('MU'):
                z['mute'] = arg[2:]
                self.emit(c)
                return
            if arg != '?':
                z['power' if arg in ('ON', 'OFF') else
                  'volume' if arg.isdigit() else 'source'] = arg
            self.emit(key + z['source'], key + z['volume'], key + z['power'])
        elif c.startswith('MSUSER'):
            n = c[6]
            if c.endswith(' MEMORY'):
                self.user[n] = self.s['SI'], self.s['MS']
            else:
                self.s['SI'], self.s['MS'] = self.user[n]
                self.emit('SI' + self.s['SI'], 'MS' + self.s['MS'])
            self.emit('MSUSER' + n)
        elif c.startswith('PSMODE:'):
            base = re.sub(r' [CMG]$', '', self.s['MS'])
            if base.startswith('DOLBY PL2'):
                self.s['MS'] = base + ' ' + c[len('PSMODE:')]
                self.emit('MS' + self.s['MS'])
        elif key in self.s:
            if arg != '?':
                if key == 'MS':
                    self.emit('MS' + self.s['MS'])   # old mode comes first
                    if arg == 'DOLBY PL2':
                        arg = 'DOLBY PL2 C'
                if arg in ('UP', 'DOWN'):
                    arg = str(int(self.s['MV'][:2]) + (1 if arg == 'UP' else -1))
                self.s[key] = arg
            self.emit(key + self.s[key])


if __name__ == '__main__':
    print('Simulated receiver on', FakeReceiver().port, flush=True)
    threading.Event().wait()
