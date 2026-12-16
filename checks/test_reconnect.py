import unittest, asyncio
from nexus import Nexus, retry_delay, BLE_GATE, async_ble_slot

class ReconnectTests(unittest.TestCase):
    def setUp(self):
        self.n=Nexus({'MT':{'channel':0},'MC':{'channel':0},'relay_interval_seconds':5},True)
    def tearDown(self): self.n.db.close()
    def test_backoff(self):
        self.assertEqual([retry_delay(i) for i in range(1,7)],[5,10,20,30,30,30])
    def test_clear_on_connection(self):
        self.n.connection('MT'); self.n.connection_error('MT', RuntimeError('not found')); self.n.retrying('MT'); self.n.connected('MT')
        s=self.n.snapshot(); self.assertEqual(s['attempts']['MT'],0); self.assertEqual(s['errors']['MT'],''); self.assertEqual(s['retry']['MT'],0)
    def test_independent_reconnect(self):
        self.n.sim=False; self.n.request_reconnect('MT'); self.assertTrue(self.n.reconnect['MT'].is_set()); self.assertFalse(self.n.reconnect['MC'].is_set())
    def test_reconnect_requires_pause(self):
        self.n.sim=False; self.n.toggle(True)
        with self.assertRaises(ValueError): self.n.request_reconnect('MC')
        self.assertFalse(self.n.reconnect['MC'].is_set())
    def test_simulator_rejects_reconnect(self):
        with self.assertRaises(ValueError): self.n.request_reconnect('MT')
    def test_async_gate_cancellation(self):
        async def run():
            async def waiting():
                async with async_ble_slot(): pass
            BLE_GATE.acquire()
            try:
                task=asyncio.create_task(waiting()); await asyncio.sleep(.01); task.cancel()
                with self.assertRaises(asyncio.CancelledError): await task
                self.assertTrue(BLE_GATE.locked())
            finally: BLE_GATE.release()
            async with async_ble_slot(): self.assertTrue(BLE_GATE.locked())
            self.assertFalse(BLE_GATE.locked())
        asyncio.run(run())
