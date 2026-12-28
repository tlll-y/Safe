"""Offline-only tests of safe diagnostics; the real Qwen API is never contacted."""
from __future__ import annotations

import asyncio
import copy
import json
import re

import httpx
import pytest

import ai_core as core
import server
from test_phase2 import configured, send, upstream, MODEL, FOLDER, ORIGINAL_ASYNC_CLIENT
from test_phase2_r3 import SITUATION, MODEL_SITUATION, GOOD, BAD_LEGAL, BAD_CONTRACT, BAD_BLOCK, changed


def json_string(obj):
    return json.dumps(obj, ensure_ascii=False)


def invalid(content, expected, *, only_final=False):
    with pytest.raises(core.SafeError) as exc:
        core.validate_model_reply(content, only_final=only_final)
    assert exc.value.code == 'INVALID_RESPONSE'
    assert exc.value.status == 502
    assert exc.value.retryable
    assert exc.value.diagnostic_category == expected
    assert 'DO_NOT_LOG' not in str(exc.value)
    return exc.value


@pytest.mark.parametrize('content', [
    '{truncated-DO_NOT_LOG', '', 'not json', '{"kind": DO_NOT_LOG}',
])
def test_format_invalid_separate_from_schema(content):
    invalid(content, 'FORMAT_INVALID')


@pytest.mark.parametrize('broken', [
    dict(GOOD, steps=None),
    dict(GOOD, risk='totally_safe'),
    dict(GOOD, question='Почему?'),
    dict(GOOD, steps=['одна строка']),
    dict(GOOD, unexpected='DO_NOT_LOG'),
    dict(GOOD, summary='X' * 601),
    dict(GOOD, kind='clarify', question=''),
])
def test_pydantic_schema_invalid(broken):
    invalid(json_string(broken), 'SCHEMA_INVALID')


def test_final_only_restriction_is_schema_invalid():
    model = dict(GOOD, kind='clarify', question='Какие действия?')
    invalid(json_string(model), 'SCHEMA_INVALID', only_final=True)


@pytest.mark.parametrize('text', [
    'Перейдите на https://unsafe.example.invalid/secret',
    'Никому не сообщайте пароль: DO_NOT_LOG',
    'Пишите на fake.private@example.invalid',
])
def test_output_safety_internal_category(text):
    invalid(json_string(dict(GOOD, summary=text)), 'OUTPUT_SAFETY')


def test_safe_error_only_allowlisted_categories():
    for category in core.REJECTION_CATEGORIES:
        err = core.SafeError('INVALID_RESPONSE', diagnostic_category=category)
        assert err.diagnostic_category == category
        assert str(err) == 'INVALID_RESPONSE'
    bad = core.SafeError('INVALID_RESPONSE', diagnostic_category='DO_NOT_LOG_NEWLINE\nSECRET')
    assert bad.diagnostic_category is None
    assert bad.code == 'INVALID_RESPONSE'
    for category in ('LEGAL_CLAIM', 'UNSUPPORTED_CONTRACT', 'CARD_BLOCK_ASSUMPTION'):
        err = core.SafeError('INVALID_RESPONSE', retryable=True, repair_hint=category)
        assert err.diagnostic_category == category


@pytest.mark.parametrize('field,phrase,expected', [
    ('summary', BAD_LEGAL, 'LEGAL_CLAIM'),
    ('clues', BAD_CONTRACT, 'UNSUPPORTED_CONTRACT'),
    ('steps', BAD_BLOCK, 'CARD_BLOCK_ASSUMPTION'),
])
def test_semantic_internal_category(field, phrase, expected):
    obj = changed(field, phrase)
    reply = core.validate_model_reply(json_string(obj), only_final=False)
    with pytest.raises(core.SafeError) as exc:
        core.validate_transfer_scenario(reply, user_turns=[SITUATION])
    assert exc.value.code == 'INVALID_RESPONSE'
    assert exc.value.diagnostic_category == exc.value.repair_hint == expected
    assert phrase not in str(exc.value)


def test_valid_reply_and_known_good_semantics_unchanged():
    result = core.validate_model_reply(json_string(GOOD), only_final=True)
    core.validate_transfer_scenario(result, user_turns=[SITUATION])
    assert result.summary == GOOD['summary']


