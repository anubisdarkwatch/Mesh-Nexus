import platform, sys, importlib.metadata, os, sqlite3, csv, io, asyncio, json, time, threading, queue, secrets, argparse, webbrowser, re, ipaddress
from collections import deque
from contextlib import contextmanager, asynccontextmanager
from pathlib import Path
from usb_ports import normalize
from health import Link
from manual import Manual, READY, validate_text
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT=Path(__file__).resolve().parent
MARK='[NEXUS '
MT_HEALTH_INTERVAL=5.0

def mt_ble_health(iface):
    """Check the actual Bleak transport, not time since the last mesh message."""
    wrapper=getattr(iface,"client",None)
    if wrapper is None: return False, "BLE client closed"
    client=getattr(wrapper,"bleak_client",None)
    if client is None: return False, "BLE transport health unavailable"
    try:
        connected=client.is_connected
        if not isinstance(connected,bool): return False, "Unsupported BLE health API"
        if not connected: return False, "Bluetooth link disconnected"
        if getattr(iface,"_want_receive",True) is False: return False, "BLE receive loop stopped"
        thread=getattr(iface,"_receiveThread",None)
        if thread is not None and not thread.is_alive(): return False, "BLE receive thread stopped"
        return True, ""
    except Exception as e: return False, "Bluetooth health check failed: "+str(e)


# One discovery/connection handshake at a time on the host BLE adapter.
BLE_GATE=threading.Lock()
@contextmanager
def ble_slot():
    with BLE_GATE: yield

@asynccontextmanager
async def async_ble_slot():
    while not BLE_GATE.acquire(blocking=False):
        await asyncio.sleep(.2)
    try: yield
    finally: BLE_GATE.release()

def retry_delay(failures):
    return min(30, 5 * 2 ** min(3,max(0,failures-1)))


def fit(s, limit=140):
    b=s.encode('utf-8')
    return s if len(b)<=limit else b[:limit-3].decode('utf-8','ignore')+'...'

def network_endpoint(raw, protocol):
    raw_host=raw.get('host','')
    if raw_host is None: raw_host=''
    if not isinstance(raw_host,str): raise ValueError('Enter an IPv4 address or hostname, not a URL')
    host=raw_host.strip().lower()
    port=raw.get('tcp_port',4403 if protocol=='MT' else 5000)
    if type(port) is not int or not 1<=port<=65535: raise ValueError('TCP port must be 1–65535')
    try: ipaddress.IPv4Address(host)
    except ValueError:
        if not re.fullmatch(r'(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*',host): raise ValueError('Enter an IPv4 address or hostname, not a URL')
    return host,port

def validate_settings(d, old):
    if not isinstance(d,dict): raise ValueError('Invalid settings payload')
    new={}
    for p in ('MT','MC'):
        raw=d.get(p)
        if not isinstance(raw,dict) or 'channel' not in raw: raise ValueError('Invalid transport or channel (0–7)')
        mode=raw.get('transport') or 'usb'
        port_raw=raw.get('port'); addr_raw=raw.get('address'); host_raw=raw.get('host')
        port=(port_raw if isinstance(port_raw,str) else '').strip()
        address=(addr_raw if isinstance(addr_raw,str) else '').strip()
        host=(host_raw if isinstance(host_raw,str) else '').strip()
        ch=raw['channel']
        if mode not in ('usb','ble','tcp') or type(ch) is not int or not 0<=ch<=7: raise ValueError('Invalid transport or channel (0–7)')
        if mode=='usb': port=normalize(port)
        if mode=='ble' and not re.fullmatch(r'(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}',address): raise ValueError('Select a compatible BLE address. Use USB for this release candidate.')
        new[p]=dict(port=port,channel=ch,transport=mode,address=address.upper(),host=host,tcp_port=raw.get('tcp_port',4403 if p=='MT' else 5000))
        if mode=='tcp': new[p]['host'],new[p]['tcp_port']=network_endpoint(raw,p)
    a,b=new['MT'],new['MC']
    def identity(c):
        return (c['transport'], c['port'] if c['transport']=='usb' else c['address'] if c['transport']=='ble' else (c['host'],c['tcp_port']))
    if identity(a)==identity(b): raise ValueError('Choose two different radios')
    new['relay_interval_seconds']=old['relay_interval_seconds']
    return new

