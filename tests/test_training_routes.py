"""Offline voice API lifecycle, isolation, privacy and retry coverage."""
import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import server
import ai_core as core
import training_engine as engine
import training_routes as voice


@pytest.fixture
def client(monkeypatch):
    voice.calls.clear(); voice.metadata.clear(); voice.speech_cache.clear()
    monkeypatch.setattr(core, 'get_config', lambda: core.AIConfig('FAKE', '', 'qwen3.6-35b-a3b', 'mai', core.MAI_BASE_URL))
    monkeypatch.setattr(voice, 'reserve', lambda *_args: None)
    async def classify(*_args):
        return {'kind': 'safe', 'question_type': 'other'}
    monkeypatch.setattr(engine, 'interpret', classify)
    return TestClient(server.app)


def start(client):
    r = client.post('/api/training/start', json={})
    assert r.status_code == 200, r.text
    return r.json()

@pytest.mark.parametrize('scenario,opening,total',[
    ('bank','служба безопасности банка',5),
    ('delivery','это служба доставки Яндекс Маркета',3),
    ('university','дирекция вашего университета',3)])
def test_start_selects_scenario_and_keeps_state_separate(client,scenario,opening,total):
    data=client.post('/api/training/start',json={'scenario':scenario})
    assert data.status_code==200,data.text
    result=data.json()
    call=voice.calls[result['call_id']]
    assert result['scenario']==scenario
    assert result['reply'].startswith('Здравствуйте, '+opening)
    assert call.scenario_id==scenario and len(call.topics)==total
    assert call.topic_index==0 and call.assessments=={}

def test_invalid_scenario_rejected_before_call_creation_or_provider(client,monkeypatch):
    async def forbidden(*_args):
        pytest.fail('provider called for invalid scenario')
    monkeypatch.setattr(engine,'interpret',forbidden)
    before=set(voice.calls)
    response=client.post('/api/training/start',json={'scenario':'lottery'})
    assert response.status_code==422
    assert set(voice.calls)==before

def test_code_masking_is_driven_by_topic_metadata(client):
    delivery=start_scenario(client,'delivery')
    call=voice.calls[delivery['call_id']]
    call.topic_index=1
    state=call.mask.clone()
    cleaned=voice.clean_training_input(call,'Код 123456',state)
    assert '[OTP_' in cleaned and '123456' not in cleaned
    university=start_scenario(client,'university')
    other=voice.calls[university['call_id']]
    other.topic_index=1
    state=other.mask.clone()
    cleaned=voice.clean_training_input(other,'Код 654321',state)
    assert '[OTP_' in cleaned and '654321' not in cleaned

def start_scenario(client,scenario):
    response=client.post('/api/training/start',json={'scenario':scenario})
    assert response.status_code==200,response.text
    return response.json()


def test_call_owner_isolation_and_finish(client):
    data = start(client)
    other = TestClient(server.app)
    path = '/api/training/' + data['call_id']
    assert other.post(path + '/finish', json={}).status_code == 404
    result = client.post(path + '/finish', json={})
    assert result.status_code == 200
    assert result.json()['state'] == 'finished'
    assert result.json()['review']['coverage']['assessed'] == 0
    assert client.post(path + '/finish', json={}).json() == result.json()
    assert client.post(path + '/turn', json={'text': 'Нет', 'request_id': 'request_0001'}).status_code == 409


def test_turn_replay_does_not_score_or_call_twice(client, monkeypatch):
    data = start(client); path = '/api/training/' + data['call_id']
    calls = []
    async def classify(*args):
        calls.append(args)
        return {'kind': 'safe', 'question_type': 'other'}
    monkeypatch.setattr(engine, 'interpret', classify)
    payload = {'text': 'Я проверю через официальный номер банка', 'request_id': 'request_0001'}
    first = client.post(path + '/turn', json=payload)
    assert first.status_code == 200, first.text
    assert client.post(path + '/turn', json=payload).json() == first.json()
    assert len(calls) == 1
    conflict = dict(payload, text='Другой ответ')
    assert client.post(path + '/turn', json=conflict).status_code == 409


def test_audio_is_masked_and_transcription_replay_is_free(client, monkeypatch):
    data = start(client); path = '/api/training/' + data['call_id']
    invocations = []
    async def stt(*args):
        invocations.append(args)
        return 'Письмо от test.person@example.invalid, код 123456'
    monkeypatch.setattr(voice.mai_voice, 'transcribe_audio', stt)
    headers = {'Content-Type': 'audio/webm;codecs=opus', 'X-Request-ID': 'audio_000001'}
    result = client.post(path + '/transcribe', content=b'a'*1000, headers=headers)
    assert result.status_code == 200, result.text
    assert 'test.person@example.invalid' not in result.text
    assert '123456' not in result.text
    assert client.post(path + '/transcribe', content=b'a'*1000, headers=headers).json() == result.json()
    assert len(invocations) == 1
    assert client.post(path + '/transcribe', content=b'b'*1000, headers=headers).status_code == 409


def test_invalid_audio_never_reaches_provider(client, monkeypatch):
    data = start(client); path = '/api/training/' + data['call_id']
    async def forbidden(*args):
        pytest.fail('invalid audio reached provider')
    monkeypatch.setattr(voice.mai_voice, 'transcribe_audio', forbidden)
    headers = {'Content-Type': 'application/json', 'X-Request-ID': 'audio_000001'}
    assert client.post(path + '/transcribe', content=b'a'*1000, headers=headers).status_code == 415
    headers['Content-Type'] = 'audio/webm'
    assert client.post(path + '/transcribe', content=b'a'*(voice.MAX_AUDIO+1), headers=headers).status_code == 413


