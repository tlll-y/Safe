// Package-free regression check; import this file from a Node REPL to run it.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import vm from 'node:vm';
import { Blob } from 'node:buffer';

class Element {
  constructor() {
    this.innerHTML = '';
    this.checked = false;
    this.disabled = false;
    this.listeners = {};
  }

  addEventListener(name, callback) {
    this.listeners[name] = callback;
  }

  setAttribute() {}
  removeAttribute() {}
  replaceChildren() { this.innerHTML = ''; }
  querySelector() { return null; }
}

const source = await readFile(
  new URL('../public/voice-training.js', import.meta.url),
  'utf8'
);
const host = new Element();
const check = new Element();
const begin = new Element();
const cancel = new Element();
const retry = new Element();
const elements = new Map([
  ['#voiceTrainingHost', host],
  ['#vtConsentCheck', check],
  ['[data-vt="consent-start"]', begin],
  ['[data-vt="consent-cancel"]', cancel]
]);

let mediaCalls = 0;
let transcribeCalls = 0;
let turnCalls = 0;
let requestId = 0;
let now = 0;
const transcriptRequestIds = [];

class Recorder {
  static isTypeSupported() { return false; }
  constructor(stream) {
    this.stream = stream;
    this.state = 'inactive';
    this.mimeType = 'audio/webm';
  }
  start() { this.state = 'recording'; }
  stop() {
    if (this.state === 'inactive') return;
    this.state = 'inactive';
    this.ondataavailable?.({ data: new Blob(['x'.repeat(500)]) });
    this.onstop?.();
  }
}

class AudioContextStub {
  destination = {};
  resume() { return Promise.resolve(); }
  close() { return Promise.resolve(); }
  decodeAudioData() { return Promise.resolve({}); }
  createBufferSource() {
    return {
      connect() {},
      start() { queueMicrotask(() => this.onended?.()); },
      stop() {}
    };
  }
  createMediaStreamSource() { return { connect() {}, disconnect() {} }; }
  createAnalyser() {
    let samples = 0;
    return {
      fftSize: 0,
      getByteTimeDomainData(array) {
        array.fill(samples++ < 4 ? 140 : 128);
      }
    };
  }
}

const realSetTimeout = setTimeout;
const timers = (callback, delay = 0) => {
  if (delay === 50 || delay === 0) {
    callback();
    return 1;
  }
  return realSetTimeout(callback, delay);
};

const windowStub = {
  isSecureContext: true,
  MediaRecorder: Recorder,
  AudioContext: AudioContextStub,
  addEventListener() {},
  dispatchEvent() {}
};
const sandbox = {
  window: windowStub,
  document: {
    querySelector(selector) {
      if (selector === '#voiceTrainingHost [data-vt="retry"]') {
        return host.innerHTML.includes('data-vt="retry"') ? retry : null;
      }
      return elements.get(selector) || null;
    },
    querySelectorAll() { return []; }
  },
  navigator: {
    mediaDevices: {
      getUserMedia() {
        mediaCalls++;
        return Promise.resolve({ getTracks: () => [{ stop() {} }], getAudioTracks: () => [{ enabled: true, stop() {} }] });
      }
    }
  },
  location: { hash: '#/sim/phone' },
  crypto: { randomUUID: () => `request-${++requestId}` },
  MediaRecorder: Recorder,
  AbortController,
  Blob,
  CustomEvent: class FakeCustomEvent {
    constructor(type, options = {}) { this.type = type; this.detail = options.detail; }
  },
  URL,
  Uint8Array,
  Math,
  Date,
  Promise,
  queueMicrotask,
  performance: { now: () => (now += 50) },
  setTimeout: timers,
  clearTimeout,
  fetch: async (url, options = {}) => {
    if (url.endsWith('/status')) {
      return { ok: true, json: async () => ({ configured: true, tts_configured: true, stt_model: 'whisper-large-v3' }) };
    }
    if (url.endsWith('/start')) {
      return { ok: true, json: async () => ({ call_id: 'call-1', turn_id: 'turn-1' }) };
    }
    if (url.endsWith('/speech')) {
      return { ok: true, blob: async () => new Blob(['audio']) };
    }
    if (url.endsWith('/transcribe')) {
      transcribeCalls++;
      transcriptRequestIds.push(options.headers['X-Request-ID']);
      return { ok: false, status: 422, json: async () => ({ detail: { code: 'VOICE_NOT_UNDERSTOOD' } }) };
    }
    if (url.endsWith('/turn')) turnCalls++;
    throw Error(`Unexpected endpoint ${url}`);
  }
};

vm.runInNewContext(source, sandbox, { filename: 'voice-training.js' });
sandbox.window.VoiceTraining.showConsent();
check.checked = true;
check.onchange();
begin.onclick();

for (let i = 0; i < 100; i++) await Promise.resolve();
assert.match(host.innerHTML, /Не удалось разобрать русскую речь/);
assert.equal(transcribeCalls, 1);
assert.equal(turnCalls, 0, 'unrecognized speech is not sent for scoring');
assert.match(host.innerHTML, /data-vt="retry"/);

retry.listeners.click();
for (let i = 0; i < 100; i++) await Promise.resolve();
assert.equal(mediaCalls, 3, 'retry captures fresh audio after preflight and first recording');
assert.equal(transcribeCalls, 2, 'fresh recording is transcribed once');
assert.notEqual(transcriptRequestIds[0], transcriptRequestIds[1], 'fresh audio uses a fresh request id');
assert.equal(turnCalls, 0, 'neither rejected recording is scored');
assert.match(host.innerHTML, /Можно повторить ещё 1 раз/);

console.log('Wrong-language retry checks passed.');