async def scan_ble():
    from bleak import BleakScanner
    devices=await BleakScanner.discover(timeout=15,return_adv=True)
    return sorted([dict(name=a.local_name or d.name or 'Unnamed BLE device',address=d.address,rssi=a.rssi,services=list(a.service_uuids)) for d,a in devices.values()],key=lambda x:x['rssi'],reverse=True)

def open_mt(cfg):
    if cfg.get('transport')=='tcp':
        from meshtastic.tcp_interface import TCPInterface
        return TCPInterface(hostname=cfg['host'],portNumber=cfg['tcp_port'])
    if cfg.get('transport','usb')=='ble':
        from meshtastic.ble_interface import BLEInterface
        return BLEInterface(address=cfg['address'])
    from meshtastic.serial_interface import SerialInterface
    return SerialInterface(devPath=cfg['port'])

async def open_mc(cfg):
    from meshcore import MeshCore
    if cfg.get('transport')=='tcp':
        return await MeshCore.create_tcp(cfg['host'],cfg['tcp_port'])
    if cfg.get('transport','usb')=='ble':
        # OS pairing is preferred; optional PIN supplied through local environment, never dashboard or logs.
        pin=os.environ.get('NEXUS_MC_PIN')
        return await MeshCore.create_ble(address=cfg['address'], **({'pin':pin} if pin else {}))
    return await MeshCore.create_serial(cfg['port'])

