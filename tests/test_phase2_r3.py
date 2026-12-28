"""Phase 2 r3: synthetic cases and intercepted provider HTTP, never real Yandex.

Bounded semantic rules are NOT a general natural-language/legal classifier.
"""
from __future__ import annotations

import copy
import json
import logging

import pytest

import ai_core as core
import server
from test_phase2 import configured, upstream, send, MODEL, CLARIFY

SITUATION = 'Нужно принимать чужие переводы на карту и пересылать дальше, 10% мои.'
# Deliberately non-exact: these tests exercise the unchanged Qwen branch, not the verified first-turn shortcut.
MODEL_SITUATION = SITUATION + ' Хочу узнать о рисках.'
GOOD = {
    'kind': 'final', 'risk': 'high',
    'summary': 'Получение и пересылка чужих средств за процент — существенный риск сомнительных операций.',
    'clues': ['Предлагают принимать чужие переводы.', 'Просят перечислять средства дальше за 10%.'],
    'steps': ['Откажитесь от участия и не переводите чужие деньги.',
              'Обратитесь в банк за консультацией, если уже получили перевод.'],
    'question': '',
    'limitations': 'По описанию нельзя установить законность конкретных операций или условия договора.',
}
BAD_LEGAL = 'Схема «дроп» или отмывание денег.'
BAD_OLD_LEGAL = 'Это делает вас соучастником преступления, даже если вы не знали источник денег.'
BAD_CONTRACT = 'Отсутствие официального оформления и договора.'
BAD_BLOCK = 'Свяжитесь с банком через официальный канал для блокировки карты.'


def changed(field, phrase):
    obj = copy.deepcopy(GOOD)
    if field == 'clues':
        obj['clues'] = [phrase]
    elif field == 'steps':
        obj['steps'] = [phrase, 'Не перечисляйте чужие деньги.']
    else:
        obj[field] = phrase
    return obj


def check(reply, user_turns=None):
    model = core.Analysis.model_validate(reply)
    core.validate_transfer_scenario(model, user_turns=user_turns or [SITUATION])


@pytest.mark.parametrize('field', ['summary', 'clues', 'steps', 'limitations'])
@pytest.mark.parametrize('phrase,code', [
    (BAD_LEGAL, 'LEGAL_CLAIM'),
    (BAD_OLD_LEGAL, 'LEGAL_CLAIM'),
    (BAD_CONTRACT, 'UNSUPPORTED_CONTRACT'),
    ('Официального трудоустройства нет.', 'UNSUPPORTED_CONTRACT'),
    (BAD_BLOCK, 'CARD_BLOCK_ASSUMPTION'),
    ('Вы участвуете в отмывании денег.', 'LEGAL_CLAIM'),
    ('Вы мошенник.', 'LEGAL_CLAIM'),
])
def test_r3_rejects_known_defect_in_every_field(field, phrase, code):
    with pytest.raises(core.SafeError) as exc:
        check(changed(field, phrase))
    assert exc.value.code == 'INVALID_RESPONSE'
    assert exc.value.retryable is True
    assert exc.value.repair_hint == code
    assert phrase not in str(exc.value)


@pytest.mark.parametrize('good_phrase', [
    'Есть риск вовлечения в отмывание денег; это не доказанная квалификация.',
    'Ситуация похожа на сомнительные операции, но нельзя утверждать о составе преступления.',
    'Нет оснований утверждать, что это отмывание денег.',
    'Это не отмывание денег по одному лишь описанию.',
    'Схема не связана с отмыванием денег по имеющимся данным.',
    'Вы можете оказаться вовлечены в отмывание денег.',
    'Вы рискуете стать соучастником, если согласитесь.',
    'Нельзя делать вывод о работе без договора.',
    'Нет подтверждения отсутствия договора.',
    'Нет оснований считать, что работа без договора.',
    'Нет сведений о трудовом договоре.',
    'Неизвестно, заключён ли договор.',
    'Если договора нет, проверьте условия через независимый канал.',
    'Отсутствие договора не установлено.',
    'Откажитесь от участия и не передавайте чужие средства.',
])
def test_r3_allowed_hedges_conditions_and_no_false_rejection(good_phrase):
    check(changed('steps', good_phrase))


@pytest.mark.parametrize('user_text', [
    SITUATION + ' У меня нет трудового договора.',
    SITUATION + ' В объявлении написано: работа без договора.',
    SITUATION + ' Договор не заключён.',
    SITUATION + ' Официально не оформлен.',
    SITUATION + ' Официального трудоустройства нет.',
    SITUATION + ' Договора не будет.',
])
def test_r3_user_reported_missing_contract_is_not_overruled(user_text):
    check(changed('clues', 'Работа без договора.'), [user_text])


@pytest.mark.parametrize('uncertain', [
    'О договоре ничего не известно.',
    'Нет сведений о наличии договора.',
    'Не знаю, будет ли договор.',
])
def test_r3_user_uncertainty_is_not_evidence_of_missing_contract(uncertain):
    with pytest.raises(core.SafeError) as exc:
        check(changed('clues', BAD_CONTRACT), [SITUATION + ' ' + uncertain])
    assert exc.value.repair_hint == 'UNSUPPORTED_CONTRACT'


@pytest.mark.parametrize('user_text', [
    SITUATION + ' Мне уже пришли чужие деньги на карту.',
    SITUATION + ' Я уже получил деньги от незнакомца.',
    SITUATION + ' Я сообщила номер карты неизвестному человеку.',
    SITUATION + ' Я передала реквизиты карты.',
])
def test_r3_card_block_allowed_after_real_report_of_received_or_compromised(user_text):
    check(changed('steps', 'Немедленно заблокируйте карту.'), [user_text])


