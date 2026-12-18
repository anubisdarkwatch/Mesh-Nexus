"""Bounded, in-memory link measurements. Call under the Nexus lock."""
from collections import deque
from math import isfinite
import time

WINDOW = 300
MAX_SAMPLES = 300


class Link:
    def __init__(self, started, sim):
        self.since = started if sim else None
        self.opens = self.drops = self.restores = self.requested = 0
        self.errors = self.tx = 0
        self.last_rx = self.last_tx = None
        self.samples = deque(maxlen=MAX_SAMPLES)
        self.transitions = deque(maxlen=12)
        self.recovering = False
        self.sim = sim

    def transition(self, previous, current, now):
        if previous == 'Connected':
            if current == 'Reconnect requested':
                self.requested += 1
            else:
                self.drops += 1
                self.recovering = True
        if current == 'Connected':
            if self.recovering:
                self.restores += 1
                self.recovering = False
        self.since = now if current in ('Connected', 'Simulator') else None
        self.transitions.appendleft((time.strftime('%H:%M:%S'), current))

    def sample(self, now, rssi, snr):
        values = {k: v for k, v in (('rssi', rssi), ('snr', snr))
                  if type(v) in (float, int) and -1000 < v < 1000 and isfinite(v)}
        if values:
            self.samples.append((now, values))
        return values

    def history(self, now):
        return [dict(age=round(max(0, now-t), 2), **values)
                for t, values in self.samples if now-t <= WINDOW]

    def summary(self, now):
        def age(stamp):
            return max(0, int(now-stamp)) if stamp is not None else None
        return dict(connected_for=age(self.since), attempts=self.opens,
                    drops=self.drops, recoveries=self.restores, requested=self.requested,
                    errors=self.errors, tx=self.tx, rx_age=age(self.last_rx),
                    tx_age=age(self.last_tx), sample_age=age(self.samples[-1][0] if self.samples else None),
                    transitions=list(self.transitions))
