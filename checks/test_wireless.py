import unittest, asyncio, sys, types
from unittest.mock import patch, Mock, AsyncMock
from nexus import validate_settings, open_mt, open_mc
class WirelessTests(unittest.TestCase):
    def setUp(self): self.old={'MT':{'port':'COM18','channel':0},'MC':{'port':'COM17','channel':0},'relay_interval_seconds':5}
    def test_legacy(self): self.assertEqual(validate_settings(self.old,self.old)['MT']['transport'],'usb')
    def test_mixed(self):
        self.old['MC'].update(transport='ble',address='aa:bb:cc:dd:ee:ff'); self.assertEqual(validate_settings(self.old,self.old)['MC']['address'],'AA:BB:CC:DD:EE:FF')
    def test_bad_address(self):
        self.old['MC'].update(transport='ble',address='bad'); self.assertRaises(ValueError,validate_settings,self.old,self.old)
    def test_same_device(self):
        for p in ('MT','MC'): self.old[p].update(transport='ble',address='AA:BB:CC:DD:EE:FF')
        self.assertRaises(ValueError,validate_settings,self.old,self.old)
    def test_mt_factories(self):
        serial=Mock(); ble=Mock()
        with patch.dict(sys.modules,{'meshtastic.serial_interface':types.SimpleNamespace(SerialInterface=serial),'meshtastic.ble_interface':types.SimpleNamespace(BLEInterface=ble)}):
            open_mt(self.old['MT']); serial.assert_called_once_with(devPath='COM18'); open_mt({'transport':'ble','address':'AA:BB:CC:DD:EE:FF'}); ble.assert_called_once_with(address='AA:BB:CC:DD:EE:FF')
    def test_mc_factories(self):
        mc=types.SimpleNamespace(create_serial=AsyncMock(),create_ble=AsyncMock())
        with patch.dict(sys.modules,{'meshcore':types.SimpleNamespace(MeshCore=mc)}),patch.dict('os.environ',{},clear=True):
            asyncio.run(open_mc(self.old['MC'])); mc.create_serial.assert_awaited_once_with('COM17'); asyncio.run(open_mc({'transport':'ble','address':'AA:BB:CC:DD:EE:FF'})); mc.create_ble.assert_awaited_once_with(address='AA:BB:CC:DD:EE:FF')
