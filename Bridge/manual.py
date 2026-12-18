"""Operator-reviewed messages. Transactions cover local queue admission only."""
import secrets
import time
from copy import deepcopy

READY = ('Connected', 'Simulator')
PENDING = ('Queued', 'Sending')


def validate_text(text):
    if (not isinstance(text, str) or not text.strip() or '\0' in text
            or len(text.encode('utf-8')) > 120):
        raise ValueError('Use 1–120 UTF-8 bytes without NUL characters.')


class Manual:
    """All mutations use the same RLock as the radio state and queue producers."""

    def __init__(self, bridge):
        self.bridge = bridge
        self.sessions = dict(MT=0, MC=0)
        self.reviews = {}
        self.receipts = {}

    def routes(self, ports):
        n = self.bridge
        return {p: (self.sessions[p], n.cfg[p]['channel']) for p in ports}

    def check(self, ports):
        n = self.bridge
        for p in ports:
            if n.status[p] not in READY or n.stop.is_set() or n.reconnect[p].is_set():
                raise ValueError(f'{p} unavailable. Nothing queued.')
            if n.out[p].full():
                raise ValueError(f'{p} queue full. Nothing queued.')

    def review(self, dest, text):
        validate_text(text)
        if dest not in ('both', 'MT', 'MC'):
            raise ValueError('Select a destination.')
        ports = ('MT', 'MC') if dest == 'both' else (dest,)
        n = self.bridge
        with n.lock:
            self.check(ports)
            now = time.monotonic()
            self.reviews = {k: v for k, v in self.reviews.items() if v[0] > now}
            if len(self.reviews) >= 64:
                del self.reviews[next(iter(self.reviews))]
            key = secrets.token_urlsafe(24)
            ref = secrets.token_hex(5).upper()
            routes = self.routes(ports)
            payload = '[NEXUS LOCAL] ' + text
            self.reviews[key] = (now + 60, ref, routes, payload)
            return dict(ticket=key, ref=ref, payload=payload, simulator=n.sim,
                        channels={p: ch for p, (_, ch) in routes.items()})

    def confirm(self, ticket):
        n = self.bridge
        with n.lock:
            # A duplicate POST can never submit another copy, even if the
            # first HTTP response was lost. The browser checks the receipt.
            entry = self.reviews.pop(ticket, None) if isinstance(ticket, str) else None
            if not entry:
                raise ValueError('Review missing or already used. Check recent sends before retrying.')
            expires, ref, routes, payload = entry
            now = time.monotonic()
            if now >= expires:
                raise ValueError('Review expired. Nothing queued. Review again.')
            if self.routes(routes) != routes:
                raise ValueError('Connection or channel changed. Nothing queued. Review again.')
            self.check(routes)
            # Every producer holds n.lock. Consumers may only free capacity
            # and must take the same lock before starting the radio write.
            receipt = dict(ref=ref, time=time.strftime('%H:%M:%S'),
                           channels={p: ch for p, (_, ch) in routes.items()},
                           result={p: 'Queued' for p in routes})
            self.receipts[ref] = receipt
            for p in routes:
                n.out[p].put_nowait((payload, None, n.epoch, now, ref))
            self.trim()
            return deepcopy(receipt)

    def trim(self):
        completed = [k for k, r in self.receipts.items()
                     if all(v not in PENDING for v in r['result'].values())]
        for k in completed[:-20]:
            del self.receipts[k]

    def recent(self):
        with self.bridge.lock:
            return deepcopy(list(reversed(self.receipts.values())))

    def mark(self, p, item, status):
        if len(item) < 5:
            return
        with self.bridge.lock:
            row = self.receipts.get(item[4])
            if not row or row['result'][p] not in PENDING:
                return
            if status == 'Not sent' and all(v == 'Queued' for v in row['result'].values()):
                # A disconnect before the first worker starts cancels the pair.
                # A sibling queue entry may remain until its worker discards it.
                row['result'] = dict.fromkeys(row['result'], 'Not sent')
            else:
                row['result'][p] = status
            self.trim()

    def begin(self, p, item, lost=False):
        n = self.bridge
        with n.lock:
            if (lost or n.stop.is_set() or n.status[p] not in READY
                    or n.reconnect[p].is_set() or not n.valid(item)):
                self.mark(p, item, 'Not sent')
                n.log('DROP', p + ' expired, paused or disconnected before submission')
                return False
            if len(item) > 4:
                row = self.receipts.get(item[4])
                if not row or row['result'][p] != 'Queued':
                    return False
                if row['channels'][p] != n.cfg[p]['channel']:
                    self.mark(p, item, 'Not sent')
                    return False
                self.mark(p, item, 'Sending')
            return True
