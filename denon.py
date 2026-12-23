#!/usr/bin/env python3
"""Control a Denon AVR-3805 over RS-232 from the command line.

Examples:
    denon.py on
    denon.py off
    denon.py on cinema          # commands run in order
    denon.py music
    denon.py 7ch
    denon.py status
    denon.py --port /dev/ttyUSB1 raw "MS?"
"""

import argparse
import os
import sys
import time

import denonavr_serial as dn

DEFAULT_PORT = os.environ.get('DENON_PORT', '/dev/ttyUSB0')

# The receiver ignores commands for a moment after waking up.
POWER_ON_DELAY = 2.0


# Give the receiver time to switch before asking for the resulting mode.
MODE_CHANGE_DELAY = 0.5


def is_on(d):
    """Return the power state, or exit if the receiver doesn't answer."""
    resp = d._query('PW?', timeout=1.0)
    if resp not in ('PWON', 'PWSTANDBY'):
        sys.exit('No valid reply from receiver (got {!r}); '
                 'check port and cable'.format(resp))
    return resp == 'PWON'


def power_on(d):
    if is_on(d):
        print('Already on')
        return
    d._command('PWON')
    time.sleep(POWER_ON_DELAY)
    if not is_on(d):
        sys.exit('Receiver did not power on')
    print('Powered on')


def power_off(d):
    if not is_on(d):
        print('Already in standby')
        return
    d._command('PWSTANDBY')
    print('Standby command sent')


def set_mode(d, mode, pl2_mode=None):
    if not is_on(d):
        sys.exit('Receiver is in standby; run "on" first')
    d.main.set_surround_mode(mode, pl2_mode)
    time.sleep(MODE_CHANGE_DELAY)
    # Show what the receiver reports, not what was requested.
    print('Surround mode is now:', d.main.get_surround_mode() or 'unknown')


def cinema(d):
    set_mode(d, dn.DENON_MODE_DOLBY_PL2, dn.DENON_PL2_CINEMA)


def music(d):
    set_mode(d, dn.DENON_MODE_DOLBY_PL2, dn.DENON_PL2_MUSIC)


def seven_ch(d):
    set_mode(d, dn.DENON_MODE_7CH_STEREO)


def status(d):
    on = is_on(d)
    print('Power:   ', 'ON' if on else 'STANDBY')
    if on:
        print('Surround:', d.main.get_surround_mode())
        print('PL2 mode:', d.main.get_pl2_mode() or '-')


COMMANDS = {
    'on': (power_on, 'power on'),
    'off': (power_off, 'power off (standby)'),
    'cinema': (cinema, 'Dolby Pro Logic II Cinema'),
    'music': (music, 'Dolby Pro Logic II Music'),
    '7ch': (seven_ch, '7 channel stereo'),
    'status': (status, 'show power and surround mode'),
}


def main():
    parser = argparse.ArgumentParser(
        description='Control a Denon AVR-3805 via serial port.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='commands:\n' + '\n'.join(
            '  {:8} {}'.format(k, v[1]) for k, v in COMMANDS.items())
        + '\n  raw CMD  send a raw protocol command, e.g. raw "MS?"')
    parser.add_argument('-p', '--port', default=DEFAULT_PORT,
                        help='serial port (default: %(default)s, '
                             'or $DENON_PORT)')
    parser.add_argument('commands', nargs='+', metavar='command',
                        help='one or more commands, run in order')
    args = parser.parse_args()

    # Validate everything before touching the serial port.
    cmds = args.commands
    i = 0
    while i < len(cmds):
        if cmds[i] == 'raw':
            if i + 1 >= len(cmds):
                parser.error('raw needs an argument')
            i += 2
            continue
        if cmds[i] not in COMMANDS:
            parser.error('unknown command: ' + cmds[i])
        i += 1

    try:
        d = dn.Avr3805(args.port)
    except Exception as e:
        sys.exit('Cannot open {}: {}'.format(args.port, e))

    i = 0
    while i < len(cmds):
        if cmds[i] == 'raw':
            for line in d._command(cmds[i + 1], lines=1, timeout=1.0):
                print(line)
            i += 2
        else:
            COMMANDS[cmds[i]][0](d)
            i += 1


if __name__ == '__main__':
    main()
