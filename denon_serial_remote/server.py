"""HTTP side: imitates the web API of newer, network-enabled Denon receivers.

    python3 -m denon_serial_remote.server --config examples/avr-3806.toml

It also serves the web remote (see web.py) at /.
"""

import argparse
import logging
import math
import re
import threading
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

from .receiver import Receiver, ReceiverError, UnsupportedCommand
from .web import WebRemote

log = logging.getLogger(__name__)

# 8080: API port of 2016+ receivers. 60006: their UPnP description, which
# client libraries read to identify the model.
DEFAULT_PORTS = [8080, 60006]
MAX_BODY = 64 * 1024
ZONE_NAMES = {1: 'MAIN ZONE', 2: 'ZONE2', 3: 'ZONE3'}


def element(tag, *children, **attrs):
    """Build an element; children are elements or a text."""
    e = ET.Element(tag, attrs)
    for child in children:
        if isinstance(child, ET.Element):
            e.append(child)
        else:
            e.text = str(child)
    return e


def value(tag, text):
    return element(tag, element('value', text))


def on_off(flag):
    return 'ON' if flag else 'OFF'


def volume_text(db):
    return '--' if db is None else '{:.1f}'.format(db)


class Api:
    """Maps API requests to receiver calls. Independent of the web server."""

    def __init__(self, web):
        self.web = web
        self.receiver = web.receiver

    @property
    def name(self):
        return self.web.config()['title']

    @property
    def model(self):
        return self.web.config()['receiver']['model']

    @property
    def inputs(self):
        return self.web.config()['receiver']['inputs']

    # -- documents ----------------------------------------------------------

    def status(self, zone):
        s = self.receiver.state()
        z = s['zones'][zone]
        inputs = self.inputs
        doc = element(
            'item',
            value('FriendlyName', self.name),
            value('Power', 'ON' if s['power'] else 'STANDBY'),
            value('ZonePower', on_off(z['power'])),
            value('RenameZone', ZONE_NAMES[zone]),
            value('ModelId', self.model),
            element('InputFuncList', *[element('value', x) for x in inputs]),
            element('RenameSource',
                    *[element('value', element('value', x)) for x in inputs]),
            element('SourceDelete', *[element('value', 'USE') for _ in inputs]),
            value('InputFuncSelect', self._source(s, zone)),
            value('VolumeDisplay', 'Absolute'),
            value('MasterVolume', volume_text(z['volume'])),
            value('Mute', 'on' if z['mute'] else 'off'))
        if zone == 1:
            doc.append(value('selectSurround', s['surround']))
        return doc

    @staticmethod
    def _source(state, zone):
        source = state['zones'][zone]['source']
        # "SOURCE" means the zone follows the main zone
        return state['zones'][1]['source'] if source == 'SOURCE' else source

    def device_info(self):
        doc = element('Device_Info',
                      element('DeviceInfoVers', '0001'),
                      element('CommApiVers', '0301'),
                      element('BrandCode', '0'),
                      element('CategoryName', 'AV RECEIVER'),
                      element('ManualModelName', self.model),
                      element('ModelName', self.model),
                      element('DeviceZones', '3'))
        for no in range(3):
            sources = [element('Source', element('FuncName', x),
                               element('DefaultName', x)) for x in self.inputs]
            doc.append(element(
                'DeviceZoneCapabilities',
                element('Zone', element('No', no)),
                element('InputSource', element('Control', '1'),
                        element('List', *sources))))
        return doc

    def description(self):
        return element(
            'root',
            element('device',
                    element('deviceType',
                            'urn:schemas-upnp-org:device:MediaRenderer:1'),
                    element('friendlyName', self.name),
                    element('manufacturer', 'Denon'),
                    element('modelName', self.model),
                    element('serialNumber',
                            self.model.replace('-', '') + '-SERIAL-BRIDGE')),
            xmlns='urn:schemas-upnp-org:device-1-0')

    # -- AppCommand.xml -----------------------------------------------------

    def app_command(self, body):
        text = body.decode('utf-8', 'replace')
        if '<!' in text:   # no DTDs or entities
            raise UnsupportedCommand('malformed XML')
        # Clients may send several <tx> documents in a row.
        text = re.sub(r'<\?xml.*?\?>', '', text)
        try:
            root = ET.fromstring('<all>' + text + '</all>')
        except ET.ParseError as e:
            raise UnsupportedCommand('malformed XML: {}'.format(e))
        rx = element('rx')
        for cmd in root.iter('cmd'):
            content = self._app_command((cmd.text or '').strip())
            rx.append(element('error', '2') if content is None
                      else element('cmd', *content))
        return rx

    def _app_command(self, name):
        if name == 'GetFriendlyName':
            return [element('friendlyname', self.name)]
        if name == 'GetZoneName':
            return [element('zone%d' % n, t) for n, t in ZONE_NAMES.items()]
        if name == 'GetRenameSource':
            return [element('functionrename')]
        if name == 'GetDeletedSource':
            return [element('functiondelete')]
        if name == 'GetSurroundModeStatus':
            return [element('surround', self.receiver.state()['surround'])]
        per_zone = {
            'GetAllZonePowerStatus': lambda s, n, z: [on_off(z['power'])],
            'GetAllZoneMuteStatus':
                lambda s, n, z: ['on' if z['mute'] else 'off'],
            'GetAllZoneSource':
                lambda s, n, z: [element('source', self._source(s, n))],
            'GetAllZoneVolume': lambda s, n, z: [
                element('volume', volume_text(z['volume'])),
                element('state', 'variable'),
                element('limit', 'OFF'),
                element('disptype', 'ABSOLUTE'),
                element('dispvalue', '--' if z['volume'] is None
                        else volume_text(z['volume'] + 80))],
        }.get(name)
        if per_zone is None:
            return None
        s = self.receiver.state()
        return [element('zone%d' % n, *per_zone(s, n, z))
                for n, z in s['zones'].items()]

    # -- commands -----------------------------------------------------------

    def app_control(self, page, query):
        """formiPhoneApp{Power,Volume,Mute}.xml?<zone>+<argument>"""
        m = re.fullmatch(r'([123])[+ ](.+)', query)
        if not m:
            raise UnsupportedCommand('expected <zone>+<argument>')
        zone, arg = int(m.group(1)), m.group(2)
        if page == 'Volume':
            self.receiver.set_volume(zone, self._db(arg))
            return
        choices = {'Power': {'PowerOn': True, 'PowerStandby': False},
                   'Mute': {'MuteOn': True, 'MuteOff': False}}[page]
        if arg not in choices:
            raise UnsupportedCommand('unknown argument: ' + arg)
        if page == 'Power':
            self.receiver.set_zone_power(zone, choices[arg])
        else:
            self.receiver.set_mute(zone, choices[arg])

    def index_put(self, params):
        """MainZone/index.put.asp?cmd0=PutXxx/argument[&ZoneName=ZONE2]"""
        zone = {'': 1, 'MAIN ZONE': 1, 'ZONE2': 2, 'ZONE3': 3}.get(
            params.get('ZoneName', [''])[0].upper())
        cmds = [v[0] for k, v in sorted(params.items())
                if re.fullmatch(r'cmd\d+', k)]
        if zone is None or not cmds:
            raise UnsupportedCommand('missing cmd0 or unknown ZoneName')
        r = self.receiver
        volume, source = ('MV', 'SI') if zone == 1 else (r.zones[zone],) * 2
        for cmd in cmds:
            name, _, arg = cmd.partition('/')
            if name.startswith('aspMainZone_WebUpdateStatus'):
                continue   # sent by the original web page; does nothing
            if name in ('PutZone_OnOff', 'PutSystem_OnStandby') \
                    and arg in ('ON', 'OFF', 'STANDBY'):
                if name == 'PutSystem_OnStandby':
                    r.command('PWON' if arg == 'ON' else 'PWSTANDBY')
                else:
                    r.set_zone_power(zone, arg == 'ON')
            elif name == 'PutMasterVolumeBtn' and arg in ('<', '>'):
                r.command(volume + ('UP' if arg == '>' else 'DOWN'))
            elif name == 'PutMasterVolumeSet':
                r.set_volume(zone, self._db(arg))
            elif name == 'PutVolumeMute' and arg.upper() in ('ON', 'OFF'):
                r.set_mute(zone, arg.upper() == 'ON')
            elif name == 'PutZone_InputFunction':
                r.command(source + arg)
            elif name == 'PutSurroundMode':
                r.command('MS' + arg)
            else:
                raise UnsupportedCommand('unknown command: ' + cmd)

    @staticmethod
    def _db(text):
        try:
            db = float(text)
        except ValueError:
            db = math.nan
        if not math.isfinite(db):   # float() also accepts "nan" and "inf"
            raise UnsupportedCommand('not a volume: ' + text)
        return db

    # -- routing ------------------------------------------------------------

    def handle(self, method, path, query, body=b''):
        """Return the response, or None if the path doesn't exist.

        A response is an Element, a text or a tuple (content type, bytes).
        """
        response = self.web.handle(method, path, body)
        if response is not None:
            return response
        if path == '/goform/AppCommand.xml' and method == 'POST':
            return self.app_command(body)
        if path == '/MainZone/index.put.asp':
            raw = body.decode('utf-8', 'replace') if method == 'POST' else query
            self.index_put(parse_qs(raw))
            return ''
        if method != 'GET':
            return None
        if path == '/goform/Deviceinfo.xml':
            return self.device_info()
        if path in ('/description.xml',
                    '/upnp/desc/aios_device/aios_device.xml'):
            return self.description()
        if re.fullmatch(r'/goform/formMainZone_MainZoneXml(Status(Lite)?)?\.xml',
                        path):
            zone = parse_qs(query).get('ZoneName', [''])[0].upper()
            return self.status({'ZONE2': 2, 'ZONE3': 3}.get(zone, 1))
        m = re.fullmatch(r'/goform/formZone([23])_Zone\1XmlStatus(Lite)?\.xml',
                         path)
        if m:
            return self.status(int(m.group(1)))
        if path == '/goform/formiPhoneAppDirect.xml':
            return '\r'.join(self.receiver.command(unquote(query)))
        m = re.fullmatch(r'/goform/formiPhoneApp(Power|Volume|Mute)\.xml', path)
        if m:
            self.app_control(m.group(1), unquote(query))
            return ''
        return None


