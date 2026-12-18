"""Validate the USB stack inside the project environment."""
import importlib, sys
errors=[]
print('Mesh Nexus Network Sentinel — startup checks',flush=True)
print('Python',sys.version.split()[0],flush=True)
for name in ('serial.tools.list_ports','meshtastic.serial_interface','meshtastic.tcp_interface','meshcore.serial_cx','bleak','Crypto.Util._raw_api','meshcore'):
    try:
        importlib.import_module(name)
        print('OK',name,flush=True)
    except Exception as exc:
        print('ERROR',name,str(exc),flush=True)
        errors.append(name)
if errors:
    print('Check the Python version and USB packages in START-HERE.html.',flush=True)
raise SystemExit(bool(errors))
