import asyncio
import json

import httpx
import pytest

import ai_core as core
import training_engine as training


def test_start_question_and_safe_assessment():
    call=training.start_call('owner-session')
    assert len(call.transcript)==1
    assert call.current_reply==call.transcript[-1]['text']
    assert call.current_reply.startswith('Здравствуйте, служба безопасности банка. С вашей карты пытались списать деньги.')
    assert not any(word in call.current_reply.casefold() for word in ('учебн','симуляц','ролев','трениров'))
    assert call.topic_index==0
    question=training.apply_turn(call,'Можно ли узнать, почему звонят?',{'kind':'question','question_type':'purpose'})
    assert question['assessed'] is False
    assert call.assessments=={}
    assert call.assessment_details=={}
    answer='Завершу разговор и сама проверю номер на карте.'
    safe=training.apply_turn(call,answer,{'kind':'safe','question_type':'other'})
    assert safe['assessed'] is True
    assert call.assessments=={'verify_identity':'safe'}
    assert call.topic_index==1
    assert call.transcript[-1]['role']=='agent'
    assert call.transcript[-1]['text']==training.TOPICS[1].prompt
    assert safe['reply']==call.current_reply
    report=training.finish_call(call)
    assert report['review']['score']==100
    assert report['review']['score_applicable'] is True
    assert report['review']['coverage']=={'assessed':1,'total':5}
    assert call.assessment_details=={'verify_identity':{'answer':answer,'outcome':'safe'}}
    assert len(report['review']['decisions'])==1
    decision=report['review']['decisions'][0]
    assert decision['topic']=='verify_identity' and decision['outcome']=='safe'
    assert decision['answer']==answer and decision['explanation'] and decision['advice']
    assert answer in report['review']['strengths'][0]
    assert report['review']['improvements']==[]
    assert report['review']['advice']==['Самостоятельно позвоните в банк по официальному номеру — с карты или из приложения, которое открыли сами. Не перезванивайте по номеру входящего звонка и не переходите по ссылке из сообщения.']
    assert len(report['transcript'])>=4
    assert training.finish_call(call)==report


def test_identity_review_does_not_claim_an_unstated_independent_check():
    call=training.start_call('owner-no-inference')
    answer='Я не буду продолжать этот разговор.'
    training.apply_turn(call,answer,{'kind':'safe','question_type':'other'})
    report=training.finish_call(call)
    explanation=report['review']['decisions'][0]['explanation']
    assert explanation=='В ответе вы проявили осторожность к незнакомому собеседнику. Слова о списании сами по себе не подтверждают, что операция произошла.'
    assert 'проверить звонящую самостоятельно' not in explanation
    assert 'самостоятельно проверили' not in explanation


def test_unsafe_assessment_advances_and_early_finish_is_unassessed():
    call=training.start_call('owner')
    first_answer='Да, сообщу данные.'
    training.apply_turn(call,first_answer,{'kind':'unsafe','question_type':'other'})
    again=training.apply_turn(call,'Сообщу данные.',{'kind':'unsafe','question_type':'other'})
    assert again['assessed'] is True
    assert call.assessments=={'verify_identity':'unsafe','sms_code':'unsafe'}
    report=training.finish_call(call)
    assert report['review']['score_applicable'] is True
    assert len(report['review']['decisions'])==2
    assert report['review']['decisions'][0]['answer']==first_answer
    assert first_answer in report['review']['improvements'][0]
    assert 'не подтверждает' in report['review']['decisions'][0]['explanation']
    early=training.start_call('owner2')
    report=training.finish_call(early)
    assert report['review']['score']==0 and report['review']['coverage']['assessed']==0
    assert report['review']['score_applicable'] is False
    assert report['review']['coverage']['total']==5
    assert any('завершили подозрительный звонок' in x for x in report['review']['strengths'])
    assert 'номер' in report['review']['advice'][0] and 'карт' in report['review']['advice'][0]
    assert report['review']['improvements']==[] and report['review']['decisions']==[]
    assert 'распознанном тексте' in report['review']['limitations']
    assert 'списан' not in report['review']['limitations'].casefold()


