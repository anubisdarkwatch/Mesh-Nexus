import socket, threading, unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock
from network_sentinel import arm_keepalive,tcp_health
from nexus import Nexus
class NetworkSentinelTests(unittest.TestCase):
    def test_arm_real_socket(self):
        with socket.socket() as s:
            arm_keepalive(s); self.assertEqual(s.getsockopt(socket.SOL_SOCKET,socket.SO_KEEPALIVE),1)
    def test_socket_missing(self): self.assertFalse(tcp_health(NS(socket=None))[0])
    def test_closed_socket(self):
        s=socket.socket();s.close();self.assertFalse(tcp_health(NS(socket=s))[0])
    def test_socket_error(self):
        s=Mock();s.fileno.return_value=3;s.getsockopt.return_value=10060
        self.assertFalse(tcp_health(NS(socket=s))[0])
    def test_protocol_disconnected(self):
        s=Mock();s.fileno.return_value=3;s.getsockopt.return_value=0
        self.assertFalse(tcp_health(NS(socket=s,isConnected=threading.Event()))[0])
    def test_idle_connected(self):
        s=Mock();s.fileno.return_value=3;s.getsockopt.return_value=0;e=threading.Event();e.set()
        self.assertTrue(tcp_health(NS(socket=s,isConnected=e))[0])
    def test_rf_missing_not_invented(self):
        n=Nexus({'MT':{'channel':0},'MC':{'channel':0},'relay_interval_seconds':5},True)
        try:
            n.record_rf('MC',None,None);self.assertEqual(n.snapshot()['rf']['MC'],{})
            n.record_rf('MT',-42,9);self.assertEqual(n.snapshot()['rf']['MT']['rssi'],-42)
        finally: n.db.close()
