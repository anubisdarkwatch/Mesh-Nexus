import unittest
from nexus import Nexus
class TelemetryTests(unittest.TestCase):
    def setUp(self):
        self.n=Nexus({'MT':{'channel':0},'MC':{'channel':0},'relay_interval_seconds':5},True)
    def tearDown(self): self.n.db.close()
    def test_activity(self):
        self.n.log('MT RX','hello'); self.n.log('MC TX','hello')
        s=self.n.snapshot(); self.assertTrue(s['activity']['MT']['RX']); self.assertTrue(s['activity']['MC']['TX']); self.assertEqual(sum(s['traffic']['MT']),1); self.assertEqual(sum(s['traffic']['MC']),1)
    def test_retry(self):
        self.n.connection_error('MT',RuntimeError('timeout')); self.n.retrying('MT'); s=self.n.snapshot(); self.assertEqual(s['status']['MT'],'Reconnecting'); self.assertEqual(s['retry']['MT'],5); self.assertEqual(s['errors']['MT'],'timeout'); self.n.connection('MT'); self.assertEqual(self.n.snapshot()['retry']['MT'],0)