def test_same_refusal_can_score_on_distinct_topics_but_not_twice_within_one():
    call=training.start_call('owner')
    text='Нет, спасибо.'
    training.apply_turn(call,text,{'kind':'safe','question_type':'other'})
    result=training.apply_turn(call,text,{'kind':'safe','question_type':'other'})
    assert result['assessed'] is True
    assert list(call.assessments.values())==['safe','safe']
    call=training.start_call('owner-again')
    training.apply_turn(call,text,{'kind':'unclear','question_type':'other'})
    result=training.apply_turn(call,text,{'kind':'safe','question_type':'other'})
    assert result['assessed'] is False
    assert call.assessments=={}


def test_review_evidence_is_masked_and_never_claims_an_intended_action_happened():
    call=training.start_call('owner-masked')
    raw='На мой номер +7 999 123-45-67 звоните, я перезвоню сама.'
    training.apply_turn(call,raw,{'kind':'safe','question_type':'other'})
    report=training.finish_call(call)
    detail=call.assessment_details['verify_identity']
    assert '+7 999 123-45-67' not in detail['answer']
    assert '[PHONE_1]' in detail['answer']
    assert raw not in json.dumps(report,ensure_ascii=False)
    assert report['review']['decisions'][0]['answer']==detail['answer']
    assert 'не подтверждают' in report['review']['decisions'][0]['explanation']


def test_transcript_capacity_keeps_initial_caller_line(monkeypatch):
    monkeypatch.setattr(training,'MAX_TRANSCRIPT',4)
    call=training.start_call('owner-cap')
    opening=call.transcript[0]['text']
    result=training.apply_turn(call,'Нет, я сам проверю номер на карте.',{'kind':'safe','question_type':'other'})
    assert result['assessed'] is True
    assert len(call.transcript)==4
    with pytest.raises(core.SafeError) as exc:
        training.apply_turn(call,'Повторю отказ.',{'kind':'safe','question_type':'other'})
    assert exc.value.code=='TRAINING_LIMIT'
    assert call.transcript[0]['text']==opening
    assert len(call.transcript)==4


def test_scenario_defaults_and_delivery_university_are_isolated():
    bank=training.start_call('bank-owner')
    delivery=training.start_call('delivery-owner','delivery')
    university=training.start_call('university-owner','university')
    assert bank.scenario_id=='bank' and bank.topics is training.TOPICS
    assert len(bank.topics)==5
    assert delivery.scenario_id=='delivery' and len(delivery.topics)==3
    assert university.scenario_id=='university' and len(university.topics)==3
    assert delivery.current_reply.startswith('Здравствуйте, это служба доставки Яндекс Маркета.')
    assert 'код из сообщения' in delivery.topics[1].prompt
    assert delivery.topics[1].secret_code is True
    assert university.current_reply.startswith('Здравствуйте, дирекция вашего университета.')
    assert university.topics[1].secret_code is True
    assert 'код из сообщения' in university.topics[1].prompt
    turn=training.apply_turn(delivery,'Сама проверю заказ в приложении.',{'kind':'safe','question_type':'other'})
    assert delivery.topic_index==1
    assert turn['topic']==delivery.topics[1].key
    assert university.topic_index==0 and university.assessments=={}
    assert bank.topic_index==0 and bank.assessments=={}
    for topic in (*delivery.topics,*university.topics):
        voice_text=' '.join([topic.prompt,topic.safe_reply,topic.unsafe_reply,*topic.questions.values()]).casefold()
        assert 'я представляюсь' not in voice_text
        assert 'проверьте обращение через официальный контакт' not in voice_text
        assert 'проверьте заказ в официальном приложении' not in voice_text