# The adapter is given only an in-process HTTP MockTransport, never a real socket.
@pytest.mark.parametrize('wire_json,expected_category', [
    ({'choices': []}, 'PROVIDER_RESPONSE_INVALID'),
    ({'choices': [{'finish_reason': 'length', 'message': {'content': '{}'}}]}, 'PROVIDER_RESPONSE_INVALID'),
    ({'choices': [{'finish_reason': 'stop', 'message': {}}]}, 'PROVIDER_RESPONSE_INVALID'),
    ({'choices': [{'finish_reason': 'stop', 'message': {'content': None}}]}, 'PROVIDER_RESPONSE_INVALID'),
    ([], 'PROVIDER_RESPONSE_INVALID'),
])
def test_provider_shape_invalid_and_transport_counts(monkeypatch, wire_json, expected_category):
    seen = []
    def client(*args, **kwargs):
        async def handle(req):
            seen.append(req)
            return httpx.Response(200, json=wire_json)
        return ORIGINAL_ASYNC_CLIENT(*args, transport=httpx.MockTransport(handle), **kwargs)
    monkeypatch.setattr(core.httpx, 'AsyncClient', client)
    obs = core.TransportObservation()
    token = core.ACTIVE_TRANSPORT.set(obs)
    try:
        with pytest.raises(core.SafeError) as exc:
            asyncio.run(core.provider_chat(
                core.AIConfig('NOT_REAL_KEY', FOLDER, MODEL),
                [{'role':'system','content':'Тест'}, {'role':'user','content':'Пример'}],
                only_final=False))
    finally:
        core.ACTIVE_TRANSPORT.reset(token)
    assert exc.value.code == 'INVALID_RESPONSE'
    assert exc.value.diagnostic_category == expected_category
    assert obs.http_post_invocations == obs.http_responses == len(seen) == 1


def test_provider_unparseable_http_json_not_format_invalid(monkeypatch):
    def client(*args, **kwargs):
        async def handle(req):
            return httpx.Response(200, content=b'not a JSON response')
        return ORIGINAL_ASYNC_CLIENT(*args, transport=httpx.MockTransport(handle), **kwargs)
    monkeypatch.setattr(core.httpx, 'AsyncClient', client)
    with pytest.raises(core.SafeError) as exc:
        asyncio.run(core.provider_chat(
            core.AIConfig('NOT_REAL_KEY', FOLDER, MODEL),
            [{'role':'system','content':'Тест'}, {'role':'user','content':'Пример'}],
            only_final=False))
    assert exc.value.code == 'INVALID_RESPONSE'
    assert exc.value.diagnostic_category == 'PROVIDER_RESPONSE_INVALID'


def test_transport_ledger_token_metadata_from_failed_choice(monkeypatch):
    def client(*args, **kwargs):
        async def handle(req):
            return httpx.Response(200, json={
                'choices': [], 'usage': {'prompt_tokens': 11, 'completion_tokens': 17,
                                       'total_tokens': 28, 'private': 'DO_NOT_LOG'}})
        return ORIGINAL_ASYNC_CLIENT(*args, transport=httpx.MockTransport(handle), **kwargs)
    monkeypatch.setattr(core.httpx, 'AsyncClient', client)
    obs = core.TransportObservation()
    token = core.ACTIVE_TRANSPORT.set(obs)
    try:
        with pytest.raises(core.SafeError):
            asyncio.run(core.provider_chat(
                core.AIConfig('NOT_REAL_KEY', FOLDER, MODEL),
                [{'role':'system','content':'Тест'}, {'role':'user','content':'Пример'}],
                only_final=False))
    finally:
        core.ACTIVE_TRANSPORT.reset(token)
    assert obs.usage == {'prompt_tokens':11,'completion_tokens':17,'total_tokens':28}
    assert 'DO_NOT_LOG' not in repr(obs)


@pytest.mark.parametrize('raw,expected', [
    ({'prompt_tokens':15,'completion_tokens':8,'total_tokens':23}, {'prompt_tokens':15,'completion_tokens':8,'total_tokens':23}),
    ({'prompt_tokens':True,'completion_tokens':-2,'total_tokens':'DO_NOT_LOG'}, {}),
    ({'prompt_tokens':9999999999, 'total_tokens':0}, {'total_tokens':0}),
    ({'prompt_tokens':11,'unrecognized':'DO_NOT_LOG'}, {'prompt_tokens':11}),
    (None, {}),
    ('raw.DO_NOT_LOG', {}),
])
def test_usage_numeric_only_allowlist(raw, expected):
    assert core.safe_usage(raw) == expected


