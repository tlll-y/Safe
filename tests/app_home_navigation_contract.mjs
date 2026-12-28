import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

const appSource = await readFile(new URL('../public/app.js', import.meta.url), 'utf8');
assert.match(appSource, /href="#\/schemes">Изучить схемы/, 'the hero CTA navigates through the app router');
assert.doesNotMatch(appSource, /href="#directions">Изучить схемы/, 'the hero CTA does not trigger a router rerender via a plain anchor');
assert.match(appSource, /route==='schemes'\)page\.innerHTML=schemeList\(\)/, 'the schemes route renders the destination page');

console.log('Home CTA navigation contract checks passed.');
