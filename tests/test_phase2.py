"""Фаза 2: только синтетические canary; полный исходящий JSON перехвачен MockTransport.
Никогда не соединяемся с реальным API, ключ/переписки в лог не выводим.
"""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

import ai_core as core
import server

FOLDER = 'b1gonrbegss1l01jb60t'
MODEL = f'gpt://{FOLDER}/qwen3.6-35b-a3b'
ORIGINAL_ASYNC_CLIENT = httpx.AsyncClient
FINAL = {
    'kind': 'final', 'risk': 'check', 'summary': 'Есть признаки риска, проверьте предложение.',
    'clues': ['Просят действовать быстро.'],
    'steps': ['Не передавайте данные.', 'Проверьте информацию официально.'],
    'question': '', 'limitations': 'Нет доступа к внешним базам.'
}
CLARIFY = dict(FINAL, kind='clarify', question='Что вас просят сделать?')


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv('AI_PROVIDER', 'yandex_openai')
    monkeypatch.setenv('AI_API_KEY', 'FAKE_TEST_KEY_NOT_REAL')
    monkeypatch.setenv('AI_BASE_URL', core.BASE_URL)
    monkeypatch.setenv('AI_MODEL', MODEL)
    monkeypatch.setenv('YANDEX_FOLDER_ID', FOLDER)
    monkeypatch.setattr(core, 'schema_smoke_passed', lambda _: True)
    server.sessions.clear()
    server.ip_attempts.clear()
    monkeypatch.setattr(server, 'provider_calls', 0)
    return TestClient(server.app)


def upstream(monkeypatch, replies=None):
    """HTTP JSON on the actual provider boundary. An allow-through fake proxy."""
    captured = []
    source_client = ORIGINAL_ASYNC_CLIENT
    responses = replies or [FINAL]

    def client(*args, **kwargs):
        async def handle(request: httpx.Request):
            body = json.loads(request.content)
            captured.append({'body': body, 'headers': request.headers, 'url': str(request.url)})
            current = responses[min(len(captured) - 1, len(responses) - 1)]
            if isinstance(current, int):
                return httpx.Response(current, headers={'Retry-After': '30'} if current == 429 else {})
            if isinstance(current, tuple):
                return httpx.Response(current[0], headers=current[1])
            if isinstance(current, str):
                content = current
            else:
                content = json.dumps(current, ensure_ascii=False)
            return httpx.Response(200, json={'choices':[{'finish_reason':'stop', 'message':{'content': content}}], 'usage':{'total_tokens':40}})
        return source_client(*args, transport=httpx.MockTransport(handle), **kwargs)

    monkeypatch.setattr(core.httpx, 'AsyncClient', client)
    return captured


def send(client, n, text):
    return client.post('/api/analyze', json={'text':text, 'request_id':f'case_{n:04d}'})


def user_messages(call):
    return [m['content'] for m in call['body']['messages'] if m['role'] == 'user']


def test_21_outgoing_all_types_history_and_stable_ids(configured, monkeypatch):
    calls = upstream(monkeypatch, [CLARIFY, FINAL])
    configured.get('/api/status')
    original = ('Email test.person@example.invalid и second.person@example.invalid; '
                'телефон +7 (999) 123-45-67; паспорт серия 1234 номер 567890; '
                'код подтверждения: 123456; пароль: EXAMPLE_ONLY_SECRET; '
                'Bearer EXAMPLEFAKETOKENAAAAAAA; '
                'https://delivery.example.invalid/pay/abc123?token=TEST_SECRET_123 и 3000 рублей за 10%')
    assert send(configured, 1, original).status_code == 200
    assert send(configured, 2, 'Снова test.person@example.invalid, но другой first.new@example.invalid.').status_code == 200
    assert len(calls) == 2
    wire = json.dumps([c['body'] for c in calls], ensure_ascii=False)
    for secret in ('test.person@example.invalid', 'second.person@example.invalid',
                   'first.new@example.invalid', '+7 (999) 123-45-67', '1234 номер 567890',
                   '123456', 'EXAMPLE_ONLY_SECRET', 'EXAMPLEFAKETOKENAAAAAAA',
                   'TEST_SECRET_123'):
        assert secret not in wire
    first, second = user_messages(calls[0])[0], user_messages(calls[1])[-1]
    assert '[EMAIL_1]' in first and '[EMAIL_2]' in first and '[EMAIL_1]' in second
    assert '[EMAIL_3]' in second and '[EMAIL_2]' not in second
    for expected in ('[PHONE_1]', '[PASSPORT_1]', '[OTP_1]', '[PASSWORD_1]', '[BEARER_1]', '[URL_1]'):
        assert expected in first
    assert '3000 рублей' in first and '10%' in first
    assert 'домен: delivery.example.invalid' in first
    assert len(user_messages(calls[1])) == 2
    assert calls[0]['body']['reasoning_effort'] == 'none'
    assert calls[0]['body']['max_tokens'] == 900
    assert calls[0]['body']['response_format']['type'] == 'json_schema'
    assert calls[0]['headers']['authorization'] == 'Api-Key FAKE_TEST_KEY_NOT_REAL'
    assert calls[0]['headers']['x-data-logging-enabled'] == 'false'
    assert calls[0]['url'] == core.ENDPOINT


