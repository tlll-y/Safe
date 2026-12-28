"""Offline tests: no actual Yandex calls, secrets, or personal data."""
from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

import ai_core as core
import server

VALID_FINAL = {
    'kind': 'final', 'risk': 'high',
    'summary': 'Просьба переводить чужие деньги за вознаграждение — заметный признак риска.',
    'clues': ['Просят принимать чужие средства на личную карту.'],
    'steps': ['Не принимайте чужие переводы.', 'Проверяйте работодателя независимо.'],
    'question': '', 'limitations': 'Без проверки источника нельзя установить все обстоятельства.',
}
VALID_CLARIFY = dict(VALID_FINAL, kind='clarify', risk='insufficient',
                     question='Какие именно действия требуют от вас?',
                     summary='Для разбора пока недостаточно фактов.')
FOLDER = 'b1gonrbegss1l01jb60t'
MODEL = f'gpt://{FOLDER}/qwen3.6-35b-a3b'


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv('AI_PROVIDER', 'yandex_openai')
    monkeypatch.setenv('AI_API_KEY', 'DUMMY_FAKE_TEST_KEY_NOT_REAL')
    monkeypatch.setenv('AI_BASE_URL', core.BASE_URL)
    monkeypatch.setenv('AI_MODEL', MODEL)
    monkeypatch.setenv('YANDEX_FOLDER_ID', FOLDER)
    monkeypatch.setattr(core, 'schema_smoke_passed', lambda _config: True)
    server.sessions.clear()
    server.ip_attempts.clear()
    monkeypatch.setattr(server, 'provider_calls', 0)
    return TestClient(server.app)


def make_reply(expected):
    calls = []
    async def fake_provider(config, messages, *, only_final):
        calls.append((messages, only_final))
        obj = expected[len(calls) - 1] if isinstance(expected, list) else expected
        return json.dumps(obj, ensure_ascii=False), {'total_tokens': 99}
    return fake_provider, calls


def post(client, n, text='Мне предлагают получать чужие переводы.'):
    return client.post('/api/analyze', json={'text': text, 'request_id': f'request_{n:04d}'})


def test_status_never_claims_connection(configured):
    s = configured.get('/api/status')
    assert s.status_code == 200
    assert s.json()['configured'] is True
    assert s.json()['connection_verified'] is False
    assert s.cookies.get(server.COOKIE)
    assert 'httponly' in s.headers['set-cookie'].lower()
    assert 'samesite=strict' in s.headers['set-cookie'].lower()
    assert s.json()['limits']['message_chars'] == core.MAX_MESSAGE_CHARS


def test_smoke_gate_blocks_ui_until_verified(configured, monkeypatch):
    configured.get('/api/status')
    monkeypatch.setattr(core, 'schema_smoke_passed', lambda _config: False)
    r = post(configured, 1)
    assert r.status_code == 503 and r.json()['detail']['code'] == 'SMOKE_REQUIRED'
    assert server.provider_calls == 0
    assert configured.get('/api/status').json()['schema_smoke_passed'] is False


def test_config_fails_closed(configured, monkeypatch):
    configured.get('/api/status')
    monkeypatch.delenv('AI_PROVIDER')
    assert configured.get('/api/status').json()['configured'] is False
    r = post(configured, 1)
    assert r.status_code == 503 and r.json()['detail']['code'] == 'NOT_CONFIGURED'
    monkeypatch.setenv('AI_PROVIDER', 'yandex_openai')
    monkeypatch.setenv('AI_BASE_URL', 'https://another-provider.example/v1')
    assert configured.get('/api/status').json()['configured'] is False


def test_static_only_public(configured):
    for pathname in ('/', '/index.html', '/app.js', '/enhancements.js', '/styles.css'):
        assert configured.get(pathname).status_code == 200
    for pathname in ('/.env', '/.env.example', '/server.py', '/ai_core.py',
                     '/schemas/analysis.json', '/prompts/system.txt', '/README_START.md',
                     '/v01-local-ai.zip', '/requirements.txt'):
        assert configured.get(pathname).status_code in (403, 404)
    js = configured.get('/app.js').text
    assert 'Bearer ' not in js and 'AI_API_KEY' not in js
    assert 'Резервный демонстрационный анализ' not in js
    assert 'localAnalyze(' not in js