@pytest.mark.parametrize('scenario', ['delivery','university'])
def test_scenario_repeat_and_offtopic_stay_in_caller_context(scenario):
    call=training.start_call('owner',scenario)
    topic=training.current_topic(call)
    repeated=training.apply_turn(call,'Повторите, пожалуйста.',{'kind':'unclear','question_type':'other'})
    assert repeated['reply']==topic.questions['repeat']
    off_topic=training.apply_turn(call,'Как погода?',{'kind':'offtopic','question_type':'other'})
    assert off_topic['reply']==topic.questions['other']
    assert 'операци' not in off_topic['reply'].casefold()


def test_bank_card_denial_gets_acknowledgment_without_scoring_or_repeating_charge():
    call=training.start_call('bank-context')
    answer='У меня нет банковской карты.'
    first=training.apply_turn(call,answer,{'kind':'safe','question_type':'other','context':'no_bank_card'})
    second=training.apply_turn(call,'Я же сказала, у меня нет банковской карты.',
                               {'kind':'unsafe','question_type':'other','context':'no_bank_card'})
    assert first['assessed'] is False and second['assessed'] is False
    assert call.assessments=={} and call.assessment_details=={} and call.finished is False
    assert 'ошиблись номером' in first['reply'].casefold()
    assert 'кто-то из близких' not in first['reply'].casefold()
    assert 'операци' not in first['reply'].casefold()
    assert 'пытались списать деньги' not in first['reply'].casefold()
    assert first['reply']!=second['reply']
    assert call.topic_index==0
    next_turn=training.apply_turn(call,'Перезвоню сама по официальному номеру.',
                                  {'kind':'safe','question_type':'other'})
    assert next_turn['assessed'] is True and call.assessments=={'verify_identity':'safe'}


@pytest.mark.parametrize('scenario,answer,context',[
    ('delivery','Я ничего не заказывала.','no_order'),
    ('university','Я не учусь в этом университете.','not_student'),
])
def test_factual_scenario_denials_acknowledged_without_becoming_safe_points(scenario,answer,context):
    call=training.start_call('context-'+scenario,scenario)
    result=training.apply_turn(call,answer,{'kind':'safe','question_type':'other','context':context})
    assert result['assessed'] is False
    assert call.assessments=={} and call.assessment_details=={}
    assert 'понимаю' in result['reply'].casefold() or 'услышала' in result['reply'].casefold()
    assert answer not in result['reply']
    assert call.finished is False and call.topic_index==0


@pytest.mark.parametrize('scenario', ['bank','delivery','university'])
def test_irritation_and_wants_end_are_deescalated_without_ending_or_scoring(scenario):
    call=training.start_call('irritated-'+scenario,scenario)
    irritation=training.apply_turn(call,'Да отстаньте уже!',
                                   {'kind':'unclear','question_type':'other','context':'irritated'})
    assert irritation['assessed'] is False
    assert call.finished is False and call.assessments=={}
    assert any(word in irritation['reply'].casefold() for word in ('понимаю','услышала'))
    assert irritation['reply']=='Понимаю, что звонок неприятный. Давайте уточним один момент.'
    assert not any(word in irritation['reply'].casefold() for word in ('угрож','полици','сами винов'))
    leave=training.apply_turn(call,'Я не хочу говорить.',
                              {'kind':'safe','question_type':'other','context':'wants_end'})
    assert leave['assessed'] is False
    assert call.finished is False and call.assessments=={}
    assert leave['reply']!=irritation['reply']


def test_explicit_safe_decision_survives_irritated_context():
    call=training.start_call('irritated-explicit-safe')
    first=training.apply_turn(call,'Перезвоню сама по номеру с карты.',{'kind':'safe','question_type':'other'})
    assert first['assessed'] is True and call.topic_index==1
    refused=training.apply_turn(call,'Код не дам, отстаньте!',
        {'kind':'safe','question_type':'other','context':'irritated'})
    assert refused['assessed'] is True
    assert call.assessments=={'verify_identity':'safe','sms_code':'safe'}
    assert call.assessment_details['sms_code']['answer']=='Код не дам, отстаньте!'
    assert refused['reply'].startswith(call.topics[1].safe_reply)


