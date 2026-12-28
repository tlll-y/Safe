// Package-free data contract check; import from Node REPL.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import vm from 'node:vm';

const root = new URL('../public/', import.meta.url);
const contentSource = await readFile(new URL('site-content.js', root), 'utf8');
const expansionSource = await readFile(new URL('expansion.js', root), 'utf8');
const enhancementSource = await readFile(new URL('enhancements.js', root), 'utf8');
const styles = await readFile(new URL('styles.css', root), 'utf8');
const html = await readFile(new URL('index.html', root), 'utf8');
const windowStub = {};
vm.runInNewContext(contentSource, { window: windowStub });
const content = windowStub.CIFRO_CONTENT;

const ids = ['phone', 'delivery', 'university', 'family', 'phishing', 'sms', 'lottery'];
assert.deepEqual(Object.keys(content.materials).sort(), [...ids].sort());
assert.equal(content.sources.length, 17);
assert.equal(content.quiz.length, 7);
for (const id of ids) {
  const material = content.materials[id];
  assert.ok(material.title && material.intro, `${id} has a title and intro`);
  for (const field of ['signs', 'actions', 'after', 'sourceIds']) assert.ok(Array.isArray(material[field]), `${id}.${field} is a list`);
  for (const sourceId of material.sourceIds) assert.ok(content.sources.some(source => source.id === sourceId), `${id} source ${sourceId} resolves`);
}
assert.match(content.materials.university.sourceNote, /собраны в каталоге/);
assert.doesNotMatch(content.materials.university.sourceNote, /ниже/);
for (const question of content.quiz) {
  assert.ok(question.title && question.question && question.explanation);
  assert.ok(question.answer >= 0 && question.answer < question.options.length);
}
for (const fragment of [
  "const aliases = { links: 'delivery', jobs: 'phishing' }",
  "const cardIds = ['phone', 'delivery', 'university', 'family', 'phishing', 'sms', 'lottery']",
  'material.sourceNote',
  'data-quiz-answer',
  "kind: 'chat'",
  "intro.textContent = 'Прочитайте сообщения и выбирайте, как ответить.'",
  "const chatResponses = {",
  "story.history.push({ role: 'agent', text: adaptiveLine() })",
  'voice-call-layout',
  'data-source-open',
  'function scenarioNavigation',
  'scenarioNavigation(story.id)',
  'sourceNote ?'
]) assert.ok(expansionSource.includes(fragment), `frontend expansion contains ${fragment}`);
assert.doesNotMatch(expansionSource, /material-sources|sourceLink\(/, 'material pages do not render a second source list');
assert.match(expansionSource, /<svg viewBox="0 0 24 24"/, 'catalogue icons use compact line SVGs');
assert.match(expansionSource, /scenario-navigation-result/, 'scenario results retain both navigation actions');
const callMarkupStart = expansionSource.indexOf('  function renderVoiceCall() {');
const callMarkupEnd = expansionSource.indexOf('\n  window.addEventListener(\'voice-training-accepted\'', callMarkupStart);
assert.ok(callMarkupStart >= 0 && callMarkupEnd > callMarkupStart, 'voice call markup is present');
const callMarkup = expansionSource.slice(callMarkupStart, callMarkupEnd);
assert.doesNotMatch(callMarkup, /ВХОДЯЩИЙ ЗВОНОК|Вам поступил звонок|info\.summary/, 'aside shows only the privacy caution and navigation');
assert.match(callMarkup, /phone-avatar"><svg/);
assert.match(callMarkup, /phone-action-icon/);
assert.match(callMarkup, /phone-status-signal/);
assert.match(expansionSource, /lottery:\s*\{[^}]*protect:/, 'the lottery scenario defines its result guidance');
assert.match(enhancementSource, /escapeStory\(schemes\[s\.id\]\.protect\)/, 'story results render the scenario guidance field');
assert.match(expansionSource, /phishing:\s*\{[^}]*protect:\s*'[^']+'/s, 'phishing results have practical safe guidance');
assert.doesNotMatch(expansionSource, /function renderPhishing|data-phish-mark|data-phish-action/,
  'the phishing story no longer uses the separate mark-and-select flow');
const phishingRenderStart = expansionSource.indexOf('  renderStory = function () {');
const phishingRenderEnd = expansionSource.indexOf('\n  function appendStoryNavigation', phishingRenderStart);
assert.ok(phishingRenderStart >= 0 && phishingRenderEnd > phishingRenderStart);
const phishingRender = expansionSource.slice(phishingRenderStart, phishingRenderEnd);
assert.match(phishingRender, /story\?\.id === 'phishing' && !story\.ended/,
  'phishing-only intro and scroll overrides run only during the active story');
assert.match(phishingRender, /messages\.scrollTop = messages\.scrollHeight/,
  'the active phishing chat scrolls its newest incoming message into view');
assert.match(phishingRender, /classList\.add\('phishing-chat-layout'\)/,
  'the active story applies only its own narrow-screen layout class');
assert.match(styles, /\.phishing-chat-layout \.phone-device\{width:min\(355px,100%\)/,
  'the phishing phone scales to the mobile content width');
assert.match(styles, /\.phishing-chat-layout \.msg\{overflow-wrap:anywhere\}/,
  'long plain-text domains cannot widen the mobile page');
assert.match(html, /styles\.css\?v=20261118-4/);
assert.match(html, /expansion\.js\?v=20261122-1/);

const phishingStart = expansionSource.indexOf('  scripts.phishing = {');
const phishingEnd = expansionSource.indexOf('\n  function catalogue()', phishingStart);
assert.ok(phishingStart >= 0 && phishingEnd > phishingStart, 'phishing chat script is present');
const phishingStory = { id: 'phishing', index: 0, history: [], choices: [], score: 0, ended: false };
const phishingContext = {
  cards: Array.from({ length: 5 }, (_, index) => ({ title: `Card ${index}` })),
  scripts: { delivery: {} },
  schemes: { links: {} },
  story: phishingStory,
  adaptiveLine: () => '', renderStory() {},
  nextStoryChoice(choiceIndex) {
    const current = phishingContext.scripts.phishing.stages[phishingStory.index];
    phishingStory.history.push({ role: 'self', text: current[2][choiceIndex][0] });
    phishingStory.index += 1;
    if (phishingStory.index === 7) phishingStory.ended = true;
  }
};
vm.runInNewContext(`${expansionSource.slice(phishingStart, phishingEnd)}; globalThis.phishing = scripts.phishing;`, phishingContext);
const phishing = phishingContext.phishing;
assert.equal(phishing.kind, 'chat');
assert.equal(phishing.stages.length, 7, 'shared chat renderer receives exactly seven turns');
for (const [index, stage] of phishing.stages.entries()) {
  assert.equal(stage.length, 3, `turn ${index + 1} includes message, lesson, and choices`);
  assert.equal(stage[2].length, 3, `turn ${index + 1} has three intent choices`);
  assert.equal(stage[2][0][1], 2, `turn ${index + 1} begins with a fully safe response`);
  assert.equal(stage[2][1][1], -2, `turn ${index + 1} includes a risky response`);
  assert.ok(stage[2][2][1] === 0 || stage[2][2][1] === 1,
    `turn ${index + 1} includes a neutral or partial clarification`);
  assert.doesNotMatch(stage[0], /<a\b|href=/i, `turn ${index + 1} contains no clickable links`);
  assert.doesNotMatch(stage[0], /\bты\b|\bтебе\b|\bтвой\b/i, `turn ${index + 1} addresses the user formally`);
}
assert.match(phishing.stages[0][0], /delivery-confirm\.invalid/);
assert.match(phishing.stages[1][0], /49 ₽.*18:00/);
assert.equal(phishing.stages[0][2][2][1], 1, 'checking the sender and order number earns partial credit');
assert.equal(phishing.stages[1][2][2][1], 0, 'a generic question remains neutral');
assert.equal(phishing.stages[2][2][2][1], 1, 'asking where to check the order earns partial credit');
assert.equal(phishing.stages[3][2][2][1], 1, 'asking which service sent the SMS earns partial credit');
assert.equal(phishing.stages[4][2][2][1], 1, 'asking where to check the official status earns partial credit');
assert.equal(phishing.stages[5][2][2][1], 0, 'asking how much time remains is neutral');
assert.equal(phishing.stages[6][2][2][1], 0, 'asking why the deadline cannot be extended is neutral');
for (let turn = 0; turn < 7; turn++) phishingContext.nextStoryChoice(turn % 3);
assert.equal(phishingStory.ended, true);
assert.equal(phishingStory.history.length, 14, 'all seven chat turns retain both incoming and chosen messages');
for (let turn = 0; turn < 7; turn++) {
  assert.equal(phishingStory.history[turn * 2].role, 'agent');
  assert.ok(phishingStory.history[turn * 2].text.endsWith(phishing.stages[turn][0]));
  assert.equal(phishingStory.history[turn * 2 + 1].role, 'self');
}

const finalRouter = expansionSource.indexOf('bindRoute = function (scroll = true)');
const initialRender = expansionSource.indexOf('bindRoute(false)', finalRouter);
assert.ok(finalRouter >= 0 && initialRender > finalRouter, 'the final router rerenders the current hash after overrides');
assert.match(expansionSource.slice(finalRouter), /page\.innerHTML = catalogue\(\)/, 'the final schemes route renders all seven cards');
assert.doesNotMatch(expansionSource.slice(finalRouter, initialRender), /originalBindRoute/, 'the final route avoids the older wrapper chain and its duplicate renders');
assert.doesNotMatch(expansionSource, /addEventListener\(['"]hashchange/, 'the app owns one hashchange handler and the expansion replaces its route function');

console.log('Expansion content and source mapping checks passed.');