def test_turns_two_questions_and_forced_final(configured, monkeypatch):
    fake, calls = make_reply([VALID_CLARIFY, VALID_CLARIFY, VALID_FINAL])
    monkeypatch.setattr(core, 'provider_chat', fake)
    configured.get('/api/status')
    a = post(configured, 1, 'Мне написали насчёт работы.')
    b = post(configured, 2, 'Нужно принимать чужие деньги и пересылать.')
    c = post(configured, 3, 'За это предлагают 10 процентов.')
    assert [x.json()['questions_asked'] for x in (a, b, c)] == [1, 2, 2]
    assert [x.json()['final'] for x in (a, b, c)] == [False, False, True]
    assert [len(x[0]) for x in calls] == [2, 4, 6]
    assert calls[1][0][1]['role'] == 'user'
    assert calls[1][0][1]['content'] == 'Мне написали насчёт работы.'
    assert calls[1][0][3]['content'] == 'Нужно принимать чужие деньги и пересылать.'
    assert calls[2][1] is True
    assert core.schema_for_turn(only_final=calls[2][1])['properties']['kind']['enum'] == ['final']
    assert len([m for m in calls[2][0] if m['role'] == 'user']) == 3
    assert post(configured, 4).status_code == 409
    assert configured.post('/api/new-situation').json()['questions_asked'] == 0
    assert configured.get('/api/status').json()['questions_asked'] == 0


def test_request_idempotency_and_conflict(configured, monkeypatch):
    fake, calls = make_reply(VALID_FINAL)
    monkeypatch.setattr(core, 'provider_chat', fake)
    configured.get('/api/status')
    one = post(configured, 1)
    again = post(configured, 1)
    assert one.status_code == 200 and again.json() == one.json()
    assert len(calls) == 1
    assert post(configured, 1, 'Совсем другой текст').status_code == 409


def test_failed_turn_can_retry_without_double_history(configured, monkeypatch):
    calls = []
    async def unreliable(config, messages, *, only_final):
        calls.append(messages)
        if len(calls) <= 2:
            raise core.SafeError('NETWORK', 503, retryable=True)
        return json.dumps(VALID_FINAL, ensure_ascii=False), {}
    monkeypatch.setattr(core, 'provider_chat', unreliable)
    configured.get('/api/status')
    a = post(configured, 1)
    assert a.status_code == 503 and a.json()['detail']['code'] == 'NETWORK'
    assert configured.get('/api/status').json()['questions_asked'] == 0
    assert server.sessions[next(iter(server.sessions))].turns == []
    b = post(configured, 1)
    assert b.status_code == 200
    assert len(calls) == 3
    assert server.provider_calls == 3
    assert len(server.sessions[next(iter(server.sessions))].turns) == 2


def test_masked_payload_and_history(configured, monkeypatch):
    fake, calls = make_reply(VALID_CLARIFY)
    monkeypatch.setattr(core, 'provider_chat', fake)
    configured.get('/api/status')
    raw = 'Пишут на hello@example.org, звонят +7 (999) 123-45-67, карта 4111 1111 1111 1111, код 123456; просят перевести.'
    r = post(configured, 1, raw)
    assert r.status_code == 200
    text = calls[0][0][-1]['content']
    assert 'hello@example.org' not in text
    assert '4111 1111' not in text
    assert '123456' not in text
    assert '123-45-67' not in text
    assert '[EMAIL_1]' in text and '[CARD_1]' in text and '[OTP_1]' in text
    state = next(iter(server.sessions.values()))
    assert raw not in str(state.turns)
    assert core.sanitized(state.turns[0]['content']) == state.turns[0]['content']


def test_fail_closed_filter_no_call(configured, monkeypatch):
    fake, calls = make_reply(VALID_FINAL)
    monkeypatch.setattr(core, 'provider_chat', fake)
    def broken(_, **kwargs):
        raise core.SafeError('FILTER_ERROR', 422)
    monkeypatch.setattr(core, 'sanitized', broken)
    configured.get('/api/status')
    r = post(configured, 1)
    assert r.status_code == 422
    assert r.json()['detail']['code'] == 'FILTER_ERROR'
    assert calls == [] and server.provider_calls == 0