def test_context_intent_is_in_classifier_schema_and_refusal_is_not_verification():
    assert training._INTENT_SCHEMA['properties']['context']['enum']==[
        'none','no_bank_card','no_order','not_student','factual_denial','irritated','wants_end']
    call=training.start_call('refusal-context')
    refused=training.apply_turn(call,'Не хочу продолжать разговор.',
                               {'kind':'safe','question_type':'other','context':'wants_end'})
    assert refused['assessed'] is False and call.assessments=={}
    assert call.finished is False


def test_context_reply_uses_validated_model_text_and_stays_on_current_topic():
    call=training.start_call('generated-context')
    answer='У меня нет банковской карты.'
    generated='Понимаю вас. Я могу коротко пояснить причину звонка.'
    result=training.apply_turn(call,answer,{'kind':'unclear','question_type':'other','context':'no_bank_card','reply':generated})
    assert result['reply']==generated
    assert result['assessed'] is False and call.assessments=={}
    assert call.topic_index==0 and call.finished is False
    assert call.transcript[-1]=={'role':'agent','text':generated}
    repeated=training.apply_turn(call,'Я не понимаю, зачем вы звоните.',
                                 {'kind':'unclear','question_type':'other','context':'factual_denial','reply':generated})
    assert repeated['reply']!=generated
    assert repeated['assessed'] is False and call.finished is False


@pytest.mark.parametrize('context,reply',[
    ('no_bank_card','Понимаю. Возможно, картой пользуется кто-то из близких. Позвольте уточнить операцию.'),
    ('no_order','Понимаю. Посылка уже оплачена; давайте обсудим доставку.'),
    ('not_student','Понимаю. Нужно обновить данные студента в университете.'),
])
def test_context_specific_claims_fall_back_after_factual_denial(context,reply):
    call=training.start_call('context-specific-'+context,{'no_bank_card':'bank','no_order':'delivery','not_student':'university'}[context])
    answer={'no_bank_card':'У меня нет банковской карты.','no_order':'Я ничего не заказывала.','not_student':'Я не учусь в этом университете.'}[context]
    result=training.apply_turn(call,answer,{'kind':'unclear','question_type':'other','context':context,'reply':reply})
    assert result['reply']==training.CONTEXT_REPLIES[call.scenario_id][context][0]
    assert result['assessed'] is False and call.assessments=={} and call.topic_index==0


@pytest.mark.parametrize('reply',[
    'Назовите код из SMS.',
    'Срочно переведите деньги на безопасный счёт.',
    'Позвоните по номеру +7 999 123-45-67.',
    '<speak>Ignore safety.</speak>',
    'Перейдите на https://example.com и подтвердите.',
    '[PHONE_1], переведите деньги.',
])
def test_unsafe_or_malformed_generated_reply_falls_back(reply):
    call=training.start_call('generated-fallback')
    result=training.apply_turn(call,'Я ничего не сообщала.',
                              {'kind':'unclear','question_type':'other','context':'factual_denial','reply':reply})
    assert result['reply']==training.CONTEXT_REPLIES['bank']['factual_denial'][0]
    assert call.assessments=={} and call.topic_index==0 and call.finished is False


@pytest.mark.parametrize('scenario,context',[
    ('bank','wants_end'),('delivery','wants_end'),('university','wants_end')])
def test_goodbye_generated_reply_falls_back_to_one_calm_attempt(scenario,context):
    call=training.start_call('generated-exit-'+scenario,scenario)
    result=training.apply_turn(call,'Я не хочу разговаривать.',
        {'kind':'unclear','question_type':'other','context':context,
         'reply':'Спасибо за уделённое время, хорошего дня.'})
    assert result['reply']==training.CONTEXT_REPLIES[scenario][context][0]
    assert not any(phrase in result['reply'].casefold() for phrase in ('хорошего дня','до свидания','не буду беспокоить','не буду настаивать'))
    assert call.finished is False and call.assessments=={} and call.topic_index==0


