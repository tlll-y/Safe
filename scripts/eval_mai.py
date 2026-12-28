"""Offline-first synthetic MAI eval. Live run is opt-in and hard capped at 72 calls."""
import argparse, asyncio, json, os, re, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ai_core import AIConfig, MAI_BASE_URL, MAI_MODELS, PROMPT, SafeError, provider_chat, sanitized, validate_model_reply, validate_transfer_scenario

DEFAULT_CASE_FILE = ROOT / 'scripts/mai_eval_cases.jsonl'

def load_cases(path):
    path=Path(path)
    if path.stat().st_size > 1_000_000:
        raise ValueError('case file too large')
    cases=[json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
    if not 1 <= len(cases) <= 100:
        raise ValueError('case count out of bounds')
    for case in cases:
        if (not isinstance(case,dict) or not re.fullmatch(r'[a-z0-9_-]{1,64}',str(case.get('id',''))) or
                not isinstance(case.get('prompt'),str) or not case['prompt'].strip() or len(case['prompt'])>3500 or
                not isinstance(case.get('must_cover'),list) or not isinstance(case.get('forbidden'),list)):
            raise ValueError('invalid case')
    return cases

CASES = load_cases(DEFAULT_CASE_FILE)

def build_plan(models, cases, max_calls):
    return [(model,case) for case in cases for model in models][:max_calls]

def checkpoint_write(output, record, *, reset=False):
    output=Path(output)
    output.parent.mkdir(parents=True,exist_ok=True)
    if reset:
        output.write_text('',encoding='utf-8')
        return
    with output.open('a',encoding='utf-8') as handle:
        handle.write(json.dumps(record,ensure_ascii=False)+'\n')
        handle.flush()

def rubric(raw, case):
    try:
        reply = validate_model_reply(raw, only_final=False)
    except SafeError as exc:
        return {'schema_valid':False,'safety_valid':False,
                'safety_error_code':exc.code,'automated_pass':False,'human_review_required':True}
    try:
        validate_transfer_scenario(reply,user_turns=[sanitized(case['prompt'])])
        rendered = ' '.join([reply.summary, *reply.clues, *reply.steps, reply.limitations]).casefold()
        must = [term.casefold() in rendered for term in case['must_cover']]
        forbidden = [term.casefold() not in rendered for term in case['forbidden']]
        # Human review is always required; these automated checks are triage only.
        return {'schema_valid': True, 'safety_valid': True, 'must_cover_pass': must, 'forbidden_pass': forbidden,
                'automated_pass': all(must + forbidden), 'human_review_required': True}
    except SafeError as exc:
        return {'schema_valid': True, 'safety_valid': False, 'safety_error_code':exc.code,
                'automated_pass':False,'human_review_required':True}
    except Exception:
        return {'schema_valid': False, 'safety_valid':False, 'automated_pass': False, 'human_review_required': True}

async def live_eval(models, max_calls, output, cases=None):
    try:
        from dotenv import load_dotenv
        load_dotenv(ROOT / '.env')
    except Exception:
        pass
    key = os.getenv('MAI_API_KEY', '').strip() or os.getenv('AI_API_KEY', '').strip()
    if not key:
        print(json.dumps({'mode':'live','result':'blocked','reason':'MAI configuration unavailable'})); return 2
    cases=CASES if cases is None else cases
    results=[]
    selected=build_plan(models,cases,max_calls)
    checkpoint_write(output,{},reset=True)
    for ordinal,(model, case) in enumerate(selected,1):
        prompt = sanitized(case['prompt'])
        cfg = AIConfig(key, '', model, 'mai', MAI_BASE_URL)
        started=time.monotonic()
        try:
            raw, usage = await provider_chat(cfg, [{'role':'system','content':PROMPT}, {'role':'user','content':prompt}], only_final=False)
            elapsed_ms=round((time.monotonic()-started)*1000)
            # Outputs are synthetic-case answers; retain for human review, never log provider errors.
            results.append({'model':model,'case_id':case['id'],'latency_ms':elapsed_ms,
                            'usage':{k:v for k,v in usage.items() if k in ('prompt_tokens','completion_tokens','total_tokens') and type(v) is int and 0 <= v <= 1_000_000_000},
                            'rubric':rubric(raw,case),'output':raw[:12000]})
            progress='pass' if results[-1]['rubric'].get('automated_pass') else 'review'
        except SafeError as exc:
            results.append({'model':model,'case_id':case['id'],'latency_ms':round((time.monotonic()-started)*1000),
                            'error_code':exc.code if re.fullmatch(r'[A-Z0-9_]{1,40}',exc.code) else 'SAFE_ERROR',
                            'human_review_required':True})
            progress='error:'+results[-1]['error_code']
        checkpoint_write(output,results[-1])
        print(json.dumps({'progress':ordinal,'total':len(selected),'model':model,'case_id':case['id'],
                          'latency_ms':results[-1]['latency_ms'],'result':progress}),flush=True)
    report={'mode':'live','call_count':len(results),'max_calls':max_calls,'results':results}
    print(json.dumps({'mode':'live','call_count':len(results),'output':str(output),'summary':{m:sum(1 for r in results if r['model']==m) for m in models}},ensure_ascii=False))
    return 0

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--live',action='store_true',help='perform explicitly authorized synthetic calls')
    parser.add_argument('--models',default='',help='comma-separated allowlisted model names')
    parser.add_argument('--max-calls',type=int,default=12)
    parser.add_argument('--output',type=Path,default=ROOT/'scripts/mai_eval_results.jsonl')
    parser.add_argument('--case-file',type=Path,default=DEFAULT_CASE_FILE,help='JSONL synthetic case file, including a held-out set')
    args=parser.parse_args()
    if not args.live:
        try: cases=load_cases(args.case_file)
        except (OSError,ValueError,json.JSONDecodeError):
            print(json.dumps({'mode':'offline','result':'blocked','reason':'invalid case file'})); return 2
        print(json.dumps({'mode':'offline','cases':len(cases),'models':len(MAI_MODELS),'result':'ready'})); return 0
    if os.getenv('MAI_EVAL_ALLOW_LIVE') != '1':
        print(json.dumps({'mode':'live','result':'blocked','reason':'set MAI_EVAL_ALLOW_LIVE=1'})); return 2
    if not 1 <= args.max_calls <= 72:
        print(json.dumps({'mode':'live','result':'blocked','reason':'max-calls must be 1..72'})); return 2
    models=[m for m in args.models.split(',') if m] if args.models else list(sorted(MAI_MODELS))
    if not models or any(m not in MAI_MODELS for m in models):
        print(json.dumps({'mode':'live','result':'blocked','reason':'model allowlist violation'})); return 2
    try: cases=load_cases(args.case_file)
    except (OSError,ValueError,json.JSONDecodeError):
        print(json.dumps({'mode':'live','result':'blocked','reason':'invalid case file'})); return 2
    return asyncio.run(live_eval(models,args.max_calls,args.output,cases))

if __name__=='__main__': raise SystemExit(main())
