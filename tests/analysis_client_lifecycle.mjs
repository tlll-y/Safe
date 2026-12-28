import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import vm from 'node:vm';
const source=await readFile(new URL('../public/app.js',import.meta.url),'utf8');
const fn=source.slice(source.indexOf('async function setupAnalyze(){'),source.indexOf('\nconst proposals='));
function harness(){
 const nodes=new Map();
 for(const id of ['chatForm','chatInput','sendBtn','retryTurn','newSituation','chatNotice','modeLabel','messages'])
  nodes.set(id,{value:'',disabled:false,hidden:false,textContent:'',children:[],focus(){},appendChild(n){this.children.push(n)},replaceChildren(){this.children=[]}});
 const listeners={},timers=new Map(),calls=[];let seq=0;
 const ctx={document:{getElementById:id=>nodes.get(id),createElement:()=>({}),querySelectorAll:()=>[]},window:{addEventListener:(n,f)=>listeners[n]=f},crypto:{randomUUID:()=> 'fictional-request-id'},AbortController,
 setTimeout:f=>{timers.set(++seq,f);return seq},clearTimeout:id=>timers.delete(id),
 fetch(url,opts){let resolve,reject;const p=new Promise((a,b)=>{resolve=a;reject=b});opts.signal?.addEventListener('abort',()=>reject(Object.assign(Error('aborted'),{name:'AbortError'})));calls.push({url,opts,resolve,reject});return p}};
 vm.runInNewContext(fn+';globalThis.start=setupAnalyze',ctx);
 return {ctx,nodes,listeners,timers,calls};
}
const flush=async()=>{for(let i=0;i<8;i++)await Promise.resolve()};
const h=harness();const started=h.ctx.start();
h.nodes.get('chatInput').value='Предлагают переводить чужие деньги за процент.';
h.nodes.get('chatForm').onsubmit({preventDefault(){}});
assert.equal(h.calls[1].url,'/api/analyze');
const firstBody=h.calls[1].opts.body;
// A slow status response must never enable Send while analysis is pending.
h.calls[0].resolve({ok:true,json:async()=>({limits:{message_chars:3500},questions_asked:0,final:false})});
await started;
assert.equal(h.nodes.get('sendBtn').disabled,true);
assert.match(h.nodes.get('chatNotice').textContent,/Анализируем/);
// Timeout provides a retry, without generating a fresh billable request identity.
[...h.timers.values()][0]();await flush();
assert.equal(h.nodes.get('retryTurn').hidden,false);
assert.match(h.nodes.get('chatNotice').textContent,/Время ожидания/);
h.nodes.get('retryTurn').onclick();
assert.equal(h.calls[2].opts.body,firstBody);
h.listeners.hashchange();await flush();
assert.equal(h.calls[2].opts.signal.aborted,true);
// Late replies must not write into a new situation or route.
const before=h.nodes.get('messages').children.length;
h.calls[2].resolve({ok:true,json:async()=>({final:true,result:{}})});await flush();
assert.equal(h.nodes.get('messages').children.length,before);
const r=harness();const init=r.ctx.start();
r.calls[0].resolve({ok:true,json:async()=>({limits:{message_chars:3500},questions_asked:0,final:false})});await init;
r.nodes.get('newSituation').onclick();assert.equal(r.nodes.get('sendBtn').disabled,true);
r.listeners.pagehide();await flush();assert.equal(r.calls[1].opts.signal.aborted,true);
console.log('Analysis timeout, retry identity, delayed status and navigation cancellation checks passed.');