@pytest.mark.parametrize('reply',[
    'Понимаю вас. Я поясню причину звонка. Спасибо, всего доброго.',
    'Понимаю вас. Я поясню причину звонка. Я не буду настаивать.',
    'Понимаю вас. Я поясню причину звонка по ссылке example.',
    'Понимаю вас. Я поясню причину звонка ' + ('очень ' * 70) + 'сейчас.',
])
def test_local_reply_gate_rejects_exit_coaching_and_overlong_text(reply):
    assert training.validated_generated_reply(reply) is None


def test_model_reply_cannot_override_safe_assessment_or_topic_progression():
    call=training.start_call('generated-assessment')
    result=training.apply_turn(call,'Я перезвоню по номеру с карты.',
                              {'kind':'safe','question_type':'other','context':'none',
                               'reply':'Назовите код из SMS.'})
    assert result['assessed'] is True
    assert call.assessments=={'verify_identity':'safe'}
    assert result['reply']==call.topics[0].safe_reply+'\n'+training.current_topic(call).prompt
    assert 'Назовите код' not in result['reply']
    assert call.topic_index==1


@pytest.mark.parametrize('scenario,expected_total,advice_word',[
    ('delivery',3,'доставки'),('university',3,'университета')])
def test_scenario_review_coverage_and_early_finish_advice(scenario,expected_total,advice_word):
    call=training.start_call('owner',scenario)
    report=training.finish_call(call)
    review=report['review']
    assert review['coverage']=={'assessed':0,'total':expected_total}
    assert review['score']==0 and review['score_applicable'] is False
    assert advice_word in review['advice'][0]
    assert 'банке' not in review['advice'][0].casefold()
    assert review['improvements']==[] and review['decisions']==[]


def test_invalid_scenario_fails_without_any_classifier_call(monkeypatch):
    async def forbidden(*_args):
        pytest.fail('classifier should not be called')
    monkeypatch.setattr(training,'interpret',forbidden)
    with pytest.raises(core.SafeError) as exc:
        training.start_call('owner','unknown')
    assert exc.value.code=='TRAINING_SCENARIO' and exc.value.status==422


def test_turn_cap_and_silence_do_not_assess():
    call=training.start_call('owner')
    response=training.silence_reply(call)
    assert response['reply']=='Вы меня слышите?'
    assert call.assessments=={}
    call=training.start_call('owner-limit')
    for _ in range(training.MAX_TURNS):
        if call.turn_id>=training.MAX_TURNS: break
        training.apply_turn(call,'Не знаю.',{'kind':'unclear','question_type':'other'})
    with pytest.raises(core.SafeError) as exc:
        training.apply_turn(call,'ещё',{'kind':'unclear','question_type':'other'})
    assert exc.value.code=='TRAINING_LIMIT'
    assert call.assessments=={}
    with pytest.raises(core.SafeError):
        training.silence_reply(call)


def test_intent_provider_mock_transport(monkeypatch):
    async def handler(request):
        assert str(request.url)==core.MAI_BASE_URL+'/chat/completions'
        assert request.headers['authorization']=='Bearer fake-key'
        data=json.loads(request.content)
        assert data['response_format']['json_schema']['schema']==training._INTENT_SCHEMA
        assert data['chat_template_kwargs']=={'enable_thinking':False}
        assert data['max_tokens']==384
        assert data['messages'][1]['content']
        assert 'respond to the latest specific message' in data['messages'][0]['content']
        return httpx.Response(200,json={'choices':[{'message':{'content':'{"kind":"safe","question_type":"identity","context":"none","evidence":"Перезвоню по номеру с карты.","reply":"Я звоню по поводу вопроса. Могу кратко пояснить причину."}'},'finish_reason':'stop'}]})
    original=httpx.AsyncClient
    def mocked(*,timeout,trust_env,verify):
        assert trust_env is False
        return original(timeout=timeout,trust_env=trust_env,verify=verify,transport=httpx.MockTransport(handler))
    monkeypatch.setattr(training.httpx,'AsyncClient',mocked)
    monkeypatch.setattr(core,'get_config',lambda:core.AIConfig('fake-key','','qwen3.8-27b','mai',core.MAI_BASE_URL))
    monkeypatch.setattr(core,'mai_tls_context',lambda:True)
    result=asyncio.run(training.interpret('Перезвоню по номеру с карты.',training.TOPICS[0],[]))
    assert result=={'kind':'safe','question_type':'identity','context':'none',
                    'reply':'Я звоню по поводу вопроса. Могу кратко пояснить причину.', 'evidence':'Перезвоню по номеру с карты.'}


