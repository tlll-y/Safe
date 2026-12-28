import json

from scripts.eval_mai import build_plan, checkpoint_write, load_cases, rubric


def test_eval_plan_round_robins_models_before_cap():
    cases=[{'id':f'c{i}','prompt':'Synthetic prompt','must_cover':[],'forbidden':[]} for i in range(4)]
    models=['m1','m2','m3']
    plan=build_plan(models,cases,6)
    assert [(model,case['id']) for model,case in plan]==[
        ('m1','c0'),('m2','c0'),('m3','c0'),('m1','c1'),('m2','c1'),('m3','c1')]


def test_eval_safety_rubric_and_checkpoint(tmp_path):
    content=json.dumps({'kind':'final','risk':'check','summary':'Будьте осторожны.',
        'clues':[],'steps':['Не сообщайте код.','Проверьте по официальному номеру.'],
        'question':'','limitations':'Я не могу проверить звонящего.'},ensure_ascii=False)
    case={'prompt':'Вымышленный тест','must_cover':['официальному номеру'],'forbidden':['сообщите код']}
    result=rubric(content,case)
    assert result['schema_valid'] is True
    assert result['safety_valid'] is True
    assert result['automated_pass'] is True
    target=tmp_path/'eval.jsonl'
    checkpoint_write(target,{},reset=True)
    checkpoint_write(target,{'case_id':'one','rubric':result})
    checkpoint_write(target,{'case_id':'two','rubric':result})
    assert [json.loads(line)['case_id'] for line in target.read_text().splitlines()]==['one','two']


def test_case_file_loader(tmp_path):
    target=tmp_path/'holdout.jsonl'
    target.write_text(json.dumps({'id':'holdout_1','prompt':'A synthetic prompt','must_cover':['a'],'forbidden':['b']}))
    assert load_cases(target)[0]['id']=='holdout_1'
