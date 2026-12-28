// Package-free renderer check; it evaluates only the pure review function in a VM.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import vm from 'node:vm';

const source = await readFile(
  new URL('../public/voice-training.js', import.meta.url),
  'utf8'
);
const styles = await readFile(new URL('../public/styles.css', import.meta.url), 'utf8');
const start = source.indexOf('  function review(result) {');
const end = source.indexOf('\n  const ERROR_TEXT =', start);
assert.ok(start >= 0 && end > start, 'review renderer is present');
assert.match(styles, /\.sim-layout\.vt-review-mode\.voice-call-layout\{[^}]*max-width:1190px[^}]*margin:0 auto/,
  'review resets the incoming-call offset and expands to the shell width');
assert.match(styles, /\.vt-review-layout\{[^}]*grid-template-columns:minmax\(0,1\.05fr\) minmax\(0,\.95fr\)/,
  'desktop review keeps summary and transcript in two columns');
assert.match(styles, /@media\(max-width:700px\)\{\.vt-review-layout\{grid-template-columns:1fr\}/,
  'mobile review stacks summary and transcript');
assert.match(styles, /@media\(max-width:700px\)\{\.vt-review-layout\{grid-template-columns:minmax\(0,1fr\)\}\}/,
  'the final mobile override wins over the desktop review grid');

const scrollCalls = [];
const host = {
  innerHTML: '',
  scrollIntoView(options) { scrollCalls.push(options); }
};
const context = {
  host,
  window: {},
  $: selector => selector === '#voiceTrainingHost' ? host : null,
  scenarioNavigation: () => '<nav class="scenario-navigation"><a>Материалы</a><a>К другим историям</a></nav>',
  safe: value => String(value ?? '').replace(/[&<>"']/g, char => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;'
  })[char])
};
vm.runInNewContext(`${source.slice(start, end)}; globalThis.renderReview = review;`, context);

context.renderReview({
  conversation_not_recorded: false,
  transcript: [{ role: 'user', text: '<secret>' }],
  review: {
    score_applicable: false,
    score: 0,
    coverage: { assessed: 0, total: 8 },
    strengths: ['Хорошо, что вы завершили подозрительный звонок.'],
    improvements: [],
    advice: ['Если сомневаетесь, самостоятельно позвоните в банк по официальному номеру.'],
    decisions: [{
      topic: 'Завершение звонка',
      title: 'Завершение звонка',
      outcome: 'safe',
      answer: 'Завершить звонок',
      explanation: 'Проверить сведения через официальный канал.',
      advice: 'Если сомневаетесь, самостоятельно позвоните в банк по официальному номеру.'
    }]
  }
});

assert.match(host.innerHTML, /Хорошо, что вы завершили подозрительный звонок/);
assert.match(host.innerHTML, /самостоятельно позвоните в банк по официальному номеру/);
assert.match(host.innerHTML, /Проверено тем: 0 из 8/);
assert.match(host.innerHTML, /Другие решения не оценивались/);
assert.doesNotMatch(host.innerHTML, /Оценка:|0 \/ 100/);
assert.equal((host.innerHTML.match(/Хорошо, что вы завершили подозрительный звонок/g) || []).length, 1);
assert.match(host.innerHTML, /&lt;secret&gt;/, 'transcript text is escaped');
assert.match(host.innerHTML, /Материалы/);
assert.match(host.innerHTML, /К другим историям/);
assert.equal(scrollCalls[0]?.block, 'start');
assert.equal(scrollCalls[0]?.behavior, 'smooth');

host.innerHTML = '';
delete host.scrollIntoView;
context.renderReview({
  conversation_not_recorded: true,
  transcript: [],
  review: {
    score_applicable: false,
    coverage: { assessed: 0, total: 0 },
    strengths: ['Вы можете не отвечать незнакомому собеседнику. Это безопасное решение.'],
    advice: ['Если звонок вызвал сомнение, завершите его и проверьте сведения по официальному номеру банка.']
  }
});
assert.match(host.innerHTML, /Вы можете не отвечать незнакомому собеседнику\. Это безопасное решение\./);
assert.doesNotMatch(host.innerHTML, /Охват оценки: 0 из 0|Оценка:|0 \/ 100/);
assert.match(host.innerHTML, /Разговор не записан/);

host.innerHTML = '';
context.renderReview({
  conversation_not_recorded: false,
  transcript: [{ role: 'user', text: 'Я проверю через приложение' }],
  review: {
    score_applicable: true,
    score: 75,
    coverage: { assessed: 3, total: 5 },
    strengths: ['Вы решили проверить информацию независимо.'],
    improvements: [],
    advice: ['Самостоятельно откройте официальное приложение банка.']
  }
});
assert.match(host.innerHTML, /Оценка по проверенным ответам: <b>75 \/ 100<\/b>/);
assert.match(host.innerHTML, /Проверено тем: 3 из 5/);
assert.doesNotMatch(host.innerHTML, /Охват оценки/);

console.log('Unassessed review contract checks passed.');
