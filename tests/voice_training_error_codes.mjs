// Package-free client/server contract check; import from a Node REPL.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import vm from 'node:vm';

const source = await readFile(new URL('../public/voice-training.js', import.meta.url), 'utf8');
const start = source.indexOf('  const SAFE_ERROR_CODES = new Set(');
const end = source.indexOf('\n  function fail(error, session)', start);
assert.ok(start >= 0 && end > start, 'known errors and safe user messages are defined');
const context = {};
vm.runInNewContext(`${source.slice(start, end)}\nglobalThis.codes = SAFE_ERROR_CODES; globalThis.messages = ERROR_TEXT;`, context);

for (const code of [
  'TRAINING_CONFIG', 'TRAINING_BUSY', 'VOICE_PROVIDER', 'VOICE_CAPACITY',
  'VOICE_NETWORK', 'VOICE_TIMEOUT', 'TURN_IN_PROGRESS', 'CALL_FINISHED'
]) {
  assert.ok(context.codes.has(code), `${code} is allowlisted without exposing response bodies`);
  assert.ok(context.messages[code], `${code} has a readable user message`);
  assert.doesNotMatch(context.messages[code], /\b(?:http|Traceback|Exception|API key)\b/i);
}
assert.match(context.messages.TRAINING_CONFIG, /ошибку конфигурации/);
assert.match(source, /JSON\.stringify\(\{ scenario: session\.scenario \}\)/, 'the selected scenario reaches the start API');
assert.match(source, /speech: \(\) => speak\(session, session\.turnId\)/, 'a speech retry keeps the same turn ID');
assert.match(source, /turn: \(\) => turn\(session\)/, 'a turn retry uses its saved transcript and request ID');

console.log('Voice scenario and safe error mapping checks passed.');
