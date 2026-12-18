import unittest
from nexus import Nexus,fit,validate_settings
class Tests(unittest.TestCase):
    def setUp(self):
        self.n=Nexus({'MT':{'channel':1},'MC':{'channel':1},'relay_interval_seconds':5},True)
    def tearDown(self):
        self.n.close()
    def test_paused(self):
        self.n.process('MT',1,'a','hello',1); self.assertTrue(self.n.out['MC'].empty())
    def test_both_directions(self):
        self.n.toggle(True)
        for p,q in [('MT','MC'),('MC','MT')]:
            self.n.last=0; self.n.process(p,1,'a','hello',1); item=self.n.out[q].get_nowait(); self.assertIn('[NEXUS '+p+']',item[0]); self.n.sent(q,item); self.assertEqual(self.n.count[p+' → '+q],1)
    def test_duplicate_loop_channel(self):
        self.n.toggle(True); self.n.process('MT',1,'a','hello',1); self.n.out['MC'].get_nowait(); self.n.last=0
        self.n.process('MT',1,'a','hello',1); self.n.process('MT',1,'a','[NEXUS MC] hello',2); self.n.process('MT',0,'a','other channel',3)
        self.assertTrue(self.n.out['MC'].empty()); self.assertEqual(self.n.count['Blocked'],2)
    def test_rate(self):
        self.n.toggle(True); self.n.process('MT',1,'a','hello',1); self.n.process('MC',1,'b','hi',2); self.assertTrue(self.n.out['MT'].empty())
    def test_pause_invalidates_queue(self):
        self.n.toggle(True); self.n.process('MT',1,'a','hello',1); item=self.n.out['MC'].get_nowait(); self.n.toggle(False); self.assertFalse(self.n.valid(item))
    def test_utf8(self): self.assertLessEqual(len(fit('🐕'*100).encode()),140)
    def test_validate_null_fields(self):
        old={'MT':{'port':'COM7','channel':0},'MC':{'port':'COM8','channel':0},'relay_interval_seconds':5}
        self.assertRaises(ValueError,validate_settings,{'MT':{'port':None,'channel':0},'MC':{'port':'COM8','channel':0}},old)
        self.assertRaises(ValueError,validate_settings,'bad',old)
    def test_close_idempotent(self):
        self.n.close(); self.n.close(); self.assertIsNone(self.n.db)
if __name__=='__main__': unittest.main()