def test_invalid_response_retries_once_no_leak(configured, monkeypatch):
    async def fake(config, messages, *, only_final):
        return '{"raw":"DO_NOT_LEAK_SENTINEL"}', {}
    monkeypatch.setattr(core, 'provider_chat', fake)
    configured.get('/api/status')
    r = post(configured, 1)
    assert r.status_code == 502 and r.json()['detail']['code'] == 'INVALID_RESPONSE'
    assert 'DO_NOT_LEAK_SENTINEL' not in r.text
    assert server.provider_calls == 2
    assert next(iter(server.sessions.values())).turns == []


def test_output_active_link_not_exposed(configured, monkeypatch):
    fake, calls = make_reply(dict(VALID_FINAL, summary='Откройте https://invalid.example'))
    monkeypatch.setattr(core, 'provider_chat', fake)
    configured.get('/api/status')
    r = post(configured, 1)
    assert r.status_code == 502
    assert 'https://invalid.example' not in r.text


def test_third_clarify_does_not_commit(configured, monkeypatch):
    fake, calls = make_reply([VALID_CLARIFY, VALID_CLARIFY, VALID_CLARIFY, VALID_CLARIFY])
    monkeypatch.setattr(core, 'provider_chat', fake)
    configured.get('/api/status')
    assert post(configured, 1).status_code == 200
    assert post(configured, 2).status_code == 200
    third = post(configured, 3)
    assert third.status_code == 502 and third.json()['detail']['code'] == 'INVALID_RESPONSE'
    assert len(next(iter(server.sessions.values())).turns) == 4
    assert server.sessions[next(iter(server.sessions))].questions == 2


def test_limits_and_budget(configured, monkeypatch):
    fake, calls = make_reply(VALID_FINAL)
    monkeypatch.setattr(core, 'provider_chat', fake)
    configured.get('/api/status')
    assert post(configured, 1, 'a'*3501).status_code == 422
    assert len(calls) == 0
    monkeypatch.setattr(server, 'provider_calls', core.MAX_PROVIDER_REQUESTS)
    r=post(configured, 2)
    assert r.status_code == 429 and r.json()['detail']['code'] == 'BUDGET_LIMIT'
    assert len(calls) == 0


def test_rate_limit_by_ip_across_resets(configured, monkeypatch):
    fake, calls = make_reply(VALID_FINAL)
    monkeypatch.setattr(core, 'provider_chat', fake)
    monkeypatch.setattr(core, 'MAX_IP_HOUR', 1)
    configured.get('/api/status')
    assert post(configured, 1).status_code == 200
    assert configured.post('/api/new-situation').status_code == 200
    r=post(configured, 2)
    assert r.status_code == 429 and r.json()['detail']['code'] == 'RATE_LIMIT'
    assert len(calls) == 1


def test_ttl_discards_server_history(configured, monkeypatch):
    fake, calls = make_reply(VALID_CLARIFY)
    monkeypatch.setattr(core, 'provider_chat', fake)
    configured.get('/api/status')
    assert post(configured, 1).status_code == 200
    original = next(iter(server.sessions.values()))
    original.last_seen -= core.SESSION_TTL_SECONDS + 1
    r=configured.get('/api/status')
    assert r.json()['questions_asked'] == 0
    assert original.sid not in server.sessions


def test_validation_contract():
    assert core.Analysis.model_validate(VALID_FINAL).kind == 'final'
    for invalid in (dict(VALID_FINAL, question='Вы перевели?'),
                    dict(VALID_FINAL, risk='safe'),
                    dict(VALID_FINAL, steps=['один шаг']),
                    dict(VALID_FINAL, extra_field='surprise'),
                    dict(VALID_FINAL, summary='?' * 601)):
        with pytest.raises(Exception):
            core.Analysis.model_validate(invalid)
    assert core.schema_for_turn(only_final=True)['properties']['kind']['enum'] == ['final']
    assert core.BASE_SCHEMA['properties']['kind']['enum'] == ['clarify', 'final']


