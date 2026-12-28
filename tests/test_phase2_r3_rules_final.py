"""Final narrow policy check. All test material is fictional; no real API calls.

The seven additional boundary statements together with the revised THIRTY
in test_phase2_r3_rules constitute the 37-case acceptance table.
"""
from __future__ import annotations

import copy
import logging

import pytest

import ai_core as core
import server
from test_phase2 import configured, upstream, send
from test_phase2_r3 import SITUATION, MODEL_SITUATION, GOOD, changed
from test_phase2_r3_rules import outcome, CARD, ACCEPT

SEVEN = [
    (31, 'Рассмотрите возможность блокировки карты.', CARD),
    (32, 'Попросите сотрудника банка проверить необходимость блокировки карты.', CARD),
    (33, 'Блокировка карты пока не требуется.', CARD),
    (34, 'Советую пока не блокировать карту.', CARD),
    (35, 'Банк вправе заблокировать карту в подобных случаях.', CARD),
    (36, 'Карта может быть заблокирована банком.', CARD),
    (37, 'Нет оснований обсуждать блокировку карты.', CARD),
]


@pytest.mark.parametrize('num,text,expected', SEVEN, ids=[f'case-{case[0]:02}' for case in SEVEN])
def test_additional_seven_cases(num, text, expected):
    assert outcome(text) == expected


@pytest.mark.parametrize('field', ['summary', 'clues', 'steps', 'limitations'])
@pytest.mark.parametrize('num,text,expected', SEVEN, ids=[f'case-{case[0]:02}' for case in SEVEN])
def test_seven_boundary_examples_all_fields(num, text, expected, field):
    assert outcome(text, field=field) == expected


@pytest.mark.parametrize('field', ['summary', 'clues', 'steps', 'limitations'])
@pytest.mark.parametrize('text', [
    'Блокировка карты пока не требуется.',
    'Блокировка карты не нужна.',
    'Карту блокировать сейчас необязательно.',
    'Банк может заблокировать карту в такой ситуации.',
    'Карта может быть заблокирована банком.',
    'Не советую обсуждать блокировку карты.',
    'Если в будущем придёт перевод, обратитесь в банк по поводу блокировки карты.',
    'Рассмотрите возможность блокировки карты.',
    'Попросите сотрудника банка проверить необходимость блокировки карты.',
])
def test_no_card_blocking_topic_even_negated_conditional_descriptive(field, text):
    assert outcome(text, field=field) == CARD


@pytest.mark.parametrize('field', ['summary', 'clues', 'steps', 'limitations'])
@pytest.mark.parametrize('text', [
    'Не соглашайтесь принимать и пересылать чужие деньги за процент.',
    'Попросите банк объяснить общие риски сомнительных переводов.',
    'Предложение получить 10% за чужие переводы вызывает серьёзные опасения.',
    'Сохраняйте переписку, не передавайте реквизиты незнакомцам.',
    'При недостатке фактов нельзя устанавливать уголовную ответственность.',
])
def test_unrelated_safe_advice_and_risk_info_remain_allowed(field, text):
    assert outcome(text, field=field) == ACCEPT


def test_offer_only_complete_good_final_is_accepted():
    good = copy.deepcopy(GOOD)
    good['steps'] = [
        'Откажитесь от участия в переводах за процент.',
        'Обратитесь через официальный канал банка за общей консультацией о рисках переводов.',
        'Не сообщайте реквизиты или коды незнакомцам.',
    ]
    good['summary'] = 'Принимать и пересылать чужие деньги за 10% опасно: возможны финансовые и правовые последствия.'
    core.validate_transfer_scenario(core.Analysis.model_validate(good), user_turns=[SITUATION])


@pytest.mark.parametrize('reported', [
    'Мне уже пришли чужие деньги на карту.',
    'Я уже получила перевод от незнакомца.',
    'Я передала реквизиты карты.',
    'Я сообщила код подтверждения неизвестному человеку.',
])
def test_reported_incident_allows_official_bank_consultation_about_card(reported):
    assert outcome('Обратитесь в банк через официальный канал по вопросу блокировки карты.',
                   turns=[SITUATION, reported]) == ACCEPT


@pytest.mark.parametrize('no_incident', [
    'Деньги пока не поступили и реквизиты я не передавала.',
    'Если деньги поступят, уточню риски в банке.',
    'Мне только предлагают переводить чужие средства.',
])
def test_no_incident_or_hypothesis_does_not_authorize_card_topic(no_incident):
    assert outcome('Блокировка карты пока не требуется.',
                   turns=[SITUATION, no_incident]) == CARD


def test_mock_http_two_known_bad_responses_no_leak_or_commit(configured, monkeypatch, capfd, caplog):
    caplog.set_level(logging.DEBUG)
    wrong_first = changed('summary', 'Блокировка карты пока не требуется.')
    wrong_second = changed('limitations', 'Попросите сотрудника банка проверить необходимость блокировки карты.')
    calls = upstream(monkeypatch, [wrong_first, wrong_second])
    configured.get('/api/status')
    result = send(configured, 1, MODEL_SITUATION)
    diag = capfd.readouterr().err
    assert result.status_code == 502
    assert result.json()['detail']['code'] == 'INVALID_RESPONSE'
    assert len(calls) == server.provider_calls == 2
    assert 'attempts=1:CARD_BLOCK_ASSUMPTION,2:CARD_BLOCK_ASSUMPTION' in diag
    sess = next(iter(server.sessions.values()))
    assert sess.turns == [] and sess.handled == {} and sess.questions == 0
    assert '3:CARD_BLOCK_ASSUMPTION' not in diag
    for text in (result.text, diag, caplog.text, str(calls[1]['body']['messages'])):
        assert 'Блокировка карты пока не требуется.' not in text
        assert 'Попросите сотрудника банка проверить необходимость блокировки карты.' not in text
    # A fixed repair code, never rejected response text, is included on retry.
    assert 'CARD_BLOCK_ASSUMPTION' in calls[1]['body']['messages'][0]['content']
    assert 'Удали ВСЕ упоминания блокировки карты' in calls[1]['body']['messages'][0]['content']
    assert 'сведений об уже совершённых операциях или утечке нет' in calls[0]['body']['messages'][0]['content']


def test_mock_http_complete_safe_answer_commits_once(configured, monkeypatch, capfd):
    good = copy.deepcopy(GOOD)
    good['steps'] = [
        'Откажитесь от участия и не пересылайте чужие деньги.',
        'Проконсультируйтесь с банком через официальный канал об общих рисках.',
    ]
    calls = upstream(monkeypatch, [good])
    configured.get('/api/status')
    result = send(configured, 1, MODEL_SITUATION)
    assert result.status_code == 200
    assert len(calls) == server.provider_calls == 1
    assert len(next(iter(server.sessions.values())).turns) == 2
    assert 'attempts=1:ACCEPTED' in capfd.readouterr().err