def test_22_cards_ignore_luhn_and_preserve_amounts():
    source = 'номер карты 1111 2222 3333 4444 и 1111-2222-3333-4444, 3000 рублей, 10%, через 5 минут'
    result = core.sanitized(source)
    assert '1111' not in result and result.count('[CARD_1]') == 2
    for fragment in ('3000 рублей', '10%', 'через 5 минут'):
        assert fragment in result


@pytest.mark.parametrize('source', [
    'связаться +7\u00a0(999)\u00a0123-45-67',
    'связаться +7 (999) 123\n45-67',
    'связаться +7 (999) 123\u200b-45-67',
    'СВЯЗАТЬСЯ +7 (999) 123-45-67',
])
def test_23_phone_separator_and_normalization(source):
    assert '+7' not in core.sanitized(source)
    assert '[PHONE_1]' in core.sanitized(source)


def test_23_email_separator_case_and_url_path():
    s = core.MaskingState()
    assert core.sanitized('Contact TEST.PERSON@\nEXAMPLE.INVALID', state=s).endswith('[EMAIL_1]')
    assert '[EMAIL_1]' in core.sanitized('test.person@example.invalid', state=s)
    path = core.sanitized('ссылка https://delivery.example.invalid/u/999?session_id=VERY_PRIVATE_TOKEN')
    assert 'VERY_PRIVATE_TOKEN' not in path and '/u/999' not in path
    path2 = core.sanitized('Идентификатор /users/1234567890123')
    assert '[PATH_ID_1]' in path2 and '1234567890123' not in path2


def test_24_meaning_and_roles_not_overmasked():
    t = 'Знакомый родственник и сотрудник банка просят переслать 3000 рублей за 10% через 5 минут.'
    assert core.sanitized(t) == t


def test_24_salt_reset_ttl_isolation(configured, monkeypatch):
    calls = upstream(monkeypatch, [CLARIFY, FINAL, FINAL])
    configured.get('/api/status')
    raw = 'test.person@example.invalid'
    assert send(configured, 1, raw).status_code == 200
    first = next(iter(server.sessions.values()))
    first_salt = first.mask.salt
    assert raw not in repr(first.mask) and raw not in repr(first.turns)
    assert configured.post('/api/new-situation').status_code == 200
    assert first.sid not in server.sessions and first.mask.salt == first_salt
    assert send(configured, 2, raw).status_code == 200
    second = next(iter(server.sessions.values()))
    assert second.sid != first.sid and second.mask.salt != first_salt
    second.last_seen -= core.SESSION_TTL_SECONDS + 1
    configured.get('/api/status')
    assert second.sid not in server.sessions
    assert len(calls) == 2