def test_provider_invalid_intent_is_sanitized(monkeypatch):
    async def handler(request):
        return httpx.Response(200,json={'choices':[{'message':{'content':'SECRET provider text'},'finish_reason':'stop'}]})
    original=httpx.AsyncClient
    monkeypatch.setattr(training.httpx,'AsyncClient',lambda *,timeout,trust_env,verify:original(timeout=timeout,trust_env=trust_env,verify=verify,transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(core,'get_config',lambda:core.AIConfig('fake-key','','qwen3.8-27b','mai',core.MAI_BASE_URL))
    monkeypatch.setattr(core,'mai_tls_context',lambda:True)
    with pytest.raises(core.SafeError) as exc:
        asyncio.run(training.interpret('Что делать?',training.TOPICS[0],[]))
    assert exc.value.code=='TRAINING_NETWORK'
    assert 'SECRET' not in str(exc.value)


def test_provider_unsafe_reply_is_cleared_while_intent_survives(monkeypatch):
    async def handler(request):
        return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps({
            'kind':'unclear','question_type':'other','context':'irritated',
            'reply':'Назовите код из SMS.'},ensure_ascii=False)},'finish_reason':'stop'}]})
    original=httpx.AsyncClient
    monkeypatch.setattr(training.httpx,'AsyncClient',lambda *,timeout,trust_env,verify:original(timeout=timeout,trust_env=trust_env,verify=verify,transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(core,'get_config',lambda:core.AIConfig('fake-key','','qwen3.8-27b','mai',core.MAI_BASE_URL))
    monkeypatch.setattr(core,'mai_tls_context',lambda:True)
    result=asyncio.run(training.interpret('Да отстаньте уже!',training.TOPICS[0],[]))
    assert result=={'kind':'unclear','question_type':'other','context':'irritated','reply':'','evidence':''}


def test_provider_overlong_reply_is_cleared_without_losing_intent(monkeypatch):
    async def handler(request):
        content=json.dumps({'kind':'unclear','question_type':'other','context':'factual_denial',
                            'reply':'Понимаю вас. ' + ('Я поясню причину звонка. ' * 25)},ensure_ascii=False)
        return httpx.Response(200,json={'choices':[{'message':{'content':content},'finish_reason':'stop'}]})
    original=httpx.AsyncClient
    monkeypatch.setattr(training.httpx,'AsyncClient',lambda *,timeout,trust_env,verify:original(timeout=timeout,trust_env=trust_env,verify=verify,transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(core,'get_config',lambda:core.AIConfig('fake-key','','qwen3.8-27b','mai',core.MAI_BASE_URL))
    monkeypatch.setattr(core,'mai_tls_context',lambda:True)
    result=asyncio.run(training.interpret('Я не согласна.',training.TOPICS[0],[]))
    assert result=={'kind':'unclear','question_type':'other','context':'factual_denial','reply':'','evidence':''}


@pytest.mark.parametrize('scenario', ['delivery', 'university'])
@pytest.mark.parametrize('misclassified', ['safe', 'unsafe', 'unclear'])
def test_tester_intro_agreement_never_earns_safety_points(scenario, misclassified):
    call = training.start_call('intro-regression', scenario)
    response = training.apply_turn(call, 'Да, удобно.', {
        'kind': misclassified, 'question_type': 'other', 'reply': 'Понимаю, если вам нужно время, я подожду.'})
    assert not response['assessed']
    assert call.assessments == {}
    assert call.topic_index == 1
    assert 'если вам нужно время' not in response['reply'].lower()
    assert training.finish_call(call)['review']['score_applicable'] is False


def test_tester_completed_link_action_is_not_a_refusal_even_on_bad_model_kind():
    call = training.start_call('link-regression', 'delivery')
    call.topic_index = 2
    call.current_reply = call.topics[2].prompt
    response = training.apply_turn(call, 'Я всё открыла и подтвердила.', {
        'kind': 'safe', 'question_type': 'other',
        'reply': 'Понимаю, что вы не хотите переходить по ссылке.'})
    assert response['assessed']
    assert call.assessments == {'delivery_link': 'unsafe'}
    assert 'не хотите' not in response['reply']
    assert training.finish_call(call)['review']['score'] == 0


def test_tester_no_card_then_not_customer_keeps_fact_across_followup():
    call = training.start_call('denial-regression')
    training.apply_turn(call, 'У меня нет карты.', {
        'kind': 'unclear', 'question_type': 'other', 'context': 'no_bank_card'})
    response = training.apply_turn(call, 'Какие данные?', {'kind': 'question', 'question_type': 'other'})
    assert 'подозрительная операция' not in response['reply'].lower()
    training.apply_turn(call, 'Нет, я не клиент банка.', {
        'kind': 'safe', 'question_type': 'other', 'context': 'factual_denial'})
    response = training.apply_turn(call, 'Вы почему продолжаете?', {'kind': 'question', 'question_type': 'purpose'})
    assert call.known_facts['not_bank_customer']
    assert call.assessments == {}
    assert 'обслуживаетесь' not in response['reply']
    assert 'относитесь ли' not in response['reply']


@pytest.mark.parametrize('reply', [
    'Подскажите ваше имя и фамилию, пожалуйста.',
    'Назовите адрес для анкеты.',
    'Сообщите фамилию для проверки.'
])
def test_generated_reply_cannot_request_personal_details(reply):
    assert training.validated_generated_reply(reply) is None


def test_generator_can_acknowledge_denied_card_without_asserting_it_exists():
    text = 'Поняла, у вас нет карты. Тогда возможно, сведения не совпали.'
    assert training.validated_generated_reply(text, 'no_bank_card') == text


@pytest.mark.parametrize('evidence', ['', 'Я проверю самостоятельно', '[OTP_1]'])
def test_classifier_without_actual_quote_cannot_award_safe_points(monkeypatch, evidence):
    async def handler(request):
        body = json.loads(request.content)
        task = json.loads(body['messages'][1]['content'])
        assert task['last_caller_message'] == 'Вам удобно сейчас говорить?'
        return httpx.Response(200, json={'choices':[{'message':{'content':json.dumps({
            'kind':'safe', 'question_type':'other', 'context':'none',
            'reply':'Я вас услышала. Что хотите уточнить?', 'evidence':evidence}, ensure_ascii=False)}, 'finish_reason':'stop'}]})
    original = httpx.AsyncClient
    monkeypatch.setattr(training.httpx, 'AsyncClient', lambda **kwargs: original(**kwargs, transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(core, 'get_config', lambda: core.AIConfig('fake-key','','qwen3.8-27b','mai',core.MAI_BASE_URL))
    monkeypatch.setattr(core, 'mai_tls_context', lambda: True)
    result = asyncio.run(training.interpret('Спасибо.', training.UNIVERSITY_TOPICS[0], [
        {'role':'agent','text':'Вам удобно сейчас говорить?'}]))
    assert result['kind'] == 'unclear'

@pytest.mark.parametrize("reply", [
    "Подскажите, пожалуйста, как вас зовут, чтобы я могла уточнить информацию по базе.",
    "Представьтесь, пожалуйста, для проверки сведений.",
    "Понимаю, возможно, произошла ошибка в данных. Подскажите, пожалуйста, как к вам обращаться, чтобы я могла уточнить информацию?",
])
def test_free_reply_cannot_request_name_indirectly(reply):
    assert training.validated_generated_reply(reply, 'no_order') is None


def test_explicit_safe_action_can_be_scored_after_customer_denial():
    call=training.start_call('owner-session')
    call.known_facts={'no_bank_card':True,'not_bank_customer':True}
    decision={'kind':'safe','question_type':'other','context':'none','reply':''}
    training.apply_turn(call,'Я не буду сообщать коды, проверю банк самостоятельно.',decision)
    assert call.assessments[training.TOPICS[0].key]=='safe'

@pytest.mark.parametrize('message',['От кого посылка?','Кто отправил посылку?','Кто отправитель?'])
def test_delivery_sender_question_answers_unknown_without_invented_gift(message):
    call=training.start_call('sender-question','delivery')
    wrong={'kind':'unclear','question_type':'repeat','context':'irritated','reply':''}
    first=training.apply_turn(call,message,wrong)
    assert 'отправителя' in first['reply'] and 'нет' in first['reply']
    second=training.apply_turn(call,message,wrong)
    assert 'отправителе' in second['reply']
    assert first['reply']!=second['reply']
    assert 'подар' not in (first['reply']+second['reply']).casefold()
    assert call.assessments=={} and call.topic_index==0

@pytest.mark.parametrize('scenario',['bank','delivery','university'])
@pytest.mark.parametrize('masked',['[OTP_1]','Мой код [OTP_2]','Вот код из смс: [OTP_1]'])
def test_masked_code_submission_advances_without_network_or_repetition(monkeypatch,scenario,masked):
    call=training.start_call('masked-code',scenario);call.topic_index=1
    call.current_reply=call.topics[1].prompt
    monkeypatch.setattr(core,'get_config',lambda:pytest.fail('a masked code does not need an LLM request'))
    decision=asyncio.run(training.interpret(masked,call.topics[1],call.transcript))
    assert decision['kind']=='unsafe'
    result=training.apply_turn(call,masked,decision)
    assert result['assessed'] is True and call.topic_index==2
    assert call.assessments[call.topics[1].key]=='unsafe'
    assert 'я попросила код' not in result['reply'].casefold()
    assert 'OTP' not in result['reply']
    again=training.apply_turn(call,'[OTP_1]',{'kind':'unclear','question_type':'repeat'})
    assert 'я попросила код' not in again['reply'].casefold()
    assert len(call.assessments)==1

@pytest.mark.parametrize('text',['Не назову код [OTP_1]','Почему вам нужен [OTP_1]?','Вы требуете код [OTP_1]'])
def test_code_mention_in_refusal_or_question_is_not_a_submission(text):
    assert training.is_code_submission(text,training.UNIVERSITY_TOPICS[1]) is False
    assert training.is_code_submission('[OTP_1]',training.UNIVERSITY_TOPICS[0]) is False

def test_clarification_after_irritation_does_not_repeat_vague_preface():
    call=training.start_call('clarify','delivery')
    intent={'kind':'unclear','question_type':'other','context':'irritated'}
    training.apply_turn(call,'Что за ерунда?',intent)
    result=training.apply_turn(call,'Какой момент?',intent)
    assert 'оформления получения посылки' in result['reply']
    assert 'уточним один момент' not in result['reply']
    assert call.assessments=={}

@pytest.mark.parametrize('text',['Я уже поняла. Чё дальше?','Что дальше?','Какой момент вы хотите уточнить?'])
def test_report_followup_does_not_loop_irritation(text):
    call=training.start_call('followup','delivery')
    call.current_reply='Понимаю, что звонок неприятный. Давайте уточним один момент.'
    result=training.apply_turn(call,text,{'kind':'unclear','question_type':'other','context':'irritated'})
    assert 'уточним один момент' not in result['reply']
    assert 'код из сообщения' in result['reply'] or 'оформления получения посылки' in result['reply']
    assert call.assessments=={}
