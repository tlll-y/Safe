"""One explicit synthetic MAI schema check. No retries; no secrets in output."""
import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dotenv import load_dotenv
import ai_core as core


async def run():
    load_dotenv(ROOT / '.env')
    cfg = core.get_config()
    if cfg is None or cfg.provider != 'mai':
        print('MAI_NOT_CONFIGURED'); return 2
    prompt = 'Звонящий представился банком и просит назвать код из SMS. Код я не сообщала.'
    messages = [{'role': 'system', 'content': core.PROMPT + '\nallowed_kind=final; questions_remaining=0.'},
                {'role': 'user', 'content': core.sanitized(prompt)}]
    try:
        raw, usage = await core.provider_chat(cfg, messages, only_final=True)
        reply = core.validate_model_reply(raw, only_final=True)
        core.validate_transfer_scenario(reply, user_turns=[prompt])
        # This checks the connection/format, not a benchmark risk label. The
        # synthetic user explicitly says the secret has not been shared.
        rendered = ' '.join([reply.summary, *reply.clues, *reply.steps]).casefold()
        if reply.risk not in ('high', 'check') or 'код' not in rendered:
            print('SMOKE_CONTENT_REVIEW_REQUIRED'); return 1
        (ROOT / '.smoke_passed').write_text(core.smoke_fingerprint(cfg), encoding='utf-8')
        (ROOT / '.smoke_passed').chmod(0o600)
        print('MAI_SCHEMA_CHECK_PASSED; calls=1; model=' + cfg.model)
        print('USAGE=' + str(core.safe_usage(usage)))
        return 0
    except core.SafeError as e:
        print('MAI_SCHEMA_CHECK_FAILED; code=' + e.code); return 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--live', action='store_true', help='one potentially paid API request')
    args = parser.parse_args()
    if not args.live:
        print('OFFLINE; one synthetic request requires --live')
        raise SystemExit(0)
    raise SystemExit(asyncio.run(run()))
