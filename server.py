"""Цифрощит phase 2: single-process, loopback-only FastAPI app.

Only synthetic input; phase 1 Qwen schema support confirmed by owner.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sys
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

# .env is not read automatically by Python; only read from the project root.
ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / '.env', override=False)

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

import ai_core as core
import verified_scenarios

app = FastAPI(title='Цифрощит — локальный API', docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost', 'testserver'])


@app.exception_handler(RequestValidationError)
async def input_validation_error(_request: Request, _error: RequestValidationError):
    # FastAPI's default 422 payload contains the rejected user input. Suppress it.
    return JSONResponse({'detail': {'code': 'INVALID_REQUEST'}}, status_code=422,
                        headers={'Cache-Control': 'no-store'})
COOKIE = 'cifroshield_session'


@dataclass
class Session:
    sid: str
    last_seen: float
    turns: list[dict] = field(default_factory=list)
    questions: int = 0
    final: bool = False
    has_submitted_message: bool = False  # Strict template: only the first submission in this situation.
    handled: dict[str, tuple[str, dict]] = field(default_factory=dict)
    attempts: deque = field(default_factory=deque)
    mask: core.MaskingState = field(default_factory=core.MaskingState)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


sessions: dict[str, Session] = {}
ip_attempts: dict[str, deque] = {}
rate_lock = asyncio.Lock()
quota_lock = asyncio.Lock()
provider_calls = 0
provider_slots = asyncio.Semaphore(core.MAX_PARALLEL)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    text: str = Field(min_length=1, max_length=core.MAX_MESSAGE_CHARS)
    request_id: str = Field(pattern=r'^[a-zA-Z0-9_-]{8,80}$', max_length=80)


def _now() -> float:
    return time.monotonic()


def _session(cookie: str | None) -> Session:
    now = _now()
    # Bounded by TTL; cleaned on any API interaction. No persistence.
    for sid, entry in list(sessions.items()):
        if now - entry.last_seen >= core.SESSION_TTL_SECONDS and not entry.lock.locked():
            sessions.pop(sid, None)
    current = sessions.get(cookie or '')
    if current is None:
        current = Session(sid=secrets.token_urlsafe(32), last_seen=now)
        sessions[current.sid] = current
    current.last_seen = now
    return current


def _cookie(response: Response, session: Session) -> None:
    response.set_cookie(COOKIE, session.sid, httponly=True, secure=False,
                        samesite='strict', max_age=core.SESSION_TTL_SECONDS,
                        path='/', domain=None)
    response.headers['Cache-Control'] = 'no-store'


def _error(err: core.SafeError, request_id: str) -> HTTPException:
    # Never return the provider body, user message, stack trace or key.
    return HTTPException(status_code=err.status,
                         detail={'code': err.code, 'request_id': request_id})


# One metadata-only line per attempted turn. This logger has its own console
# handler and does not use request text, provider exceptions or response bodies.
# No diagnostics are exposed through a route or stored on disk by the app.
class _CurrentStderrStream:
    # Resolve the output stream at emit-time (also works with test capture).
    def write(self, value: str) -> None:
        sys.stderr.write(value)

    def flush(self) -> None:
        sys.stderr.flush()


_diagnostic_logger = logging.getLogger('cifroshield.safe_diagnostics')
_diagnostic_logger.setLevel(logging.INFO)
_diagnostic_logger.propagate = False
if not _diagnostic_logger.handlers:
    _handler = logging.StreamHandler(_CurrentStderrStream())
    _handler.setFormatter(logging.Formatter('%(message)s'))
    _diagnostic_logger.addHandler(_handler)


@dataclass
class _AttemptRecord:
    number: int
    observation: core.TransportObservation
    category: str = 'UNCLASSIFIED'


def _emit_turn_diagnostics(records: list[_AttemptRecord], outcome: str) -> None:
    """Allowlisted categories and numeric metadata only; no user identifiers."""
    if not records:
        return
    outcome = outcome if outcome in ('ACCEPTED', 'INVALID_RESPONSE', 'OTHER_FAILURE', 'CANCELLED') else 'OTHER_FAILURE'
    categories = ','.join(f'{r.number}:{r.category}' for r in records)
    # A post() invocation is not proof of bytes transmitted or provider billing.
    post_calls = sum(r.observation.http_post_invocations for r in records)
    http_responses = sum(r.observation.http_responses for r in records)
    usage_parts = []
    for r in records:
        if r.observation.usage:
            fields = ','.join(f'{k}={r.observation.usage[k]}' for k in
                              ('prompt_tokens', 'completion_tokens', 'total_tokens')
                              if k in r.observation.usage)
            usage_parts.append(f'{r.number}:({fields})')
        else:
            usage_parts.append(f'{r.number}:(unavailable)')
    _diagnostic_logger.info(
        'CIFRO_DIAG outcome=%s adapter_invocations=%d '
        'http_post_invocations=%d http_responses=%d attempts=%s usage=%s',
        outcome, len(records), post_calls, http_responses, categories,
        ';'.join(usage_parts),
    )


def _payload(session: Session, latest: str, correction: str | None = None) -> list[dict]:
    only_final = session.questions >= core.MAX_QUESTIONS
    state = (f'\n\nДОВЕРЕННОЕ СОСТОЯНИЕ СЕРВЕРА: allowed_kind='
             f'{"final" if only_final else "clarify|final"}; '
             f'questions_remaining={core.MAX_QUESTIONS - session.questions}. '
             'Верни только один JSON-объект по schema. '
             'Вопросы допустимы только в поле question.')
    if correction:
        state += ('\nПредыдущий ответ не прошёл серверную проверку (' + correction + '). ' +
                  'Исправь ответ, соблюдая доверенные правила о фактах, рисках и безопасных действиях. ' +
                  'Не проси дополнительные данные.')
    state += ('\nЕсли пользователь только получил предложение принимать чужие деньги и переводить '
              'их дальше за процент, не упоминай блокировку карты ни как рекомендацию, ни как '
              'возможное последствие: сведений об уже совершённых операциях или утечке нет. '
              'Объясни риск использования счёта для чужих операций и предложи отказаться. '
              'Если пользователь прямо сообщил о передаче секретов или получении денег, '
              'учти этот факт и рекомендуй самостоятельно связаться с банком.')
    repairs = {
        'CARD_BLOCK_ASSUMPTION': 'Удали ВСЕ упоминания блокировки карты из всех полей. Не заменяй их советом обсудить блокировку. Достаточно отказаться от чужих переводов и не передавать доступ к счёту.',
        'UNSUPPORTED_CONTRACT': 'Не утверждай отсутствие или наличие договора, если пользователь этого не сообщил.',
        'LEGAL_CLAIM': 'Не объявляй человека виновным, а схему доказанным преступлением. Опиши наблюдаемые признаки и возможные риски.',
    }
    if correction in repairs:
        state += '\n' + repairs[correction]
    messages = [{'role': 'system', 'content': core.PROMPT + state}]
    messages.extend(session.turns)
    messages.append({'role': 'user', 'content': latest})
    # Note: last user text is added exactly once, and the history is server-owned.
    all_chars = sum(len(x['content']) for x in messages)
    if all_chars > core.MAX_CONTEXT_CHARS:
        raise core.SafeError('CONTEXT_LIMIT', 413)
    if core.estimate_tokens(messages) > core.MAX_ESTIMATED_INPUT_TOKENS:
        raise core.SafeError('TOKEN_LIMIT', 413)
    core.ensure_clean_history(messages[1:])
    return messages


async def _check_rate(session: Session, ip: str) -> None:
    now = _now()
    async with rate_lock:
        ipq = ip_attempts.setdefault(ip, deque())
        while ipq and now - ipq[0] >= 3600:
            ipq.popleft()
        while session.attempts and now - session.attempts[0] >= 60:
            session.attempts.popleft()
        if len(ipq) >= core.MAX_IP_HOUR or len(session.attempts) >= core.MAX_SESSION_MINUTE:
            raise core.SafeError('RATE_LIMIT', 429)
        ipq.append(now)
        session.attempts.append(now)
        # Remove other expired IP entries opportunistically.
        if len(ip_attempts) > 32:
            for key, items in list(ip_attempts.items()):
                if items and now - items[-1] >= 3600:
                    ip_attempts.pop(key, None)


async def _reserve_provider_call() -> None:
    global provider_calls
    async with quota_lock:
        if provider_calls >= core.MAX_PROVIDER_REQUESTS:
            raise core.SafeError('BUDGET_LIMIT', 429)
        provider_calls += 1


async def _perform(session: Session, cleaned: str, config: core.AIConfig) -> core.Analysis:
    correction = None
    records: list[_AttemptRecord] = []
    outcome = 'OTHER_FAILURE'
    try:
        for attempt_index in range(core.MAX_ATTEMPTS):
            messages = _payload(session, cleaned, correction)
            await _reserve_provider_call()
            observation = core.TransportObservation()
            record = _AttemptRecord(attempt_index + 1, observation)
            records.append(record)
            # Context-local observation avoids changing the adapter call signature
            # and keeps concurrent sessions' transport counters independent.
            binding = core.ACTIVE_TRANSPORT.set(observation)
            try:
                content, usage = await core.provider_chat(
                    config, messages, only_final=session.questions >= core.MAX_QUESTIONS)
                # On mocked adapters this is the only source of metadata. The
                # real adapter already captures it on HTTP reception, even
                # when a malformed choice prevents a returned tuple.
                if not observation.usage:
                    observation.usage = core.safe_usage(usage)
                reply = core.validate_model_reply(content, only_final=session.questions >= core.MAX_QUESTIONS)
                core.validate_transfer_scenario(
                    reply, user_turns=[m['content'] for m in session.turns if m['role'] == 'user'] + [cleaned])
                record.category = 'ACCEPTED'
                outcome = 'ACCEPTED'
                return reply
            except core.SafeError as error:
                # Do not record or interpolate arbitrary external exception data.
                record.category = error.diagnostic_category or 'UNCLASSIFIED'
                if not error.retryable or attempt_index + 1 == core.MAX_ATTEMPTS:
                    outcome = 'INVALID_RESPONSE' if error.code == 'INVALID_RESPONSE' else 'OTHER_FAILURE'
                    raise
                if error.retry_after > 3:
                    outcome = 'OTHER_FAILURE'
                    raise core.SafeError('PROVIDER_BUSY', 503) from None
                if error.retry_after:
                    await asyncio.sleep(error.retry_after)
                if error.code == 'INVALID_RESPONSE':
                    correction = error.repair_hint or 'INVALID_RESPONSE'
            finally:
                core.ACTIVE_TRANSPORT.reset(binding)
        raise core.SafeError('PROVIDER_ERROR', 502)
    except asyncio.CancelledError:
        outcome = 'CANCELLED'
        raise
    finally:
        _emit_turn_diagnostics(records, outcome)


@app.middleware('http')
async def local_only(request: Request, call_next):
    # Defense in depth if someone accidentally starts uvicorn on 0.0.0.0.
    peer = request.client.host if request.client else ''
    if peer not in ('127.0.0.1', '::1', 'testclient'):
        return JSONResponse({'detail': {'code': 'LOCAL_ONLY'}}, status_code=403)
    if request.method not in ('GET', 'HEAD', 'OPTIONS'):
        origin = request.headers.get('origin', '')
        port = os.getenv('CIFRO_PORT', '8000')
        if not port.isdigit() or not 1024 <= int(port) <= 65535:
            return JSONResponse({'detail': {'code': 'LOCAL_CONFIG'}}, status_code=503)
        if origin and origin not in (f'http://127.0.0.1:{port}', f'http://localhost:{port}'):
            return JSONResponse({'detail': {'code': 'ORIGIN_DENIED'}}, status_code=403)
    response = await call_next(request)
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Referrer-Policy'] = 'no-referrer'
    return response


@app.get('/api/status')
async def status(request: Request, response: Response):
    session = _session(request.cookies.get(COOKIE))
    _cookie(response, session)
    config = core.get_config()
    return {
        'configured': config is not None,
        'schema_smoke_passed': bool(config and core.schema_smoke_passed(config)),
        'connection_verified': False,  # Only the local real smoke-test can verify it.
        'mode': 'real', 'limits': {'message_chars': core.MAX_MESSAGE_CHARS,
                                  'max_questions': core.MAX_QUESTIONS},
        'questions_asked': session.questions,
        'final': session.final,
    }


@app.post('/api/new-situation')
async def new_situation(request: Request, response: Response):
    old = request.cookies.get(COOKIE, '')
    existing = sessions.get(old)
    if existing and existing.lock.locked():
        raise HTTPException(status_code=409, detail={'code': 'TURN_IN_PROGRESS'})
    sessions.pop(old, None)
    next_session = _session(None)
    _cookie(response, next_session)
    return {'ok': True, 'questions_asked': 0, 'final': False}


@app.post('/api/analyze')
async def analyze(data: ChatRequest, request: Request, response: Response):
    session = _session(request.cookies.get(COOKIE))
    if session.lock.locked():
        raise HTTPException(status_code=409,
                            detail={'code': 'TURN_IN_PROGRESS', 'request_id': data.request_id})
    async with session.lock:
        try:
            # Replays of completed turns are free and are checked before 'final' state.
            # A request_id replay is checked against a keyed fingerprint of the
            # original text. No raw text is retained and different originals
            # that mask to the same placeholder do not silently deduplicate.
            raw_tag = hmac.new(session.mask.salt, data.text.encode('utf-8'), hashlib.sha256).hexdigest()
            match = session.handled.get(data.request_id)
            if match:
                if not hmac.compare_digest(match[0], raw_tag):
                    raise core.SafeError('REQUEST_ID_CONFLICT', 409)
                _cookie(response, session)
                return match[1]
            # Even an earlier failed/unconfigured submission is a previous
            # message: do not turn a later request into a first-turn template.
            is_first_submission = not session.has_submitted_message
            session.has_submitted_message = True
            # Transactional masking: failed requests do not alter fingerprints
            # or placeholder numbering in the active situation.
            next_mask = session.mask.clone()
            cleaned = core.sanitized(data.text, state=next_mask)
            if not cleaned:
                raise core.SafeError('EMPTY_MESSAGE', 422)
            if session.final:
                raise core.SafeError('SITUATION_FINISHED', 409)
            if len([x for x in session.turns if x['role'] == 'user']) >= core.MAX_USER_TURNS:
                raise core.SafeError('TURN_LIMIT', 409)
            # Static first-turn answers still pass input masking, context limits,
            # duplicate-id protection and the same request rate limits. No model
            # configuration, smoke-gate or provider slot is needed on THIS path.
            is_verified = verified_scenarios.matches_first_turn(
                cleaned, has_history=(not is_first_submission or bool(session.turns)))
            if is_verified:
                _payload(session, cleaned)  # Also checks sanitized history / limits.
                await _check_rate(session, request.client.host if request.client else 'unknown')
                answer = verified_scenarios.approved_reply()
            else:
                # The pre-existing Qwen path and its smoke-gate remain intact.
                config = core.get_config()
                if config is None:
                    raise core.SafeError('NOT_CONFIGURED', 503)
                if not core.schema_smoke_passed(config):
                    raise core.SafeError('SMOKE_REQUIRED', 503)
                _payload(session, cleaned)  # Validate filters and limits before charge.
                await _check_rate(session, request.client.host if request.client else 'unknown')
                try:
                    await asyncio.wait_for(provider_slots.acquire(), timeout=1)
                except asyncio.TimeoutError:
                    raise core.SafeError('CAPACITY', 429) from None
                try:
                    try:
                        reply = await asyncio.wait_for(_perform(session, cleaned, config), timeout=core.TURN_TIMEOUT)
                    except asyncio.TimeoutError:
                        raise core.SafeError('TIMEOUT', 504) from None
                finally:
                    provider_slots.release()
                answer = reply.model_dump()
            # Only successful results are committed; errors leave history intact.
            session.mask = next_mask
            session.turns.append({'role': 'user', 'content': cleaned})
            session.turns.append({'role': 'assistant', 'content': json.dumps(answer, ensure_ascii=False)})
            if answer['kind'] == 'clarify':
                session.questions += 1
            else:
                session.final = True
            result = {'result': answer, 'questions_asked': session.questions,
                      'questions_remaining': core.MAX_QUESTIONS - session.questions,
                      'final': session.final, 'request_id': data.request_id}
            session.handled[data.request_id] = (raw_tag, result)
            session.last_seen = _now()
            _cookie(response, session)
            return result
        except core.SafeError as err:
            raise _error(err, data.request_id) from None
        except Exception:
            # No exception formatting: provider/library errors may include secrets.
            raise HTTPException(status_code=502, detail={
                'code': 'INTERNAL_ERROR', 'request_id': data.request_id}) from None


@app.post('/api/voice')
async def voice_disabled():
    # Phase 1 retains browser speech synthesis but never calls paid TTS.
    raise HTTPException(503, detail={'code': 'VOICE_DISABLED_PHASE_1'})


# Order matters: mount only explicitly public HTML/CSS/JS; never project root.
from training_routes import router as training_router
app.include_router(training_router)
app.mount('/', StaticFiles(directory=ROOT / 'public', html=True), name='public')
