"""Safe diagnostic for the EXACT v01-local-ai Qwen3.6 JSON Schema smoke request.

Run locally in v01-local-ai/scripts/diagnose_smoke.py. Makes ONE potentially
billable request. Never prints the API key, prompts, generated content,
provider error body, exception messages, headers, or validation inputs.
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx
from dotenv import load_dotenv

load_dotenv(ROOT / '.env', override=False)
import ai_core as core

FIELDS = frozenset({'kind', 'risk', 'summary', 'clues', 'steps', 'question', 'limitations'})
ERROR_TYPES = frozenset({
    'missing', 'extra_forbidden', 'literal_error', 'string_type', 'list_type',
    'string_too_long', 'string_too_short', 'too_short', 'too_long',
    'value_error', 'json_invalid', 'model_type',
})


def safe_usage(body: object) -> None:
    usage = body.get('usage', {}) if isinstance(body, dict) else {}
    if not isinstance(usage, dict):
        usage = {}
    for key in ('prompt_tokens', 'completion_tokens', 'total_tokens'):
        v = usage.get(key)
        print('usage.' + key + '=' + (str(v) if type(v) is int and v >= 0 else 'unavailable'))
    details = usage.get('completion_tokens_details')
    if isinstance(details, dict):
        v = details.get('reasoning_tokens')
        if type(v) is int and v >= 0:
            print('usage.reasoning_tokens=' + str(v))


def diagnose(body: object) -> bool:
    """Return True only for accepted schema + Pydantic + server safety rules.

    All terminal output is fixed identifiers or integer counts, not model data.
    """
    safe_usage(body)
    if not isinstance(body, dict) or not isinstance(body.get('choices'), list) or not body['choices']:
        print('DIAG=RESPONSE_ENVELOPE')
        return False
    choice = body['choices'][0]
    if not isinstance(choice, dict):
        print('DIAG=RESPONSE_ENVELOPE')
        return False
    finish = choice.get('finish_reason')
    reason = finish if finish in ('stop', 'length', 'content_filter', 'tool_calls') else 'other'
    print('FINISH_REASON=' + reason)
    message = choice.get('message')
    if not isinstance(message, dict):
        print('DIAG=MESSAGE_MISSING')
        return False
    print('REASONING_FIELD=' + ('present' if message.get('reasoning_content') else 'absent'))
    content = message.get('content')
    if content is None:
        print('DIAG=CONTENT_MISSING')
        return False
    if not isinstance(content, str):
        print('DIAG=CONTENT_NOT_STRING')
        return False
    if not content.strip():
        print('DIAG=CONTENT_EMPTY')
        return False
    if reason != 'stop':
        print('DIAG=FINISH_NOT_STOP')
        return False
    try:
        parsed = json.loads(content)
    except (ValueError, TypeError):
        print('DIAG=JSON_INVALID')
        return False
    if not isinstance(parsed, dict):
        print('DIAG=JSON_NOT_OBJECT')
        return False
    try:
        core.Analysis.model_validate(parsed)
    except Exception as error:
        print('DIAG=PYDANTIC_INVALID')
        # Only print trusted field names and trusted error-type tags; never the
        # exception string, model-generated values or complete errors objects.
        if hasattr(error, 'errors'):
            try:
                rows = error.errors(include_input=False, include_context=False, include_url=False)
                seen = set()
                for item in rows[:12]:
                    loc = item.get('loc', ())
                    field = next((str(p) for p in loc if str(p) in FIELDS), 'root')
                    typ = item.get('type', '')
                    typ = typ if typ in ERROR_TYPES else 'other'
                    seen.add((field, typ))
                for field, typ in sorted(seen):
                    print('SCHEMA_ISSUE=' + field + ':' + typ)
            except Exception:
                print('SCHEMA_ISSUE=root:other')
        return False
    try:
        core.validate_model_reply(content, only_final=True)
    except core.SafeError:
        # This is the server's additional safety screening, *not* just schema.
        print('DIAG=OUTPUT_SAFETY')
        return False
    print('DIAG=VALID')
    return True


async def main() -> int:
    try:
        (ROOT / '.smoke_passed').unlink(missing_ok=True)
    except OSError:
        print('DIAG=LOCAL_MARKER_ERROR')
        return 2
    config = core.get_config()
    if config is None:
        print('DIAG=NOT_CONFIGURED')
        return 2
    sample = 'Предлагают принимать чужие деньги на свою карту и пересылать дальше за 10%.'
    messages = [
        {'role': 'system', 'content': core.PROMPT + '\n\nДОВЕРЕННОЕ СОСТОЯНИЕ СЕРВЕРА: allowed_kind=final; questions_remaining=0. Только итог, question="".'},
        {'role': 'user', 'content': core.sanitized(sample)},
    ]
    try:
        core.ensure_clean_history(messages[1:])
        if core.estimate_tokens(messages) > core.MAX_ESTIMATED_INPUT_TOKENS:
            print('DIAG=TOKEN_LIMIT')
            return 2
        payload = core.provider_payload(config, messages, only_final=True)
        core.ensure_clean_payload(payload)
        headers = {
            'Authorization': 'Api-Key ' + config.key,
            'OpenAI-Project': config.folder,
            'Content-Type': 'application/json',
            'x-data-logging-enabled': 'false',
        }
        async with httpx.AsyncClient(timeout=httpx.Timeout(core.ATTEMPT_TIMEOUT), trust_env=False) as client:
            response = await client.post(core.ENDPOINT, headers=headers, json=payload)
        status = response.status_code
        print('HTTP_STATUS=' + str(status if status in (200, 400, 401, 403, 404, 422, 429, 500, 502, 503, 504) else 'other'))
        if not 200 <= status < 300:
            print('DIAG=HTTP_REJECTED')
            return 1
        try:
            body = response.json()
        except (ValueError, TypeError):
            print('DIAG=RESPONSE_NOT_JSON')
            return 1
        if not diagnose(body):
            return 1
        usage = body.get('usage') if isinstance(body, dict) else {}
        if not isinstance(usage, dict) or not any(type(usage.get(k)) is int for k in ('prompt_tokens', 'completion_tokens', 'total_tokens')):
            print('DIAG=USAGE_MISSING')
            return 2
        try:
            (ROOT / '.smoke_passed').write_text(core.smoke_fingerprint(config) + '\n', encoding='utf-8')
        except OSError:
            print('DIAG=LOCAL_MARKER_ERROR')
            return 2
        print('SMOKE_OK')
        print('UI_GATE=passed')
        return 0
    except (httpx.TimeoutException, httpx.TransportError):
        print('DIAG=NETWORK')
        return 1
    except core.SafeError as error:
        print('DIAG=' + (error.code if error.code in ('FILTER_ERROR', 'TOKEN_LIMIT') else 'LOCAL_ERROR'))
        return 1
    except Exception:
        print('DIAG=UNEXPECTED')
        return 1


if __name__ == '__main__':
    raise SystemExit(asyncio.run(main()))
