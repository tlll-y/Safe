"""Local pilot voice routes. Audio is bounded, never persisted or logged."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import time
from collections import OrderedDict, deque
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

import ai_core as core
import mai_voice
import training_engine as engine

router = APIRouter(prefix='/api/training')
COOKIE = 'cifroshield_training'
TTL = 1800
MAX_CALLS = 32
MAX_AUDIO = 8 * 1024 * 1024
calls: dict = {}
metadata: dict = {}
slots = asyncio.Semaphore(2)
speech_cache: OrderedDict = OrderedDict()
audio_types = {'audio/webm', 'audio/ogg', 'audio/mp4', 'audio/wav', 'audio/x-wav', 'audio/mpeg'}


class EmptyBody(BaseModel):
    model_config = ConfigDict(extra='forbid')

class StartBody(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    scenario: Literal['bank','delivery','university'] = 'bank'


class TurnBody(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    text: str = Field(min_length=1, max_length=3500)
    request_id: str = Field(pattern=r'^[a-zA-Z0-9_-]{8,80}$')


class IdBody(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    request_id: str = Field(pattern=r'^[a-zA-Z0-9_-]{8,80}$')


class SpeechBody(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    turn_id: int = Field(ge=0, le=200)


def error(code, status=503):
    return HTTPException(status_code=status, detail={'code': code})


def no_store(response):
    response.headers['Cache-Control'] = 'no-store'
    return response


def clean_training_input(call, text, state):
    cleaned = core.sanitized(text, state=state)
    # A bare number is a secret too when the immediately preceding fictional
    # caller asked for an SMS code. Do not send its value to the LLM/history.
    if engine.current_topic(call).secret_code:
        digit_names = ['ноль', 'один', 'два', 'три', 'четыре', 'пять', 'шесть', 'семь', 'восемь', 'девять']
        words = re.findall(r'[а-яё]+', cleaned.casefold())
        if 4 <= len(words) <= 8 and all(word in digit_names for word in words):
            digits = ''.join(str(digit_names.index(word)) for word in words)
            cleaned = state.label('OTP', digits)
        else:
            word_pattern=r'(?<![а-яё])(?:'+'|'.join(digit_names)+r')(?:[\s,.-]+(?:'+'|'.join(digit_names)+r')){3,7}(?![а-яё])'
            def mask_words(match):
                matched=re.findall(r'[а-яё]+',match.group().casefold())
                digits=''.join(str(digit_names.index(word)) for word in matched)
                return state.label('OTP',digits)
            cleaned = re.sub(word_pattern,mask_words,cleaned,flags=re.I)
            if re.fullmatch(r'[\d\s,.-]+', cleaned) and 4 <= len(re.sub(r'\D', '', cleaned)) <= 8:
                cleaned = state.label('OTP', cleaned)
            cleaned = re.sub(r'(?<!\d)\d{4,8}(?!\d)', lambda m: state.label('OTP', m.group()), cleaned)
    return cleaned


def owner(request):
    return request.cookies.get(COOKIE, '')


def lookup(call_id, request, *, active=True):
    now = time.monotonic()
    for key, call in list(calls.items()):
        if now - call.last_seen > TTL and not call.lock.locked():
            calls.pop(key, None)
            metadata.pop(key, None)
    call = calls.get(call_id)
    if call is None or not hmac.compare_digest(call.owner_sid, owner(request)):
        raise error('CALL_NOT_FOUND', 404)
    if active and call.finished:
        raise error('CALL_FINISHED', 409)
    call.last_seen = now
    return call


def reserve(call, operation):
    """Bound retries, rate and daily provider attempts across process restarts."""
    info = metadata[call.id]
    now = time.monotonic()
    queue = info['rate']
    while queue and now - queue[0] > 60:
        queue.popleft()
    if len(queue) >= 30:
        raise error('VOICE_RATE_LIMIT', 429)
    queue.append(now)
    attempts = info['attempts'].get(operation, 0)
    if attempts >= 2:
        raise error('VOICE_RETRY_LIMIT', 429)
    path = core.ROOT / '.local' / 'voice-budget.sqlite3'
    path.parent.mkdir(exist_ok=True)
    try:
        limit = min(1000, max(1, int(os.getenv('VOICE_DAILY_CALL_LIMIT', '300'))))
        with sqlite3.connect(path, timeout=2) as db:
            db.execute('CREATE TABLE IF NOT EXISTS budget (day TEXT PRIMARY KEY, attempts INTEGER NOT NULL)')
            db.execute('BEGIN IMMEDIATE')
            day = datetime.now(timezone.utc).date().isoformat()
            db.execute('INSERT OR IGNORE INTO budget VALUES (?, 0)', (day,))
            used = db.execute('SELECT attempts FROM budget WHERE day=?', (day,)).fetchone()[0]
            if used >= limit:
                raise error('VOICE_BUDGET_LIMIT', 429)
            db.execute('UPDATE budget SET attempts=attempts+1 WHERE day=?', (day,))
        info['attempts'][operation] = attempts + 1
    except HTTPException:
        raise
    except (ValueError, OSError, sqlite3.Error):
        raise error('VOICE_BUDGET_UNAVAILABLE') from None


async def invoke(call, operation, function, timeout):
    try:
        await asyncio.wait_for(slots.acquire(), timeout=1)
    except asyncio.TimeoutError:
        raise error('VOICE_CAPACITY', 429) from None
    try:
        if call.finished:
            raise error('CALL_FINISHED', 409)
        reserve(call, operation)
        return await asyncio.wait_for(function(), timeout=timeout)
    finally:
        slots.release()


@router.get('/status')
async def status(response: Response):
    no_store(response)
    s = mai_voice.voice_configuration_status()
    cfg = core.get_config()
    return {'configured': bool(cfg and cfg.provider == 'mai' and s['configured'] and s['trusted_endpoint']),
            'stt_model': 'whisper-large-v3', 'tts_configured': bool(s['speech_available'] and s['trusted_endpoint'])}


@router.post('/start')
async def start(data: StartBody, request: Request, response: Response):
    cfg = core.get_config()
    if not cfg or cfg.provider != 'mai':
        raise error('VOICE_NOT_CONFIGURED')
    # Clean expired calls without retaining their content beyond TTL.
    now = time.monotonic()
    for key, value in list(calls.items()):
        if now - value.last_seen > TTL and not value.lock.locked():
            calls.pop(key, None); metadata.pop(key, None)
    sid = owner(request)
    if not sid or len(sid) > 128:
        sid = secrets.token_urlsafe(32)
    # Explicitly starting again supersedes an abandoned call owned by this browser.
    for previous in calls.values():
        if previous.owner_sid == sid and not previous.finished:
            engine.finish_call(previous)
    for key, previous in list(calls.items()):
        if len(calls) < MAX_CALLS:
            break
        if previous.finished and not previous.lock.locked():
            calls.pop(key, None); metadata.pop(key, None)
    if len(calls) >= MAX_CALLS:
        raise error('VOICE_CAPACITY', 429)
    call = engine.start_call(sid, data.scenario)
    calls[call.id] = call
    metadata[call.id] = {'rate': deque(), 'attempts': {}, 'transcripts': {}, 'replays': {}, 'salt': secrets.token_bytes(32)}
    response.set_cookie(COOKIE, sid, httponly=True, samesite='strict', secure=request.url.scheme == 'https', max_age=TTL)
    no_store(response)
    return {'call_id': call.id, 'turn_id': call.turn_id, 'reply': call.current_reply, 'state': 'active', 'scenario':call.scenario_id}


@router.post('/{call_id}/transcribe')
async def transcribe(call_id: str, request: Request, response: Response):
    call = lookup(call_id, request)
    request_id = request.headers.get('x-request-id', '')
    if not re.fullmatch(r'[a-zA-Z0-9_-]{8,80}', request_id):
        raise error('INVALID_REQUEST', 422)
    mime = request.headers.get('content-type', '').split(';')[0].strip().lower()
    if mime not in audio_types:
        raise error('VOICE_INPUT', 415)
    chunks = bytearray()
    async for chunk in request.stream():
        if len(chunks) + len(chunk) > MAX_AUDIO:
            raise error('VOICE_INPUT', 413)
        chunks.extend(chunk)
    if len(chunks) < 100:
        raise error('VOICE_INPUT', 422)
    if call.lock.locked():
        raise error('TURN_IN_PROGRESS', 409)
    async with call.lock:
        info = metadata[call.id]
        digest = hmac.new(info['salt'], chunks, hashlib.sha256).hexdigest()
        old = info['transcripts'].get(request_id)
        if old:
            if not hmac.compare_digest(old[0], digest):
                raise error('REQUEST_ID_CONFLICT', 409)
            no_store(response)
            return {'transcript': old[1]}
        try:
            raw = await invoke(call, 'stt:' + request_id,
                               lambda: mai_voice.transcribe_audio(bytes(chunks), mime), 35)
            if call.finished:
                raise error('CALL_FINISHED', 409)
            if isinstance(raw, str) and not re.search(r'[А-Яа-яЁёA-Za-z0-9]', raw):
                raise error('VOICE_NO_SPEECH', 422)
            mai_voice.validate_russian_transcript(raw)
            state = call.mask.clone()
            cleaned = clean_training_input(call, raw, state)
            if not cleaned or len(cleaned) > 3500:
                raise error('VOICE_NOT_UNDERSTOOD', 422)
            call.mask = state
            info['transcripts'][request_id] = (digest, cleaned)
            no_store(response)
            return {'transcript': cleaned}
        except core.SafeError as e:
            raise error(e.code, e.status) from None
        except asyncio.TimeoutError:
            raise error('VOICE_TIMEOUT', 504) from None
        finally:
            chunks.clear()


@router.post('/{call_id}/turn')
async def turn(call_id: str, data: TurnBody, request: Request, response: Response):
    call = lookup(call_id, request)
    if call.lock.locked():
        raise error('TURN_IN_PROGRESS', 409)
    async with call.lock:
        info = metadata[call.id]
        tag = hmac.new(info['salt'], data.text.encode(), hashlib.sha256).hexdigest()
        previous = info['replays'].get(data.request_id)
        if previous:
            if not hmac.compare_digest(previous[0], tag):
                raise error('REQUEST_ID_CONFLICT', 409)
            no_store(response)
            return previous[1]
        if len(call.transcript) >= 81:
            raise error('TRAINING_LIMIT', 429)
        try:
            state = call.mask.clone()
            cleaned = clean_training_input(call, data.text, state)
            intent = await invoke(call, 'llm:' + data.request_id,
                                  lambda: engine.interpret(cleaned, engine.current_topic(call), call.transcript), 30)
            if call.finished:
                raise error('CALL_FINISHED', 409)
            result = engine.apply_turn(call, cleaned, intent)
            call.mask = state
            info['replays'][data.request_id] = (tag, result)
            no_store(response)
            return result
        except core.SafeError as e:
            raise error(e.code, e.status) from None
        except asyncio.TimeoutError:
            raise error('VOICE_TIMEOUT', 504) from None


@router.post('/{call_id}/silence')
async def silence(call_id: str, data: IdBody, request: Request, response: Response):
    call = lookup(call_id, request)
    if call.lock.locked():
        raise error('TURN_IN_PROGRESS', 409)
    key = 'silence:' + data.request_id
    info = metadata[call.id]
    if key in info['replays']:
        no_store(response)
        return info['replays'][key]
    if call.silence_count >= 2:
        raise error('VOICE_SILENCE_LIMIT', 429)
    result = engine.silence_reply(call)
    info['replays'][key] = result
    no_store(response)
    return result


@router.post('/{call_id}/speech')
async def speech(call_id: str, data: SpeechBody, request: Request):
    call = lookup(call_id, request)
    if data.turn_id != call.turn_id:
        raise error('STALE_TURN', 409)
    if call.lock.locked():
        raise error('TURN_IN_PROGRESS', 409)
    async with call.lock:
        text = call.current_reply
        cache_key = (mai_voice.TTS_PRONUNCIATION_VERSION, os.getenv('MAI_SILERO_MODEL', 'silero-tts'), os.getenv('MAI_SILERO_VOICE', mai_voice.DEFAULT_VOICE), text)
        try:
            if cache_key in speech_cache:
                audio, mime = speech_cache[cache_key]
                speech_cache.move_to_end(cache_key)
            else:
                audio, mime = await invoke(call, 'tts:' + str(data.turn_id),
                                          lambda: mai_voice.synthesize_speech(text), 35)
                if call.finished:
                    raise error('CALL_FINISHED', 409)
                speech_cache[cache_key] = (audio, mime)
                while len(speech_cache) > 24 or sum(len(a[0]) for a in speech_cache.values()) > 16 * 1024 * 1024:
                    speech_cache.popitem(last=False)
            return Response(audio, media_type=mime, headers={'Cache-Control': 'no-store'})
        except core.SafeError as e:
            raise error(e.code, e.status) from None
        except asyncio.TimeoutError:
            raise error('VOICE_TIMEOUT', 504) from None


@router.post('/{call_id}/finish')
async def finish(call_id: str, _data: EmptyBody, request: Request, response: Response):
    call = lookup(call_id, request, active=False)
    # No await: finishing immediately prevents an in-flight STT/LLM from committing.
    result = engine.finish_call(call)
    no_store(response)
    return result
