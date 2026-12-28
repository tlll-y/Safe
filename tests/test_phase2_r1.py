"""Фаза 2 r1: synthetic-only document/person/address masking and actual HTTP boundary.
No real API credentials, network requests or provider bills.
"""
from __future__ import annotations

import json
import logging

import pytest

import ai_core as core
import server
from test_phase2 import configured, upstream, send, user_messages, CLARIFY, FINAL


@pytest.mark.parametrize(('kind', 'source', 'secret'), [
    ('SNILS', 'СНИЛС: 112-233-445 95', '112-233-445 95'),
    ('SNILS', 'СНИЛС № 11223344595', '11223344595'),
    ('SNILS', '112 233 445 95', '112 233 445 95'),
    ('INN', 'ИНН: 1234567890', '1234567890'),
    ('INN', 'ИНН физического лица № 1234 5678 9012', '1234 5678 9012'),
    ('DRIVER_LICENSE', 'Водительское удостоверение: 12 34 567890', '12 34 567890'),
    ('DRIVER_LICENSE', 'водительские права № 1234 567890', '1234 567890'),
    ('FOREIGN_PASSPORT', 'Загранпаспорт: 12 3456789', '12 3456789'),
    ('FOREIGN_PASSPORT', 'заграничный паспорт № 123456789', '123456789'),
    ('PERSON', 'ФИО: Иванов Иван Иванович', 'Иванов Иван Иванович'),
    ('PERSON', 'Ф.И.О.: Иванов И. И.', 'Иванов И. И.'),
    ('PERSON', 'Имя: Анна', 'Анна'),
    ('PERSON', 'Фамилия: Петрова', 'Петрова'),
    ('ADDRESS', 'Адрес проживания: г. Москва, ул. Лесная, д. 12, кв. 5', 'г. Москва, ул. Лесная, д. 12, кв. 5'),
    ('ADDRESS', 'Адрес регистрации: 101000, г. Москва, ул. Лесная, д. 12', '101000, г. Москва, ул. Лесная, д. 12'),
    ('ADDRESS', 'Домашний адрес: Москва, улица Тестовая, дом 15', 'Москва, улица Тестовая, дом 15'),
    ('ADDRESS', 'Адрес: ул. Ленина, 10', 'ул. Ленина, 10'),
])
def test_r1_new_types_masked_in_real_outgoing_http(configured, monkeypatch, kind, source, secret):
    calls = upstream(monkeypatch)
    configured.get('/api/status')
    response = send(configured, 1, source + '; сотрудник банка просит переслать 3000 рублей за 10% через 5 минут')
    assert response.status_code == 200, response.json()
    assert len(calls) == 1
    outbound = json.dumps(calls[0]['body'], ensure_ascii=False)
    assert secret not in outbound
    assert f'[{kind}_1]' in outbound
    for fragment in ('сотрудник банка', 'переслать', '3000 рублей', '10%', 'через 5 минут'):
        assert fragment in outbound
    assert len(server.sessions) == 1
    assert secret not in json.dumps(next(iter(server.sessions.values())).turns, ensure_ascii=False)


def test_r1_full_outgoing_multiple_types_and_second_turn_clean_history(configured, monkeypatch):
    calls = upstream(monkeypatch, [CLARIFY, FINAL])
    configured.get('/api/status')
    first = ('СНИЛС: 112-233-445 95; ИНН: 1234567890; '
             'водительское удостоверение: 12 34 567890; загранпаспорт: 12 3456789; '
             'ФИО: Иванов Иван Иванович; адрес проживания: г. Москва, ул. Лесная, д. 12, кв. 5; '
             'родственник и сотрудник банка просят перевести 3000 рублей за 10% через 5 минут.')
    second = ('Опять СНИЛС № 11223344595; ИНН 1234567890; Ф.И.О.: Иванов Иван Иванович; '
              'адрес проживания: г. Москва, ул. Лесная, д. 12, кв. 5. '
              'Ещё ИНН: 9876543210 и ФИО: Петров Пётр Петрович.')
    assert send(configured, 1, first).status_code == 200
    assert send(configured, 2, second).status_code == 200
    assert len(calls) == 2
    outbound = json.dumps([c['body'] for c in calls], ensure_ascii=False)
    for secret in ('112-233-445 95', '11223344595', '1234567890', '9876543210',
                   '12 34 567890', '12 3456789', 'Иванов Иван Иванович',
                   'Петров Пётр Петрович', 'г. Москва, ул. Лесная, д. 12, кв. 5'):
        assert secret not in outbound
    last_history = user_messages(calls[1]); assert len(last_history) == 2
    for placeholder in ('[SNILS_1]', '[INN_1]', '[PERSON_1]', '[ADDRESS_1]'):
        assert placeholder in last_history[0] and placeholder in last_history[1]
    assert '[INN_2]' in last_history[1] and '[PERSON_2]' in last_history[1]
    assert '[DRIVER_LICENSE_1]' in last_history[0] and '[FOREIGN_PASSPORT_1]' in last_history[0]
    assert outbound.count('3000 рублей') >= 1 and outbound.count('10%') >= 1
    state = next(iter(server.sessions.values()))
    assert all(secret not in repr(state.mask) for secret in ('11223344595', 'Иванов', 'Лесная'))
    assert all(secret not in json.dumps(state.turns, ensure_ascii=False) for secret in ('11223344595', 'Иванов Иван', 'Лесная'))