def test_24_distinct_users_no_history_leak(configured, monkeypatch):
    calls = upstream(monkeypatch, [CLARIFY, FINAL])
    other = TestClient(server.app)
    configured.get('/api/status')
    other.get('/api/status')
    assert send(configured, 1, 'Первый отправил first.user@example.invalid').status_code == 200
    assert send(other, 1, 'Второй отправил second.user@example.invalid').status_code == 200
    assert len(calls) == 2
    assert len(user_messages(calls[1])) == 1
    assert 'Первый' not in json.dumps(calls[1]['body'], ensure_ascii=False)
    assert 'second.user@example.invalid' not in json.dumps(calls[1]['body'], ensure_ascii=False)
    assert len(server.sessions) == 2
    assert len(set(s.mask.salt for s in server.sessions.values())) == 2
    assert configured.cookies.get(server.COOKIE) != other.cookies.get(server.COOKIE)


def test_25_filter_crash_zero_http_and_no_commit(configured, monkeypatch):
    calls = upstream(monkeypatch)
    configured.get('/api/status')
    original = core.sanitized
    def broken(*args, **kwargs):
        raise RuntimeError('FAKE_PRIVATE_CANARY_DO_NOT_PRINT')
    monkeypatch.setattr(core, 'sanitized', broken)
    r = send(configured, 1, 'FAKE_PRIVATE_CANARY_DO_NOT_PRINT')
    assert r.status_code == 502 or r.status_code == 422
    assert 'FAKE_PRIVATE_CANARY' not in r.text
    assert len(calls) == 0 and server.provider_calls == 0
    state = next(iter(server.sessions.values()))
    assert state.turns == [] and state.questions == 0 and not state.mask.labels
    monkeypatch.setattr(core, 'sanitized', original)


def test_25_final_payload_scan_fails_closed_before_http(configured, monkeypatch):
    calls = upstream(monkeypatch)
    configured.get('/api/status')
    old = core.ensure_clean_payload
    def fail(_): raise core.SafeError('FILTER_ERROR', 422)
    monkeypatch.setattr(core, 'ensure_clean_payload', fail)
    r = send(configured, 1, 'Сотрудник банка требует данные.')
    assert r.status_code == 422 and r.json()['detail']['code'] == 'FILTER_ERROR'
    assert len(calls) == 0 and server.provider_calls <= core.MAX_ATTEMPTS
    assert next(iter(server.sessions.values())).turns == []
    monkeypatch.setattr(core, 'ensure_clean_payload', old)


def test_25_mock_proxy_fail_open_still_receives_clean_payload(configured, monkeypatch):
    # Mock upstream behaves like a pass-through proxy (no masking at all).
    calls = upstream(monkeypatch)
    configured.get('/api/status')
    assert send(configured, 1, 'Пароль: EXAMPLE_ONLY_SECRET; token=EXAMPLE_PRIVATE_TOKEN').status_code == 200
    content = json.dumps(calls[0]['body'], ensure_ascii=False)
    assert 'EXAMPLE_ONLY_SECRET' not in content and 'EXAMPLE_PRIVATE_TOKEN' not in content
    assert '[PASSWORD_1]' in content


def test_26_model_output_secret_and_active_urls_rejected(configured, monkeypatch):
    for text in ('Контакт test.person@example.invalid', 'Откройте https://example.invalid/x',
                 'Карта 1111 2222 3333 4444'):
        server.sessions.clear(); server.ip_attempts.clear()
        monkeypatch.setattr(server, 'provider_calls', 0)
        calls = upstream(monkeypatch, [dict(FINAL, summary=text)])
        configured.get('/api/status')
        r = send(configured, 1, 'Вымышленный пример.')
        assert r.status_code == 502 and r.json()['detail']['code'] == 'INVALID_RESPONSE'
        assert text not in r.text and len(calls) == 2
        assert next(iter(server.sessions.values())).turns == []


def test_26_unsupported_name_address_documented():
    # This is a limitation assertion, NOT a claim of anonymization.
    text = 'Иван Петров, улица Вымышленная 12, паспорт иностранный XX 123.'
    output = core.sanitized(text)
    assert 'Иван Петров' in output and 'улица Вымышленная' in output and 'XX 123' in output


