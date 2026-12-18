"""Mesh Nexus beta. Local setup for a dedicated Windows USB gateway pair."""
from pathlib import Path
import json, os, re, socket, sys, subprocess
root=Path(__file__).resolve().parent
app=root/'Bridge'
sys.path.insert(0,str(app))
os.environ.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
def run(args):
    subprocess.run(list(map(str,args)),cwd=app,check=True)
def available():
    with socket.socket() as sock:
        try:sock.bind(('127.0.0.1',8765))
        except OSError:raise ValueError('Port 8765 is busy. Stop the other dashboard console and try again.')
def inputs(label):
    x=input(label+' > ').strip().upper()
    if x=='Q':raise KeyboardInterrupt
    return x
def mapping(ports,old):
    import nexus
    ports={s.upper() for s in ports if re.fullmatch(r'COM[1-9][0-9]{0,3}',s.upper())}
    if len(ports)<2:raise ValueError('Need two visible USB serial ports. Check data cables, drivers and companion firmware.')
    new={}
    for p,desc in [('MT','Meshtastic'),('MC','MeshCore USB Companion')]:
        print('\n'+desc)
        while True:
            port=inputs('COM number')
            if port.isdecimal():port='COM'+port
            if port in ports and port!=new.get('MT',{}).get('port'):break
            print('Pick a different listed port.')
        while True:
            slot=inputs('Authorized test channel index (0-7)')
            if slot in list('01234567'):break
        new[p]=dict(transport='usb',port=port,channel=int(slot))
    return nexus.validate_settings(new,old)
def usb():
    from serial.tools import list_ports
    import nexus
    path=app/'config.json'
    cfg=json.loads((path if path.exists() else app/'config.example.json').read_text(encoding='utf-8'))
    print('Close serial monitors, other apps and web clients using the radios. Q cancels.')
    print('Connect only your two gateway radios. Press Enter to refresh the port list.')
    while True:
        ports={p.device.upper():p.description for p in list_ports.comports()}
        for p,desc in ports.items():print(' ',p,desc)
        if inputs('Type SET to map both radios or press Enter to refresh')=='SET':break
    new=mapping(ports,cfg)
    print('\nReview your two dedicated test channels in the native apps before continuing.')
    for p in ('MT','MC'):print(p,new[p]['port'],'channel',new[p]['channel'])
    print('The two networks have separate channel lists. Index 0 often means public.')
    print('Automatic forwarding starts paused. Manual Send can still transmit.')
    print('Mapped messages are stored locally in plaintext. Keep this folder private.')
    if inputs('Type START to save these settings and connect')!='START':return
    available()
    tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(new,indent=2),encoding='utf-8');tmp.replace(path)
    run([sys.executable,'nexus.py'])
def main():
    if sys.version_info[:2] not in [(3,11),(3,12)]:raise ValueError('Use Python 3.11 or 3.12 for this beta.')
    if sys.argv[1:]==['--usb']:return usb()
    print('ANUBIS DARKWATCH    /    MESH NEXUS    /    WINDOWS BETA 01\n')
    print('1   Simulator       No radios or package installation')
    print('2   USB bridge      Two gateway radios. First run downloads Python packages')
    print('3   Test card       Open the local setup and feedback page')
    print('Q   Quit')
    mode=inputs('Choose 1, 2 or 3')
    if mode=='3':
        import webbrowser
        webbrowser.open((root/'START-HERE.html').as_uri());return
    if mode not in ('1','2'):return
    available()
    print('Keep this window open. Press Ctrl+C here to stop. Closing the browser alone leaves the app running.')
    if mode=='1':return run([sys.executable,'nexus.py','--simulate'])
    env=root/'.venv';python=env/'Scripts'/'python.exe'
    if not python.exists():run([sys.executable,'-m','venv',env])
    flag=env/'ready-beta01'
    if not flag.exists():
        run([python,'-m','pip','install','--disable-pip-version-check','-r','requirements.txt'])
        run([python,'-m','pip','check'])
    run([python,'preflight.py']);flag.touch()
    run([python,Path(__file__).resolve(),'--usb'])
if __name__=='__main__':
    try:main()
    except (KeyboardInterrupt,EOFError):print('\nStopped.')
    except (Exception,) as e:
        print('Stopped:',e)
        print('See START-HERE.html for troubleshooting. Leave Windows security enabled.')
        sys.exit(1)
