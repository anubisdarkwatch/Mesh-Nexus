import multiprocessing as mp
import time, unittest
from mt_session import dispose_session

def normal(pipe):
    pipe.send("ready"); pipe.recv(); pipe.close()

def stalled(pipe):
    pipe.send("ready"); pipe.recv(); time.sleep(60)

class SessionTests(unittest.TestCase):
    def check_cleanup(self,target,forced):
        ctx=mp.get_context('spawn'); parent,child=ctx.Pipe()
        proc=ctx.Process(target=target,args=(child,),daemon=True)
        proc.start(); child.close()
        self.assertTrue(parent.poll(10), "worker did not start")
        self.assertEqual(parent.recv(), "ready")
        self.assertEqual(dispose_session(proc,parent,grace=.8 if forced else 3),forced)
        self.assertTrue(parent.closed)
    def test_graceful_cleanup(self): self.check_cleanup(normal,False)
    def test_stalled_cleanup(self): self.check_cleanup(stalled,True)
    def test_fresh_process_after_stall(self):
        self.check_cleanup(stalled,True); self.check_cleanup(normal,False)