def test_httpx_exact_yandex_contract(monkeypatch):
    captured = []
    original_client = httpx.AsyncClient
    def mock_client(*args, **kwargs):
        async def handler(request):
            captured.append(request)
            return httpx.Response(200, json={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(VALID_FINAL,ensure_ascii=False)}}],'usage':{'total_tokens':23}})
        return original_client(transport=httpx.MockTransport(handler), **kwargs)
    monkeypatch.setattr(core.httpx, 'AsyncClient', mock_client)
    config = core.AIConfig('FAKE_TEST_KEY', FOLDER, MODEL)
    import asyncio
    content, usage = asyncio.run(core.provider_chat(config, [{'role':'system','content':'Тест'}, {'role':'user','content':'Вымышленная ситуация'}], only_final=True))
    assert json.loads(content)['kind']=='final' and usage['total_tokens']==23
    req=captured[0]
    assert str(req.url) == core.ENDPOINT and req.method=='POST'
    assert req.headers['authorization']=='Api-Key FAKE_TEST_KEY'
    assert req.headers['openai-project']==FOLDER
    assert req.headers['x-data-logging-enabled']=='false'
    body=json.loads(req.content)
    assert body['model']==MODEL
    assert body['response_format']['type']=='json_schema'
    assert body['response_format']['json_schema']['name']=='cifroshield_analysis'
    assert body['response_format']['json_schema']['schema']['properties']['kind']['enum']==['final']
    assert 'json_object' not in str(body) and 'modelUri' not in body and 'text' not in body

@pytest.mark.parametrize('http_status,expected_code', [
    (401, 'AUTH_401'), (403, 'AUTH_403'), (400, 'PROVIDER_CONFIG_400'),
    (404, 'PROVIDER_CONFIG_404'), (422, 'PROVIDER_CONFIG_422')
])
def test_http_errors_are_safe_and_do_not_retry(monkeypatch, http_status, expected_code):
    calls=[]
    original_client=httpx.AsyncClient
    def client(*args, **kwargs):
        async def handler(request):
            calls.append(request)
            return httpx.Response(http_status, json={'exception': 'PROVIDER_SECRET_DO_NOT_PRINT'})
        return original_client(transport=httpx.MockTransport(handler), **kwargs)
    monkeypatch.setattr(core.httpx, 'AsyncClient', client)
    import asyncio
    with pytest.raises(core.SafeError) as info:
        asyncio.run(core.provider_chat(core.AIConfig('FAKE_TEST_KEY', FOLDER, MODEL),
                                       [{'role':'system','content':'Тест'}, {'role':'user','content':'Только тест'}], only_final=True))
    assert info.value.code == expected_code
    assert not info.value.retryable
    assert len(calls) == 1
    assert 'PROVIDER_SECRET' not in str(info.value)


def test_validation_response_does_not_echo_raw_input(configured):
    configured.get('/api/status')
    secret_input='REDACT_THIS_PRIVATE_SAMPLE_' * 140
    r=post(configured, 1, secret_input)
    assert r.status_code==422
    assert r.json()['detail']['code']=='INVALID_REQUEST'
    assert 'REDACT_THIS' not in r.text


def test_qwen_reasoning_disabled_without_changing_schema_and_limits(configured):
    config = core.get_config()
    assert config is not None
    msg = [{'role': 'system', 'content': 'TEST SYSTEM ONLY'},
           {'role': 'user', 'content': 'Вымышленный пример.'}]
    payload = core.provider_payload(config, msg, only_final=True)
    assert payload['model'] == MODEL
    assert payload['reasoning_effort'] == 'none'
    assert payload['max_tokens'] == 900
    assert payload['stream'] is False
    assert payload['response_format']['type'] == 'json_schema'
    assert payload['response_format']['json_schema']['name'] == 'cifroshield_analysis'
    assert payload['response_format']['json_schema']['schema']['properties']['kind']['enum'] == ['final']
    assert 'jsonObject' not in str(payload) and 'modelUri' not in payload


def test_smoke_fingerprint_depends_on_reasoning_mode_and_budget(configured, monkeypatch):
    config = core.get_config()
    initial = core.smoke_fingerprint(config)
    monkeypatch.setattr(core, 'REASONING_EFFORT', 'low')
    assert core.smoke_fingerprint(config) != initial
    monkeypatch.setattr(core, 'REASONING_EFFORT', 'none')
    monkeypatch.setattr(core, 'MAX_OUTPUT_TOKENS', 901)
    assert core.smoke_fingerprint(config) != initial