def test_provider_real_mock_two_rejections_console_diagnostics(configured, monkeypatch, capfd):
    # Uses the real server and real adapter but replaces httpx transport with fake HTTP.
    wire = [changed('summary', BAD_LEGAL), changed('clues', BAD_CONTRACT)]
    counter = []
    def client(*args, **kwargs):
        async def handle(req):
            counter.append(req)
            content = json_string(wire[len(counter)-1])
            return httpx.Response(200, json={
                'choices':[{'finish_reason':'stop','message':{'content':content}}],
                'usage': {'prompt_tokens': 88 + len(counter),
                          'completion_tokens': 19, 'total_tokens': 108 + len(counter),
                          'private': 'DO_NOT_LOG'}
            })
        return ORIGINAL_ASYNC_CLIENT(*args, transport=httpx.MockTransport(handle), **kwargs)
    monkeypatch.setattr(core.httpx, 'AsyncClient', client)
    configured.get('/api/status')
    result = send(configured, 1, MODEL_SITUATION)
    output = capfd.readouterr()
    both = output.out + output.err
    assert result.status_code == 502
    assert result.json()['detail']['code'] == 'INVALID_RESPONSE'
    assert 'CIFRO_DIAG outcome=INVALID_RESPONSE' in both
    assert 'adapter_invocations=2' in both
    assert 'http_post_invocations=2' in both and 'http_responses=2' in both
    assert 'attempts=1:LEGAL_CLAIM,2:UNSUPPORTED_CONTRACT' in both
    assert '1:(prompt_tokens=89,completion_tokens=19,total_tokens=109)' in both
    assert '2:(prompt_tokens=90,completion_tokens=19,total_tokens=110)' in both
    for forbidden in [BAD_LEGAL, BAD_CONTRACT, 'DO_NOT_LOG', 'Api-Key', 'Authorization',
                      SITUATION, 'NOT_REAL_KEY', 'FAKE_TEST_KEY_NOT_REAL', 'Traceback']:
        assert forbidden not in both
        assert forbidden not in result.text
    assert len(counter) == server.provider_calls == 2
    assert server.sessions[next(iter(server.sessions))].turns == []
    assert server.sessions[next(iter(server.sessions))].handled == {}


def test_one_rejected_then_fixed_records_both_attempts(configured, monkeypatch, capfd):
    replies = [changed('summary', BAD_LEGAL), GOOD]
    requests = upstream(monkeypatch, replies)
    configured.get('/api/status')
    response = send(configured, 1, MODEL_SITUATION)
    out = capfd.readouterr().err
    assert response.status_code == 200 and len(requests) == 2
    assert 'outcome=ACCEPTED' in out
    assert 'attempts=1:LEGAL_CLAIM,2:ACCEPTED' in out
    assert 'adapter_invocations=2' in out
    assert 'usage=1:(total_tokens=40);2:(total_tokens=40)' in out
    assert BAD_LEGAL not in response.text and BAD_LEGAL not in out


def test_missing_usage_logged_as_unavailable_not_zero(configured, monkeypatch, capfd):
    async def fake_adapter(config, messages, *, only_final):
        return json_string(changed('clues', BAD_CONTRACT)), {}
    monkeypatch.setattr(core, 'provider_chat', fake_adapter)
    configured.get('/api/status')
    resp = send(configured, 1, MODEL_SITUATION)
    log = capfd.readouterr().err
    assert resp.status_code == 502
    assert 'adapter_invocations=2 http_post_invocations=0 http_responses=0' in log
    assert 'usage=1:(unavailable);2:(unavailable)' in log
    assert 'attempts=1:UNSUPPORTED_CONTRACT,2:UNSUPPORTED_CONTRACT' in log


