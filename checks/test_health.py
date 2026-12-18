"""Network health, sender directory and signal window tests."""
import unittest
from unittest.mock import patch

from health import Link, MAX_SAMPLES
from nexus import Nexus


class TestLinks(unittest.TestCase):
    def setUp(self):
        self.n = Nexus({'MT': {'channel': 0}, 'MC': {'channel': 1},
                        'relay_interval_seconds': 5}, True)
        self.addCleanup(self.n.db.close)

    def test_age_uptime_recovery(self):
        link = Link(0, False)
        self.assertIsNone(link.summary(1)['connected_for'])
        link.transition('Connecting', 'Connected', 12)
        self.assertEqual(link.summary(20)['connected_for'], 8)
        link.transition('Connected', 'Disconnected', 23)
        link.transition('Disconnected', 'Reconnecting', 24)
        self.assertIsNone(link.summary(29)['connected_for'])
        link.transition('Reconnecting', 'Connected', 33)
        s = link.summary(35)
        self.assertEqual((s['drops'], s['recoveries'], s['connected_for']), (1, 1, 2))

    def test_independent_links(self):
        n = self.n
        for p in ('MT','MC'):
            n.connection(p)
            n.connected(p)
        n.state('MC','Disconnected')
        n.state('MC','Disconnected')
        n.connection('MC')
        n.connected('MC')
        n.state('MT','Reconnect requested')
        n.state('MT','Disconnected')
        n.connected('MT')
        a = n.snapshot()['health']
        self.assertEqual([a['MC'][k] for k in ('attempts','drops','recoveries')],[2,1,1])
        self.assertEqual([a['MT'][k] for k in ('requested','drops','recoveries')],[1,0,0])

    def test_missing_data_and_zero(self):
        n = self.n
        n.record_rf('MT', float('nan'), float('inf'))
        n.record_rf('MC', False, None)
        self.assertEqual(n.snapshot()['signals'], {'MT': [], 'MC': []})
        n.record_rf('MT', None, 0)
        r = n.snapshot()['signals']['MT'][0]
        self.assertEqual(r['snr'],0)
        self.assertNotIn('rssi',r)

    def test_bounded_and_expires(self):
        link = Link(0, False)
        for i in range(MAX_SAMPLES + 5):
            link.sample(i,-70,3)
        self.assertEqual(len(link.history(MAX_SAMPLES + 4)), MAX_SAMPLES)
        self.assertEqual(link.history(MAX_SAMPLES + 305),[])
        self.assertEqual(link.summary(MAX_SAMPLES + 305)['sample_age'],301)

    def test_sender_order_and_channel_separation(self):
        n = self.n
        with patch('nexus.time.monotonic', return_value=100):
            n.process('MT',0,'Station','A')
            n.process('MC',1,'Station','B')
            n.process('MT',3,'Station','C')
        with patch('nexus.time.monotonic', return_value=143):
            n.process('MT',0,'Station','D')
            rows=n.snapshot()['nodes']
        self.assertEqual(len(rows),3)
        self.assertEqual([(v['count'],v['age']) for v in rows],[(2,0),(1,43),(1,43)])

    def test_diagnostics_omit_raw_errors(self):
        self.n.connection_error('MT',RuntimeError('private-name'))
        self.n.record_rf('MT', -90, 2.5)
        r=self.n.snapshot()['health']
        self.assertNotIn('private-name',str(r))
        self.assertEqual(r['MT']['errors'],1)
        self.assertIsNone(r['MC']['sample_age'])

    def test_queue_is_not_a_transmission(self):
        n=self.n
        n.enqueue('MC','example')
        self.assertEqual(n.snapshot()['health']['MC']['tx'],0)
        n.sent('MC',n.out['MC'].get_nowait())
        self.assertEqual(n.snapshot()['health']['MC']['tx'],1)
        self.assertEqual(n.snapshot()['health']['MT']['tx'],0)