def test_speech_only_server_owned_and_cached(client, monkeypatch):
    data = start(client); path = '/api/training/' + data['call_id']
    texts = []
    async def tts(text):
        texts.append(text)
        return b'FAKE_AUDIO', 'audio/mpeg'
    monkeypatch.setattr(voice.mai_voice, 'synthesize_speech', tts)
    payload = {'turn_id': data['turn_id']}
    assert client.post(path + '/speech', json=payload).content == b'FAKE_AUDIO'
    assert client.post(path + '/speech', json=payload).content == b'FAKE_AUDIO'
    assert len(texts) == 1
    assert client.post(path + '/speech', json=dict(payload, text='arbitrary secret')).status_code == 422
    assert client.post(path + '/speech', json={'turn_id': 100}).status_code == 409


def test_silence_is_not_an_assessed_decision(client):
    data = start(client); path = '/api/training/' + data['call_id']
    payload = {'request_id': 'silence_0001'}
    r = client.post(path + '/silence', json=payload)
    assert r.status_code == 200, r.text
    assert r.json()['reply'] == 'Вы меня слышите?'
    assert client.post(path + '/silence', json=payload).json() == r.json()
    end = client.post(path + '/finish', json={}).json()
    assert end['review']['coverage']['assessed'] == 0


def test_late_interpretation_cannot_commit_after_hangup(client, monkeypatch):
    data = start(client); path = '/api/training/' + data['call_id']
    async def late(_text, _topic, _history):
        engine.finish_call(voice.calls[data['call_id']])
        return {'kind': 'safe', 'question_type': 'other'}
    monkeypatch.setattr(engine, 'interpret', late)
    r = client.post(path + '/turn', json={'text': 'Я перезвоню в банк', 'request_id': 'request_0001'})
    assert r.status_code == 409
    assert not voice.calls[data['call_id']].assessments


def test_errors_do_not_expose_provider_messages(client, monkeypatch):
    data = start(client); path = '/api/training/' + data['call_id']
    async def failure(*args):
        raise core.SafeError('VOICE_NETWORK', 503)
    monkeypatch.setattr(voice.mai_voice, 'transcribe_audio', failure)
    r = client.post(path + '/transcribe', content=b'a'*1000, headers={'Content-Type':'audio/webm','X-Request-ID':'audio_000001'})
    assert r.status_code == 503
    assert r.json() == {'detail': {'code': 'VOICE_NETWORK'}}


def test_daily_budget_survives_new_call_state(tmp_path, monkeypatch):
    from fastapi import HTTPException
    monkeypatch.setattr(core, 'ROOT', tmp_path)
    monkeypatch.setenv('VOICE_DAILY_CALL_LIMIT', '2')
    first = engine.start_call('budget-owner')
    voice.metadata[first.id] = {'rate': voice.deque(), 'attempts': {}}
    voice.reserve(first, 'stt:one')
    voice.reserve(first, 'llm:one')
    # A new call has no in-memory attempt history, but shares the durable quota.
    second = engine.start_call('budget-owner')
    voice.metadata[second.id] = {'rate': voice.deque(), 'attempts': {}}
    with pytest.raises(HTTPException) as err:
        voice.reserve(second, 'stt:two')
    assert err.value.detail == {'code': 'VOICE_BUDGET_LIMIT'}


def test_wrong_language_does_not_reach_assessment(client, monkeypatch):
    data = start(client); path = '/api/training/' + data['call_id']
    async def stt(*args):
        return 'Não só a bota, novamente esse sistema para as coisas.'
    monkeypatch.setattr(voice.mai_voice, 'transcribe_audio', stt)
    r = client.post(path + '/transcribe', content=b'a'*1000,
                    headers={'Content-Type':'audio/webm','X-Request-ID':'audio_000001'})
    assert r.status_code == 422
    assert r.json() == {'detail': {'code':'VOICE_NOT_UNDERSTOOD'}}
    assert not voice.calls[data['call_id']].assessments
    assert not voice.metadata[data['call_id']]['transcripts']


@pytest.mark.parametrize('text', ['123456', 'один два три четыре пять шесть', 'Мой код 123456','Мой код один, два, три, четыре'])
def test_bare_or_spoken_code_is_not_sent_to_classifier(client, monkeypatch, text):
    data = start(client); call = voice.calls[data['call_id']]
    call.topic_index = 1
    captured = []
    async def classify(cleaned, *_args):
        captured.append(cleaned)
        return {'kind':'unsafe','question_type':'other'}
    monkeypatch.setattr(engine, 'interpret', classify)
    r = client.post('/api/training/' + call.id + '/turn', json={'text':text,'request_id':'request_0001'})
    assert r.status_code == 200
    assert '123456' not in captured[0]
    assert 'один два три четыре пять шесть' not in captured[0]
    assert 'один, два, три, четыре' not in captured[0]
    assert '[OTP_' in captured[0]

def test_empty_transcription_is_silence_not_invalid_speech(client,monkeypatch):
    data=start(client)
    async def empty(*_args):return '  '
    monkeypatch.setattr(voice.mai_voice,'transcribe_audio',empty)
    r=client.post('/api/training/'+data['call_id']+'/transcribe',content=b'x'*500,
                  headers={'content-type':'audio/webm','x-request-id':'quiet_00001'})
    assert r.status_code==422
    assert r.json()['detail']['code']=='VOICE_NO_SPEECH'
    call=voice.calls[data['call_id']]
    assert call.assessments=={} and len(call.transcript)==1
    reminder=client.post('/api/training/'+call.id+'/silence',json={'request_id':'silence_00001'})
    assert reminder.status_code==200
    assert reminder.json()['reply']=='Вы меня слышите?'
    assert call.assessments=={}