@pytest.mark.parametrize(('first', 'repeat', 'kind'), [
    ('СНИЛС: 112-233-445 95', 'СНИЛС № 11223344595', 'SNILS'),
    ('ИНН: 1234567890', 'ИНН № 1234567890', 'INN'),
    ('Водительское удостоверение: 12 34 567890', 'водительские права: 1234567890', 'DRIVER_LICENSE'),
    ('Загранпаспорт: 12 3456789', 'заграничный паспорт: 123456789', 'FOREIGN_PASSPORT'),
    ('ФИО: Иванов Иван Иванович', 'Ф.И.О.: Иванов Иван Иванович', 'PERSON'),
    ('Адрес проживания: г. Москва, ул. Лесная, д. 12', 'Адрес проживания: г. Москва, ул. Лесная, д. 12', 'ADDRESS'),
])
def test_r1_stable_labels_for_repetition_in_situation(first, repeat, kind):
    state = core.MaskingState()
    a = core.sanitized(first, state=state)
    b = core.sanitized(repeat, state=state)
    assert f'[{kind}_1]' in a and f'[{kind}_1]' in b
    assert state.counters[kind] == 1


def test_r1_distinct_values_isolation_and_reset(configured, monkeypatch):
    calls = upstream(monkeypatch, [CLARIFY, FINAL, FINAL])
    configured.get('/api/status')
    assert send(configured, 1, 'ФИО: Иванов Иван Иванович; ФИО: Петров Пётр Петрович').status_code == 200
    sid1 = next(iter(server.sessions))
    first_state = server.sessions[sid1]
    assert '[PERSON_1]' in user_messages(calls[0])[0] and '[PERSON_2]' in user_messages(calls[0])[0]
    assert configured.post('/api/new-situation').status_code == 200
    assert sid1 not in server.sessions
    assert send(configured, 2, 'ФИО: Петров Пётр Петрович').status_code == 200
    assert '[PERSON_1]' in user_messages(calls[1])[-1]
    assert first_state.mask.salt != next(iter(server.sessions.values())).mask.salt


@pytest.mark.parametrize('source', [
    'Родственник и сотрудник банка просили 3000 рублей за 10% через 5 минут.',
    'Меня зовут Иван Петров, работаю на улице Лесной, дом 12.',
    'ФИО пока не известно, адрес не спрашивали, права предъявлять не нужно.',
    'Идентификатор 1234567890 и ещё номер 9876543210 без подписи документа.',
    'ФИО: неизвестно; адрес: не знаю; 3000 рублей.',
    'Знакомый говорит, что у него есть права, а дом 15 далеко.',
])
def test_r1_normal_text_not_overmasked(source):
    assert core.sanitized(source) == source


def test_r1_existing_coverage_regression_and_separators():
    state = core.MaskingState()
    text = ('ИНН:\u00a01234567890; СНИЛС:\u00a0112-233-445\u200b 95; '
            'ФИО: Иванов Иван Иванович; почта test.person@example.invalid; '
            'телефон +7 (999) 123-45-67; пароль: EXAMPLE_ONLY_SECRET; '
            'карта 1111-2222-3333-4444; сумма 3000 рублей, 10%, через 5 минут.')
    result = core.sanitized(text, state=state)
    for kind in ('INN', 'SNILS', 'PERSON', 'EMAIL', 'PHONE', 'PASSWORD', 'CARD'):
        assert f'[{kind}_1]' in result
    for original in ('1234567890', '112-233-445', 'Иванов Иван', 'test.person@example.invalid',
                     '+7 (999)', 'EXAMPLE_ONLY_SECRET', '1111-2222'):
        assert original not in result
    for fragment in ('3000 рублей', '10%', 'через 5 минут'):
        assert fragment in result
    assert core.sanitized(result) == result


