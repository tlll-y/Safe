// Exercise the complete quiet-input -> server reminder -> audible playback chain.
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import vm from 'node:vm';
const source=await readFile(new URL('../public/voice-training.js',import.meta.url),'utf8');
async function scenario(mode){
 let now=0,seq=0,sample=0,nudges=0,played=0,transcriptions=0,turns=0;
 const timers=new Map(),host={innerHTML:'',querySelector:()=>null},listeners={};
 class Recorder {
  static isTypeSupported(){return true}
  constructor(){this.state='inactive';this.mimeType='audio/webm'}
  start(){this.state='recording'}
  stop(){if(this.state==='inactive')return;this.state='inactive';this.ondataavailable?.({data:new Blob(['x'.repeat(500)])});this.onstop?.()}
 }
 const session={controller:new AbortController(),captureSequence:0,silenceUsed:false,callId:'fictional',retries:{},ctx:{
  createMediaStreamSource:()=>({connect(){},disconnect(){}}),
  createAnalyser:()=>({fftSize:1024,getByteTimeDomainData(a){
   const loud=mode==='click' ? sample===10 : mode==='empty-stt' && sample<6;
   a.fill(loud?140:128);sample++;
  }}),decodeAudioData:async()=>({}),destination:{},close(){},
  createBufferSource(){return {connect(){},stop(){},start(){played++;queueMicrotask(()=>this.onended?.())}}}
 }};
 const ctx={window:{addEventListener:(n,f)=>listeners[n]=f},document:{querySelector:()=>host,querySelectorAll:()=>[]},
 navigator:{mediaDevices:{getUserMedia:async()=>({getTracks:()=>[{stop(){}}],getAudioTracks:()=>[{enabled:true}]})}},
 MediaRecorder:Recorder,location:{hash:'#/sim/phone'},crypto:{randomUUID:()=>`fake-${++seq}`},Uint8Array,Blob,AbortController,Math,Date,performance:{now:()=>now},
 setTimeout:(f,delay)=>{const id=++seq;timers.set(id,{f,due:now+delay});return id},clearTimeout:id=>timers.delete(id),
 fetch:async url=>{
  if(url.endsWith('/silence')){nudges++;return {ok:true,json:async()=>({turn_id:1,reply:'Вы меня слышите?'})}}
  if(url.endsWith('/speech'))return {ok:true,blob:async()=>new Blob(['fake-reminder-audio'])};
  if(url.endsWith('/transcribe')){transcriptions++;return {ok:false,status:422,json:async()=>({detail:{code:'VOICE_NO_SPEECH'}})}}
  if(url.endsWith('/turn'))turns++;
  throw Error(`Unexpected API request: ${url}`);
 }};
 vm.runInNewContext(source.replace('window.VoiceTraining = {',`window.captureTest = {record, activate(s){s.gen=generation;active=s}};window.VoiceTraining = {`),ctx);
 ctx.window.captureTest.activate(session);
 const recording=ctx.window.captureTest.record(session);
 const flush=async()=>{for(let i=0;i<30;i++)await Promise.resolve()};await flush();
 async function advance(ms){const end=now+ms;while(now<end){now+=50;for(const [id,t] of [...timers])if(t.due<=now){timers.delete(id);t.f()}await flush()}}
 await advance(13500);
 assert.equal(nudges,1,`${mode}: the first pause requests one reminder`);
 assert.equal(played,1,`${mode}: the reminder is actually played, not only rendered as text`);
 assert.equal(transcriptions,mode==='empty-stt'?1:0);
 assert.equal(turns,0,'no silent input is assessed by the dialogue model');
 assert.equal(session.rec.state,'recording','listening resumes automatically after reminder playback');
 assert.doesNotMatch(host.innerHTML,/data-vt="retry"/);
 await advance(48000);
 assert.equal(nudges,1,'continued silence does not loop API requests or reminders');
 assert.equal(played,1);
 assert.doesNotMatch(host.innerHTML,/data-vt="retry"/);
 ctx.window.VoiceTraining.cancel();await recording;
 assert.equal(timers.size,0);
}
for(const mode of ['quiet','click','empty-stt'])await scenario(mode);
console.log('Silence, a short noise click and empty STT all play one reminder and keep listening.');
