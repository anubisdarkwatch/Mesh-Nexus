"""Local import check; does not alter Windows security policy."""
import importlib, sys
errors=[]
print('Mesh Nexus Network Sentinel — startup checks',flush=True)
print('Python',sys.version.split()[0],flush=True)
for name in ('meshtastic','meshtastic.tcp_interface','bleak','Crypto.Util._raw_api','meshcore'):
    try:
        importlib.import_module(name)
        print('OK',name,flush=True)
    except Exception as exc:
        print('ERROR',name,str(exc),flush=True)
        errors.append(name)
if errors:
    print('Dependency or Windows policy issue. Install requirements in the Nexus environment or ask your administrator to review the block.',flush=True)
raise SystemExit(bool(errors))