def test_two_different_validation_categories(configured, monkeypatch, capfd):
    sequence = ['{not-json', json_string(dict(GOOD, steps=None))]
    async def fake_adapter(config, messages, *, only_final):
        return sequence.pop(0), {}
    monkeypatch.setattr(core, 'provider_chat', fake_adapter)
    configured.get('/api/status')
    response = send(configured, 1, 'Мне предлагают работу.')
    assert response.status_code == 502
    assert response.json()['detail']['code'] == 'INVALID_RESPONSE'
    log = capfd.readouterr().err
    assert 'attempts=1:FORMAT_INVALID,2:SCHEMA_INVALID' in log
    assert 'http_post_invocations=0 http_responses=0' in log


def test_network_post_invoked_but_no_response_not_claimed_delivered(configured, monkeypatch, capfd):
    def client(*args, **kwargs):
        async def handle(req):
            raise httpx.ConnectError('DO_NOT_LOG', request=req)
        return ORIGINAL_ASYNC_CLIENT(*args, transport=httpx.MockTransport(handle), **kwargs)
    monkeypatch.setattr(core.httpx, 'AsyncClient', client)
    configured.get('/api/status')
    response = send(configured, 1, 'Мне предлагают работу.')
    assert response.status_code == 503
    assert response.json()['detail']['code'] == 'NETWORK'
    log = capfd.readouterr().err
    assert 'adapter_invocations=2 http_post_invocations=2 http_responses=0' in log
    assert 'attempts=1:UNCLASSIFIED,2:UNCLASSIFIED' in log
    assert 'DO_NOT_LOG' not in log


def test_corrections_dont_leak_response_to_second_provider_call(configured, monkeypatch, capfd):
    seen = []
    async def fake_adapter(config, messages, *, only_final):
        seen.append(messages)
        return json_string(changed('summary', BAD_LEGAL)), {'private_text':'DO_NOT_LOG'}
    monkeypatch.setattr(core, 'provider_chat', fake_adapter)
    configured.get('/api/status')
    result = send(configured, 1, MODEL_SITUATION)
    assert result.status_code == 502 and len(seen) == 2
    assert BAD_LEGAL not in json.dumps(seen[1], ensure_ascii=False)
    assert 'LEGAL_CLAIM' in seen[1][0]['content']
    assert 'DO_NOT_LOG' not in capfd.readouterr().err
    assert len(server.sessions[next(iter(server.sessions))].turns) == 0


def test_no_diagnostics_exposed_by_status_or_analyze(configured, monkeypatch, capfd):
    async def bad(config, messages, *, only_final):
        return '{broken JSON', {}
    monkeypatch.setattr(core, 'provider_chat', bad)
    configured.get('/api/status')
    result = send(configured, 1, 'Только вымышленный текст.')
    status = configured.get('/api/status')
    assert result.status_code == 502
    assert set(result.json()['detail']) == {'code','request_id'}
    assert 'attempts' not in result.text and 'usage' not in result.text
    assert 'diagnos' not in status.text.lower() and 'usage' not in status.text.lower()
    for endpoint in ('/api/diagnostics','/api/diagnostic','/diagnostics'):
        assert configured.get(endpoint).status_code == 404


def test_smoke_fingerprint_still_original_prompt_schema_and_model():
    # Changes in code must NOT change the smoke gate fingerprint.
    config = core.AIConfig('NOT_REAL_KEY', FOLDER, MODEL)
    assert isinstance(core.smoke_fingerprint(config), str)
    assert core.MAX_OUTPUT_TOKENS == 900
    assert core.REASONING_EFFORT == 'none'
    assert core.provider_payload(config, [{'role':'system','content':'Тест'}], only_final=False)['model'] == MODEL

