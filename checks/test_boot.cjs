const assert=require('node:assert/strict'), fs=require('fs'), path=require('path'), vm=require('vm');
const html=fs.readFileSync(path.join(__dirname,'..','Bridge','dashboard.html'),'utf8');
const code=html.split('<script>')[1].split('</script>')[0];
const prefs=new Map();
function run(w,h,reduce=false){
 const event=()=>({handlers:{},addEventListener(k,f){(this.handlers[k]??=[]).push(f)},fire(k,e){for(let f of this.handlers[k]||[])f(e)}});
 const els={}, get=id=>els[id]??=event();
 const modal=get('nxIntro'), mq={...event(),matches:reduce};
 let timeout=null, raf=null, draws=0, count=0;
 const surface={getContext:()=>({clearRect(){},drawImage(){draws++}})};
 Object.assign(modal,{open:false,showModal(){this.open=true},close(){this.open=false},clientWidth:w,clientHeight:h,querySelector(){return surface}});
 get('nxSkip').focus=()=>{};
 const document={...event(),hidden:false,getElementById:get,body:{classList:{contains:()=>true}}};
 vm.runInNewContext(code,{document,matchMedia:()=>mq,localStorage:{getItem:k=>prefs.get(k),setItem:(k,v)=>prefs.set(k,v)},
  performance:{now:()=>100},setTimeout(f,d){assert.equal(d,2550);timeout=f;return ++count},clearTimeout(){timeout=null},
  requestAnimationFrame(f){raf=f;return 1},cancelAnimationFrame(){raf=null}});
 document.fire('DOMContentLoaded');document.fire('nexus-art',{detail:{}});
 return {modal,document,get,mq,surface,get timer(){return timeout},get raf(){return raf},get draws(){return draws}};
}
for(const [w,h] of [[1366,768],[390,844],[820,360]]){
 const a=run(w,h);
 assert(a.modal.open&&a.draws&&a.raf);
 assert.equal(a.surface.width,w);assert.equal(a.surface.height,h);
 a.timer(); assert(!a.modal.open&&!a.raf&&!a.timer);
 a.get('nxReplay').onclick();assert(a.modal.open);a.get('nxSkip').fire('click');assert(!a.modal.open);
 a.get('nxReplay').onclick();a.modal.fire('cancel');assert(!a.modal.open);
 a.get('nxReplay').onclick();a.document.hidden=true;a.document.fire('visibilitychange');assert(!a.modal.open&&!a.raf);
 a.get('nxAuto').checked=false;a.get('nxAuto').onchange();
 const b=run(w,h);assert(!b.modal.open&&!b.get('nxAuto').checked);b.get('nxReplay').onclick();assert(b.modal.open);
 b.mq.matches=true;b.mq.fire('change');assert(!b.modal.open&&b.get('nxReplay').disabled);
 b.get('rainReset').fire('click');assert(b.get('nxAuto').checked);
 const c=run(w,h,true);assert(!c.modal.open&&c.get('nxReplay').disabled&&!c.timer);
}
console.log('Intro events and canvas sizing passed');