class Nexus:
    def __init__(self,cfg,sim=False):
        self.reconnect={p:threading.Event() for p in ("MT","MC")}; self.attempts={p:0 for p in self.reconnect}; self.cfg=cfg; self.sim=sim; self.enabled=False; self.lock=threading.RLock(); self.events=deque(maxlen=300); self.inbox=queue.Queue(maxsize=200); self.out={p:queue.Queue(maxsize=20) for p in ('MT','MC')}; self.status={p:'Simulator' if sim else 'Connecting' for p in self.out}; self.count={'MT → MC':0,'MC → MT':0,'Blocked':0,'Sent':0}; self.seen={}; self.last=0; self.stop=threading.Event(); self.epoch=0; self.started=time.monotonic(); self.nodes={}; self.rxcount={"MT":0,"MC":0}; self.retry={p:0 for p in self.out}; self.errors={p:"" for p in self.out}; self.activity={p:{"RX":0,"TX":0} for p in self.out}; self.traffic=deque(maxlen=3600); self.db=sqlite3.connect(":memory:" if sim else str(ROOT/"history.sqlite3"),check_same_thread=False); self.db.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, time TEXT, kind TEXT, text TEXT)"); self.db.commit()
        self.manual=Manual(self)
        self.links={p:Link(self.started,sim) for p in self.out}
        self.rf={p:{} for p in self.out}; self.mc_health_at=None; self.mt_health_at=None; self.mt_disconnects=0; self.mt_recoveries=0; self.mt_needs_recovery=False
    def close(self):
        self.stop.set()
        with self.lock:
            if getattr(self,'db',None) is not None:
                try: self.db.close()
                except sqlite3.Error: pass
                self.db=None
    def mt_link_lost(self,reason):
        with self.lock:
            if self.status["MT"]=="Connected":
                self.mt_disconnects+=1; self.mt_needs_recovery=True
            self.errors["MT"]=reason; self.state("MT","Disconnected")
    def check_mt_ble(self,iface,lost):
        ok,reason=mt_ble_health(iface) if not lost.is_set() else (False,"Bluetooth disconnect event")
        with self.lock:
            if ok: self.mt_health_at=time.strftime("%Y-%m-%d %H:%M:%S")
            else: self.mt_link_lost(reason); lost.set()
        return ok
    def record_rf(self,p,rssi=None,snr=None):
        with self.lock:
            values=self.links[p].sample(time.monotonic(),rssi,snr)
            if values: self.rf[p]=dict(values,time=time.strftime('%H:%M:%S'))
    def log(self,kind,text):
        with self.lock:
            row={'time':time.strftime('%Y-%m-%d %H:%M:%S'),'kind':kind,'text':str(text)}; self.events.append(row)
            if kind.endswith((' RX',' TX')):
                p,direction=kind.split(); now=time.monotonic(); self.activity[p][direction]=now; self.traffic.append((now,p,direction))
                try:
                    if self.db is not None:
                        self.db.execute('INSERT INTO events(time,kind,text) VALUES (?,?,?)',tuple(row.values())); self.db.commit()
                except sqlite3.Error as e: print('History error:',e,flush=True)
        print(kind,text,flush=True)
    def state(self,p,s):
        with self.lock:
            if self.status[p]==s: return
            self.links[p].transition(self.status[p],s,time.monotonic())
            if self.status[p] in READY:
                self.manual.sessions[p]+=1
                dropped=0
                while True:
                    try: item=self.out[p].get_nowait()
                    except queue.Empty: break
                    self.manual.mark(p,item,'Not sent')
                    dropped+=1
                if dropped: self.log('DROP',f'{p} link changed. Discarded {dropped} queued transmission(s)')
            self.status[p]=s
            self.log(p,s)
    def connection(self,p):
        with self.lock: self.links[p].opens+=1; self.retry[p]=0; self.attempts[p]+=1; self.state(p,'Connecting')
    def retrying(self,p):
        with self.lock: self.retry[p]=time.monotonic()+retry_delay(self.attempts[p]); self.state(p,'Reconnecting')
    def connected(self,p):
        with self.lock:
            self.attempts[p]=0; self.errors[p]=''; self.retry[p]=0; self.state(p,'Connected')
            if p=='MT' and self.mt_needs_recovery:
                self.mt_recoveries+=1; self.mt_needs_recovery=False
    def request_reconnect(self,p):
        if p not in self.reconnect: raise ValueError('Invalid radio')
        with self.lock:
            if self.sim: raise ValueError('Not available in simulator')
            if self.enabled: raise ValueError('Pause forwarding first')
            self.reconnect[p].set(); self.state(p,'Reconnect requested')
            self.log('SYSTEM',p+' reconnect requested; waiting for current operation to finish')
    def wait_retry(self,p):
        while not self.stop.is_set() and not self.reconnect[p].is_set() and time.monotonic()<self.retry[p]:
            self.stop.wait(.2)
    async def async_wait_retry(self,p):
        while not self.stop.is_set() and not self.reconnect[p].is_set() and time.monotonic()<self.retry[p]:
            await asyncio.sleep(.2)
    def connection_error(self,p,e):
        with self.lock: self.links[p].errors+=1; self.errors[p]=str(e); self.log('ERROR',p+': '+str(e))
    def telemetry(self):
        now=time.monotonic(); bins={p:[0]*12 for p in self.out}
        for t,p,d in self.traffic:
            age=int((now-t)//5)
            if 0<=age<12: bins[p][11-age]+=1
        return dict(health={p:link.summary(now) for p,link in self.links.items()},
                    signals={p:link.history(now) for p,link in self.links.items()},
                    retry={p:max(0,int(v-now+0.999)) for p,v in self.retry.items()},errors=dict(self.errors),attempts=dict(self.attempts),activity={p:{d:bool(t and now-t<3) for d,t in a.items()} for p,a in self.activity.items()},traffic=bins,rf=dict(self.rf),mc_health_at=self.mc_health_at,mt_health_at=self.mt_health_at,mt_disconnects=self.mt_disconnects,mt_recoveries=self.mt_recoveries)
    def directory(self):
        now=time.monotonic()
        return [dict(row,age=max(0,int(now-seen))) for seen,row in reversed(self.nodes.values())]
    def snapshot(self):
        with self.lock: return dict(manual=self.manual.recent(),status=dict(self.status),count=dict(self.count),events=list(self.events),enabled=self.enabled,sim=self.sim,config=self.cfg, nodes=self.directory(), rx=dict(self.rxcount), queued=sum(q.qsize() for q in self.out.values()), uptime=int(time.monotonic()-self.started), **self.telemetry())
    def receive(self,p,ch,sender,text,key=None):
        if not isinstance(text,str) or not text.strip(): return
        try: self.inbox.put_nowait((p,ch,sender,text,key))
        except queue.Full: self.log('DROP','Input queue full')
    def toggle(self,on):
        with self.lock: self.enabled=on; self.epoch+=1; self.log('SYSTEM','Forwarding '+('enabled' if on else 'paused'))
    def enqueue(self,p,text,route=None):
        with self.lock:
            if self.status[p] not in ('Connected','Simulator'): self.log('DROP',p+' not connected'); return False
            try: self.out[p].put_nowait((text,route,self.epoch,time.monotonic())); return True
            except queue.Full: self.log('DROP',p+' queue full'); return False
    def process(self,p,ch,sender,text,key=None):
        with self.lock:
            self.rxcount[p]+=1
            now=time.monotonic()
            self.links[p].last_rx=now
            ident=(p,str(sender),ch)
            _,previous=self.nodes.pop(ident,(None,{}))
            self.nodes[ident]=(now,dict(network=p,name=str(sender),channel=ch,
                last=time.strftime('%H:%M:%S'),count=previous.get('count',0)+1))
            if len(self.nodes)>500: self.nodes.pop(next(iter(self.nodes)))
        if ch!=self.cfg[p]['channel']:
            self.log('FILTER',f'{p} RX on channel {ch}; configured channel {self.cfg[p]["channel"]}'); return
        with self.lock:
            self.log(p+' RX',f'{sender}: {text}')
            now=time.monotonic(); self.seen={k:v for k,v in self.seen.items() if now-v<300}
            k=(p,key) if key is not None else (p,sender,text)
            if MARK in text or k in self.seen:
                self.count['Blocked']+=1; self.log('BLOCK','Relay marker or duplicate'); return
            self.seen[k]=now
            if not self.enabled: return
            if now-self.last<self.cfg['relay_interval_seconds']:
                self.count['Blocked']+=1; self.log('BLOCK','Rate limit; message not forwarded'); return
            dest='MC' if p=='MT' else 'MT'; route=p+' → '+dest
            if self.enqueue(dest,fit(f'{MARK}{p}] {fit(str(sender),32)}: {text}'),route): self.last=now
    def valid(self,item):
        text,route,epoch,created=item[:4]
        with self.lock: return time.monotonic()-created<60 and (not route or (self.enabled and self.epoch==epoch))
    def sent(self,p,item):
        with self.lock:
            self.manual.mark(p,item,'Simulated' if self.sim else 'Submitted')
            self.links[p].last_tx=time.monotonic()
            self.links[p].tx+=1
            self.count['Sent']+=1
            if item[1]: self.count[item[1]]+=1
            self.log(p+' TX',item[0]+' (submitted; delivery unconfirmed)')
    def router(self):
        while not self.stop.is_set():
            try: self.process(*self.inbox.get(timeout=.3))
            except queue.Empty: pass
            except Exception as e: self.log('ERROR',str(e))
    def simulate(self):
        while not self.stop.wait(.2):
            for p,q in self.out.items():
                try: item=q.get_nowait()
                except queue.Empty: continue
                if self.manual.begin(p,item): self.sent(p,item)
    def mt_ble_worker(self):
        import multiprocessing as mp
        from mt_session import run_session, dispose_session
        ctx=mp.get_context('spawn'); ble=self.cfg['MT'].get('transport')=='ble'; transport='Bluetooth' if ble else 'TCP'
        while not self.stop.is_set():
            self.reconnect['MT'].clear()
            proc=None; pipe=None; child=None; gate=False; ready=False; pending=None
            try:
                self.connection('MT')
                if ble:
                    self.state('MT','Waiting for Bluetooth adapter')
                    while not self.stop.is_set() and not self.reconnect['MT'].is_set():
                        if BLE_GATE.acquire(timeout=.2): gate=True; break
                    if not gate or self.stop.is_set() or self.reconnect['MT'].is_set(): continue
                self.state('MT','Connecting')
                pipe,child=ctx.Pipe()
                proc=ctx.Process(target=run_session,args=(child,self.cfg['MT']),daemon=True)
                proc.start(); child.close(); child=None
                deadline=time.monotonic()+(90 if ble else 45); next_send=0; health_deadline=0; send_deadline=0
                while not self.stop.is_set() and not self.reconnect['MT'].is_set():
                    if pipe.poll(.2):
                        event=pipe.recv(); kind=event[0]
                        if kind=='ready':
                            ready=True; health_deadline=time.monotonic()+20
                            if gate: BLE_GATE.release(); gate=False
                            self.connected('MT')
                        elif kind=='health':
                            health_deadline=time.monotonic()+20
                            with self.lock: self.mt_health_at=time.strftime('%Y-%m-%d %H:%M:%S')
                        elif kind=='rx' and ready: self.receive('MT',*event[1:])
                        elif kind=='rf' and ready: self.record_rf('MT',*event[1:])
                        elif kind=='sent' and pending is not None:
                            self.sent('MT',pending); pending=None; next_send=time.monotonic()+2
                        elif kind in ('lost','error'): raise RuntimeError(event[1])
                    now=time.monotonic()
                    if not proc.is_alive(): raise RuntimeError(f'MT {transport} worker exited')
                    if not ready:
                        if now>=deadline: raise TimeoutError(f'MT {transport} connection timed out')
                        continue
                    if pending is not None:
                        if now>=send_deadline: raise TimeoutError('MT send timed out; delivery uncertain')
                        continue
                    if now>=health_deadline: raise TimeoutError(f'MT {transport} watchdog stopped responding')
                    if now<next_send: continue
                    try: item=self.out['MT'].get_nowait()
                    except queue.Empty: continue
                    if not self.manual.begin('MT',item): continue
                    pending=item; send_deadline=now+25; pipe.send(('send',item[0]))
            except Exception as e:
                self.connection_error('MT',e)
                if ready: self.mt_link_lost(str(e))
            finally:
                if ready and self.status['MT']=='Connected': self.mt_link_lost('MT session ended')
                self.state('MT','Disconnected')
                if pending is not None:
                    self.manual.mark('MT',pending,'Unconfirmed')
                    self.log('DROP','MT transmission interrupted. Delivery uncertain. No retry.')
                try:
                    if child is not None: child.close()
                    if proc is not None and proc.pid is not None:
                        self.state('MT',f'Closing {transport} session')
                        if dispose_session(proc,pipe): self.log('SYSTEM',f'MT stalled {transport} session terminated; starting fresh on next attempt')
                    elif pipe is not None: pipe.close()
                finally:
                    if gate: BLE_GATE.release()
            if not self.stop.is_set():
                self.retrying('MT'); self.wait_retry('MT')
    def mt_worker(self):
        if self.cfg['MT'].get('transport') in ('ble','tcp'): return self.mt_ble_worker()
        from pubsub import pub
        while not self.stop.is_set():
            self.reconnect['MT'].clear(); iface=None; lost=threading.Event(); ble=self.cfg['MT'].get('transport')=='ble'
            next_health=0
            def disconnected(interface):
                if interface is iface and iface is not None:
                    lost.set()
                    if ble: self.mt_link_lost("Bluetooth disconnect event")
            def rx(packet,interface):
                if interface is not iface or not iface: return
                if packet.get('to')!=0xffffffff and packet.get('toId')!='^all': return
                my_num=getattr(getattr(iface,'myInfo',None),'my_node_num',None)
                if my_num is not None and packet.get('from')==my_num: return
                user=(getattr(iface,'nodesByNum',None) or {}).get(packet.get('from'),{}).get('user',{})
                sender=user.get('longName') or packet.get('fromId') or str(packet.get('from','unknown'))
                self.record_rf('MT',packet.get('rxRssi'),packet.get('rxSnr'))
                self.receive('MT',packet.get('channel',0),sender,packet.get('decoded',{}).get('text'),(packet.get('from'),packet.get('id')))
            pub.subscribe(rx,'meshtastic.receive.text'); pub.subscribe(disconnected,'meshtastic.connection.lost')
            try:
                self.connection('MT')
                if self.cfg['MT'].get('transport')=='ble':
                    self.state('MT','Waiting for Bluetooth adapter')
                    with ble_slot():
                        if self.stop.is_set() or self.reconnect['MT'].is_set(): continue
                        self.state('MT','Connecting'); iface=open_mt(self.cfg['MT'])
                else: iface=open_mt(self.cfg['MT'])
                if ble and not self.check_mt_ble(iface,lost): raise RuntimeError(self.errors['MT'])
                if not self.reconnect['MT'].is_set(): self.connected('MT')
                next_health=time.monotonic()+MT_HEALTH_INTERVAL
                while not self.stop.is_set() and not lost.is_set() and not self.reconnect['MT'].is_set():
                    if ble and time.monotonic()>=next_health:
                        if not self.check_mt_ble(iface,lost): break
                        next_health=time.monotonic()+MT_HEALTH_INTERVAL
                    try: item=self.out['MT'].get(timeout=.3)
                    except queue.Empty: continue
                    if not self.manual.begin('MT',item,lost.is_set()): continue
                    if ble and not self.check_mt_ble(iface,lost):
                        self.manual.mark('MT',item,'Not sent')
                        self.log('DROP','MT disconnected before transmission'); break
                    try:
                        iface.sendText(item[0],channelIndex=self.cfg['MT']['channel'])
                        if ble and not self.check_mt_ble(iface,lost):
                            self.manual.mark('MT',item,'Unconfirmed')
                            self.log('ERROR','MT link lost during send; submission uncertain'); break
                        self.sent('MT',item)
                    except Exception as e:
                        self.manual.mark('MT',item,'Unconfirmed')
                        if ble: self.mt_link_lost('Bluetooth send failed: '+str(e))
                        self.log('ERROR','MT send failed: '+str(e)); raise
                    self.stop.wait(2)
            except Exception as e: self.connection_error('MT',e)
            finally:
                self.state('MT','Disconnected'); pub.unsubscribe(rx,'meshtastic.receive.text'); pub.unsubscribe(disconnected,'meshtastic.connection.lost')
                if iface:
                    try: iface.close()
                    except Exception: pass
            if not self.stop.is_set():
                self.retrying('MT'); self.wait_retry('MT')
    async def mc_worker(self):
        from meshcore import MeshCore, EventType
        while not self.stop.is_set():
            self.reconnect['MC'].clear(); mc=None; lost=asyncio.Event()
            async def rx(event):
                d=event.payload or {}; self.record_rf('MC',d.get('rssi'),d.get('snr')); text=d.get('text'); sender=d.get('sender') or 'MeshCore'
                if sender=='MeshCore' and isinstance(text,str) and ': ' in text:
                    candidate,body=text.split(': ',1)
                    if 0<len(candidate)<=32 and body.strip() and not candidate.startswith('[NEXUS '): sender,text=candidate,body
                self.receive('MC',d.get('channel_idx'),sender,text,(d.get('sender_timestamp',d.get('timestamp')),text))
            async def disconnected(event): lost.set()
            try:
                self.connection('MC')
                if self.cfg['MC'].get('transport')=='ble':
                    self.state('MC','Waiting for Bluetooth adapter')
                    async with async_ble_slot():
                        if self.stop.is_set() or self.reconnect['MC'].is_set(): continue
                        self.state('MC','Connecting'); mc=await asyncio.wait_for(open_mc(self.cfg['MC']),60)
                else: mc=await asyncio.wait_for(open_mc(self.cfg['MC']),60)
                if not mc: raise RuntimeError('No companion connection')
                mc.subscribe(EventType.CHANNEL_MSG_RECV,rx); mc.subscribe(EventType.DISCONNECTED,disconnected)
                await mc.start_auto_message_fetching()
                if not self.reconnect['MC'].is_set(): self.connected('MC')
                next_health=time.monotonic()+5
                while not self.stop.is_set() and not lost.is_set() and not self.reconnect['MC'].is_set():
                    if self.cfg['MC'].get('transport')=='tcp' and time.monotonic()>=next_health:
                        result=await asyncio.wait_for(mc.commands.send_device_query(),8)
                        if not result or result.type!=EventType.DEVICE_INFO: raise RuntimeError('MC TCP device query failed')
                        with self.lock: self.mc_health_at=time.strftime('%Y-%m-%d %H:%M:%S')
                        next_health=time.monotonic()+5
                    try: item=self.out['MC'].get_nowait()
                    except queue.Empty: await asyncio.sleep(.2); continue
                    if not self.manual.begin('MC',item,lost.is_set()): continue
                    try:
                        result=await asyncio.wait_for(mc.commands.send_chan_msg(self.cfg['MC']['channel'],item[0]),20)
                    except (Exception,asyncio.CancelledError):
                        self.manual.mark('MC',item,'Unconfirmed')
                        raise
                    if result and result.type in (EventType.OK,getattr(EventType,'MSG_OK',EventType.OK)): self.sent('MC',item)
                    else:
                        self.manual.mark('MC',item,'Unconfirmed')
                        self.log('ERROR','MC send not confirmed: '+str(result))
                    await asyncio.sleep(2)
            except Exception as e: self.connection_error('MC',e)
            finally:
                self.state('MC','Disconnected')
                if mc:
                    try: await asyncio.wait_for(mc.disconnect(),5)
                    except Exception: pass
            if not self.stop.is_set():
                self.retrying('MC'); await self.async_wait_retry('MC')
    def start(self):
        def guarded(fn,p):
            try: fn()
            except Exception as e: self.state(p,'Error'); self.log('ERROR',str(e))
        threading.Thread(target=self.router,daemon=True).start()
        jobs=[(self.simulate,'MT')] if self.sim else [(self.mt_worker,'MT'),(lambda:asyncio.run(self.mc_worker()),'MC')]
        for fn,p in jobs: threading.Thread(target=guarded,args=(fn,p),daemon=True).start()

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--simulate',action='store_true'); ap.add_argument('--no-browser',action='store_true'); args=ap.parse_args()
    path=ROOT/'config.json'
    cfg=json.loads((path if path.exists() else ROOT/'config.example.json').read_text(encoding='utf-8'))
    if not args.simulate:
        cfg=validate_settings(cfg,cfg)
    else:
        cfg={k:dict(cfg[k],port='SIM-'+k,transport='usb',address='',host='',channel=0) for k in ('MT','MC')} | {'relay_interval_seconds':5}
    n=Nexus(cfg,args.simulate); scan_lock=threading.Lock(); token=secrets.token_urlsafe(24)
    class Handler(BaseHTTPRequestHandler):
        def reply(self,data,status=200,typ='application/json'):
            b=data if isinstance(data,bytes) else data.encode() if isinstance(data,str) else json.dumps(data).encode(); self.send_response(status); self.send_header('Content-Type',typ); self.send_header('Content-Length',str(len(b))); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(b)
        def do_GET(self):
            if self.headers.get('Host')!='127.0.0.1:8765': return self.reply({},403)
            if self.path=='/': return self.reply((ROOT/'dashboard.html').read_text(encoding='utf-8').replace('__TOKEN__',token),typ='text/html; charset=utf-8')
            if self.path=='/network-art.jpg': return self.reply((ROOT/'network-art.jpg').read_bytes(),typ='image/jpeg')
            if self.path=='/header-art.jpg': return self.reply((ROOT/'header-art.jpg').read_bytes(),typ='image/jpeg')
            if self.path=='/api/history':
                with n.lock: rows=n.db.execute('SELECT time,kind,text FROM events ORDER BY id DESC LIMIT 500').fetchall() if n.db is not None else []
                return self.reply([dict(zip(('time','kind','text'),r)) for r in reversed(rows)])
            if self.path in ('/nexus-logo.png','/nexus.ico'):
                name=self.path[1:]; return self.reply((ROOT/name).read_bytes(),typ='image/png' if name.endswith('.png') else 'image/x-icon')
            if self.path in ('/Audiowide-Regular.ttf','/Orbitron.ttf','/PlusJakartaSans.ttf'):
                f=ROOT/self.path[1:]
                return self.reply(f.read_bytes(),typ='font/ttf') if f.is_file() else self.reply({},404)
            if self.path=='/api/state': return self.reply(n.snapshot())
            if self.path=='/api/diagnostic-report':
                state=n.snapshot(); versions={}
                for package in ('meshtastic','meshcore','bleak','pycryptodome'):
                    try: versions[package]=importlib.metadata.version(package)
                    except importlib.metadata.PackageNotFoundError: versions[package]='not installed'
                return self.reply(dict(version='1.0.0-rc.1',simulator=n.sim,platform=platform.system(),os_release=platform.release(),python=platform.python_version(),packages=versions,health=state['health'],status=state['status'],transport={p:state['config'][p].get('transport','usb') for p in ('MT','MC')},uptime=state['uptime'],count=state['count'],attempts=state['attempts'],mt_disconnects=state['mt_disconnects'],mt_recoveries=state['mt_recoveries'],mt_health_at=state['mt_health_at'],mc_health_at=state['mc_health_at'],rf=state['rf']))
            self.reply({},404)
        def do_POST(self):
            if self.headers.get('Host')!='127.0.0.1:8765' or not secrets.compare_digest(self.headers.get('X-Nexus-Token',''),token): return self.reply({},403)
            if self.path not in ('/api','/api/action'): return self.reply({},404)
            try:
                length=int(self.headers.get('Content-Length','0'))
                if not 0<length<8192: raise ValueError('Invalid request size')
                d=json.loads(self.rfile.read(length))
                if not isinstance(d,dict) or 'action' not in d: raise ValueError('Invalid request payload')
                action=d['action']
                if action=='toggle':
                    if not isinstance(d['enabled'],bool): raise ValueError('Invalid setting')
                    if d['enabled'] and any(v not in ('Connected','Simulator') for v in n.snapshot()['status'].values()):
                        raise ValueError('Connect both radios first')
                    n.toggle(d['enabled'])
                elif action=='settings':
                    if n.sim: raise ValueError('Settings are read-only in simulator')
                    if n.enabled: raise ValueError('Pause forwarding first')
                    new=validate_settings(d,cfg)
                    temp=ROOT/'config.tmp'; temp.write_text(json.dumps(new,indent=2),encoding='utf-8'); temp.replace(ROOT/'config.json')
                    n.log('SYSTEM','Settings saved; restart required')
                elif action=='reconnect':
                    n.request_reconnect(d['radio'])
                elif action=='scan':
                    if n.sim: return self.reply({'devices':[{'name':'Simulated radio','address':'00:11:22:33:44:55','rssi':-50,'services':[]}]})
                    if n.enabled: raise ValueError('Pause forwarding before scanning')
                    if not scan_lock.acquire(blocking=False): raise ValueError('Scan already running')
                    try:
                        if not BLE_GATE.acquire(blocking=False): raise ValueError('Bluetooth adapter busy connecting a radio; retry after connection attempt')
                        try: return self.reply({'devices':asyncio.run(asyncio.wait_for(scan_ble(),25))})
                        finally: BLE_GATE.release()
                    finally: scan_lock.release()
                elif action=='review':
                    return self.reply(n.manual.review(d.get('dest'),d.get('text')))
                elif action=='send':
                    if set(d)!={'action','ticket'}:
                        raise ValueError('Review the message and destinations before sending.')
                    return self.reply(n.manual.confirm(d['ticket']))
                elif action=='inject':
                    text=d['text']; dest=d['dest']
                    validate_text(text)
                    if not n.sim or dest not in ('MT','MC'): raise ValueError('Simulator only')
                    # Generated readings exist only in the simulator.
                    index=n.rxcount[dest] % 6
                    if dest=='MT': n.record_rf(dest,(-72,-69,-82,-76,-74,-80)[index],(7.5,8,4,6,5,4.5)[index])
                    else: n.record_rf(dest,(-102,-96,-97,-107,-104,-92)[index],(1.5,3,4,-3,-2,5)[index])
                    n.receive(dest,cfg[dest]['channel'],'Test node',text)
                else: raise ValueError('Unknown action')
                self.reply({'ok':True})
            except Exception as e: self.reply({'error':str(e)},400)
        def log_message(self,*a): pass
    server=ThreadingHTTPServer(('127.0.0.1',8765),Handler); n.start(); print('Dashboard: http://127.0.0.1:8765',flush=True)
    if not args.no_browser: webbrowser.open('http://127.0.0.1:8765')
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: n.close(); server.server_close()
if __name__=='__main__': main()
