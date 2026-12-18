// Keep USB permissions and pairing preferences on the original Pages origin.
const home = 'https://anubisdarkwatch.github.io/Nexus-GO/';
const key = location.hash.slice(1);
const flash = ['Deck','Tab','Nano','Lab','L2','Xiao','D1001','apps','guide','flasher','compat','keys'];
const hub = ['main','systems','start','map','devices','manual','downloads','updates'];
const target = flash.includes(key) ? '#' + key :
  key === 'docs' ? 'docs.html' :
  key === 'developer' ? 'developer.html' :
  'nexus.html' + (hub.includes(key) ? '#' + key : '');
location.replace(home + target);
