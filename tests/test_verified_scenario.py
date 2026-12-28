"""One approved scenario, exact first turn only. 100% offline mocks.

No local, provider or network credentials are ever required for these tests.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import ai_core as core
import server
import verified_scenarios as verified
from test_phase2 import CLARIFY, FINAL, configured, send, upstream
from test_phase2_r3 import SITUATION, MODEL_SITUATION, BAD_LEGAL, BAD_CONTRACT, changed


@pytest.fixture
def no_provider(monkeypatch):
    # Fail if any call, including the smoke gate / provider-adapter, is attempted.
    for name in ('AI_PROVIDER', 'AI_API_KEY', 'AI_BASE_URL', 'AI_MODEL', 'YANDEX_FOLDER_ID'):
        monkeypatch.delenv(name, raising=False)
    server.sessions.clear()
    server.ip_attempts.clear()
    monkeypatch.setattr(server, 'provider_calls', 0)
    def forbidden(*args, **kwargs):
        raise AssertionError('provider/smoke must not be touched on verified path')
    monkeypatch.setattr(core, 'get_config', forbidden)
    monkeypatch.setattr(core, 'schema_smoke_passed', forbidden)
    monkeypatch.setattr(core, 'provider_chat', forbidden)
    return TestClient(server.app)


def test_verified_full_answer_without_provider_config(no_provider, capfd):
    res = send(no_provider, 1, SITUATION)
    assert res.status_code == 200
    data = res.json()
    answer = data['result']
    assert data['final'] is True and data['questions_asked'] == 0
    assert answer['source'] == 'verified'
    assert answer['risk'] == 'high' and answer['kind'] == 'final'
    assert len(answer['clues']) == len(answer['consequences']) == len(answer['steps']) == 3
    assert 'чужие переводы' in answer['clues'][0]
    assert '10%' in answer['clues'][2]
    assert 'обманным путём' in answer['consequences'][0]
    assert 'финансовые потери' in answer['consequences'][1]
    assert 'правовые последствия' in answer['consequences'][2]
    assert 'Отказаться' in answer['steps'][0]
    assert 'Не принимать и не пересылать' in answer['steps'][1]
    assert 'коды и пароли' in answer['steps'][2]
    assert 'нельзя установить происхождение денег' in answer['limitations']
    rendered = json.dumps(answer, ensure_ascii=False).casefold()
    for forbidden in ('блокировк', 'нет договор', 'отсутствие договор', 'вы преступник', 'вы соучастник'):
        assert forbidden not in rendered
    assert server.provider_calls == 0
    assert 'CIFRO_DIAG' not in capfd.readouterr().err
    sess = next(iter(server.sessions.values()))
    assert sess.questions == 0 and sess.final is True and len(sess.turns) == 2
    assert sess.turns[0]['content'] == SITUATION
    assert json.loads(sess.turns[1]['content']) == answer


@pytest.mark.parametrize('value', [
    SITUATION,
    SITUATION.upper(),
    '   Нужно   принимать  чужие переводы на карту и пересылать дальше, 10% мои.  ',
    'Нужно принимать чужие переводы на карту и пересылать дальше; 10% мои!',
    'Нужно принимать чужие переводы на карту и\nпересылать дальше, 10% мои',
    'Нужно принимать чужие переводы на карту и пересылать дальше, 10% мои???',
])
def test_exact_limited_normalization(value):
    assert verified.matches_first_turn(core.sanitized(value), has_history=False)


@pytest.mark.parametrize('value', [
    SITUATION + ' Мне уже пришли деньги.',
    SITUATION + ' Я раскрыл реквизиты карты.',
    SITUATION + ' Деньги пока не пришли.',
    SITUATION + ' Я только спрашиваю.',
    SITUATION + ' Никакого договора нет.',
    SITUATION + ' У меня ещё один вопрос.',
    'Мне предлагают переводить чужие деньги за 10%, я согласен?',
    'Нужно принимать чужие переводы на карту и пересылать дальше, 20% мои.',
    'Не нужно принимать чужие переводы на карту и пересылать дальше, 10% мои.',
    'Нужно принимать чужие переводы на карту и пересылать обратно, 10% мои.',
    'Нужно принимать чужие переводы на карту и пересылать дальше, 10% мои и я уже перевёл.',
    'Нужно принимать чужие переводы на карту и пересылать дальше, 10% мои. Договор есть?',
    SITUATION + ' Контакт: test.person@example.invalid',
    SITUATION + ' карта 1111 2222 3333 4444',
    'Принимать чужие переводы на карту и пересылать дальше, 10% мои.',
])
def test_mismatch_is_not_approved(value):
    assert not verified.matches_first_turn(core.sanitized(value), has_history=False)


def test_history_blocks_exact_match():
    assert not verified.matches_first_turn(SITUATION, has_history=True)


def test_invalid_or_conflicting_request_id_is_never_a_second_response(no_provider):
    r = send(no_provider, 1, SITUATION)
    assert r.status_code == 200
    again = send(no_provider, 1, SITUATION)
    assert again.status_code == 200 and again.json() == r.json()
    conflict = send(no_provider, 1, SITUATION + ' уже пришли деньги')
    assert conflict.status_code == 409 and conflict.json()['detail']['code'] == 'REQUEST_ID_CONFLICT'
    assert server.provider_calls == 0
    sess = next(iter(server.sessions.values()))
    assert len(sess.turns) == 2 and len(sess.handled) == 1
    other = send(no_provider, 2, SITUATION)
    assert other.status_code == 409 and other.json()['detail']['code'] == 'SITUATION_FINISHED'




def test_prior_failed_submission_blocks_later_verified_template(no_provider, monkeypatch):
    # The original situation had an earlier user message even though Qwen was
    # unconfigured and no turns could be committed to history.
    monkeypatch.setattr(core, 'get_config', lambda: None)
    assert no_provider.get('/api/status').status_code == 200  # Browser establishes the session cookie.
    assert send(no_provider, 1, MODEL_SITUATION).json()['detail']['code'] == 'NOT_CONFIGURED'
    second = send(no_provider, 2, SITUATION)
    assert second.status_code == 503 and second.json()['detail']['code'] == 'NOT_CONFIGURED'
    assert server.provider_calls == 0
    assert not any(s.turns for s in server.sessions.values())
    # The only way to re-enable the first-turn match is to start fresh.
    assert no_provider.post('/api/new-situation').status_code == 200
    third = send(no_provider, 3, SITUATION)
    assert third.status_code == 200 and third.json()['result']['source'] == 'verified'


def test_filter_rejected_first_submission_still_blocks_later_match(no_provider, monkeypatch):
    normal_sanitized = core.sanitized
    def one_failed(value, *, state=None):
        if value.startswith('First failed'):
            raise core.SafeError('FILTER_ERROR', 422)
        return normal_sanitized(value, state=state)
    monkeypatch.setattr(core, 'sanitized', one_failed)
    monkeypatch.setattr(core, 'get_config', lambda: None)
    assert no_provider.get('/api/status').status_code == 200
    assert send(no_provider, 1, 'First failed input').status_code == 422
    response = send(no_provider, 2, SITUATION)
    assert response.status_code == 503 and response.json()['detail']['code'] == 'NOT_CONFIGURED'

def test_new_situation_resets_first_turn_logic(no_provider):
    assert send(no_provider, 1, SITUATION).status_code == 200
    assert no_provider.post('/api/new-situation').status_code == 200
    assert send(no_provider, 2, SITUATION).status_code == 200
    assert server.provider_calls == 0


def test_rate_limit_does_not_exempt_verified_path(no_provider, monkeypatch):
    monkeypatch.setattr(core, 'MAX_IP_HOUR', 1)
    assert send(no_provider, 1, SITUATION).status_code == 200
    assert no_provider.post('/api/new-situation').status_code == 200
    refused = send(no_provider, 2, SITUATION)
    assert refused.status_code == 429 and refused.json()['detail']['code'] == 'RATE_LIMIT'
    # Reset removed the first situation; denied second turn was not committed.
    assert sum(len(s.handled) for s in server.sessions.values()) == 0
    assert server.provider_calls == 0


def test_failed_filter_cannot_show_verified_reply(no_provider, monkeypatch):
    def fail(_value, *, state=None):
        raise core.SafeError('FILTER_ERROR', 422)
    monkeypatch.setattr(core, 'sanitized', fail)
    result = send(no_provider, 1, SITUATION)
    assert result.status_code == 422 and result.json()['detail']['code'] == 'FILTER_ERROR'
    assert server.provider_calls == 0
    assert all(not s.turns and not s.handled for s in server.sessions.values())


def test_failed_context_validation_cannot_show_verified_reply(no_provider, monkeypatch):
    monkeypatch.setattr(core, 'MAX_CONTEXT_CHARS', 10)
    result = send(no_provider, 1, SITUATION)
    assert result.status_code == 413 and result.json()['detail']['code'] == 'CONTEXT_LIMIT'
    assert server.provider_calls == 0
    assert all(not s.turns and not s.handled for s in server.sessions.values())


def test_raw_personal_data_does_not_influence_static_reply_or_diagnostics(no_provider, monkeypatch, capfd):
    # A PII-bearing input must NOT be downgraded into a locally accepted match.
    # With no configured model, it fails safely rather than sending to the cloud.
    monkeypatch.setattr(core, 'get_config', lambda: None)
    secret = 'test.person@example.invalid'
    result = send(no_provider, 1, SITUATION + ' ' + secret)
    diagnostics = capfd.readouterr().err
    assert result.status_code == 503 and result.json()['detail']['code'] == 'NOT_CONFIGURED'
    assert secret not in result.text and secret not in diagnostics
    assert 'CIFRO_DIAG' not in diagnostics
    assert not any(session.turns for session in server.sessions.values())
    assert server.provider_calls == 0




def test_local_answer_is_available_when_provider_budget_exhausted(no_provider, monkeypatch):
    monkeypatch.setattr(server, 'provider_calls', core.MAX_PROVIDER_REQUESTS)
    r = send(no_provider, 1, SITUATION)
    assert r.status_code == 200 and r.json()['result']['source'] == 'verified'
    assert server.provider_calls == core.MAX_PROVIDER_REQUESTS


def test_local_answer_with_status_reporting_not_configured(no_provider, monkeypatch):
    monkeypatch.setattr(core, 'get_config', lambda: None)
    status = no_provider.get('/api/status')
    assert status.status_code == 200 and status.json()['configured'] is False
    assert status.json()['schema_smoke_passed'] is False
    result = send(no_provider, 1, SITUATION)
    assert result.status_code == 200 and result.json()['result']['source'] == 'verified'

def test_nonmatching_situation_without_config_uses_original_gate(no_provider, monkeypatch):
    monkeypatch.setattr(core, 'get_config', lambda: None)
    res = send(no_provider, 1, MODEL_SITUATION)
    assert res.status_code == 503 and res.json()['detail']['code'] == 'NOT_CONFIGURED'
    assert server.provider_calls == 0


def test_nonmatching_situation_with_config_still_checks_smoke(configured, monkeypatch):
    monkeypatch.setattr(core, 'schema_smoke_passed', lambda _: False)
    response = send(configured, 1, MODEL_SITUATION)
    assert response.status_code == 503 and response.json()['detail']['code'] == 'SMOKE_REQUIRED'
    assert server.provider_calls == 0


def test_qwen_branch_mocked_response_unchanged(configured, monkeypatch, capfd):
    calls = upstream(monkeypatch, [FINAL])
    r = send(configured, 1, MODEL_SITUATION)
    assert r.status_code == 200
    assert r.json()['result'] == FINAL
    assert 'source' not in r.json()['result'] and 'consequences' not in r.json()['result']
    assert len(calls) == server.provider_calls == 1
    assert 'attempts=1:ACCEPTED' in capfd.readouterr().err


def test_qwen_two_bad_responses_still_fail_closed(configured, monkeypatch, capfd):
    calls = upstream(monkeypatch, [changed('summary', BAD_LEGAL), changed('clues', BAD_CONTRACT)])
    r = send(configured, 1, MODEL_SITUATION)
    assert r.status_code == 502 and r.json()['detail']['code'] == 'INVALID_RESPONSE'
    assert len(calls) == server.provider_calls == 2
    assert 'attempts=1:LEGAL_CLAIM,2:UNSUPPORTED_CONTRACT' in capfd.readouterr().err
    sess = next(iter(server.sessions.values()))
    assert sess.turns == [] and sess.handled == {} and not sess.final


def test_previous_turn_even_exact_text_goes_to_qwen(configured, monkeypatch):
    calls = upstream(monkeypatch, [CLARIFY, FINAL])
    first = send(configured, 1, 'Мне предложили подозрительную подработку.')
    assert first.status_code == 200 and first.json()['result']['kind'] == 'clarify'
    second = send(configured, 2, SITUATION)
    assert second.status_code == 200
    assert second.json()['result'] == FINAL
    assert len(calls) == server.provider_calls == 2


def test_pii_in_nonmatching_branch_only_masked_payload(configured, monkeypatch):
    calls = upstream(monkeypatch, [FINAL])
    secret = 'first.person@example.invalid'
    r = send(configured, 1, SITUATION + ' Контакт: ' + secret)
    assert r.status_code == 200
    assert 'source' not in r.json()['result']
    wire = json.dumps(calls[0]['body'], ensure_ascii=False)
    assert secret not in wire and '[EMAIL_1]' in wire
    assert len(calls) == server.provider_calls == 1


def test_verified_result_is_not_mutable_global_singleton():
    a = verified.approved_reply()
    a['clues'].clear()
    a['steps'].append('ДОБАВЛЕНО')
    b = verified.approved_reply()
    assert len(b['clues']) == 3 and len(b['steps']) == 3
    assert 'ДОБАВЛЕНО' not in str(b)


def test_ui_uses_text_content_and_has_all_verified_section_labels():
    js = (Path(__file__).resolve().parent.parent / 'public' / 'app.js').read_text(encoding='utf-8')
    assert "el.textContent=t" in js  # Text rendering, never innerHTML for messages.
    assert "if(r.source==='verified')return renderVerifiedResult(r)" in js
    for label in ('Признаки риска:', 'Возможные последствия:', 'Советы:', 'Ограничение оценки:'):
        assert label in js
    assert "if(r.kind==='clarify')parts.push('Уточняющий вопрос: '+r.question)" in js


def test_browser_formatter_executes_all_verified_sections():
    js = (Path(__file__).resolve().parent.parent / 'public' / 'app.js').read_text(encoding='utf-8')
    section = js.split('function renderVerifiedResult(r){', 1)[1].split('async function setupAnalyze(){', 1)[0]
    snippet = ('function renderVerifiedResult(r){' + section)
    obj = verified.approved_reply()
    statement = snippet + f'\nconst out=renderVerifiedResult({json.dumps(obj,ensure_ascii=False)});console.log(out);'
    if shutil.which('node') is None:
        # Node is optional on macOS; retain a source-level check instead.
        for label in ('Признаки риска:', 'Возможные последствия:', 'Советы:', 'Ограничение оценки:'):
            assert label in snippet
        return
    process = subprocess.run(['node', '-e', statement], text=True, capture_output=True, timeout=5, check=True)
    result = process.stdout
    for label in ('Признаки риска:', 'Возможные последствия:', 'Советы:', 'Ограничение оценки:'):
        assert label in result
    for item in (*obj['clues'], *obj['consequences'], *obj['steps'], obj['limitations']):
        assert item in result
    assert result.index('Признаки риска:') < result.index('Возможные последствия:') < result.index('Советы:')


def test_schema_and_trusted_approved_text_separate():
    schema = core.BASE_SCHEMA
    assert 'consequences' not in schema['properties'] and 'source' not in schema['properties']
    reply = verified.approved_reply()
    assert len(reply['consequences']) == 3
    assert verified.matches_first_turn(SITUATION, has_history=False)
