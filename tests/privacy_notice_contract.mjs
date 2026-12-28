// Package-free behavior check with a small DOM double; it makes no network calls.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import vm from 'node:vm';

const root = new URL('../public/', import.meta.url);
const [moduleSource, configSource, html, css] = await Promise.all([
  readFile(new URL('privacy-notice.js', root), 'utf8'),
  readFile(new URL('privacy-content.js', root), 'utf8'),
  readFile(new URL('index.html', root), 'utf8'),
  readFile(new URL('styles.css', root), 'utf8')
]);

class Element {
  constructor(tag, document) {
    this.tagName = tag.toUpperCase();
    this.ownerDocument = document;
    this.children = [];
    this.listeners = {};
    this.attributes = {};
    this.className = '';
    this.classList = {
      add: name => { this.className = `${this.className} ${name}`.trim(); },
      remove: name => { this.className = this.className.split(' ').filter(item => item !== name).join(' '); }
    };
    this.hidden = false;
    this.textContent = '';
    this.href = '';
    this.inert = false;
    this.parentElement = null;
  }
  append(...items) { items.forEach(item => { item.parentElement = this; this.children.push(item); }); }
  replaceChildren(...items) { this.children = []; this.append(...items); }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return this.attributes[name] ?? null; }
  removeAttribute(name) { delete this.attributes[name]; }
  addEventListener(type, callback) { (this.listeners[type] ||= []).push(callback); }
  dispatch(type, event = {}) {
    const value = { target: this, preventDefault() {}, ...event };
    (this.listeners[type] || []).forEach(callback => callback(value));
  }
  focus() { this.ownerDocument.activeElement = this; }
  get isConnected() { return Boolean(this.parentElement); }
  querySelectorAll(selector) {
    const results = [];
    const visit = node => {
      for (const child of node.children) {
        if ((selector.includes('button') && child.tagName === 'BUTTON')
          || (selector.includes('a[href]') && child.tagName === 'A' && child.href)
          || selector === 'button' && child.tagName === 'BUTTON') results.push(child);
        visit(child);
      }
    };
    visit(this);
    return results;
  }
  click() { this.dispatch('click'); }
}

const app = { inert: false, getAttribute: () => null, setAttribute() {}, removeAttribute() {} };
const footerTrigger = new Element('a', null);
footerTrigger.href = '/privacy-policy.pdf?v=20261118-1';
footerTrigger.target = '_blank';
footerTrigger.rel = 'noopener noreferrer';
footerTrigger.hidden = true;
const voiceHost = { hangupPresent: false };
const body = new Element('body', null);
body.classList = { add() {}, remove() {} };
const elements = new Map();
const document = {
  activeElement: null,
  body,
  createElement(tag) { return new Element(tag, document); },
  querySelector(selector) {
    if (selector === '#app') return app;
    if (selector === '[data-privacy-policy]') return footerTrigger;
    if (selector === '#voiceTrainingHost [data-vt="hangup"]') return voiceHost.hangupPresent ? {} : null;
    return elements.get(selector) || null;
  }
};
footerTrigger.ownerDocument = document;
body.ownerDocument = document;
const values = new Map();
const sessionStorage = {
  getItem(key) { return values.get(key) ?? null; },
  setItem(key, value) { values.set(key, String(value)); }
};
const window = {
  sessionStorage,
  addEventListener() {}
};
const context = { window, document, console };
vm.runInNewContext(configSource, context);
vm.runInNewContext(moduleSource, context);
const dialog = body.children[0];
assert.ok(dialog && !dialog.hidden, 'first visit opens the warning');
assert.equal(app.inert, true, 'background app is inert while a dialog is open');

const allButtons = () => dialog.querySelectorAll('button');
const closeButton = () => allButtons().find(button => button.className === 'privacy-notice-close');
const acceptButton = () => allButtons().find(button => button.className.includes('privacy-notice-accept'));
const pdfLink = () => dialog.querySelectorAll('a[href]')[0];
assert.equal(pdfLink().textContent, window.CIFRO_PRIVACY.detailsLabel);
assert.equal(pdfLink().href, '/privacy-policy.pdf?v=20261118-1');
assert.equal(pdfLink().target, '_blank');
assert.equal(pdfLink().rel, 'noopener noreferrer');
pdfLink().click();
assert.equal(dialog.hidden, false, 'opening the PDF leaves the notice open');
assert.equal(values.size, 0, 'opening the PDF does not acknowledge the warning');

closeButton().click();
assert.equal(dialog.hidden, true, 'dismissal closes the notice');
assert.equal(values.size, 0, 'dismissal is not stored as acknowledgement');
window.PrivacyNotice.openNotice();
assert.equal(dialog.hidden, false, 'the warning can be reopened before acknowledgement');
acceptButton().click();
assert.equal(dialog.hidden, true, 'acknowledgement closes the warning');
assert.equal(values.get('cifroPrivacyNoticeAckVersion'), window.CIFRO_PRIVACY.version);

voiceHost.hangupPresent = true;
assert.equal(footerTrigger.href, '/privacy-policy.pdf?v=20261118-1', 'footer opens the same policy PDF');
assert.equal(footerTrigger.textContent, 'Конфиденциальность ↗', 'footer retains its own label');
assert.equal(footerTrigger.target, '_blank');
footerTrigger.click();
assert.equal(dialog.hidden, true, 'footer PDF access does not open another dialog during a call');
assert.equal(app.inert, false, 'the active call remains outside a privacy modal');
assert.equal(voiceHost.hangupPresent, true, 'PDF access does not change the active call');

assert.ok(html.indexOf('privacy-content.js?v=20261118-2') < html.indexOf('privacy-notice.js?v=20261118-5'));
assert.match(html, /data-privacy-policy href="\/privacy-policy\.pdf\?v=20261118-1" target="_blank" rel="noopener noreferrer" hidden/);
assert.match(configSource, /"detailsLabel": "Подробнее об обработке данных"/);
assert.match(configSource, /"policyHref": "\/privacy-policy\.pdf"/);
assert.match(moduleSource, /target = '_blank'/);
assert.match(moduleSource, /rel = 'noopener noreferrer'/);
assert.doesNotMatch(moduleSource, /VoiceTraining|data-vt|privacy-call-status|renderDetails|openDetailsFromFooter/);
assert.match(css, /\.privacy-notice-panel\{[^}]*width:min\(600px,100%\)[^}]*max-height:80vh/);
assert.match(css, /\.privacy-notice-content\{overflow-y:auto/);
assert.match(css, /prefers-reduced-motion:reduce\)\{\.privacy-notice-panel\{animation:none\}\}/);
console.log('Privacy notice lifecycle checks passed.');