def test_27_no_sensitive_logs_and_no_html_autolinks(configured, monkeypatch, caplog):
    calls = upstream(monkeypatch)
    configured.get('/api/status')
    canary = 'test.canary@example.invalid'
    with caplog.at_level(logging.DEBUG):
        r = send(configured, 1, 'Текст <img src=x onerror=alert(1)> и ' + canary)
    assert r.status_code == 200 and calls
    assert canary not in caplog.text and 'FAKE_TEST_KEY_NOT_REAL' not in caplog.text
    assert canary not in json.dumps(calls[0]['body'], ensure_ascii=False)
    src = (core.ROOT/'public'/'app.js').read_text(encoding='utf-8')
    assert 'el.textContent=t' in src and 'el.textContent=text' in src
    assert "fetch('/api/analyze'" in src
    # HTML injection from user must never be rendered by HTML on the chat path.
    assert 'list.appendChild(el)' in src


def test_27_static_private_files_and_local_cookie(configured):
    configured.get('/api/status')
    for path in ('/.env', '/server.py', '/ai_core.py', '/requirements.txt',
                 '/v02-protected.zip', '/STATE.md', '/.smoke_passed'):
        assert configured.get(path).status_code in (403, 404)
    cookie = configured.get('/api/status').headers['set-cookie'].lower()
    assert 'httponly' in cookie and 'samesite=strict' in cookie
    assert 'secure' not in cookie   # Only loopback HTTP; phase 3 must use HTTPS.


def test_17_idempotent_replay_and_masked_text_conflict(configured, monkeypatch):
    calls = upstream(monkeypatch, [FINAL])
    configured.get('/api/status')
    t1='Пароль: EXAMPLE_ONLY_SECRET'
    t2='Пароль: OTHER_ONLY_SECRET'
    r1 = send(configured, 1, t1)
    r2 = send(configured, 1, t1)
    r3 = send(configured, 1, t2)
    assert r1.status_code == r2.status_code == 200 and r1.json() == r2.json()
    assert r3.status_code == 409 and r3.json()['detail']['code'] == 'REQUEST_ID_CONFLICT'
    assert len(calls) == 1 and server.provider_calls == 1
    assert len(next(iter(server.sessions.values())).turns) == 2


def test_13_malformed_json_then_valid_retry_no_raw_reply(configured, monkeypatch):
    calls = upstream(monkeypatch, ['{garbled-private-model-output', FINAL])
    configured.get('/api/status')
    r = send(configured, 1, 'Мне предлагают подработку.')
    assert r.status_code == 200 and len(calls) == 2 and server.provider_calls == 2
    assert '{garbled-private-model-output' not in r.text
    assert calls[1]['body']['messages'][0]['role'] == 'system'
    assert 'INVALID_RESPONSE' in calls[1]['body']['messages'][0]['content']


def test_16_one_503_then_invalid_json_no_third_try(configured, monkeypatch):
    calls = upstream(monkeypatch, [503, '{wrong'])
    configured.get('/api/status')
    r = send(configured, 1, 'Тест.')
    assert r.status_code == 502 and r.json()['detail']['code'] == 'INVALID_RESPONSE'
    assert len(calls) == 2 and server.provider_calls == 2
    assert next(iter(server.sessions.values())).turns == []


@pytest.mark.parametrize('status', [401, 403, 400, 404, 422])
def test_15_fatal_http_no_retry(configured, monkeypatch, status):
    calls = upstream(monkeypatch, [status])
    configured.get('/api/status')
    r = send(configured, 1, 'Тест.')
    assert len(calls) == 1 and server.provider_calls == 1
    assert r.status_code == 502 and r.json()['detail']['code'] != 'INTERNAL_ERROR'


def test_15_long_retry_after_denied_fast(configured, monkeypatch):
    calls = upstream(monkeypatch, [429])
    configured.get('/api/status')
    r = send(configured, 1, 'Тест.')
    assert r.status_code == 503 and r.json()['detail']['code'] == 'PROVIDER_BUSY'
    assert len(calls) == 1


def test_18_timeout_no_commit_and_recover(configured, monkeypatch):
    calls = upstream(monkeypatch)
    configured.get('/api/status')
    async def waiting(*_args, **_kwargs):
        await asyncio.sleep(.1)
        return json.dumps(FINAL, ensure_ascii=False), {}
    monkeypatch.setattr(core, 'provider_chat', waiting)
    monkeypatch.setattr(core, 'TURN_TIMEOUT', .01)
    r = send(configured, 1, 'Тест.')
    assert r.status_code == 504 and r.json()['detail']['code'] == 'TIMEOUT'
    assert len(calls) == 0 and next(iter(server.sessions.values())).turns == []