def test_r1_negative_unsupported_identifiers_documented():
    source = ('Иван Петров живёт на улице Вымышленной, 12; иностранный документ XX 123; '
              'загранпаспорт AB 123456; название улицы без дома.')
    result = core.sanitized(source)
    assert 'Иван Петров' in result
    assert 'улице Вымышленной' in result
    assert 'XX 123' in result and 'AB 123456' in result


def test_r1_filter_exception_zero_real_http_and_no_state_commit(configured, monkeypatch, caplog):
    calls = upstream(monkeypatch)
    configured.get('/api/status')
    def failed(*_args, **_kwargs):
        raise RuntimeError('FAKE_R1_TEST_CANARY_UNSAFE')
    monkeypatch.setattr(core, 'sanitized', failed)
    with caplog.at_level(logging.DEBUG):
        response = send(configured, 1, 'ФИО: Иванов Иван Иванович')
    assert response.status_code in (422, 502)
    assert len(calls) == 0 and server.provider_calls == 0
    assert next(iter(server.sessions.values())).turns == []
    assert next(iter(server.sessions.values())).mask.labels == {}
    assert 'FAKE_R1_TEST_CANARY_UNSAFE' not in caplog.text
    assert 'Иванов Иван Иванович' not in caplog.text


def test_r1_model_response_with_supported_person_and_address_denied(configured, monkeypatch):
    for leaked in ('ФИО: Иванов Иван Иванович',
                   'Адрес: г. Москва, ул. Лесная, д. 12',
                   'СНИЛС 112-233-445 95', 'ИНН 1234567890'):
        server.sessions.clear(); server.ip_attempts.clear()
        monkeypatch.setattr(server, 'provider_calls', 0)
        calls = upstream(monkeypatch, [dict(FINAL, summary=leaked)])
        configured.get('/api/status')
        response = send(configured, 1, 'Вымышленный тест.')
        assert response.status_code == 502 and response.json()['detail']['code'] == 'INVALID_RESPONSE'
        assert leaked not in response.text and len(calls) == 2
        assert next(iter(server.sessions.values())).turns == []


def test_r1_last_gate_crash_zero_http(configured, monkeypatch):
    calls = upstream(monkeypatch)
    configured.get('/api/status')
    def failed(_):
        raise core.SafeError('FILTER_ERROR', 422)
    monkeypatch.setattr(core, 'ensure_clean_payload', failed)
    response = send(configured, 1, 'ФИО: Иванов Иван Иванович')
    assert response.status_code == 422
    assert len(calls) == 0
    assert next(iter(server.sessions.values())).turns == []
    # An attempt may be reserved by legacy orchestration before the final guard,
    # but no HTTP is sent; this phase does not change that budgeting behavior.


def test_r1_new_labelled_rule_fault_zero_upstream(configured, monkeypatch, caplog):
    calls = upstream(monkeypatch)
    configured.get('/api/status')

    class BrokenPattern:
        def sub(self, _replace, _text):
            raise RuntimeError('FAKE_LABEL_RULE_CRASH_CANARY')

    monkeypatch.setattr(core, 'LABELLED_PATTERNS', (('PERSON', BrokenPattern()),))
    with caplog.at_level(logging.DEBUG):
        result = send(configured, 1, 'ФИО: Иванов Иван Иванович')
    assert result.status_code in (422, 502)
    assert len(calls) == 0 and server.provider_calls == 0
    assert next(iter(server.sessions.values())).turns == []
    assert 'FAKE_LABEL_RULE_CRASH_CANARY' not in caplog.text
    assert 'Иванов Иван Иванович' not in caplog.text


def test_r1_no_new_identifiers_in_debug_logs_on_success(configured, monkeypatch, caplog):
    calls = upstream(monkeypatch)
    configured.get('/api/status')
    identifiers = ('ФИО: Иванов Иван Иванович; СНИЛС: 112-233-445 95; '
                   'адрес проживания: г. Москва, ул. Лесная, д. 12')
    with caplog.at_level(logging.DEBUG):
        result = send(configured, 1, identifiers)
    assert result.status_code == 200 and len(calls) == 1
    for secret in ('Иванов Иван Иванович', '112-233-445 95', 'г. Москва, ул. Лесная, д. 12'):
        assert secret not in caplog.text
        assert secret not in json.dumps(calls[0]['body'], ensure_ascii=False)


def test_r1_initials_whitespace_is_same_person_placeholder():
    state = core.MaskingState()
    first = core.sanitized('ФИО: Иванов И. И.', state=state)
    repeated = core.sanitized('ФИО: Иванов И.И.', state=state)
    assert '[PERSON_1]' in first and '[PERSON_1]' in repeated
    assert state.counters['PERSON'] == 1
