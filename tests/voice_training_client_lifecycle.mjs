// Package-free lifecycle check; import this file from a Node REPL to run it.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import vm from 'node:vm';

class FakeElement {
  constructor() {
    this.innerHTML = '';
    this.checked = false;
    this.disabled = false;
    this.attributes = {};
    this.listeners = {};
  }

  setAttribute(name, value) {
    this.attributes[name] = value;
  }

  removeAttribute(name) {
    delete this.attributes[name];
  }

  addEventListener(name, callback) {
    this.listeners[name] = callback;
  }

  querySelector(selector) {
    if (selector === '[data-vt="hangup"]' && this.innerHTML.includes('data-vt="hangup"')) {
      return hangupButton;
    }
    return null;
  }

  replaceChildren() {
    this.innerHTML = '';
  }
}

const clientSource = await readFile(
  new URL('../public/voice-training.js', import.meta.url),
  'utf8'
);

let permissionResolve;
let permissionCalls = 0;
let stoppedTracks = 0;
let fetchCalls = 0;
let audioContextClosed = false;
const host = new FakeElement();
const hangupButton = new FakeElement();
const check = new FakeElement();
const begin = new FakeElement();
const cancelConsent = new FakeElement();
const elements = new Map([
  ['#voiceTrainingHost', host],
  ['#vtConsentCheck', check],
  ['[data-vt="consent-start"]', begin],
  ['[data-vt="consent-cancel"]', cancelConsent]
]);
const listeners = {};
const windowStub = {
  isSecureContext: true,
  MediaRecorder: class FakeRecorder {},
  AudioContext: class FakeAudioContext {
    resume() { return Promise.resolve(); }
    close() { audioContextClosed = true; return Promise.resolve(); }
  },
  addEventListener(name, callback) {
    listeners[name] = callback;
  },
  dispatchEvent(event) {
    listeners[event.type]?.(event);
  }
};
const sandbox = {
  window: windowStub,
  document: {
    querySelector(selector) { return elements.get(selector) || null; },
    querySelectorAll() { return []; }
  },
  navigator: {
    mediaDevices: {
      getUserMedia() {
        permissionCalls++;
        return new Promise(resolve => { permissionResolve = resolve; });
      }
    }
  },
  location: { hash: '#/sim/phone' },
  crypto: { randomUUID: () => 'test-request-id' },
  MediaRecorder: windowStub.MediaRecorder,
  AbortController,
  URL,
  Blob: globalThis.Blob,
  CustomEvent: class FakeCustomEvent {
    constructor(type, options = {}) { this.type = type; this.detail = options.detail; }
  },
  Uint8Array,
  Math,
  Date,
  Promise,
  setTimeout,
  clearTimeout,
  performance,
  fetch() {
    fetchCalls++;
    throw new Error('Unexpected network access in lifecycle test');
  }
};

vm.runInNewContext(clientSource, sandbox, { filename: 'voice-training.js' });
sandbox.window.VoiceTraining.showConsent();
assert.equal(permissionCalls, 0, 'microphone permission waits for explicit consent');
assert.equal(fetchCalls, 0, 'consent screen does not contact the server');

check.checked = true;
check.onchange();
assert.equal(begin.disabled, false, 'consent enables the continue button');
begin.onclick();
assert.equal(permissionCalls, 1, 'the consent gesture starts one microphone permission request');

// Hangup before connection gives an unscored, no-transcript review and cancels setup.
hangupButton.listeners.click();
assert.match(host.innerHTML, /Разговор завершён/);
assert.match(host.innerHTML, /Другие решения не оценивались/);
assert.match(host.innerHTML, /Разговор не записан/);
assert.match(host.innerHTML, /официальному номеру банка/);
assert.doesNotMatch(host.innerHTML, /Оценка:.*100/);
assert.doesNotMatch(host.innerHTML, /<ol class=\"vt-transcript/);

// A late microphone grant is released even after the user has hung up.
sandbox.location.hash = '#/schemes';
listeners.hashchange();
const stream = {
  getTracks() {
    return [{ stop() { stoppedTracks++; } }];
  }
};
permissionResolve(stream);
await new Promise(resolve => setTimeout(resolve, 0));
assert.equal(stoppedTracks, 1, 'a late microphone stream is stopped after route cancellation');
assert.equal(fetchCalls, 0, 'cancelled setup does not continue into API requests');
assert.equal(audioContextClosed, true, 'route cancellation closes the prepared audio context');

assert.equal(typeof listeners.pagehide, 'function', 'pagehide cleanup is registered');
// A full document navigation does not emit hashchange. Verify pagehide while a
// second microphone request is pending, then ensure its late grant is released.
sandbox.window.VoiceTraining.showConsent();
check.checked = true;
check.onchange();
begin.onclick();
assert.equal(permissionCalls, 2, 'a second explicit consent starts a fresh setup');
listeners.pagehide();
const lateStream = {
  getTracks() {
    return [{ stop() { stoppedTracks++; } }];
  }
};
permissionResolve(lateStream);
await new Promise(resolve => setTimeout(resolve, 0));
assert.equal(stoppedTracks, 2, 'a microphone grant after pagehide is released');
assert.equal(audioContextClosed, true, 'pagehide closes the prepared audio context');

console.log('Voice client lifecycle and pre-connection hangup checks passed.');