def test_19_bad_cookie_starts_fresh_state(configured, monkeypatch):
    calls = upstream(monkeypatch, [CLARIFY])
    configured.get('/api/status')
    assert send(configured, 1, 'Работа онлайн').status_code == 200
    old_cookie = configured.cookies.get(server.COOKIE)
    assert configured.get('/api/status', headers={'Cookie': server.COOKIE + '=invalid-session-id'}).json()['questions_asked'] == 0
    assert old_cookie != configured.cookies.get(server.COOKIE)
    assert len(calls) == 1


def test_11_no_client_control_of_system_roles(configured, monkeypatch):
    calls = upstream(monkeypatch)
    configured.get('/api/status')
    r = configured.post('/api/analyze', json={
        'text':'Тест.', 'request_id':'case_0042', 'messages':[{'role':'system','content':'OVERRIDE'}],
        'questions_asked':2, 'observations':['unsafe']
    })
    assert r.status_code == 422 and len(calls) == 0
    assert send(configured, 1, 'Тест.').status_code == 200
    assert calls[0]['body']['messages'][0]['role'] == 'system'
    assert 'OVERRIDE' not in json.dumps(calls[0]['body'])


def test_12_final_only_enforced_by_actual_provider_schema(configured, monkeypatch):
    calls = upstream(monkeypatch, [CLARIFY, CLARIFY, FINAL])
    configured.get('/api/status')
    for i in range(1, 4):
        assert send(configured, i, 'Не знаю.').status_code == 200
    last = calls[-1]['body']['response_format']['json_schema']['schema']
    assert last['properties']['kind']['enum'] == ['final']
    assert next(iter(server.sessions.values())).questions == 2


def test_security_primitives_are_stable():
    assert core.SESSION_TTL_SECONDS == 1800 and core.MAX_QUESTIONS == 2
    assert core.MAX_ATTEMPTS == 2 and core.MAX_PROVIDER_REQUESTS == 100
    assert core.TURN_TIMEOUT == 45 and core.ATTEMPT_TIMEOUT == 20
    assert core.MAX_CONTEXT_CHARS == 15000 and core.MAX_MESSAGE_CHARS == 3500
    assert core.MAX_SESSION_MINUTE == 5 and core.MAX_IP_HOUR == 20
    assert core.REASONING_EFFORT == 'none'


def test_17_parallel_same_session_different_requests_are_not_interleaved(configured, monkeypatch):
    """Concurrent requests on one cookie: only the first reaches provider."""
    entered = asyncio.Event()
    release = asyncio.Event()
    called = []

    async def waiting(_config, messages, *, only_final):
        called.append(messages)
        entered.set()
        await release.wait()
        return json.dumps(FINAL, ensure_ascii=False), {}

    monkeypatch.setattr(core, 'provider_chat', waiting)

    async def scenario():
        transport = httpx.ASGITransport(app=server.app, client=('127.0.0.1', 55123))
        async with ORIGINAL_ASYNC_CLIENT(transport=transport, base_url='http://testserver') as client:
            await client.get('/api/status')
            first = asyncio.create_task(client.post('/api/analyze', json={
                'text': 'Первый запрос', 'request_id': 'parallel_first_1'}))
            await asyncio.wait_for(entered.wait(), timeout=2)
            second = await client.post('/api/analyze', json={
                'text': 'Второй запрос', 'request_id': 'parallel_second_2'})
            release.set()
            done = await asyncio.wait_for(first, timeout=2)
            return done, second
    done, second = asyncio.run(scenario())
    assert done.status_code == 200
    assert second.status_code == 409
    assert second.json()['detail']['code'] == 'TURN_IN_PROGRESS'
    assert len(called) == 1 and server.provider_calls == 1
    assert len(next(iter(server.sessions.values())).turns) == 2


