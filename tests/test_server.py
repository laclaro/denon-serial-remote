import threading
import unittest
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from denon_serial_remote.receiver import Receiver, db_to_volume, volume_to_db
from denon_serial_remote.server import Api, make_server
from denon_serial_remote.web import WebRemote
from tests.fake_receiver import FakeReceiver

CONFIG = Path(__file__).parents[1] / 'examples/avr-3806.toml'
DIRECT = '/goform/formiPhoneAppDirect.xml?'
STATUS = '/goform/formMainZone_MainZoneXmlStatus.xml'


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeReceiver()
        self.receiver = Receiver(self.fake.port)
        self.receiver.WAKEUP = self.receiver.SETTLE = 0.05
        self.receiver.USER_SETTLE = 0.05
        self.receiver.REPLY_TIMEOUT = 0.3
        self.server = make_server(Api(WebRemote(self.receiver, CONFIG)),
                                  '127.0.0.1', 0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.receiver.close)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def get(self, path, body=None):
        url = 'http://127.0.0.1:%d%s' % (self.server.server_port, path)
        with urllib.request.urlopen(url, body, timeout=10) as r:
            return r.read().decode()

    def code(self, path, body=None):
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.get(path, body)
        e.exception.close()
        return e.exception.code

    def status(self, tag, path=STATUS):
        return ET.fromstring(self.get(path)).findtext(tag + '/value')

    def on(self):
        self.get(DIRECT + 'PWON')

    def test_power(self):
        self.assertEqual(self.status('Power'), 'STANDBY')
        self.get('/goform/formiPhoneAppPower.xml?1+PowerOn')
        self.assertEqual(self.status('ZonePower'), 'ON')
        self.get('/goform/formiPhoneAppPower.xml?1+PowerStandby')
        self.assertEqual(self.fake.s['PW'], 'STANDBY')
        self.assertEqual(self.status('Power'), 'STANDBY')

    def test_main_zone_off_keeps_zone2_running(self):
        self.on()
        self.get('/goform/formiPhoneAppPower.xml?2+PowerOn')
        self.get('/goform/formiPhoneAppPower.xml?1+PowerStandby')
        self.assertEqual((self.fake.s['PW'], self.fake.s['ZM']), ('ON', 'OFF'))
        self.assertEqual(self.status('ZonePower'), 'OFF')

    def test_surround_modes(self):
        self.on()
        for cmd, expected in [('MSDOLBY%20PL2', 'DOLBY PL2 C'),
                              ('PSMODE:MUSIC', 'DOLBY PL2 M'),
                              ('PSMODE:CINEMA', 'DOLBY PL2 C'),
                              ('MS7CH%20STEREO', '7CH STEREO'),
                              ('MSPURE%20DIRECT', 'PURE DIRECT')]:
            self.get(DIRECT + cmd)
            self.assertEqual(self.fake.s['MS'], expected)
            self.assertEqual(self.status('selectSurround'), expected)

    def test_volume_mute_source(self):
        self.on()
        self.get('/goform/formiPhoneAppVolume.xml?1+-35.5')
        self.assertEqual(self.fake.s['MV'], '445')
        self.assertEqual(self.status('MasterVolume'), '-35.5')
        self.get('/goform/formiPhoneAppMute.xml?1+MuteOn')
        self.assertEqual(self.status('Mute'), 'on')
        self.get(DIRECT + 'SIDBS')
        self.assertEqual(self.status('InputFuncSelect'), 'DBS')

    def test_zone3(self):
        self.on()
        zone3 = '/goform/formZone3_Zone3XmlStatus.xml'
        self.get(DIRECT + 'Z3TUNER')
        self.assertIn('Z3TUNER', self.get(DIRECT + 'Z3?'))
        self.get('/goform/formiPhoneAppMute.xml?3+MuteOn')
        self.get('/goform/formiPhoneAppVolume.xml?3+-35.5')
        self.assertEqual(self.status('InputFuncSelect', zone3), 'TUNER')
        self.assertEqual(self.status('Mute', zone3), 'on')
        self.assertEqual(self.status('MasterVolume', zone3), '-36.0')
        self.assertEqual(self.status('Mute'), 'off')

    def test_user_modes(self):
        self.on()
        self.get(DIRECT + 'SIDVD')
        self.get(DIRECT + 'MSDOLBY%20PL2')
        self.get(DIRECT + 'MSUSER2%20MEMORY')
        self.get(DIRECT + 'MSUSER1')
        self.assertEqual(self.status('InputFuncSelect'), 'CD')
        self.assertEqual(self.status('selectSurround'), 'STEREO')
        self.assertEqual(self.receiver.state()['user'], '1')
        self.get(DIRECT + 'MSUSER2')
        self.assertEqual(self.status('InputFuncSelect'), 'DVD')
        self.assertEqual(self.status('selectSurround'), 'DOLBY PL2 C')
        self.fake.emit('MSUSER0')
        self.get(DIRECT + 'PWON')
        self.assertEqual(self.receiver.state()['user'], '0')

    def test_commands_are_sent_unchanged(self):
        self.on()
        for cmd in ('PSMODE : MUSIC', 'SIAUXNET', 'MSMOVIE', 'NS9A'):
            self.get(DIRECT + cmd.replace(' ', '%20'))
            self.assertIn(cmd, self.fake.received)

    def test_ignored_command_is_logged(self):
        self.on()
        self.receiver.state()
        self.fake.ignore = True
        with self.assertLogs('denon_serial_remote.receiver', 'WARNING') as logs:
            self.get(DIRECT + 'SINOPE')
            self.get(DIRECT + 'SICD')          # already selected: no warning
        self.assertEqual(len(logs.output), 1)
        self.assertIn('SINOPE had no effect', logs.output[0])

    def test_index_put(self):
        self.get('/MainZone/index.put.asp?cmd0=PutZone_OnOff/ON')
        self.get('/MainZone/index.put.asp', b'cmd0=PutMasterVolumeBtn%2F%3E')
        self.assertEqual(self.fake.s['MV'], '41')
        self.get('/MainZone/index.put.asp?cmd0=PutZone_InputFunction/CD'
                 '&ZoneName=ZONE2')
        self.assertEqual(self.fake.zones['Z2']['source'], 'CD')

    def test_app_command(self):
        self.on()
        body = (b'<?xml version="1.0" encoding="utf-8"?>\n<tx>'
                b'<cmd id="1">GetAllZoneVolume</cmd><cmd id="1">GetNope</cmd>'
                b'</tx><tx><cmd id="1">GetAllZoneSource</cmd></tx>')
        rx = ET.fromstring(self.get('/goform/AppCommand.xml', body))
        self.assertEqual([e.tag for e in rx], ['cmd', 'error', 'cmd'])
        self.assertEqual(rx.findtext('cmd/zone1/volume'), '-40.0')
        self.assertEqual(rx.findtext('cmd/zone2/source'), 'CD')

    def test_front_panel_change_is_seen(self):
        self.on()
        self.status('Power')
        self.fake.emit('MV50')
        with self.receiver._cond:
            self.receiver._cond.wait_for(
                lambda: self.receiver._state['MV'] == '50', 1)
        self.assertEqual(self.status('MasterVolume'), '-30.0')

    def test_errors(self):
        self.assertEqual(self.code(DIRECT + 'MSSTEREO'), 400)     # standby
        self.on()
        for bad in ('', 'MV', 'MV40%0DPWSTANDBY', 'MV%C3%A4'):
            self.assertEqual(self.code(DIRECT + bad), 400, bad)
        for bad in ('99', 'nan', 'x'):
            self.assertEqual(
                self.code('/goform/formiPhoneAppVolume.xml?1+' + bad), 400)
        self.assertEqual(
            self.code('/goform/formiPhoneAppVolume.xml?2+nan'), 400)
        self.assertEqual(self.code('/goform/AppCommand.xml', b'<tx>'), 400)
        self.assertEqual(self.code('/nope'), 404)

    def test_no_reply(self):
        self.fake.silent = True
        self.assertEqual(self.code(STATUS), 503)
        self.assertEqual(self.code(DIRECT + 'PWON'), 503)
        self.fake.silent = False
        self.assertEqual(self.status('Power'), 'STANDBY')


class VolumeTest(unittest.TestCase):
    def test_round_trip(self):
        for text, db in [('00', -80), ('005', -79.5), ('80', 0), ('805', 0.5),
                         ('98', 18)]:
            self.assertEqual(volume_to_db(text), db)
            self.assertEqual(db_to_volume(db), text)
        self.assertIsNone(volume_to_db('99'))


if __name__ == '__main__':
    unittest.main()
