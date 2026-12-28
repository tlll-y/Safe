import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import vm from 'node:vm';
const source=await readFile(new URL('../public/voice-training.js',import.meta.url),'utf8');
let now=0,seq=0,stops=0,closed=0,fetches=0,paused=0,sourceStopped=0,revoked=0;
const timers=new Map(),listeners={},host={innerHTML:'',querySelector:()=>null};
class Recorder {
 static isTypeSupported(){return true}
 constructor(){this.state='inactive';this.mimeType='audio/webm'}
 start(){this.state='recording'}
 stop(){this.state='inactive';this.onstop?.()}
}
const ctx={window:{addEventListener:(n,f)=>listeners[n]=f},document:{querySelector:()=>host,querySelectorAll:()=>[]},
 navigator:{mediaDevices:{getUserMedia:async()=>({getTracks:()=>[{stop(){stops++}}],getAudioTracks:()=>[{enabled:true}]})}},
 MediaRecorder:Recorder,location:{hash:'#/sim/delivery'},crypto:{randomUUID:()=> 'test'},
 Uint8Array,Blob,AbortController,Math,Date,performance:{now:()=>now},
 URL:{revokeObjectURL(){revoked++}},setTimeout:f=>{timers.set(++seq,f);return seq},clearTimeout:i=>timers.delete(i),
 fetch(){fetches++;throw Error('Quiet microphone must not send requests')}};
vm.runInNewContext(source.replace('window.VoiceTraining = {',`window.captureTest = {record, activate(s){s.gen=generation;active=s}}; window.VoiceTraining = {`),ctx);
const s={controller:new AbortController(),captureSequence:0,silenceUsed:true,ctx:{
 createMediaStreamSource:()=>({connect(){},disconnect(){}}),
 createAnalyser:()=>({fftSize:1024,getByteTimeDomainData(a){a.fill(128)}}),close(){closed++}
}};
ctx.window.captureTest.activate(s);
const capture=ctx.window.captureTest.record(s);
const flush=async()=>{for(let i=0;i<8;i++)await Promise.resolve()};await flush();
async function advance(ms){const end=now+ms;while(now<end){now+=50;const tasks=[...timers.values()];timers.clear();for(const task of tasks)task();await flush()}}
await advance(13000);
assert.equal(s.rec.state,'recording','after one silence reminder, quiet listening continues beyond 12 seconds');
assert.equal(fetches,0);assert.doesNotMatch(host.innerHTML,/Повторить|не расслышали/);
await advance(33000);
assert.ok(stops>=1,'a 45-second empty capture releases its microphone');
assert.equal(s.rec.state,'recording','a fresh quiet capture starts automatically');
assert.equal(fetches,0,'empty audio is never sent to recognition repeatedly');
s.audio={pause(){paused++},removeAttribute(){},load(){}};
s.source={stop(){sourceStopped++}};s.objectUrl='blob:fake';
const lastRecorder=s.rec;
listeners.pagehide();await capture;
assert.equal(s.controller.signal.aborted,true);
assert.equal(paused,1);assert.equal(sourceStopped,1);assert.equal(revoked,1);
assert.equal(closed,1);assert.equal(s.stream,null);assert.equal(lastRecorder.state,'inactive');assert.equal(s.rec,null);
assert.equal(timers.size,0,'navigation stops recording timers');
console.log('Quiet listening resumes without retry prompts; navigation releases recording, audio and timers.');