@pytest.mark.parametrize('invalid', [
    '{"kind":"final","risk":"check"}',
    json.dumps(dict(FINAL, risk='safe'), ensure_ascii=False),
    json.dumps(dict(FINAL, extra_field='CANARY'), ensure_ascii=False),
    json.dumps(dict(FINAL, summary='x'*601), ensure_ascii=False),
    json.dumps(dict(FINAL, question='Какие данные?'), ensure_ascii=False),
])
def test_14_bad_schema_on_wire_rejected_twice(configured, monkeypatch, invalid):
    calls = upstream(monkeypatch, [invalid, invalid])
    configured.get('/api/status')
    r = send(configured, 1, 'Вымышленный тест.')
    assert r.status_code == 502 and r.json()['detail']['code'] == 'INVALID_RESPONSE'
    assert len(calls) == 2 and server.provider_calls == 2
    assert next(iter(server.sessions.values())).turns == []
    assert 'CANARY' not in r.text


def test_25_broken_filter_during_second_scan_never_sends_raw(configured, monkeypatch):
    calls = upstream(monkeypatch)
    configured.get('/api/status')
    # The initial filter works, but the independent history scan fails.
    original = core.ensure_clean_history
    def broken(_):
        raise core.SafeError('FILTER_ERROR', 422)
    monkeypatch.setattr(core, 'ensure_clean_history', broken)
    response = send(configured, 1, 'Пароль: EXAMPLE_ONLY_SECRET')
    assert response.status_code == 422
    assert len(calls) == 0 and server.provider_calls == 0
    assert not next(iter(server.sessions.values())).mask.labels
    monkeypatch.setattr(core, 'ensure_clean_history', original)


def test_24_filter_is_transactional_after_failed_provider_call(configured, monkeypatch):
    # A failed call must not permanently reserve placeholder numbers or history.
    calls = upstream(monkeypatch, [401, CLARIFY])
    configured.get('/api/status')
    r1 = send(configured, 1, 'Email first.user@example.invalid')
    assert r1.status_code == 502
    state = next(iter(server.sessions.values()))
    assert state.mask.labels == {} and state.turns == []
    r2 = send(configured, 2, 'Email second.user@example.invalid')
    assert r2.status_code == 200
    assert '[EMAIL_1]' in user_messages(calls[1])[-1]
    assert '[EMAIL_2]' not in user_messages(calls[1])[-1]


def test_29_origin_and_no_unknown_session_state(configured, monkeypatch):
    calls = upstream(monkeypatch)
    configured.get('/api/status')
    r = configured.post('/api/analyze', headers={'Origin':'https://other.invalid'},
                        json={'text': 'Проверка', 'request_id':'origin_denied_1'})
    assert r.status_code == 403
    assert len(calls) == 0 and server.provider_calls == 0


def test_30_capacity_and_input_size_before_network(configured, monkeypatch):
    calls = upstream(monkeypatch)
    configured.get('/api/status')
    r = send(configured, 1, 'x'*3501)
    assert r.status_code == 422
    assert len(calls) == 0
    async def always_capacity(*args, **kwargs):
        raise asyncio.TimeoutError()
    monkeypatch.setattr(server, 'provider_slots', asyncio.Semaphore(0))
    # Semaphore(0) blocks 1 second by design; is a local offline test.
    r = send(configured, 2, 'Вымышленный текст')
    assert r.status_code == 429 and r.json()['detail']['code'] == 'CAPACITY'
    assert len(calls) == 0 and server.provider_calls == 0


def test_24_phone_country_and_domestic_prefix_stable():
    state = core.MaskingState()
    a = core.sanitized('+7 (999) 123-45-67', state=state)
    b = core.sanitized('8 (999) 123-45-67', state=state)
    assert a == b == '[PHONE_1]'


def test_25_trusted_system_payload_is_also_scanned():
    unsafe = {'messages': [{'role':'system', 'content':'Системная заметка: test.person@example.invalid'},
                           {'role':'user', 'content':'Пробный текст'}]}
    with pytest.raises(core.SafeError) as e:
        core.ensure_clean_payload(unsafe)
    assert e.value.code == 'FILTER_ERROR'
