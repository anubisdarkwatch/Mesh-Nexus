import unittest, threading
from types import SimpleNamespace as NS
from nexus import Nexus, mt_ble_health

class SentinelTests(unittest.TestCase):
    def setUp(self):
        self.n=Nexus({'MT':{'channel':0,'transport':'ble'},'MC':{'channel':0},'relay_interval_seconds':5},True)
        self.n.connected('MT'); self.n.connected('MC')
        self.iface=NS(client=NS(bleak_client=NS(is_connected=True)),_want_receive=True)
        self.lost=threading.Event()
    def tearDown(self): self.n.db.close()
    def test_idle_healthy(self):
        self.assertTrue(self.n.check_mt_ble(self.iface,self.lost)); self.assertIsNotNone(self.n.snapshot()['mt_health_at'])
    def test_silent_disconnect(self):
        self.iface.client.bleak_client.is_connected=False
        self.assertFalse(self.n.check_mt_ble(self.iface,self.lost)); self.assertTrue(self.lost.is_set()); self.assertEqual(self.n.status['MT'],'Disconnected'); self.assertEqual(self.n.status['MC'],'Connected')
    def test_native_event(self):
        self.lost.set(); self.assertFalse(self.n.check_mt_ble(self.iface,self.lost))
    def test_closed_client(self):
        self.iface.client=None; self.assertFalse(mt_ble_health(self.iface)[0])
    def test_stopped_receiver(self):
        self.iface._want_receive=False; self.assertFalse(mt_ble_health(self.iface)[0])
    def test_unsupported_api(self):
        self.iface.client=NS(); self.assertFalse(mt_ble_health(self.iface)[0])
    def test_queue_protection(self):
        self.assertTrue(self.n.enqueue('MT','old')); self.n.mt_link_lost('lost'); self.assertTrue(self.n.out['MT'].empty()); self.assertFalse(self.n.enqueue('MT','new')); self.assertTrue(self.n.enqueue('MC','other')); self.assertEqual(self.n.count['Sent'],0)
    def test_recovery_counts(self):
        self.n.mt_link_lost('lost'); self.n.mt_link_lost('duplicate'); self.n.connected('MT'); s=self.n.snapshot(); self.assertEqual(s['mt_disconnects'],1); self.assertEqual(s['mt_recoveries'],1); self.assertEqual(s['errors']['MT'],'')