@pytest.mark.parametrize('text,scenario,expected', [
    ('{bad-private-cannot-expose', 'Обычная вымышленная ситуация.', 'FORMAT_INVALID'),
    (json_string(dict(GOOD, kind='alien_kind')), 'Обычная вымышленная ситуация.', 'SCHEMA_INVALID'),
    (json_string(dict(GOOD, summary='Проверьте https://private.invalid/secret')), 'Обычная вымышленная ситуация.', 'OUTPUT_SAFETY'),
    (json_string(changed('summary', BAD_LEGAL)), MODEL_SITUATION, 'LEGAL_CLAIM'),
    (json_string(changed('clues', BAD_CONTRACT)), MODEL_SITUATION, 'UNSUPPORTED_CONTRACT'),
    (json_string(changed('steps', BAD_BLOCK)), MODEL_SITUATION, 'CARD_BLOCK_ASSUMPTION'),
])
def test_diagnostic_categories_stay_private_end_to_end(configured, monkeypatch, capfd, text, scenario, expected):
    async def adapter(config, messages, *, only_final):
        return text, {'total_tokens': 6, 'model_private': 'DO_NOT_LOG'}
    monkeypatch.setattr(core, 'provider_chat', adapter)
    configured.get('/api/status')
    result = send(configured, 1, scenario)
    log = capfd.readouterr().err
    assert result.status_code == 502 and result.json()['detail']['code'] == 'INVALID_RESPONSE'
    assert f'attempts=1:{expected},2:{expected}' in log
    assert 'adapter_invocations=2' in log
    assert 'usage=1:(total_tokens=6);2:(total_tokens=6)' in log
    assert expected not in result.text
    assert 'DO_NOT_LOG' not in log
    assert text not in log and text not in result.text
    assert server.sessions[next(iter(server.sessions))].turns == []


def test_provider_shape_invalid_is_diagnosed_at_server_boundary(configured, monkeypatch, capfd):
    requests = []
    def client(*args, **kwargs):
        async def handle(req):
            requests.append(req)
            return httpx.Response(200, json={
                'choices': [], 'usage': {'total_tokens': 5, 'secret':'DO_NOT_LOG'}})
        return ORIGINAL_ASYNC_CLIENT(*args, transport=httpx.MockTransport(handle), **kwargs)
    monkeypatch.setattr(core.httpx, 'AsyncClient', client)
    configured.get('/api/status')
    response = send(configured, 1, 'Вымышленное предложение работы.')
    log = capfd.readouterr().err
    assert response.status_code == 502 and response.json()['detail']['code'] == 'INVALID_RESPONSE'
    assert 'attempts=1:PROVIDER_RESPONSE_INVALID,2:PROVIDER_RESPONSE_INVALID' in log
    assert 'adapter_invocations=2 http_post_invocations=2 http_responses=2' in log
    assert 'usage=1:(total_tokens=5);2:(total_tokens=5)' in log
    assert len(requests) == 2 and 'DO_NOT_LOG' not in log


def test_one_http_401_counts_one_invocation_and_one_response(configured, monkeypatch, capfd):
    seen = []
    def client(*args, **kwargs):
        async def handle(req):
            seen.append(req)
            return httpx.Response(401, json={'detail':'DO_NOT_LOG'})
        return ORIGINAL_ASYNC_CLIENT(*args, transport=httpx.MockTransport(handle), **kwargs)
    monkeypatch.setattr(core.httpx, 'AsyncClient', client)
    configured.get('/api/status')
    response = send(configured, 1, 'Вымышленный случай.')
    log = capfd.readouterr().err
    assert response.status_code == 502 and response.json()['detail']['code'] == 'AUTH_401'
    assert 'adapter_invocations=1 http_post_invocations=1 http_responses=1' in log
    assert 'attempts=1:UNCLASSIFIED' in log and 'usage=1:(unavailable)' in log
    assert 'DO_NOT_LOG' not in log and len(seen) == 1


def test_503_followed_by_schema_failure_does_not_make_third_call(configured, monkeypatch, capfd):
    seen = []
    def client(*args, **kwargs):
        async def handle(req):
            seen.append(req)
            if len(seen) == 1:
                return httpx.Response(503)
            return httpx.Response(200, json={
                'choices':[{'finish_reason':'stop','message':{'content':json_string(dict(GOOD,steps=None))}}],
                'usage':{'prompt_tokens':5,'completion_tokens':7,'total_tokens':12}})
        return ORIGINAL_ASYNC_CLIENT(*args, transport=httpx.MockTransport(handle), **kwargs)
    monkeypatch.setattr(core.httpx, 'AsyncClient', client)
    configured.get('/api/status')
    response = send(configured, 1, 'Мне предлагают работу.')
    log = capfd.readouterr().err
    assert response.status_code == 502 and response.json()['detail']['code'] == 'INVALID_RESPONSE'
    assert len(seen) == 2 and server.provider_calls == 2
    assert 'attempts=1:UNCLASSIFIED,2:SCHEMA_INVALID' in log
    assert 'usage=1:(unavailable);2:(prompt_tokens=5,completion_tokens=7,total_tokens=12)' in log
