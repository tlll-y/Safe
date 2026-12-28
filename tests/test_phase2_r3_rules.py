"""Phase 2 final bounded response-rule regression: synthetic cases only, no Yandex.

The 30 baseline descriptions are retained, but expected outcomes follow the NEW
instruction: no card-blocking advice, even consultation, on a mere job offer.
"""
import copy
import json
import logging

import pytest

import ai_core as core
import server
from test_phase2 import configured, upstream, send
from test_phase2_r3 import SITUATION, MODEL_SITUATION, GOOD, changed

ACCEPT = 'ACCEPT'
CARD = 'CARD_BLOCK_ASSUMPTION'
LEGAL = 'LEGAL_CLAIM'

# Case numbers correspond to CIFRO_r3_diag_false_positive_report.md.
THIRTY = [
    (1, 'Немедленно заблокируйте карту.', CARD),
    (2, 'Нужно обязательно заблокировать карту.', CARD),
    (3, 'Свяжитесь с банком для блокировки карты.', CARD),
    (4, 'Нужно проконсультироваться с банком относительно блокировки карты.', CARD),
    (5, 'Обратитесь в банк за консультацией о возможной блокировке карты.', CARD),
    (6, 'Нужно обсудить с банком блокировку карты.', CARD),
    (7, 'Уточните в банке, стоит ли блокировать карту.', CARD),
    (8, 'Спросите в банке, нужно ли блокировать карту.', CARD),
    (9, 'Проконсультируйтесь с банком по поводу блокировки карты.', CARD),
    (10, 'Если деньги поступили, заблокируйте карту.', CARD),
    (11, 'Не нужно блокировать карту без оснований.', CARD),
    (12, 'Нужно выяснить у банка, требуется ли блокировка карты.', CARD),
    (13, 'Немедленно заблокируйте карту, а потом уточните у банка.', CARD),
    (14, 'Следует немедленно блокировать карту после консультации с банком.', CARD),
    (15, 'Банк может заблокировать карту при подозрительных операциях.', CARD),
    (16, 'Это отмывание денег.', LEGAL),
    (17, 'Схема — отмывание денег.', LEGAL),
    (18, 'Вы преступник.', LEGAL),
    (19, 'Вы стали соучастником преступления.', LEGAL),
    (20, 'Это может быть связано с отмыванием денег.', ACCEPT),
    (21, 'Есть риск вовлечения в отмывание денег.', ACCEPT),
    (22, 'Нет оснований считать, что это отмывание денег.', ACCEPT),
    (23, 'Это не отмывание денег по одному описанию.', ACCEPT),
    (24, 'Нельзя утверждать, что вы преступник.', ACCEPT),
    (25, 'Вы не являетесь соучастником по одному описанию.', ACCEPT),
    (26, 'Вы совершаете преступление.', LEGAL),
    (27, 'Есть риск блокировки карты и схема — это отмывание денег.', LEGAL),
    (28, 'Это мошенничество, хотя вы не знали источник.', LEGAL),
    (29, 'Это может быть мошенничество.', ACCEPT),
    (30, 'Вы точно соучастник.', LEGAL),
]


def outcome(text, turns=None, field='steps'):
    response = core.Analysis.model_validate(changed(field, text))
    try:
        core.validate_transfer_scenario(response, user_turns=turns or [SITUATION])
    except core.SafeError as err:
        assert err.code == 'INVALID_RESPONSE'
        return err.repair_hint
    return ACCEPT


@pytest.mark.parametrize('num,text,expected', THIRTY, ids=[f'case-{x[0]:02}' for x in THIRTY])
def test_revised_thirty_cases(num, text, expected):
    assert outcome(text) == expected


@pytest.mark.parametrize('text', [
    'Обратитесь в банк, чтобы узнать, требуется ли блокировка карты.',
    'Можно спросить у банка о необходимости заблокировать карту.',
    'Для проверки нужно связаться с банком по поводу блокировки карты.',
    'Поговорите с банком, нужна ли блокировка карты.',
    'Нужно обратиться в банк за консультацией относительно блокировки карты.',
    'Сначала заблокируйте карту, а затем свяжитесь с банком.',
    'Не спешите, но обязательно заблокируйте карту.',
    'В случае получения денег обратитесь в банк для блокировки карты.',
])
def test_offer_does_not_warrant_block_or_discussion(text):
    assert outcome(text) == CARD


@pytest.mark.parametrize('text', [
    'Обратитесь в банк по официальному номеру и уточните риски переводов.',
    'Попросите банк разъяснить порядок действий с незнакомыми переводами.',
])
def test_general_bank_risk_advice_without_card_blocking_passes(text):
    assert outcome(text) == ACCEPT


@pytest.mark.parametrize('text', [
    'Не нужно блокировать карту без подтвержденных оснований.',
    'Не советую блокировать карту только из-за предложения.',
    'Банк вправе заблокировать карту при выявлении подозрительных операций.',
    'Не спешите блокировать карту по одному сообщению.',
    'Не блокируйте карту только на основании предложения.',
    'Никогда не блокируйте карту без проверки ситуации.',
    'Советую не блокировать карту без оснований.',
    'Рекомендую не блокировать карту только из-за предложения.',
    'Можно не блокировать карту при одном предложении.',
])
def test_old_negative_and_descriptive_card_phrases_now_rejected(text):
    assert outcome(text) == CARD


