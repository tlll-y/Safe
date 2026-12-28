import json
import httpx
import pytest
import asyncio
from xml.etree import ElementTree
import ai_core
import mai_voice
import training_engine
from ai_core import AIConfig, SafeError, provider_chat

def test_mai_chat_mock_transport(monkeypatch):
    seen = {}
    async def handler(request):
        seen['url'] = str(request.url)
        seen['authorization'] = request.headers['authorization']
        seen['body'] = json.loads(request.content)
        return httpx.Response(200, json={'choices':[{'message':{'content':'{}'},'finish_reason':'stop'}], 'usage':{'total_tokens':3}})
    original = httpx.AsyncClient
    def client(*, timeout, trust_env, verify):
        return original(timeout=timeout, trust_env=trust_env, verify=verify, transport=httpx.MockTransport(handler))
    monkeypatch.setattr(ai_core.httpx, 'AsyncClient', client)
    content, usage = asyncio.run(provider_chat(AIConfig('secret', '', 'qwen3.8-27b', 'mai', ai_core.MAI_BASE_URL),
        [{'role':'system','content':ai_core.PROMPT}, {'role':'user','content':'hello'}], only_final=True))
    assert content == '{}'
    assert usage['total_tokens'] == 3
    assert seen['url'] == ai_core.MAI_BASE_URL + '/chat/completions'
    assert seen['authorization'] == 'Bearer secret'

def test_mai_rejects_untrusted_base(monkeypatch):
    monkeypatch.setattr(ai_core.httpx, 'AsyncClient', lambda **kwargs: pytest.fail('network attempted'))
    with pytest.raises(SafeError):
        asyncio.run(provider_chat(AIConfig('secret', '', 'qwen3.8-27b', 'mai', 'https://evil.invalid/v1'), [], only_final=True))

def test_mai_qwen_override_is_model_specific():
    qwen=AIConfig('secret','','qwen3.6-35b-a3b','mai',ai_core.MAI_BASE_URL)
    deepseek=AIConfig('secret','','DeepSeek-V4-Flash','mai',ai_core.MAI_BASE_URL)
    assert ai_core.provider_model_overrides(qwen)=={'chat_template_kwargs':{'enable_thinking':False}}
    assert ai_core.provider_model_overrides(deepseek)=={}
    qwen_payload=ai_core.provider_payload(qwen,[{'role':'system','content':ai_core.PROMPT},{'role':'user','content':'hello'}],only_final=True)
    assert qwen_payload['chat_template_kwargs']=={'enable_thinking':False}
    assert 'reasoning_effort' not in qwen_payload
    assert ai_core.MAI_PROMPT_SUPPLEMENT in qwen_payload['messages'][0]['content']
    assert qwen_payload['response_format']['json_schema']['schema']['properties']['summary']['maxLength']==350
    assert qwen_payload['response_format']['json_schema']['schema']['properties']['clues']['maxItems']==3
    assert qwen_payload['response_format']['json_schema']['schema']['properties']['steps']['maxItems']==3
    original=[{'role':'system','content':ai_core.PROMPT},{'role':'user','content':'hello'}]
    ai_core.provider_payload(qwen,original,only_final=True)
    assert original[0]['content']==ai_core.PROMPT

def _mock_voice(monkeypatch, handler):
    original = httpx.AsyncClient
    def client(*, timeout, trust_env, verify):
        return original(timeout=timeout, trust_env=trust_env, verify=verify, transport=httpx.MockTransport(handler))
    monkeypatch.setattr(mai_voice.httpx, 'AsyncClient', client)
    monkeypatch.setenv('MAI_API_KEY', 'secret')

def test_mai_transcription_mock_transport(monkeypatch):
    seen = {}
    async def handler(request):
        seen['url'] = str(request.url)
        seen['content_type'] = request.headers['content-type']
        seen['body'] = (await request.aread()).decode('latin1')
        seen['filename'] = 'filename="recording.wav"' in seen['body']
        return httpx.Response(200, json={'text':'Проверочный текст'})
    _mock_voice(monkeypatch, handler)
    result = asyncio.run(mai_voice.transcribe_audio(b'fake-audio', 'audio/wav'))
    assert result == 'Проверочный текст'
    assert seen['url'] == ai_core.MAI_BASE_URL + '/audio/transcriptions'
    assert 'whisper-large-v3' in seen['body']
    assert 'language' in seen['body'] and 'ru' in seen['body']
    assert 'response_format' in seen['body'] and 'json' in seen['body']
    assert seen['filename'] is True

def test_transcription_rejects_portuguese_autodetect(monkeypatch):
    async def handler(request):
        return httpx.Response(200,json={'text':'Eu recebi uma mensagem sobre a minha conta bancária'})
    _mock_voice(monkeypatch,handler)
    with pytest.raises(SafeError) as exc:
        asyncio.run(mai_voice.transcribe_audio(b'fake-audio','audio/wav'))
    assert exc.value.code=='VOICE_NOT_UNDERSTOOD' and exc.value.status==422

