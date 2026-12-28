import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import vm from 'node:vm';
const source=await readFile(new URL('../public/expansion.js',import.meta.url),'utf8');
const start=source.indexOf('  const originalRenderStory = renderStory;');
const end=source.indexOf('\n  function appendStoryNavigation',start);
for(const id of ['family','sms','phishing','lottery']){
 let messages={scrollTop:520,scrollHeight:1100};const scrolls=[];
 const ctx={story:{id,index:3,ended:false},callInfo:{},chatResponses:{[id]:[]},appendStoryNavigation(){},
 page:{querySelector:q=>q==='#storyMessages'?messages:q==='.sim-layout'?{classList:{add(){}}}:null},
 window:{scrollY:740,scrollTo:opts=>scrolls.push(opts)},
 renderStory(){messages={scrollTop:0,scrollHeight:1450}}};
 vm.runInNewContext(source.slice(start,end),ctx);
 ctx.renderStory();
 assert.equal(messages.scrollTop,1450,`${id}: newest reply is visible after DOM replacement`);
 assert.equal(scrolls.at(-1).top,740,`${id}: document position is preserved`);
 ctx.story.ended=true;messages=null;scrolls.length=0;
 ctx.renderStory();assert.equal(scrolls.length,0,'results do not restore an obsolete chat position');
}
console.log('All four chats follow the newest reply and preserve page position.');