def make_server(api, host, port):
    class Handler(BaseHTTPRequestHandler):
        timeout = 30

        def do_GET(self):
            self._respond(b'')

        def do_POST(self):
            try:
                length = int(self.headers.get('Content-Length', 0))
            except ValueError:
                length = -1
            if not 0 <= length <= MAX_BODY:
                self._send(413, 'bad Content-Length')
                return
            self._respond(self.rfile.read(length))

        def _respond(self, body):
            url = urlsplit(self.path)
            try:
                result = api.handle(self.command, url.path, url.query, body)
            except UnsupportedCommand as e:
                self._send(400, str(e))
            except ReceiverError as e:
                log.error('%s', e)
                self._send(503, str(e))
            else:
                if result is None:
                    self._send(404, 'not found')
                else:
                    self._send(200, result)

        def _send(self, code, content):
            kind = 'text/plain'
            if isinstance(content, ET.Element):
                kind = 'text/xml'
                data = ET.tostring(content, 'utf-8', xml_declaration=True)
            elif isinstance(content, tuple):
                kind, data = content
            else:
                data = (content + '\n' if content else '').encode()
            self.send_response(code)
            self.send_header('Content-Type', kind + '; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, fmt, *args):
            # The web remote polls the state; don't fill the log with that.
            level = (logging.DEBUG if '/api/state' in getattr(self, 'path', '')
                     else logging.INFO)
            log.log(level, '%s %s', self.address_string(), fmt % args)

    return ThreadingHTTPServer((host, port), Handler)


def main():
    p = argparse.ArgumentParser(
        prog='python3 -m denon_serial_remote.server',
        description='Web remote and HTTP API for Denon receivers with a '
                    'serial port.')
    p.add_argument('-s', '--serial', default='/dev/ttyUSB0', metavar='DEVICE',
                   help='serial port (default: %(default)s)')
    p.add_argument('--host', default='0.0.0.0',
                   help='address to listen on (default: all interfaces)')
    p.add_argument('-p', '--port', type=int, action='append',
                   help='HTTP port, repeatable (default: 8080 and 60006)')
    p.add_argument('-c', '--config', required=True, metavar='FILE',
                   help='receiver and layout of the web remote, '
                        'see examples/ (required)')
    p.add_argument('-v', '--verbose', action='store_true',
                   help='log the serial traffic')
    args = p.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format='%(asctime)s %(levelname)s %(message)s')

    try:
        web = WebRemote(Receiver(args.serial), args.config)
    except (OSError, ValueError) as e:
        p.exit(1, 'cannot load {}: {}\n'.format(args.config, e))
    api = Api(web)
    servers = []
    for port in args.port or DEFAULT_PORTS:
        try:
            servers.append(make_server(api, args.host, port))
        except OSError as e:
            p.exit(1, 'cannot listen on port {}: {}\n'.format(port, e))
        log.info('listening on %s:%d', args.host, port)
    for server in servers[1:]:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        servers[0].serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
