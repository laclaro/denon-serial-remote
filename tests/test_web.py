import json
import tempfile
import unittest
from pathlib import Path

from denon_serial_remote.receiver import Receiver, UnsupportedCommand
from denon_serial_remote.web import ConfigError, WebRemote, parse_config
from tests.fake_receiver import FakeReceiver

CONFIG = '''
[[section]]
[[section.button]]
label = "Scene"
commands = ["PWON", "SIDVD", "MSDOLBY PL2"]
active = { source = "DVD", surround = "*PL2* C" }
[[section]]
type = "volume"
max = -20
'''


class ConfigTest(unittest.TestCase):
    def test_shipped_configs_are_valid(self):
        examples = list(Path(__file__).parents[1].glob('examples/*.toml'))
        self.assertTrue(examples)
        for path in examples:
            with self.subTest(path.name):
                parse_config(path.read_text('utf-8'))

    def test_mistakes(self):
        button = '[[section]]\n[[section.button]]\nlabel = "x"\n'
        for text, expected in [
                ('title = ', 'Invalid'),
                ('colour = "red"', 'colour'),
                ('[section]', 'section'),
                ('[[section]]\ncolumns = "3"', 'columns'),
                ('[[section]]\ntype = "volume"\nmax = 30', 'max'),
                (button, 'commands'),
                (button + 'commands = ["MV"]', 'invalid command'),
                ('[receiver]\nzone3 = "Z9"', 'zone3'),
                ('[receiver]\ninputs = [1]', 'inputs'),
                (button + 'commands = ["PWON"]\ncommands_active = ["PWON"]',
                 'active'),
                (button + 'commands = ["PWON"]\nspan = 9', 'span'),
                (button + 'commands = ["PWON"]\nactive = {x = "1"}', 'active')]:
            with self.subTest(text), self.assertRaisesRegex(ConfigError,
                                                            expected):
                parse_config(text)


class WebTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name, 'remote.toml')
        self.path.write_text(CONFIG)
        self.fake = FakeReceiver()
        self.receiver = Receiver(self.fake.port)
        self.receiver.WAKEUP = self.receiver.SETTLE = 0.05
        self.addCleanup(self.receiver.close)
        self.web = WebRemote(self.receiver, self.path)

    def call(self, path, **data):
        data.setdefault('version', self.web.config()['version'])
        body = json.dumps(data).encode()
        return json.loads(self.web.handle('POST', path, body)[1])

    def test_press_runs_all_commands(self):
        self.assertEqual(self.web.state()['active'], [[False], []])
        s = self.call('/api/press', section=0, button=0)
        self.assertEqual((s['power'], s['source'], s['surround']),
                         ('on', 'DVD', 'DOLBY PL2 C'))
        self.assertEqual(s['active'], [[True], []])

    def test_toggle(self):
        self.path.write_text('''
[[section]]
[[section.button]]
label = "Mute"
commands = ["MUON"]
active = { mute = "on" }
commands_active = ["MUOFF"]
''')
        self.receiver.command('PWON')
        for shown, mute in [(False, 'on'), (False, 'on'),   # double tap
                            (True, 'off'), (True, 'off'), (False, 'on')]:
            s = self.call('/api/press', section=0, button=0, active=shown)
            self.assertEqual(s['mute'], mute)
            self.assertEqual(s['active'], [[mute == 'on']])

    def test_zone3_prefix(self):
        self.path.write_text('[receiver]\nmodel = "AVR-3805"\nzone3 = "Z1"')
        self.assertEqual(self.web.config()['title'], 'Denon AVR-3805')
        self.receiver.command('PWON')
        self.receiver.set_zone_power(3, True)
        self.assertIn('Z1ON', self.fake.received)
        self.assertTrue(self.receiver.state()['zones'][3]['power'])
        self.assertNotIn('Z3?', self.fake.received)

    def test_volume_is_limited(self):
        self.receiver.command('PWON')
        self.assertEqual(
            self.call('/api/volume', section=1, db=10)['volume'], -20)

    def test_bad_requests(self):
        for data in ({}, {'section': 9}, {'section': -1}, {'section': 'x'},
                     {'section': 0, 'button': 5}, {'section': 1, 'button': 0},
                     {'section': 0, 'button': 0, 'version': 'old'}):
            with self.subTest(data), self.assertRaises(UnsupportedCommand):
                self.call('/api/press', **data)
        with self.assertRaises(UnsupportedCommand):
            self.call('/api/volume', section=1, db='loud')

    def test_reload_keeps_old_layout_on_error(self):
        old = self.web.config()['version']
        self.path.write_text('title = ')
        self.assertEqual(self.web.state()['version'], old)
        self.assertIn('remote.toml', self.web.state()['error'])
        self.path.write_text('title = "New"')
        self.assertEqual(self.web.config()['title'], 'New')
        self.assertEqual(self.web.state()['error'], '')

    def test_error_disappears_when_the_same_file_returns(self):
        self.path.unlink()
        self.assertIn('remote.toml', self.web.state()['error'])
        self.path.write_text(CONFIG)
        self.assertEqual(self.web.state()['error'], '')


if __name__ == '__main__':
    unittest.main()