def test_russian_validation_allows_short_and_technical_mixed_speech():
    assert mai_voice.validate_russian_transcript('Да')=='Да'
    text='Проверьте ссылку https://example.com и код из SMS [PHONE_1]'
    assert mai_voice.validate_russian_transcript(text)==text

def test_mai_speech_mock_transport(monkeypatch):
    seen = {}
    async def handler(request):
        seen['url'] = str(request.url)
        seen['body'] = json.loads((await request.aread()).decode())
        return httpx.Response(200, content=b'audio', headers={'content-type':'audio/mpeg'})
    _mock_voice(monkeypatch, handler)
    monkeypatch.delenv('MAI_SILERO_VOICE', raising=False)
    phrase='С вашей карты пытались списать деньги. Код из SMS. Перезвоните по номеру, уточните номера.'
    result = asyncio.run(mai_voice.synthesize_speech(phrase))
    assert result == (b'audio', 'audio/mpeg')
    assert seen['url'] == ai_core.MAI_BASE_URL + '/audio/speech'
    assert seen['body']['model'] == 'silero-tts'
    assert seen['body']['voice'] == 'baya'
    markup=seen['body']['input']
    root=ElementTree.fromstring(markup)
    assert root.tag=='speak'
    assert 'пытались списать деньги' in ''.join(root.itertext())
    assert 'код из sms' in ''.join(root.itertext()).casefold()
    assert 'н+омеру' in ''.join(root.itertext()) and 'номера' in ''.join(root.itertext())
    assert '<prosody rate="slow">пытались списать деньги</prosody>' in markup
    assert '<prosody rate="slow">Код из SMS</prosody>' in markup
    assert '<break time="210ms"/>' in markup
    assert phrase=='С вашей карты пытались списать деньги. Код из SMS. Перезвоните по номеру, уточните номера.'

def test_speech_stress_hint_matches_whole_word_case():
    assert mai_voice.prepare_speech_text('по номеру НОМЕРУ Номеру номера')=='по н+омеру Н+ОМЕРУ Н+омеру номера'
    assert mai_voice.TTS_PRONUNCIATION_VERSION=='ru-3-baya-prosody'
    assert mai_voice.prepare_speech_text('Яндекс Маркета')=='+Яндекс М+аркета'

def test_ssml_builder_escapes_untrusted_markup_and_ampersands():
    source='Текст <script>alert(1)</script> & проверка. Не открывайте ссылку.'
    markup=mai_voice.prepare_speech_markup(source)
    root=ElementTree.fromstring(markup)
    assert root.tag=='speak'
    assert not any(node.tag=='script' for node in root.iter())
    assert '&lt;script&gt;' in markup and '&amp;' in markup
    assert '<break time="210ms"/>' in markup
    assert ''.join(root.itertext())=='Текст <script>alert(1)</script> & проверка. Не открывайте ссылку.'
    assert source=='Текст <script>alert(1)</script> & проверка. Не открывайте ссылку.'
    assert '<emphasis' not in markup

def test_ssml_phrase_set_covers_scenario_cues_and_caps_emphasis():
    samples=(
        training_engine.TOPICS[0].prompt,
        training_engine.TOPICS[1].prompt,
        training_engine.TOPICS[3].prompt,
        training_engine.DELIVERY_TOPICS[1].prompt,
        training_engine.DELIVERY_TOPICS[2].prompt,
        training_engine.UNIVERSITY_TOPICS[1].prompt,
    )
    outputs=[mai_voice.prepare_speech_markup(sample) for sample in samples]
    assert 'пытались списать деньги' in outputs[0]
    assert 'код из SMS' in outputs[1]
    assert 'безопасный счёт' in outputs[2]
    assert 'код из сообщения' in outputs[3]
    assert 'получения оплаченной посылки' in outputs[3]
    assert 'выбрать время доставки' in outputs[4]
    assert 'обновления данных' in outputs[5]
    assert all(output.count('<prosody rate="slow">')<=2 for output in outputs)
    assert all(output.count('<prosody rate="medium">')<=2 for output in outputs[3:5])
    assert '<prosody rate="slow">' not in outputs[3]
    assert '<prosody rate="slow">' in outputs[0]
    delivery_markup=mai_voice.prepare_speech_markup(training_engine.DELIVERY_TOPICS[0].prompt)
    assert '+Яндекс М+аркета' in ''.join(ElementTree.fromstring(delivery_markup).itertext())

@pytest.mark.parametrize('text',['','   ','\n','…','...'])
def test_empty_recognition_has_distinct_silence_signal(monkeypatch,text):
    async def handler(request):
        return httpx.Response(200,json={'text':text})
    _mock_voice(monkeypatch,handler)
    with pytest.raises(SafeError) as exc:
        asyncio.run(mai_voice.transcribe_audio(b'fake-audio','audio/wav'))
    assert exc.value.code=='VOICE_NO_SPEECH'
