"""Review, admission and post-admission outcomes without USB hardware."""
import asyncio
import concurrent.futures
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch, Mock

from nexus import Nexus


class ManualTests(unittest.TestCase):
    def setUp(self):
        self.n = Nexus({'MT': {'channel': 1}, 'MC': {'channel': 2},
                        'relay_interval_seconds': 5}, True)
        self.m = self.n.manual
        self.addCleanup(self.n.db.close)

    def review(self, dest='both', text='hello'):
        return self.m.review(dest, text)['ticket']

    def test_single(self):
        self.n.state('MC', 'Disconnected')
        row = self.m.confirm(self.review('MT'))
        self.assertEqual(row['channels'], {'MT': 1})
        self.assertEqual(row['result'], {'MT': 'Queued'})
        self.assertTrue(self.n.out['MC'].empty())
        self.assertFalse(self.n.enabled)

    def test_unavailable_before_review(self):
        for p in ('MT', 'MC'):
            self.n.state(p, 'Disconnected')
            with self.assertRaisesRegex(ValueError, 'Nothing queued'):
                self.review()
            self.assertEqual(self.n.snapshot()['queued'], 0)
            self.n.connected(p)

    def test_disconnect_after_review(self):
        for p in ('MT', 'MC'):
            ticket = self.review()
            self.n.state(p, 'Disconnected')
            self.n.connected(p)
            with self.assertRaisesRegex(ValueError, 'changed'):
                self.m.confirm(ticket)
            self.assertEqual(self.n.snapshot()['queued'], 0)

    def test_full_during_review(self):
        for p in ('MC', 'MT'):
            ticket = self.review()
            for _ in range(self.n.out[p].maxsize):
                self.assertTrue(self.n.enqueue(p, 'other'))
            with self.assertRaisesRegex(ValueError, 'queue full'):
                self.m.confirm(ticket)
            self.assertEqual(self.n.snapshot()['queued'], self.n.out[p].maxsize)
            self.n.state(p, 'Disconnected')
            self.n.connected(p)

    def test_wrong_channel(self):
        ticket = self.review()
        self.n.cfg['MC']['channel'] = 3
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.m.confirm(ticket)
        self.assertEqual(self.n.snapshot()['queued'], 0)

    def test_expired(self):
        with patch('manual.time.monotonic', return_value=0):
            ticket = self.review()
        with patch('manual.time.monotonic', return_value=60):
            with self.assertRaisesRegex(ValueError, 'expired'):
                self.m.confirm(ticket)
        self.assertEqual(self.n.snapshot()['queued'], 0)

    def test_simultaneous_confirm(self):
        ticket = self.review()
        gate = threading.Barrier(4)
        def click(_):
            gate.wait()
            try:
                self.m.confirm(ticket)
                return 1
            except ValueError:
                return 0
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            self.assertEqual(sum(pool.map(click, range(4))), 1)
        self.assertEqual(self.n.snapshot()['queued'], 2)

    def test_disconnect_before_submission(self):
        self.m.confirm(self.review())
        self.n.state('MC', 'Disconnected')
        self.n.connected('MC')
        self.assertTrue(self.n.out['MC'].empty())
        self.assertFalse(self.m.begin('MT', self.n.out['MT'].get_nowait()))
        self.assertEqual(self.m.recent()[0]['result'], dict(MT='Not sent', MC='Not sent'))

    def test_late_disconnect(self):
        self.m.confirm(self.review())
        mt = self.n.out['MT'].get_nowait()
        self.assertTrue(self.m.begin('MT', mt))
        self.n.state('MC', 'Disconnected')
        self.n.connected('MC')
        self.n.sent('MT', mt)
        self.assertEqual(self.m.recent()[0]['result'], dict(MT='Simulated', MC='Not sent'))
        self.assertEqual(self.n.snapshot()['queued'], 0)

    def test_validation_and_privacy(self):
        for text in ('', ' ', 'bad\0', '🔥'*31):
            with self.assertRaises(ValueError):
                self.review(text=text)
        with self.assertRaises(ValueError):
            self.review('bad')
        r = self.m.review('both', '🔥'*30)
        self.assertEqual(self.n.snapshot()['queued'], 0)
        self.m.confirm(r['ticket'])
        self.assertNotIn(r['ticket'], str(self.n.snapshot()))
        self.assertNotIn('🔥', str(self.n.snapshot()['manual']))

    def test_mock_mt_worker_exception(self):
        self.m.confirm(self.review('MT'))
        iface = Mock()
        def fail(*args, **kw):
            self.n.stop.set()
            raise OSError('lost after write')
        iface.sendText.side_effect = fail
        self.n.connection = lambda p: None
        with patch.dict(sys.modules, {'pubsub': SimpleNamespace(pub=Mock())}), patch('nexus.open_mt', return_value=iface):
            self.n.status['MT'] = 'Connected'
            self.n.mt_worker()
        self.assertEqual(self.m.recent()[0]['result']['MT'], 'Unconfirmed')
        self.assertEqual(iface.sendText.call_count, 1)

    def test_mock_mc_worker_timeout(self):
        events = SimpleNamespace(CHANNEL_MSG_RECV=1, DISCONNECTED=2, OK=3)
        mc = Mock()
        async def send(channel, text):
            self.n.stop.set()
            raise TimeoutError('no response')
        async def noop():
            pass
        mc.commands.send_chan_msg = send
        mc.start_auto_message_fetching = mc.disconnect = noop
        async def connect(cfg):
            return mc
        connected = self.n.connected
        def ready(p):
            connected(p)
            self.m.confirm(self.review('MC'))
        self.n.connected = ready
        with patch.dict(sys.modules, {'meshcore': SimpleNamespace(MeshCore=Mock(), EventType=events)}), patch('nexus.open_mc', connect):
            asyncio.run(asyncio.wait_for(self.n.mc_worker(), 2))
        self.assertEqual(self.m.recent()[0]['result']['MC'], 'Unconfirmed')
        self.assertEqual(self.n.snapshot()['queued'], 0)
