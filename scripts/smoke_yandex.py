"""One REAL paid API smoke request. Run locally ONLY after setting .env.

Never prints request text, API key, response text, provider error body or tracebacks.
"""
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dotenv import load_dotenv
load_dotenv(ROOT / '.env', override=False)

import ai_core as core


async def main() -> int:
    # Re-running a failed smoke test must not leave an old success marker.
    try:
        (ROOT / '.smoke_passed').unlink(missing_ok=True)
    except OSError:
        print('SMOKE_FAIL code=LOCAL_MARKER')
        return 2
    config = core.get_config()
    if not config:
        print('SMOKE_FAIL code=NOT_CONFIGURED; проверьте поля .env и запустите снова.')
        return 2
    sample = 'Предлагают принимать чужие деньги на свою карту и пересылать дальше за 10%.'
    messages = [
        {'role':'system', 'content':core.PROMPT + '\n\nДОВЕРЕННОЕ СОСТОЯНИЕ СЕРВЕРА: allowed_kind=final; questions_remaining=0. Только итог, question="".'},
        {'role':'user', 'content':core.sanitized(sample)},
    ]
    try:
        core.ensure_clean_history(messages[1:])
        if core.estimate_tokens(messages) > core.MAX_ESTIMATED_INPUT_TOKENS:
            print('SMOKE_FAIL code=TOKEN_LIMIT')
            return 2
        content, usage = await core.provider_chat(config, messages, only_final=True)
        result = core.validate_model_reply(content, only_final=True)
        if result.kind != 'final':
            print('SMOKE_FAIL code=INVALID_RESPONSE')
            return 2
    except core.SafeError as error:
        print('SMOKE_FAIL code=' + error.code + '; ключ и ответ модели не выводились.')
        return 1
    except Exception:
        print('SMOKE_FAIL code=UNEXPECTED; содержимое исключения не выводилось.')
        return 1
    print('SMOKE_OK model=qwen3.6-35b-a3b; endpoint=chat/completions; json_schema=accepted; pydantic=valid')
    token_keys=('prompt_tokens','completion_tokens','total_tokens')
    for key in token_keys:
        value=usage.get(key)
        print('usage.'+key+'='+str(value if isinstance(value,int) and value>=0 else 'unavailable'))
    if not any(isinstance(usage.get(k),int) for k in token_keys):
        print('SMOKE_PARTIAL code=USAGE_MISSING')
        return 2
    try:
        (ROOT / '.smoke_passed').write_text(core.smoke_fingerprint(config) + '\n', encoding='utf-8')
    except OSError:
        print('SMOKE_PARTIAL code=LOCAL_MARKER')
        return 2
    print('UI_GATE=passed; после запуска сервера можно проверять ИИ-чат.')
    return 0


if __name__ == '__main__':
    raise SystemExit(asyncio.run(main()))
