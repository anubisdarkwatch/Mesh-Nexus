import sys,os,socket,json,subprocess,time,re,urllib.request as u
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path.cwd()))
import start
cfg=json.load(open('Bridge/config.example.json'))
assert cfg['MC']['port']==cfg['MT']['port']==''
with patch('builtins.input',side_effect=['18','7','1','7','15','8','2']):
 c=start.mapping(['COM7','COM15'],cfg)
 assert c['MT']['port']=='COM7' and c['MC']['port']=='COM15' and c['MC']['channel']==2
start.available()
p=subprocess.Popen([sys.executable,'-B','Bridge/nexus.py','--simulate','--no-browser'])
try:
 url='http://127.0.0.1:8765'
 opener=u.build_opener(u.ProxyHandler({}))
 page=None
 for _ in range(70):
  try:page=opener.open(url).read().decode();break
  except OSError:time.sleep(.1)
 if page is None:raise RuntimeError('Dashboard did not respond on '+url)
 token=re.search("token='([^']+)'",page)[1]
 def state():return json.load(opener.open(url+'/api/state'))
 def post(**data):return json.load(opener.open(u.Request(url+'/api',data=json.dumps(data).encode(),headers={'X-Nexus-Token':token})))
 def rx(p,msg):
  post(action='inject',dest=p,text=msg);time.sleep(.55)
 a=state()
 assert a['sim'] and not a['enabled'] and a['config']['MC']['port']=='SIM-MC'
 rx('MT','PAUSE-01');assert state()['count']['Sent']==0
 post(action='toggle',enabled=True);rx('MT','SIM-A-02');assert state()['count']['MT → MC']==1
 time.sleep(5.5);rx('MC','SIM-B-03');rx('MC','SIM-B-03');post(action='toggle',enabled=False)
 a=state()
 assert a['count']['Sent']==2 and a['count']['Blocked']==1 and a['count']['MC → MT']==1
 assert not a['enabled']
 assert json.load(opener.open(url+'/api/diagnostic-report'))['simulator']
 assert not Path('Bridge/history.sqlite3').exists()
 def rejected(**kwargs):
  from urllib.error import HTTPError
  try: post(**kwargs)
  except HTTPError as error:
   assert error.code==400 and json.load(error)['error']
  else: raise AssertionError('Expected refusal')
 rejected(action='send',dest='both',text='old unreviewed send')
 review=post(action='review',dest='both',text='MANUAL-04')
 assert review['channels']=={'MT':0,'MC':0} and state()['manual']==[]
 rejected(action='send',ticket=review['ticket'],text='changed')
 receipt=post(action='send',ticket=review['ticket'])
 assert receipt['ref']==review['ref'] and receipt['result']=={'MT':'Queued','MC':'Queued'}
 rejected(action='send',ticket=review['ticket'])
 time.sleep(.8)
 a=state()
 assert len(a['manual'])==1 and a['manual'][0]['result']=={'MT':'Simulated','MC':'Simulated'}
 assert a['count']['Sent']==4 and a['count']['MT → MC']==a['count']['MC → MT']==1
 report=json.load(opener.open(url+'/api/diagnostic-report'))
 assert report['version']=='1.0.0-rc.1' and report['simulator']
 assert 'MANUAL-04' not in str(report) and 'Test node' not in str(report)
 assert not {'signals','events','nodes','config','manual'}.intersection(report)
 for side in ('MT','MC'):
  assert a['signals'][side] and report['health'][side]['tx']==2
  assert report['health'][side]['rx_age'] is not None
  assert report['health'][side]['connected_for'] is not None
 print('PASS review, tamper rejection, single use, simulated MT/MC results, private diagnostics')
 print('PASS HTTP pause, both routes, duplicate, diagnostics and USB choices')
finally:p.terminate();p.wait()
