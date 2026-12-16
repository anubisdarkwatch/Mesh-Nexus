"""Exercise the actual Linux serial transports against two local pseudo-terminals.
No physical devices, network or LoRa traffic. Run with the USB virtual environment.
"""
import asyncio
import os
import pty
import select
from meshtastic.serial_interface import SerialInterface
from meshcore.serial_cx import SerialConnection


def read_frame(fd):
    assert select.select([fd], [], [], 2)[0], 'Timeout waiting for a serial write'
    return os.read(fd, 256)


async def test():
    m1, s1 = pty.openpty()
    m2, s2 = pty.openpty()
    mt = None
    mc = SerialConnection(os.ttyname(s2), 115200)
    try:
        mt = SerialInterface(devPath=os.ttyname(s1), noProto=True)
        assert read_frame(m1).startswith(bytes([0xc3])*32)
        await mc.connect()
        await mc.send(b'virtual')
        await asyncio.sleep(0.2)
        assert read_frame(m2) == b'<\x07\x00virtual'
        print('PASS two independent PTYs with Meshtastic and MeshCore serial transports')
    finally:
        await mc.disconnect()
        if mt:
            mt.close()
        await asyncio.sleep(0.1)
        for fd in (s1,s2,m1,m2):
            os.close(fd)


if __name__ == '__main__':
    asyncio.run(test())
