import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import vm from 'node:vm';
const e = await readFile(new URL('../public/enhancements.js',import.meta.url),'utf8');
const x = await readFile(new URL('../public/expansion.js',import.meta.url),'utf8');
const scriptsText = e.slice(e.indexOf('const scripts={'), e.indexOf('\nlet story'));
const additions = x.slice(x.indexOf('  scripts.lottery = {'), x.indexOf('  scripts.links = scripts.delivery;'));
const ctx = { cards:Array.from({length:7},()=>({title:'Example'})), renderStory(){},
 adaptiveLine(){throw Error('Unexpected legacy line')}, nextStoryChoice(){throw Error('Unexpected legacy progression')}, story:null };
vm.runInNewContext(`${scriptsText}; ${additions}; globalThis.stories=scripts;`,ctx);
for (const id of ['family','phishing','lottery','sms']) {
 for (let path=0;path<3**7;path++) {
  ctx.story={id,index:0,score:0,history:[],choices:[],ended:false};
  let choices=path;
  for(let step=0;step<7;step++) {
   const choice=choices%3; choices=Math.floor(choices/3);
   const incoming=ctx.adaptiveLine();
   assert.ok(incoming.length>10);
   ctx.nextStoryChoice(choice);
   const history=ctx.story.history;
   assert.equal(history.length,(step+1)*2);
   assert.equal(history[step*2].role,'agent');
   assert.equal(history[step*2].text,incoming);
   assert.equal(history[step*2+1].role,'self');
   assert.equal(history[step*2+1].text,ctx.stories[id].stages[step][2][choice][0]);
  }
  assert.equal(ctx.story.ended,true);
  assert.equal(ctx.story.choices.length,7);
 }
}
ctx.story={id:'family',index:0,score:0,history:[],choices:[],ended:false};
for(const c of [0,1,1,1])ctx.nextStoryChoice(c);
assert.match(ctx.adaptiveLine(),/Спасибо, я жду перевод/);
assert.doesNotMatch(ctx.adaptiveLine(),/Ты чего|Почему.*не веришь/);
ctx.story={id:'phishing',index:0,score:0,history:[],choices:[],ended:false};
ctx.nextStoryChoice(1);ctx.nextStoryChoice(2);
assert.match(ctx.adaptiveLine(),/Платёж называют сбором/);
ctx.story={id:'lottery',index:0,score:0,history:[],choices:[],ended:false};
ctx.nextStoryChoice(0);ctx.nextStoryChoice(2);
assert.doesNotMatch(ctx.adaptiveLine(),/Слушай|правда нужна помощь/);
console.log('All 8,748 chat paths retain incoming messages and selected replies; tester dialogue regressions passed.');
