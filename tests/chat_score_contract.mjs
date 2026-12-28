// Offline contract check for seven-answer scoring, per-step points, and result guidance.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import vm from 'node:vm';

const root = new URL('../public/', import.meta.url);
const [source, expansion, html, voice] = await Promise.all([
  readFile(new URL('enhancements.js', root), 'utf8'),
  readFile(new URL('expansion.js', root), 'utf8'),
  readFile(new URL('index.html', root), 'utf8'),
  readFile(new URL('voice-training.js', root), 'utf8')
]);
const helperStart = source.indexOf('function interactiveChatGrade(value)');
const helperEnd = source.indexOf('function renderStory()', helperStart);
assert.ok(helperStart >= 0 && helperEnd > helperStart, 'chat score and grade helpers are present');
const context = {};
vm.runInNewContext(`${source.slice(helperStart, helperEnd)}; globalThis.grade = interactiveChatGrade; globalThis.score = scoreInteractiveChat; globalThis.markup = interactiveChatResultMarkup;`, context);
const answers = scores => scores.map(score => ({ score }));

const fiveSafeTwoNeutral = context.score(answers([2, 2, 2, 2, 2, 0, 0]));
assert.equal(fiveSafeTwoNeutral.score, 71, 'two neutral answers still use all seven questions in the denominator');
assert.equal(fiveSafeTwoNeutral.correct, 5);
assert.equal(fiveSafeTwoNeutral.partial, 0);
assert.equal(fiveSafeTwoNeutral.answered, 7);

const screenshotSequence = context.score(answers([0, 1, 1, 1, 1, 0, 2]));
assert.equal(screenshotSequence.score, 43, 'the reviewed family sequence earns six of fourteen points');
assert.equal(screenshotSequence.correct, 1);
assert.equal(screenshotSequence.partial, 4);

const fiveSafeTwoPartial = context.score(answers([2, 2, 2, 2, 2, 1, 1]));
assert.equal(fiveSafeTwoPartial.score, 86);
assert.equal(fiveSafeTwoPartial.correct, 5);
assert.equal(fiveSafeTwoPartial.partial, 2);

assert.equal(context.score(answers(Array(7).fill(2))).score, 100);
assert.equal(context.score(answers(Array(7).fill(-2))).score, 0);
assert.equal(context.score(answers(Array(7).fill(0))).score, 0);
assert.ok(context.score(answers(Array(10).fill(2))).score <= 100);

assert.equal(context.grade(2).earned, 2);
assert.equal(context.grade(2).className, 'good');
assert.equal(context.grade(1).earned, 1);
assert.equal(context.grade(1).className, 'partial');
assert.equal(context.grade(1).color, '#bd861d');
assert.equal(context.grade(0).earned, 0);
assert.equal(context.grade(0).className, 'neutral');
assert.equal(context.grade(0).color, '#536277');
assert.equal(context.grade(-1).earned, 0);
assert.equal(context.grade(-1).className, 'danger');

const neutralMarkup = context.markup(answers(Array(7).fill(0)));
assert.match(neutralMarkup, /Оценка: <b>0 \/ 100<\/b>/);
assert.match(neutralMarkup, /Полностью безопасных ответов: 0 из 7/);
assert.doesNotMatch(neutralMarkup, /Баланс решений|Недостаточно проверенных решений/);
const partialMarkup = context.markup(answers([2, 2, 2, 2, 2, 1, 1]));
assert.match(partialMarkup, /Оценка: <b>86 \/ 100<\/b>/);
assert.match(partialMarkup, /Полностью безопасных ответов: 5 из 7/);
assert.match(partialMarkup, /Частично безопасных ответов: 2 из 7/);

assert.match(source, /isInteractiveChat\?interactiveChatResultMarkup\(s\.choices\)/,
  'interactive results use seven-answer grading');
assert.match(source, /d\.kind!=='call'/, 'calls retain their existing result branch');
const scriptStart = source.indexOf('const scripts={');
const scriptEnd = source.indexOf('\nlet story', scriptStart);
assert.ok(scriptStart >= 0 && scriptEnd > scriptStart);
const scriptsContext = {};
vm.runInNewContext(`${source.slice(scriptStart, scriptEnd)}; globalThis.stories = scripts;`, scriptsContext);
assert.equal(scriptsContext.stories.family.stages[1][2][0][1], 1);
assert.equal(scriptsContext.stories.family.stages[2][2][0][1], 2);
assert.equal(scriptsContext.stories.family.stages[4][2][0][1], 1);
assert.equal(scriptsContext.stories.sms.stages[0][2][1][1], -1);
const lotteryStart = expansion.indexOf('  scripts.lottery = {');
const lotteryEnd = expansion.indexOf('  scripts.phishing = {', lotteryStart);
const lotteryContext = { cards: Array.from({ length: 7 }, (_, index) => ({ title: `Card ${index}` })), scripts: {} };
vm.runInNewContext(`${expansion.slice(lotteryStart, lotteryEnd)}; globalThis.lottery = scripts.lottery;`, lotteryContext);
assert.equal(lotteryContext.lottery.stages[0][2][0][1], 1);
assert.equal(lotteryContext.lottery.stages[0][2][2][1], -1);
const adviceStart = source.indexOf('<h3>Что делать в жизни</h3>');
const adviceEnd = source.indexOf('<div class="actions">', adviceStart);
const adviceSection = source.slice(adviceStart, adviceEnd);
assert.ok(adviceStart >= 0 && adviceEnd > adviceStart);
assert.ok(adviceSection.indexOf('Если данные уже переданы') < adviceSection.indexOf('Прочитайте справку об этой схеме'),
  'the bold Materials reminder follows the final advice');
assert.match(source, /\['family','sms','lottery','phishing'\]/,
  'the Materials reminder is limited to the four chat stories');
assert.match(source, /grade\.earned===null[^}]*grade\.earned\}\/2/,
  'every chat timeline decision displays its points earned out of two');
assert.match(source, /d\.kind==='call'\?\{className:c\.score>0\?'good':'danger'/,
  'call chronology retains its previous labels');
assert.match(expansion, /scenario-navigation-result/, 'results provide the Materials button');
assert.match(expansion, /const percentage = Math\.max\(0, Math\.min\(100, Math\.round\(correct \/ questions\.length \* 100\)\)\)/,
  'the seven-question drop quiz displays a bounded percentage score');
assert.match(expansion, /Оценка: <b>\$\{percentage\} \/ 100<\/b>\. Правильных ответов:/,
  'drop quiz results show percentage and correct-answer count');
assert.match(voice, /Оценка по проверенным ответам:/,
  'voice review labels its score as applying to checked answers');
assert.match(voice, /Проверено тем: \$\{assessed\} из \$\{total\}/,
  'voice review describes topic coverage directly');
assert.match(html, /enhancements\.js\?v=20261121-1/);
assert.match(html, /expansion\.js\?v=20261122-1/);
assert.match(html, /voice-training\.js\?v=20261122-1/);
console.log('Seven-answer chat score checks passed.');
