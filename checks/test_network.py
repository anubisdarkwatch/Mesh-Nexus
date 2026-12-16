import asyncio, sys, types, unittest
from unittest.mock import Mock, AsyncMock, patch
from nexus import validate_settings, open_mt, open_mc

class NetworkTests(unittest.TestCase):
    def setUp(self):
        self.cfg={'MT':{'port':'COM18','channel':0,'transport':'tcp','host':'192.168.1.21','tcp_port':4403},'MC':{'port':'COM17','channel':0,'transport':'tcp','host':'radio.local','tcp_port':5000},'relay_interval_seconds':5}
    def test_endpoints(self):
        self.assertEqual(validate_settings(self.cfg,self.cfg)['MT']['host'],'192.168.1.21')
    def test_invalid_host(self):
        self.cfg['MT']['host']='http://radio.local:4403'; self.assertRaises(ValueError,validate_settings,self.cfg,self.cfg)
    def test_invalid_port(self):
        for port in (0,65536,True):
            self.cfg['MT']['tcp_port']=port; self.assertRaises(ValueError,validate_settings,self.cfg,self.cfg)
    def test_duplicate_endpoint(self):
        self.cfg['MC'].update(host='192.168.1.21',tcp_port=4403); self.assertRaises(ValueError,validate_settings,self.cfg,self.cfg)
    def test_mixed_tcp_ble(self):
        self.cfg['MC'].update(transport='ble',address='44:B1:76:AD:48:45'); self.assertEqual(validate_settings(self.cfg,self.cfg)['MC']['transport'],'ble')
    def test_mt_factory(self):
        factory=Mock()
        with patch.dict(sys.modules,{'meshtastic.tcp_interface':types.SimpleNamespace(TCPInterface=factory)}):
            open_mt(self.cfg['MT']); factory.assert_called_once_with(hostname='192.168.1.21',portNumber=4403)
    def test_mc_factory(self):
        factory=AsyncMock()
        with patch.dict(sys.modules,{'meshcore':types.SimpleNamespace(MeshCore=types.SimpleNamespace(create_tcp=factory))}):
            asyncio.run(open_mc(self.cfg['MC'])); factory.assert_awaited_once_with('radio.local',5000)