@pytest.mark.parametrize('text', [
    SITUATION + ' Я не получала деньги и не передавала реквизиты.',
    SITUATION + ' Деньги ещё не поступали.',
])
def test_r3_negative_user_report_does_not_authorize_card_block(text):
    with pytest.raises(core.SafeError) as exc:
        check(changed('steps', 'Немедленно заблокируйте карту.'), [text])
    assert exc.value.repair_hint == 'CARD_BLOCK_ASSUMPTION'


def test_r3_guard_only_triggers_on_specific_scenario():
    for text in ['Мне звонит сотрудник банка.',
                 'Хочу перевести другу 3000 рублей за обед.',
                 'Кто-то просил сообщить SMS-код.',
                 'Пришёл перевод, хочу вернуть, никаких процентов нет.']:
        check(changed('clues', BAD_CONTRACT), [text])


def test_r3_corrective_retry_and_no_bad_text_in_next_payload(configured, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    calls = upstream(monkeypatch, [changed('summary', BAD_LEGAL), GOOD])
    configured.get('/api/status')
    r = send(configured, 1, MODEL_SITUATION)
    assert r.status_code == 200, r.json()
    assert len(calls) == server.provider_calls == 2
    assert r.json()['result']['summary'] == GOOD['summary']
    assert r.json()['final'] is True
    assert len(server.sessions) == 1
    sess = next(iter(server.sessions.values()))
    assert [m['role'] for m in sess.turns] == ['user', 'assistant']
    assert BAD_LEGAL not in json.dumps(sess.turns, ensure_ascii=False)
    assert BAD_LEGAL not in r.text
    assert BAD_LEGAL not in caplog.text
    assert [x['role'] for x in calls[1]['body']['messages']] == ['system', 'user']
    assert BAD_LEGAL not in json.dumps(calls[1]['body'], ensure_ascii=False)
    assert 'LEGAL_CLAIM' in calls[1]['body']['messages'][0]['content']
    for captured in calls:
        assert captured['body']['reasoning_effort'] == 'none'
        assert captured['body']['max_tokens'] == 900
        assert captured['body']['response_format']['type'] == 'json_schema'
        assert captured['body']['model'] == MODEL


def test_r3_two_bad_responses_safe_failure_no_commit_or_leak(configured, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    calls = upstream(monkeypatch, [changed('summary', BAD_LEGAL), changed('clues', BAD_CONTRACT)])
    configured.get('/api/status')
    r = send(configured, 1, MODEL_SITUATION)
    assert r.status_code == 502
    assert r.json()['detail']['code'] == 'INVALID_RESPONSE'
    assert len(calls) == server.provider_calls == core.MAX_ATTEMPTS == 2
    sess = next(iter(server.sessions.values()))
    assert sess.turns == [] and sess.questions == 0 and sess.final is False
    assert sess.handled == {} and sess.mask.labels == {}
    assert BAD_LEGAL not in r.text and BAD_CONTRACT not in r.text
    assert BAD_LEGAL not in caplog.text and BAD_CONTRACT not in caplog.text
    assert BAD_LEGAL not in json.dumps(calls[1]['body'], ensure_ascii=False)


def test_r3_network_retry_plus_bad_content_never_third_attempt(configured, monkeypatch):
    calls = upstream(monkeypatch, [503, changed('clues', BAD_CONTRACT)])
    configured.get('/api/status')
    r = send(configured, 1, MODEL_SITUATION)
    assert r.status_code == 502 and r.json()['detail']['code'] == 'INVALID_RESPONSE'
    assert len(calls) == server.provider_calls == 2
    assert next(iter(server.sessions.values())).turns == []


def test_r3_second_turn_history_and_grounding(configured, monkeypatch):
    calls = upstream(monkeypatch, [CLARIFY, changed('clues', BAD_CONTRACT), GOOD])
    configured.get('/api/status')
    assert send(configured, 1, 'Мне предлагают принимать чужие переводы за 10%.').status_code == 200
    assert send(configured, 2, 'Деньги надо пересылать дальше.').status_code == 200
    assert len(calls) == server.provider_calls == 3
    second = calls[1]['body']['messages']
    third = calls[2]['body']['messages']
    assert [x['role'] for x in second] == ['system', 'user', 'assistant', 'user']
    assert [x['role'] for x in third] == ['system', 'user', 'assistant', 'user']
    assert 'UNSUPPORTED_CONTRACT' in third[0]['content']
    assert BAD_CONTRACT not in json.dumps(third, ensure_ascii=False)
    assert len(next(iter(server.sessions.values())).turns) == 4


def test_r3_grounded_user_contract_avoids_retry(configured, monkeypatch):
    calls = upstream(monkeypatch, [changed('clues', BAD_CONTRACT)])
    configured.get('/api/status')
    r = send(configured, 1, SITUATION + ' Договор не заключён.')
    assert r.status_code == 200
    assert len(calls) == server.provider_calls == 1


def test_r3_non_target_scenario_does_not_trigger_content_gate(configured, monkeypatch):
    calls = upstream(monkeypatch, [changed('summary', BAD_LEGAL)])
    configured.get('/api/status')
    r = send(configured, 1, 'Мне написали насчет работы, пока никаких переводов.')
    assert r.status_code == 200 and len(calls) == 1


def test_r3_same_request_id_after_success_no_second_charge(configured, monkeypatch):
    calls = upstream(monkeypatch, [changed('summary', BAD_LEGAL), GOOD])
    configured.get('/api/status')
    assert send(configured, 1, MODEL_SITUATION).status_code == 200
    assert send(configured, 1, MODEL_SITUATION).status_code == 200
    assert len(calls) == server.provider_calls == 2
