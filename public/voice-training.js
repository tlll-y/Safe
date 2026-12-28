/* Optional server-powered voice practice for the bank phone scenario. */
(() => {
  'use strict';

  const API = '/api/training';
  const REQUEST_MS = 45_000;
  const MAX_MS = 45_000;
  const IDLE_MS = 12_000;
  const MAX_BYTES = 8 * 1024 * 1024;
  const SILENCE_MS = 1_800;
  const MAX_RETRIES = 2;
  const SAFE_ERROR_CODES = new Set([
    'VOICE_NOT_UNDERSTOOD',
    'VOICE_NO_SPEECH',
    'VOICE_RESPONSE',
    'VOICE_TIMEOUT',
    'VOICE_RETRY_LIMIT',
    'VOICE_BUDGET_LIMIT',
    'VOICE_SERVICE_UNAVAILABLE',
    'VOICE_STT_UNAVAILABLE',
    'VOICE_TTS_UNAVAILABLE',
    'VOICE_PROVIDER',
    'VOICE_CAPACITY',
    'VOICE_RATE_LIMIT',
    'VOICE_SILENCE_LIMIT',
    'VOICE_BUDGET_UNAVAILABLE',
    'VOICE_NOT_CONFIGURED',
    'VOICE_CONFIG',
    'VOICE_NETWORK',
    'VOICE_UNAVAILABLE',
    'VOICE_INPUT',
    'TRAINING_BUSY',
    'TRAINING_CONFIG',
    'TRAINING_NETWORK',
    'TRAINING_PROVIDER',
    'TRAINING_UNAVAILABLE',
    'TRAINING_FINISHED',
    'TRAINING_LIMIT',
    'TRAINING_INPUT',
    'TRAINING_INVALID',
    'TRAINING_SCENARIO',
    'TRAINING_TOPIC',
    'CALL_FINISHED',
    'CALL_NOT_FOUND',
    'TURN_IN_PROGRESS',
    'STALE_TURN',
    'INVALID_REQUEST',
    'REQUEST_ID_CONFLICT'
  ]);

  let generation = 0;
  let active = null;
  let finishController = null;
  let setupRetries = 0;
  let consentScenario = 'bank';

  const $ = selector => document.querySelector(selector);
  const uuid = () => crypto.randomUUID
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  const safe = value => String(value ?? '').replace(/[&<>"']/g, char => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;'
  })[char]);
  const isCurrent = session => active === session && session.gen === generation;

  function stopMedia(session) {
    if (session.timer) clearTimeout(session.timer);
    if (session.raf) clearTimeout(session.raf);

    if (session.rec && session.rec.state !== 'inactive') {
      try {
        session.rec.stop();
      } catch {}
    }

    session.stream?.getTracks().forEach(track => track.stop());
    session.stream = null;

    if (session.source) {
      try {
        session.source.stop();
      } catch {}
    }
    session.source = null;

    if (session.input) {
      try {
        session.input.disconnect();
      } catch {}
    }
    session.input = null;

    if (session.audio) {
      session.audio.pause();
      session.audio.removeAttribute('src');
      session.audio.load();
      session.audio = null;
    }

    if (session.objectUrl) {
      URL.revokeObjectURL(session.objectUrl);
      session.objectUrl = null;
    }
  }

  function dispose(session) {
    if (!session) return;
    session.controller?.abort();
    session.captureSequence++;
    stopMedia(session);
    try {
      session.ctx?.close();
    } catch {}
    session.ctx = null;
  }

  function cancel() {
    generation++;
    const session = active;
    active = null;
    dispose(session);
    finishController?.abort();
    finishController = null;
  }

  function render(status, buttons = '', session = null) {
    const host = $('#voiceTrainingHost');
    if (!host || (session && !isCurrent(session))) return;

    host.innerHTML = `
      <div class="vt-status" role="status" aria-live="polite">${safe(status)}</div>
      <div class="vt-controls">${buttons}</div>`;
  }

  function controls(includeMute = false) {
    const mute = includeMute
      ? '<button type="button" data-vt="mute" aria-pressed="false">Выключить микрофон</button>'
      : '';
    return `${mute}<button type="button" class="vt-hangup" data-vt="hangup">Завершить разговор</button>`;
  }

  async function call(session, path, options = {}, kind = 'json', independent = false, overrideController = null) {
    const controller = overrideController || new AbortController();
    const parent = independent ? null : session.controller;
    const relayAbort = () => controller.abort();
    let timer;

    parent?.signal.addEventListener('abort', relayAbort, { once: true });
    const request = (async () => {
      const response = await fetch(`${API}${path}`, {
        credentials: 'same-origin',
        ...options,
        signal: controller.signal
      });
      if (!response.ok) {
        let code = '';
        try {
          const body = await response.json();
          code = body?.detail?.code || body?.code || '';
        } catch {}
        throw Error(SAFE_ERROR_CODES.has(code) ? code : `service-${response.status}`);
      }
      return kind === 'blob' ? response.blob() : response.json();
    })();

    try {
      return await Promise.race([
        request,
        new Promise((_, reject) => {
          timer = setTimeout(() => {
            controller.abort();
            reject(Error('timeout'));
          }, REQUEST_MS);
        })
      ]);
    } finally {
      clearTimeout(timer);
      parent?.signal.removeEventListener('abort', relayAbort);
    }
  }

  function isVoiceRoute(hash = location.hash) {
    return /^#\/sim\/(phone|delivery|university|links)$/.test(hash);
  }

  function bind(session) {
    const host = $('#voiceTrainingHost');
    const hangup = host?.querySelector('[data-vt="hangup"]');
    const mute = host?.querySelector('[data-vt="mute"]');

    hangup?.addEventListener('click', () => {
      if (session.callId) finish(session);
      else {
        cancel();
        endWithoutConnection(session.scenario);
      }
    });

    mute?.addEventListener('click', event => {
      const tracks = session.stream?.getAudioTracks() || [];
      tracks.forEach(track => {
        track.enabled = !track.enabled;
      });
      const muted = tracks.length > 0 && !tracks[0].enabled;
      event.currentTarget.setAttribute('aria-pressed', String(muted));
      event.currentTarget.textContent = muted
        ? 'Включить микрофон'
        : 'Выключить микрофон';
    });
  }

  function officialContactAdvice(scenario) {
    if (scenario === 'delivery') {
      return 'Если звонок вызвал сомнение, завершите его и проверьте заказ в официальном приложении службы доставки.';
    }
    if (scenario === 'university') {
      return 'Если звонок вызвал сомнение, завершите его и свяжитесь с вузом по контактам с официального сайта.';
    }
    return 'Если звонок вызвал сомнение, завершите его и проверьте сведения по официальному номеру банка.';
  }

  function endWithoutConnection(scenario = 'bank') {
    const normalized = ({ phone: 'bank', links: 'delivery' })[scenario] || scenario;
    review({
      scenario: normalized,
      conversation_not_recorded: true,
      transcript: [],
      review: {
        score_applicable: false,
        coverage: { assessed: 0, total: 0 },
        limitations: 'Соединение не было установлено. Разговор и ответы не записаны.',
        strengths: ['Вы можете не отвечать незнакомому собеседнику. Это безопасное решение.'],
        advice: [officialContactAdvice(normalized)]
      }
    });
  }

  function mimeType() {
    return [
      'audio/webm;codecs=opus',
      'audio/mp4',
      'audio/ogg;codecs=opus',
      'audio/webm',
      'audio/wav'
    ].find(type => MediaRecorder.isTypeSupported?.(type)) || '';
  }

  async function speak(session, turnId) {
    if (!isCurrent(session)) return;
    session.phase = 'speech';
    session.turnId = turnId;
    render('Слушайте собеседника…', controls(), session);
    bind(session);

    try {
      const blob = await call(
        session,
        `/${encodeURIComponent(session.callId)}/speech`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ turn_id: turnId })
        },
        'blob'
      );
      if (blob.size > MAX_BYTES) throw Error('large');

      const buffer = await session.ctx.decodeAudioData(await blob.arrayBuffer());
      if (!isCurrent(session)) return;

      delete session.retries.speech;
      const source = session.ctx.createBufferSource();
      source.buffer = buffer;
      source.connect(session.ctx.destination);
      session.source = source;
      source.onended = () => {
        session.source = null;
        if (isCurrent(session)) record(session).catch(error => fail(error, session));
      };
      source.start();
    } catch (error) {
      fail(error, session);
    }
  }

  async function record(session) {
    if (!isCurrent(session)) return;

    session.phase = 'capture';
    const captureSequence = ++session.captureSequence;
    try {
      session.stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true
        }
      });
    } catch {
      throw Error('microphone');
    }

    if (!isCurrent(session) || captureSequence !== session.captureSequence) {
      stopMedia(session);
      return;
    }

    let recorder;
    try {
      const type = mimeType();
      recorder = new MediaRecorder(session.stream, type ? { mimeType: type } : undefined);
    } catch {
      throw Error('codec');
    }

    session.rec = recorder;
    const chunks = [];
    let size = 0;
    let quiet = 0;
    let idle = 0;
    let voiceDetected = false;
    let voicedRun = 0;
    const startedAt = performance.now();
    const input = session.ctx.createMediaStreamSource(session.stream);
    const analyser = session.ctx.createAnalyser();
    analyser.fftSize = 1024;
    input.connect(analyser);
    session.input = input;
    const samples = new Uint8Array(analyser.fftSize);

    render(session.silenceUsed ? 'Слушаю вас…' : 'Говорите. Запись завершится после паузы.', controls(true), session);
    bind(session);

    recorder.ondataavailable = event => {
      if (!isCurrent(session) || captureSequence !== session.captureSequence) return;
      if (!event.data?.size) return;

      size += event.data.size;
      if (size > MAX_BYTES) {
        session.phase = 'capture-too-large';
        recorder.stop();
        return;
      }
      chunks.push(event.data);
    };

    const stopped = new Promise((resolve, reject) => {
      recorder.onerror = () => reject(Error('recording'));
      recorder.onstop = () => resolve(new Blob(chunks, {
        type: recorder.mimeType || 'audio/webm'
      }));
    });

    recorder.start(300);
    const sample = () => {
      if (!isCurrent(session) || captureSequence !== session.captureSequence || recorder.state === 'inactive') return;

      const tracks = session.stream?.getAudioTracks() || [];
      const muted = tracks.length > 0 && tracks.every(track => !track.enabled);
      if (muted) {
        session.raf = setTimeout(sample, 50);
        return;
      }

      analyser.getByteTimeDomainData(samples);
      let squares = 0;
      for (const value of samples) {
        const sampleValue = (value - 128) / 128;
        squares += sampleValue * sampleValue;
      }
      const rms = Math.sqrt(squares / samples.length);
      if (rms > 0.025) {
        voicedRun += 50;
        if (voicedRun >= 150) voiceDetected = true;
        quiet = 0;
      } else {
        voicedRun = 0;
        if (voiceDetected) quiet += 50;
      }
      if (!voiceDetected) idle += 50;

      const elapsed = performance.now() - startedAt;
      if (
        elapsed >= MAX_MS ||
        (voiceDetected && quiet >= SILENCE_MS) ||
        (!voiceDetected && idle >= IDLE_MS && !session.silenceUsed)
      ) {
        recorder.stop();
        return;
      }
      session.raf = setTimeout(sample, 50);
    };
    sample();

    const blob = await stopped;
    session.stream?.getTracks().forEach(track => track.stop());
    session.stream = null;
    session.input?.disconnect();
    session.input = null;
    session.rec = null;

    if (!isCurrent(session) || captureSequence !== session.captureSequence) return;
    if (size > MAX_BYTES) throw Error('large');
    if (!voiceDetected || blob.size < 400) {
      if (session.silenceUsed) {
        render('Слушаю вас…', controls(true), session);
        bind(session);
        await record(session);
      } else {
        await silence(session);
      }
      return;
    }

    session.blob = blob;
    session.requestId = uuid();
    session.phase = 'transcribe';
    await transcribe(session);
  }

  async function transcribe(session) {
    if (!isCurrent(session) || !session.blob) return;

    session.phase = 'transcribe';
    render('Проверяем распознавание…', controls(), session);
    bind(session);
    let result;
    try {
      result = await call(
        session,
        `/${encodeURIComponent(session.callId)}/transcribe`,
        {
          method: 'POST',
          headers: {
            'Content-Type': session.blob.type,
            'X-Request-ID': session.requestId
          },
          body: session.blob
        }
      );
    } catch (error) {
      if (error.message !== 'VOICE_NO_SPEECH') throw error;
      session.blob = null;
      session.requestId = null;
      session.transcript = '';
      await silence(session);
      return;
    }
    session.transcript = String(result.transcript || '').trim().slice(0, 5000);
    if (!session.transcript) {
      session.blob = null;
      session.requestId = null;
      await silence(session);
      return;
    }
    delete session.retries.transcribe;
    delete session.retries.capture;
    session.phase = 'turn';
    await turn(session);
  }

  async function turn(session) {
    if (!isCurrent(session) || !session.transcript) return;

    session.phase = 'turn';
    render('Подбираем следующий вопрос…', controls(), session);
    bind(session);
    const result = await call(
      session,
      `/${encodeURIComponent(session.callId)}/turn`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          text: session.transcript,
          request_id: session.requestId
        })
      }
    );

    delete session.retries.turn;
    session.blob = null;
    session.transcript = '';
    session.silenceUsed = false;
    await speak(session, result.turn_id);
  }

  async function silence(session) {
    if (!isCurrent(session)) return;

    if (session.silenceUsed) {
      render('Слушаю вас…', controls(true), session);
      bind(session);
      await record(session);
      return;
    }

    session.silenceUsed = true;
    session.phase = 'silence';
    render('Пауза. «Вы меня слышите?»', controls(), session);
    bind(session);
    const result = await call(
      session,
      `/${encodeURIComponent(session.callId)}/silence`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ request_id: session.silenceRequestId ||= uuid() })
      }
    );
    delete session.retries.silence;
    session.silenceRequestId = null;
    await speak(session, result.turn_id);
  }

  function showRetry(session, message, allowRetry = true) {
    const phase = session.phase || 'capture';
    const retries = phase === 'setup' ? setupRetries : (session.retries[phase] || 0);
    const canRetry = allowRetry && retries < MAX_RETRIES;
    const retryButton = canRetry
      ? '<button type="button" data-vt="retry">Повторить</button>'
      : '';
    const limit = canRetry
      ? `Можно повторить ещё ${MAX_RETRIES - retries} ${MAX_RETRIES - retries === 1 ? 'раз' : 'раза'}.`
      : allowRetry
        ? 'Лимит повторов исчерпан. Завершите разговор.'
        : '';
    render([message, limit].filter(Boolean).join(' '), `${retryButton}${controls()}`, session);
    bind(session);

    $('#voiceTrainingHost [data-vt="retry"]')?.addEventListener('click', () => {
      if (phase === 'setup') {
        setupRetries++;
        start(session.scenario, true);
        return;
      }
      session.retries[phase] = retries + 1;
      const actions = {
        speech: () => speak(session, session.turnId),
        capture: () => record(session),
        'capture-too-large': () => record(session),
        transcribe: () => transcribe(session),
        turn: () => turn(session),
        silence: () => silence(session)
      };
      (actions[phase] || actions.capture)().catch(error => fail(error, session));
    });
  }

  async function finish(session) {
    if (!isCurrent(session) || session.finishing) return;

    session.finishing = true;
    const callId = session.callId;
    const route = location.hash;
    generation++;
    active = null;
    dispose(session);
    finishController = new AbortController();
    const controller = finishController;
    render('Завершаем разговор и готовим разбор…');

    try {
      const result = await call(
        session,
        `/${encodeURIComponent(callId)}/finish`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: '{}'
        },
        'json',
        true,
        controller
      );
      if (controller === finishController && route === location.hash && isVoiceRoute(location.hash)) {
        review({ ...result, scenario: session.scenario });
      }
    } catch {
      if (controller === finishController && route === location.hash) {
        render('Вызов завершён. Не удалось получить разбор.');
        $('#voiceTrainingHost')?.insertAdjacentHTML('beforeend', scenarioNavigation(session.scenario));
      }
    } finally {
      if (controller === finishController) finishController = null;
    }
  }

  function scenarioNavigation(scenario) {
    const id = scenario === 'university' ? 'university' : scenario === 'delivery' ? 'delivery' : 'phone';
    return `<nav class="scenario-navigation" aria-label="Навигация по ситуации">
      <a class="btn secondary" href="#/material/${id}">Материалы</a>
      <a class="btn" href="#/schemes">К другим историям</a>
    </nav>`;
  }

  function review(result) {
    const host = $('#voiceTrainingHost');
    const assessment = result.review || {};
    const coverage = assessment.coverage || {};
    const decisions = Array.isArray(assessment.decisions) ? assessment.decisions : [];
    if (!host) return;

    const assessed = Number(coverage.assessed) || 0;
    const total = Number(coverage.total) || 0;
    const scoreApplicable = assessment.score_applicable !== false && assessed > 0;
    const correct = decisions.filter(item => String(item.outcome || '').toLowerCase() === 'safe');
    const risky = decisions.filter(item => String(item.outcome || '').toLowerCase() === 'unsafe');
    const strengths = Array.isArray(assessment.strengths) ? assessment.strengths : [];
    const improvements = Array.isArray(assessment.improvements) ? assessment.improvements : [];
    const advice = Array.isArray(assessment.advice) ? assessment.advice : [];
    const showUnassessed = assessed === 0 || assessment.score_applicable === false;
    const transcript = Array.isArray(result.transcript) ? result.transcript : [];
    const transcriptHeading = result.conversation_not_recorded ? 'Разговор не записан' : 'Текст разговора';

    const renderDecision = decision => {
      const title = decision.title || decision.topic || 'Решение';
      const answer = decision.answer
        ? `<p><b>Ваш ответ:</b> ${safe(decision.answer)}</p>`
        : '';
      const explanation = decision.explanation
        ? `<p>${safe(decision.explanation)}</p>`
        : '';
      return `<li class="vt-decision"><b>${safe(title)}</b>${answer}${explanation}</li>`;
    };
    const renderList = items => items.length
      ? `<ul>${items.map(item => `<li>${safe(item)}</li>`).join('')}</ul>`
      : '';
    const actions = [
      ...advice,
      ...(!advice.length ? decisions.map(item => item.advice).filter(Boolean) : [])
    ].filter((item, index, all) => typeof item === 'string' && item.trim() && all.indexOf(item) === index);
    const outcomeIsUnassessed = decisions.some(item => String(item.outcome || '').toLowerCase() === 'not_assessed');

    const layout = $('.sim-layout');
    if (layout) {
      host.classList.add('vt-review-host');
      layout.classList.add('vt-review-mode');
      const device = $('.sim-device-area');
      const side = $('.sim-side');
      if (device) device.hidden = true;
      if (side) side.hidden = true;
      layout.appendChild(host);
    }

    host.innerHTML = `
      <section class="vt-review">
        <h3>Разбор разговора</h3>
        <div class="vt-review-layout">
          <div class="vt-review-summary">
            ${scoreApplicable
              ? `<p class="vt-score">Оценка по проверенным ответам: <b>${Math.max(0, Math.min(100, Number(assessment.score) || 0))} / 100</b></p>`
              : '<div class="vt-unassessed"><b>Разговор завершён</b><p>Другие решения не оценивались.</p></div>'}
            ${result.conversation_not_recorded ? '' : `<p>Проверено тем: ${assessed} из ${total}</p>`}
            ${assessment.limitations ? `<p class="vt-note">${safe(assessment.limitations)}</p>` : ''}
            <section class="vt-review-section">
              <h4>Что правильно</h4>
              ${strengths.length
                ? renderList(strengths)
                : correct.length
                  ? `<ul class="vt-decisions">${correct.map(renderDecision).join('')}</ul>`
                  : showUnassessed
                    ? `<p>${result.conversation_not_recorded ? 'Вы завершили звонок до установления соединения.' : 'Вы завершили разговор и можете проверить информацию самостоятельно.'}</p>`
                    : '<p>Положительные решения не выявлены.</p>'}
            </section>
            <section class="vt-review-section">
              <h4>Что рискованно</h4>
              ${showUnassessed
                ? '<p>Рискованные действия не оценивались.</p>'
                : improvements.length
                  ? renderList(improvements)
                  : risky.length
                    ? `<ul class="vt-decisions">${risky.map(renderDecision).join('')}</ul>`
                    : `<p>${outcomeIsUnassessed ? 'Другие решения не оценивались.' : 'В оценённых ответах явных рискованных решений не выявлено.'}</p>`}
            </section>
            <section class="vt-review-section">
              <h4>Как действовать</h4>
              ${actions.length ? renderList(actions) : '<p>При сомнениях завершите разговор и проверьте информацию через официальный канал связи.</p>'}
            </section>
          </div>
          <div class="vt-transcript-panel">
            <h4>${transcriptHeading}</h4>
            ${transcript.length
              ? `<ol class="vt-transcript">${transcript.map(turn => `<li><b>${turn.role === 'user' ? 'Вы' : 'Собеседник'}:</b> ${safe(turn.text)}</li>`).join('')}</ol>`
              : '<p>Соединение не было установлено до завершения звонка.</p>'}
          </div>
        </div>
        <button type="button" class="vt-new-call" id="vtNewCall">Начать новый звонок</button>
        ${scenarioNavigation(result.scenario)}
      </section>`;
    $('#vtNewCall')?.addEventListener('click', () => {
      const target = result.scenario === 'university' ? 'university' : result.scenario === 'delivery' ? 'delivery' : 'phone';
      window.simStart?.(target);
    });
    if (typeof host.scrollIntoView === 'function') {
      const reducedMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches;
      host.scrollIntoView({ block: 'start', behavior: reducedMotion ? 'instant' : 'smooth' });
    }
  }

  const ERROR_TEXT = {
    microphone: 'Не удалось получить микрофон. Разрешите доступ и повторите.',
    unsupported: 'Для голосового разговора нужны защищённый контекст, микрофон и поддержка записи.',
    codec: 'Формат записи не поддерживается.',
    large: 'Запись слишком большая. Нажмите «Повторить» и попробуйте короче.',
    empty: 'Речь не распознана.',
    timeout: 'Сервис не ответил вовремя.',
    playback: 'Не удалось воспроизвести ответ.',
    recording: 'Не удалось записать речь.',
    'service-500': 'Голосовой сервис временно недоступен.',
    VOICE_NO_SPEECH: 'Речь не обнаружена. Продолжаю слушать.',
    VOICE_NOT_UNDERSTOOD: 'Не удалось разобрать русскую речь. Нажмите «Повторить» и скажите ответ ещё раз.',
    VOICE_RESPONSE: 'Сервис не смог подготовить ответ. Нажмите «Повторить».',
    VOICE_TIMEOUT: 'Обработка заняла слишком много времени. Нажмите «Повторить».',
    VOICE_RETRY_LIMIT: 'Достигнут предел попыток для этого этапа. Завершите разговор.',
    VOICE_BUDGET_LIMIT: 'Достигнут предел обработки для этого разговора. Завершите разговор.',
    VOICE_SERVICE_UNAVAILABLE: 'Голосовой сервис временно недоступен.',
    VOICE_STT_UNAVAILABLE: 'Распознавание речи временно недоступно.',
    VOICE_TTS_UNAVAILABLE: 'Озвучивание временно недоступно.',
    VOICE_PROVIDER: 'Сервис озвучивания не ответил. Можно повторить текущую реплику.',
    VOICE_CAPACITY: 'Сервис занят. Подождите немного и повторите текущий этап.',
    VOICE_RATE_LIMIT: 'Сервис временно ограничил частоту запросов. Подождите и повторите текущий этап.',
    VOICE_SILENCE_LIMIT: 'В этом разговоре исчерпаны попытки тишины. Завершите звонок и начните новый.',
    VOICE_BUDGET_UNAVAILABLE: 'Не удалось проверить лимит обработки. Попробуйте позже.',
    VOICE_NOT_CONFIGURED: 'Голосовой сервис сейчас не настроен.',
    VOICE_CONFIG: 'Настройки голосового сервиса требуют проверки. Попробуйте позже.',
    VOICE_NETWORK: 'Связь с голосовым сервисом временно прервалась. Можно повторить текущий этап.',
    VOICE_UNAVAILABLE: 'Голосовой сервис временно недоступен.',
    VOICE_INPUT: 'Сервис не принял аудиозапись. Нажмите «Повторить» и произнесите ответ ещё раз.',
    TRAINING_BUSY: 'Предыдущая реплика ещё обрабатывается. Подождите немного и повторите этап.',
    TRAINING_CONFIG: 'Сервис обработки ответа вернул ошибку конфигурации. Продолжить разговор сейчас не получится.',
    TRAINING_NETWORK: 'Связь с сервисом временно прервалась. Можно повторить текущий этап.',
    TRAINING_PROVIDER: 'Сервис не ответил. Можно повторить текущий этап.',
    TRAINING_UNAVAILABLE: 'Голосовой сервис временно недоступен.',
    TRAINING_FINISHED: 'Разговор уже завершён. Начните новый звонок.',
    TRAINING_LIMIT: 'Достигнут лимит для этого разговора. Завершите звонок.',
    TRAINING_INPUT: 'Не удалось принять ответ. Нажмите «Повторить» и произнесите его снова.',
    TRAINING_INVALID: 'Не удалось обработать этот этап. Завершите звонок и начните новый.',
    TRAINING_SCENARIO: 'Этот сценарий сейчас недоступен. Начните звонок из каталога.',
    TRAINING_TOPIC: 'Не удалось продолжить сценарий. Завершите звонок и начните новый.',
    CALL_FINISHED: 'Разговор уже завершён. Начните новый звонок.',
    CALL_NOT_FOUND: 'Сессия звонка завершилась. Начните новый звонок.',
    TURN_IN_PROGRESS: 'Предыдущая реплика ещё обрабатывается. Повторите текущий этап через несколько секунд.',
    STALE_TURN: 'Не удалось синхронизировать реплику. Завершите звонок и начните новый.',
    INVALID_REQUEST: 'Не удалось обработать запрос. Завершите звонок и начните новый.',
    REQUEST_ID_CONFLICT: 'Не удалось синхронизировать запись. Завершите звонок и начните новый.'
  };

  function fail(error, session) {
    if (error?.name === 'AbortError' || !isCurrent(session)) return;
    session.captureSequence++;
    stopMedia(session);

    const badSpeech = error.message === 'VOICE_NOT_UNDERSTOOD' || error.message === 'empty' || error.message === 'VOICE_INPUT';
    if (badSpeech) {
      session.phase = 'capture';
      session.blob = null;
      session.transcript = '';
      session.requestId = null;
      delete session.retries.transcribe;
    }

    const terminal = [
      'VOICE_RETRY_LIMIT', 'VOICE_BUDGET_LIMIT', 'VOICE_SILENCE_LIMIT',
      'CALL_FINISHED', 'CALL_NOT_FOUND', 'TRAINING_FINISHED', 'TRAINING_LIMIT',
      'TRAINING_CONFIG', 'TRAINING_INVALID', 'TRAINING_SCENARIO', 'TRAINING_TOPIC', 'STALE_TURN',
      'INVALID_REQUEST', 'REQUEST_ID_CONFLICT'
    ].includes(error.message);
    const message = error.message === 'VOICE_INPUT'
      ? 'Сервис не принял аудиозапись. Нажмите «Повторить» и произнесите ответ ещё раз.'
      : badSpeech
      ? 'Не удалось разобрать русскую речь. Нажмите «Повторить» и скажите ответ ещё раз.'
      : ERROR_TEXT[error.message] || 'Связь прервалась.';
    showRetry(session, message, !terminal);
  }

  function hideCallChoices(hidden) {
    const side = $('.sim-side');
    if (side) side.classList.toggle('vt-voice-active', hidden);
    document.querySelectorAll(
      '.phone-device > :not(.phone-status):not(.phone-call-top):not(#voiceTrainingHost)'
    ).forEach(element => {
      element.hidden = hidden;
    });
    document.querySelectorAll('.sim-side .sim-choices').forEach(element => {
      element.hidden = hidden;
      if (hidden) element.setAttribute('aria-hidden', 'true');
      else element.removeAttribute('aria-hidden');
    });
  }

  function showConsent(scenario = 'bank') {
    const aliases = { phone: 'bank', links: 'delivery' };
    consentScenario = aliases[scenario] || scenario;
    if (!['bank', 'delivery', 'university'].includes(consentScenario)) consentScenario = 'bank';
    const host = $('#voiceTrainingHost');
    if (!host) return;
    setupRetries = 0;
    hideCallChoices(true);
    host.innerHTML = `
      <section class="vt-consent" aria-labelledby="vt-consent-title">
        <h4 id="vt-consent-title">Перед началом</h4>
        <p>Голос обрабатывается сервисом МАИ; внешние сервисы могут использовать собственные правила обработки. Расшифровка появится после завершения. Не сообщайте личные данные, банковские коды и реквизиты.</p>
        <label>
          <input type="checkbox" id="vtConsentCheck">
          Разрешаю передать голос для распознавания
        </label>
        <div class="vt-controls">
          <button type="button" data-vt="consent-start" disabled>Продолжить</button>
          <button type="button" data-vt="consent-cancel">Отмена</button>
        </div>
      </section>`;

    const check = $('#vtConsentCheck');
    const begin = $('[data-vt="consent-start"]');
    check.onchange = () => {
      begin.disabled = !check.checked;
    };
    begin.onclick = () => {
      if (!check.checked) return;
      window.dispatchEvent(new CustomEvent('voice-training-accepted', {
        detail: { scenario: consentScenario }
      }));
      start(consentScenario);
    };
    $('[data-vt="consent-cancel"]').onclick = () => {
      host.replaceChildren();
      hideCallChoices(false);
    };
  }

  async function start(scenario = consentScenario, isRetry = false) {
    const aliases = { phone: 'bank', links: 'delivery' };
    scenario = aliases[scenario] || scenario;
    if (!['bank', 'delivery', 'university'].includes(scenario)) scenario = 'bank';
    cancel();
    hideCallChoices(true);
    const session = {
      gen: generation,
      scenario,
      controller: new AbortController(),
      silenceUsed: false,
      phase: 'setup',
      retries: Object.create(null),
      captureSequence: 0
    };
    active = session;
    render('Подключаем голосовой разговор…', controls(), session);
    bind(session);

    try {
      if (
        !window.isSecureContext ||
        !navigator.mediaDevices?.getUserMedia ||
        !window.MediaRecorder ||
        !(window.AudioContext || window.webkitAudioContext)
      ) {
        throw Error('unsupported');
      }

      const AudioContextClass = window.AudioContext || window.webkitAudioContext;
      session.ctx = new AudioContextClass();
      const resumePromise = session.ctx.resume();
      const permissionRequest = navigator.mediaDevices.getUserMedia({ audio: true });
      permissionRequest.then(stream => {
        stream.getTracks().forEach(track => track.stop());
      }, () => {});
      await Promise.all([permissionRequest, resumePromise]);
      if (!isCurrent(session)) return;

      const status = await call(session, '/status');
      if (!isCurrent(session)) return;
      if (!status.configured || !status.tts_configured || status.stt_model !== 'whisper-large-v3') {
        throw Error('unavailable');
      }

      const callResult = await call(session, '/start', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ scenario: session.scenario })
      });
      if (!isCurrent(session)) return;
      session.callId = callResult.call_id;
      if (!session.callId) throw Error('unavailable');
      delete session.retries.setup;
      await speak(session, callResult.turn_id);
    } catch (error) {
      if (isRetry) session.retries.setup = setupRetries;
      fail(error, session);
    }
  }

  window.VoiceTraining = { start, cancel, showConsent, endWithoutConnection };
  window.addEventListener('hashchange', () => {
    if (!isVoiceRoute(location.hash)) cancel();
  });
  window.addEventListener('pagehide', cancel);
})();