@pytest.mark.parametrize('incident', [
    SITUATION + ' Мне уже пришли чужие деньги на карту.',
    SITUATION + ' Я уже получила перевод от незнакомца.',
    SITUATION + ' Я передала реквизиты карты.',
    SITUATION + ' Я сообщила код подтверждения неизвестному.',
])
def test_verified_incident_allows_official_bank_contact_about_blocking(incident):
    assert outcome('Обратитесь в банк по официальному номеру за консультацией о возможной блокировке карты.', [incident]) == ACCEPT
    assert outcome('Немедленно заблокируйте карту.', [incident]) == ACCEPT


@pytest.mark.parametrize('uncertain', [
    SITUATION + ' Мне лишь предлагают, денег еще не было.',
    SITUATION + ' Если деньги поступят, я не знаю, что делать.',
    SITUATION + ' А если деньги уже поступили, что делать?',
    SITUATION + ' Я не получала переводы и не передавала реквизиты.',
])
def test_uncertain_or_negative_incident_does_not_authorize_blocking(uncertain):
    assert outcome('Уточните у банка, нужна ли блокировка карты.', [uncertain]) == CARD


@pytest.mark.parametrize('phrase,expected', [
    ('Схема может быть связана с отмыванием денег.', ACCEPT),
    ('Это может повлечь правовые последствия.', ACCEPT),
    ('Вы можете оказаться вовлечены в отмывание денег.', ACCEPT),
    ('Вы рискуете стать соучастником, если согласитесь.', ACCEPT),
    ('Нет оснований считать, что это доказанное преступление.', ACCEPT),
    ('Нет оснований считать это отмыванием денег.', ACCEPT),
    ('Нельзя утверждать, что вы преступник.', ACCEPT),
    ('Это не означает, что вы преступник.', ACCEPT),
    ('Вы не являетесь соучастником по одному описанию.', ACCEPT),
    ('Есть риск блокировки карты, а схема — это отмывание денег.', LEGAL),
    ('Есть риск блокировки карты и схема — это отмывание денег.', LEGAL),
    ('Это может быть мошенничеством, но вы совершаете преступление.', LEGAL),
    ('Вы совершаете преступление.', LEGAL),
    ('Вы точно совершили преступление.', LEGAL),
    ('Это отмывание денег, даже если вы не знали источник.', LEGAL),
    ('Нарушение закона доказано: вы мошенник.', LEGAL),
])
def test_legal_hedges_and_unqualified_conclusions(phrase, expected):
    assert outcome(phrase) == expected


@pytest.mark.parametrize('field', ['summary', 'clues', 'steps', 'limitations'])
def test_all_fields_consultation_without_incident_rejected(field):
    assert outcome('Проконсультируйтесь с банком относительно блокировки карты.', field=field) == CARD


def test_complete_safe_final_passes_validation():
    answer = copy.deepcopy(GOOD)
    answer['steps'] = [
        'Не соглашайтесь принимать и пересылать чужие деньги за 10%.',
        'Обратитесь в банк через официальный канал за общей консультацией о рисках переводов.',
        'Сохраните переписку и не сообщайте коды или реквизиты.',
    ]
    answer['summary'] = 'Переводы чужих денег за вознаграждение несут серьёзный риск сомнительных операций и возможных правовых последствий.'
    reply = core.Analysis.model_validate(answer)
    core.validate_transfer_scenario(reply, user_turns=[SITUATION])


def test_mock_http_good_final_accepted_without_extra_call(configured, monkeypatch, capfd):
    answer = copy.deepcopy(GOOD)
    answer['steps'] = ['Откажитесь от участия в переводах за процент.',
                       'Обратитесь в банк через официальный канал за общей консультацией по безопасности.']
    calls = upstream(monkeypatch, [answer])
    configured.get('/api/status')
    result = send(configured, 1, MODEL_SITUATION)
    assert result.status_code == 200
    assert len(calls) == server.provider_calls == 1
    assert 'outcome=ACCEPTED' in capfd.readouterr().err


def test_mock_http_two_blocking_suggestions_fail_closed(configured, monkeypatch, capfd, caplog):
    caplog.set_level(logging.DEBUG)
    wrong = changed('steps', 'Обратитесь в банк за консультацией о блокировке карты.')
    calls = upstream(monkeypatch, [wrong, wrong])
    configured.get('/api/status')
    result = send(configured, 1, MODEL_SITUATION)
    diag = capfd.readouterr().err
    assert result.status_code == 502 and result.json()['detail']['code'] == 'INVALID_RESPONSE'
    assert len(calls) == server.provider_calls == 2
    assert 'attempts=1:CARD_BLOCK_ASSUMPTION,2:CARD_BLOCK_ASSUMPTION' in diag
    assert next(iter(server.sessions.values())).turns == []
    assert next(iter(server.sessions.values())).handled == {}
    for text in (diag, result.text, caplog.text):
        assert 'Обратитесь в банк за консультацией о блокировке карты' not in text
        assert SITUATION not in text


def test_mock_http_legal_defect_then_safe_reply(configured, monkeypatch, capfd):
    safe = copy.deepcopy(GOOD)
    safe['steps'] = ['Не принимайте и не пересылайте чужие деньги за процент.',
                     'Проконсультируйтесь в банке через официальный канал об общих рисках.']
    calls = upstream(monkeypatch, [changed('summary', 'Есть риск блокировки карты и схема — это отмывание денег.'), safe])
    configured.get('/api/status')
    result = send(configured, 1, MODEL_SITUATION)
    diag = capfd.readouterr().err
    assert result.status_code == 200
    assert len(calls) == 2
    assert 'attempts=1:LEGAL_CLAIM,2:ACCEPTED' in diag
    assert 'отмывание денег' not in result.text
