import asyncio
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch, AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import start
import nexus
import usb_ports as ports


def port(name, vid=1, serial='a'):
    return SimpleNamespace(device=name, description='Virtual serial device', vid=vid, pid=2, serial_number=serial, location='port')


class PortTests(unittest.TestCase):
    def setUp(self):
        self.old = {'relay_interval_seconds': 5}
        self.mac = ['/dev/cu.SLAB_USBtoUART', '/dev/cu.usbmodemAaBC01']
        self.linux = ['/dev/ttyACM0', '/dev/ttyUSB12']

    def choose(self, names, values):
        with patch('builtins.input', side_effect=values):
            return start.mapping(names, self.old)

    def test_linux(self):
        devices = [port(n) for n in self.linux + ['/dev/ttyS0', '/dev/tty0', '/dev/pts/3']]
        eligible = ports.discovery(devices, 'linux')
        self.assertEqual(list(eligible), self.linux)
        pick = self.choose(eligible, ['1','0','1','2','7'])
        self.assertEqual(pick['MT']['port'], self.linux[0])
        self.assertEqual(pick['MC']['port'], self.linux[1])

    def test_mac(self):
        devices = [port(n) for n in self.mac + ['/dev/tty.usbmodemAaBC01', '/dev/cu.Bluetooth-Incoming-Port']]
        devices += [port('/dev/cu.debug-console', None)]
        self.assertEqual(list(ports.discovery(devices, 'darwin')), self.mac)
        pick = self.choose(self.mac, [self.mac[1],'2',self.mac[0],'3'])
        self.assertEqual(pick['MT']['port'], self.mac[1])
        self.assertEqual(pick['MC']['port'], self.mac[0])

    def test_mac_legacy(self):
        self.assertIn('/dev/cu.wchusbserialABC', ports.discovery([port('/dev/cu.wchusbserialABC',None)], 'darwin'))

    def test_windows(self):
        eligible = ports.discovery([port('com14'),port('COM10'),port(self.mac[0])], 'win32')
        pick = self.choose(eligible, ['14','1','com10','2'])
        self.assertEqual(pick['MT']['port'], 'COM14')
        self.assertEqual(pick['MC']['port'], 'COM10')

    def test_unknown_device_reprompt(self):
        pick = self.choose(self.linux, ['0','3','/dev/ttyACM99','1','8','5','2','6'])
        self.assertEqual(pick['MT']['channel'], 5)

    def test_cancel(self):
        with self.assertRaises(KeyboardInterrupt):
            self.choose(self.mac, ['q'])

    def test_invalid(self):
        for value in [None,'COM0', '/dev/null','/dev/ttyUSB1/../mem','/dev/cu.abc/x','/dev/ttyacm0','/dev/cu.Bluetooth-X','socket://host:1111']:
            with self.assertRaises(ValueError, msg=value):
                ports.normalize(value)

    def test_no_duplicate(self):
        for name in self.mac + self.linux:
            with self.assertRaises(ValueError):
                nexus.validate_settings({k: {'port': name,'channel':0} for k in ('MT','MC')}, self.old)

    @patch('usb_ports.check_access')
    def test_change_after_review(self, check):
        cfg = self.choose(self.mac, ['1','0','2','1'])
        before = {name: port(name) for name in self.mac}
        ports.check_selection(cfg, before, before)
        self.assertEqual(check.call_count, 2)
        for current in [{}, {**before,self.mac[1]:port(self.mac[1],serial='b')}]:
            with self.assertRaises(ValueError):
                ports.check_selection(cfg, before, current)

    @unittest.skipIf(sys.platform=='win32', 'POSIX access check')
    @patch('os.access', return_value=False)
    def test_permission_denied(self, _):
        with self.assertRaises(PermissionError):
            ports.check_access('/dev/null')

    def test_protocol_paths(self):
        for names in [self.mac, self.linux]:
            picked = self.choose(names, ['1','2','2','1'])
            with patch.dict(sys.modules,{'meshcore':SimpleNamespace(MeshCore=SimpleNamespace(create_serial=AsyncMock())),
                                        'meshtastic.serial_interface':SimpleNamespace(SerialInterface=unittest.mock.Mock())}):
                nexus.open_mt(picked['MT'])
                sys.modules['meshtastic.serial_interface'].SerialInterface.assert_called_once_with(devPath=names[0])
                asyncio.run(nexus.open_mc(picked['MC']))
                sys.modules['meshcore'].MeshCore.create_serial.assert_awaited_once_with(names[1])

    def test_setup_from_discovery_to_launch(self):
        import json
        import tempfile
        for platform, names in [('darwin',self.mac), ('linux',self.linux)]:
            entries = [port(name) for name in names]
            mock_serial = SimpleNamespace(list_ports=SimpleNamespace(comports=lambda:entries))
            with tempfile.TemporaryDirectory() as folder, patch.dict(sys.modules, {
                'serial': SimpleNamespace(tools=mock_serial), 'serial.tools': mock_serial
            }), patch.object(sys,'platform',platform), patch.object(start,'app',Path(folder)), \
                 patch.object(start,'available'), patch('usb_ports.check_access'), patch.object(start,'run') as run, \
                 patch('builtins.input',side_effect=['SET','1','4','2','7','START']):
                Path(folder,'config.example.json').write_text(json.dumps(self.old))
                start.usb(['--no-browser'])
                data=json.loads(Path(folder,'config.json').read_text())
                self.assertEqual(data['MT']['port'],names[0])
                self.assertEqual(data['MC']['port'],names[1])
                self.assertEqual(data['MC']['channel'],7)
                run.assert_called_once_with([sys.executable,'nexus.py','--no-browser'])
