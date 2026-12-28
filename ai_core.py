"""Single server-owned AI contract: prompt, schema, limits, validation, masking.

No user text, secrets, response bodies or provider exceptions are logged.
"""
from __future__ import annotations

import json
import math
from contextvars import ContextVar
import hashlib
import hmac
import secrets
import ssl
import unicodedata
import urllib.parse
from dataclasses import field
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

ROOT = Path(__file__).resolve().parent
PROMPT = (ROOT / 'prompts' / 'system.txt').read_text(encoding='utf-8').strip()
BASE_SCHEMA = json.loads((ROOT / 'schemas' / 'analysis.json').read_text(encoding='utf-8'))

ENDPOINT = 'https://ai.api.cloud.yandex.net/v1/chat/completions'
BASE_URL = 'https://ai.api.cloud.yandex.net/v1'
MODEL_SUFFIX = '/qwen3.6-35b-a3b'
MAI_BASE_URL = 'https://api-ai.mai.ru/v1'
MAI_MODELS = frozenset({'DeepSeek-V4-Flash', 'deepseek-v4.1-flash', 'Qwen3.5-122B-A10B', 'qwen3.8-flash-next', 'qwen3.8-27b', 'qwen3.6-35b-a3b'})
MAX_MESSAGE_CHARS = 3500
MAX_CONTEXT_CHARS = 15000
MAX_ESTIMATED_INPUT_TOKENS = 8000  # Conservative approximation; NOT a model tokenizer.
MAX_OUTPUT_TOKENS = 900
REASONING_EFFORT = 'none'  # Qwen-family thinking off; exact model support needs real smoke.
MAI_PROMPT_SUPPLEMENT = (
    'Дополнительные ограничения для этого ответа: summary не длиннее 350 символов; '
    'clues — не более 3 пунктов, steps — не более 3. Указывайте в clues только факты, '
    'прямо сообщённые пользователем; не придумывайте срочность, источник звонка, номера телефонов '
    'или иные детали. Не добавляйте номера законов, телефонов горячих линий и категоричные '
    'правовые выводы. Сам факт неожиданного кода не означает, что его уже узнали или использовали.'
)
MAX_USER_TURNS = 3
MAX_QUESTIONS = 2
SESSION_TTL_SECONDS = 1800
MAX_SESSION_MINUTE = 5
MAX_IP_HOUR = 20
MAX_PARALLEL = 2
MAX_PROVIDER_REQUESTS = 100
TURN_TIMEOUT = 45
ATTEMPT_TIMEOUT = 20
MAX_ATTEMPTS = 2

# Conservative, explicitly bounded regex protection, not NER / universal DLP.
# Patterns are applied after NFKC and removal of zero-width separators.
URL = re.compile(r"(?i)(?<![\w@])(?:https?://|www\.)[^\s<>\"'«»]+")
EMAIL = re.compile(r"(?i)(?<![\w.+-])[\w.+-]+[ \t\n]{0,2}@[ \t\n]{0,2}[\w-]+(?:[ \t\n]{0,2}\.[ \t\n]{0,2}[\w-]+)+(?![\w-])")
PHONE = re.compile(r"(?<!\d)(?:\+7|7|8)[\s()\-]*\d{3}[\s()\-]*\d{3}[\s()\-]*\d{2}[\s()\-]*\d{2}(?!\d)")
CARD = re.compile(r"(?<![\d])(?:\d[ \t\n\-]*){12,18}\d(?!\d)")  # 13-19 digits; deliberately no Luhn.
PASSPORT = re.compile(r"(?i)\b(?:паспорт(?:\s+рф)?(?:\s+(?:серия|номер))?|серия)\s*[:№-]?\s*\d{4}\s*(?:(?:номер|№|н-р)\s*[:№-]?\s*|[- ])?\d{6}(?!\d)")
OTP = re.compile(r"(?i)\b(?:код(?:\s+(?:подтверждения|из\s+(?:sms|смс)|для\s+(?:sms|смс|подтверждения)))?|otp|(?:sms|смс)[\s-]*код|sms\s*code)\s*[:=№-]?\s*\d{4,8}\b")
PASSWORD = re.compile(r"(?i)\b(?:пароль|password|passcode)\s*[:=]\s*[^\s,;]{4,100}")
API_KEY = re.compile(r"(?i)(?<![\w])(?:sk-[A-Za-z0-9_-]{16,}|(?:y0_|AQVN)[A-Za-z0-9_-]{16,}|(?:api[_ -]?key|api[_ -]?ключ|апи[_ -]?ключ)\s*[:=]\s*[^\s,;]{8,100})")
BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9_.-]{8,}\b")
QUERY_SECRET = re.compile(r"(?i)(?<!\w)(?:access_token|refresh_token|token|api_key|secret|signature|sig|auth|session_id)\s*=\s*[^\s&;]{3,}")
PATH_ID = re.compile(r"(?i)(?<![\w/])/(?:users?|profiles?|accounts?|orders?|docs?|files?)/(?:[a-f0-9]{8}-[a-f0-9-]{27,}|\d{6,}|[a-z0-9_-]{24,})(?![\w/])")
ACTIVE_URL = re.compile(r'(?:https?://|www\.|\]\s*\(\s*https?://|<\s*a\s+href)', re.I)

# Phase 2 r1: strictly bounded additional identifiers. Document numbers without a
# characteristic SNILS layout require an explicit document label. Free-form
# personal names/locations are intentionally NOT guessed by these regexes.
SEP = r'[ \t\n-]*'
SNILS_DIGITS = rf'(?:\d{{3}}{SEP}\d{{3}}{SEP}\d{{3}}{SEP}\d{{2}})'
SNILS_LABEL = re.compile(rf'(?P<prefix>(?i:(?<!\w)снилс\s*(?:No|№|номер|:|=)?\s*))(?P<value>{SNILS_DIGITS})(?!\d)')
# A clearly segmented 3-3-3-2 SNILS is distinctive enough to mask unlabelled.
SNILS_FORMATTED = re.compile(r'(?<![\d+])(?P<value>\d{3}[- \t]\d{3}[- \t]\d{3}[- \t]\d{2})(?!\d)')
INN_LABEL = re.compile(rf'(?P<prefix>(?i:(?<!\w)инн(?:\s+(?:физ(?:ического)?\s+лица|организации))?\s*(?:No|№|номер|:|=)?\s*))(?P<value>(?:\d{10}|\d{12}|\d{{2}}{SEP}\d{{2}}{SEP}\d{{6}}|\d{{4}}{SEP}\d{{4}}{SEP}\d{{4}}))(?!\d)')
DOC_PREFIX_DRIVER = r'(?:водительск(?:ое|ого|ие|их)\s+(?:удостоверени(?:е|я)|права)|в[/\.]у|вод\.?\s*удостоверение)'
DRIVER_LICENSE_LABEL = re.compile(rf'(?P<prefix>(?i:(?<!\w){DOC_PREFIX_DRIVER}\s*(?:серия\s*)?(?:No|№|номер|:|=)?\s*))(?P<value>(?:\d{{2}}{SEP}\d{{2}}{SEP}\d{{6}}|\d{{4}}{SEP}\d{{6}}|\d{{10}}))(?!\d)')
DOC_PREFIX_FOREIGN = r'(?:загранпаспорт(?:а)?|заграничн(?:ый|ого)\s+паспорт(?:а)?|паспорт\s+для\s+выезда\s+за\s+границу)'
FOREIGN_PASSPORT_LABEL = re.compile(rf'(?P<prefix>(?i:(?<!\w){DOC_PREFIX_FOREIGN}\s*(?:серия\s*)?(?:No|№|номер|:|=)?\s*))(?P<value>(?:\d{{2}}{SEP}\d{{7}}|\d{{9}}))(?!\d)')

# The name must have recognizable capitalization and a clear field label;
# 'меня зовут ...' and unlabelled conversational text remain uncovered.
NAME_PART = r'(?:[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)*|[А-ЯЁ]{2,}(?:-[А-ЯЁ]{2,})*)'
PERSON_VALUE = rf'(?:{NAME_PART}[ \t]+[А-ЯЁ]\.[ \t]*[А-ЯЁ]\.|{NAME_PART}(?:[ \t]+{NAME_PART}){{0,2}})'
PERSON_LABEL = re.compile(
    rf'(?P<prefix>(?i:(?<!\w)(?:ф\.?\s*и\.?\s*о\.?|фамилия\s+имя\s+отчество|фамилия|имя|отчество)\s*[:=]\s*))'
    rf'(?P<value>{PERSON_VALUE})(?![\w-])'
)

STREET_TYPE = r'(?:ул\.?|улица|проспект|пр-т|пр\.?|переулок|пер\.?|шоссе|бульвар|набережная|наб\.?)'
STREET_WORD = r'[А-ЯЁа-яё][А-ЯЁа-яё-]*'
STREET = rf'(?:{STREET_TYPE}\s+{STREET_WORD}(?:[ \t]+{STREET_WORD}){{0,2}}|{STREET_WORD}(?:[ \t]+{STREET_WORD})?\s+(?:улица|проспект))'
CITY = rf'(?:(?:г\.?|город)\s*)?{STREET_WORD}(?:[ \t]+{STREET_WORD})?'
HOUSE = r'(?:д\.?|дом|№)?\s*\d{1,4}[А-ЯЁа-яё]?(?:[-/]\d{1,3})?'
FLAT = r'(?:,\s*(?:кв\.?|квартира)\s*\d{1,4})?'
ADDRESS_LABEL = re.compile(
    rf'(?P<prefix>(?i:(?<!\w)(?:адрес(?:\s+(?:проживания|регистрации|жительства))?|домашний\s+адрес|мой\s+адрес)\s*[:=]\s*))'
    rf'(?P<value>(?:(?:Россия,\s*)?(?:\d{{6}},\s*)?)?(?:{CITY},\s*)?{STREET},?\s*{HOUSE}{FLAT})(?!\w)', re.I
)

# Process explicitly named fields before generic numeric and passport patterns.
# Matching the named VALUE (not its field label) gives stable placeholders even
# when the same identifier appears with a different supported label spelling.
LABELLED_PATTERNS = (
    ('SNILS', SNILS_LABEL), ('SNILS', SNILS_FORMATTED),
    ('INN', INN_LABEL), ('DRIVER_LICENSE', DRIVER_LICENSE_LABEL),
    ('FOREIGN_PASSPORT', FOREIGN_PASSPORT_LABEL),
    ('PERSON', PERSON_LABEL), ('ADDRESS', ADDRESS_LABEL),
)

# URLs are replaced as a unit BEFORE generic numeric patterns: no secret query,
# userinfo, path or fragment can reach the provider through a partial match.
MASK_PATTERNS = (
    ('BEARER', BEARER), ('API_KEY', API_KEY), ('PASSWORD', PASSWORD),
    ('OTP', OTP), ('QUERY_SECRET', QUERY_SECRET), ('EMAIL', EMAIL),
    ('PHONE', PHONE), ('PASSPORT', PASSPORT), ('PATH_ID', PATH_ID), ('CARD', CARD),
)
ZERO_WIDTH = dict.fromkeys(map(ord, ('\u200b', '\u200c', '\u200d', '\ufeff', '\u2060')), None)
URL_TRIM = '.,;:!?)]}\u3002'


# Internal categories are fixed labels, never extracted from model/user text.
REJECTION_CATEGORIES = frozenset({
    'FORMAT_INVALID', 'SCHEMA_INVALID', 'OUTPUT_SAFETY',
    'PROVIDER_RESPONSE_INVALID', 'LEGAL_CLAIM',
    'UNSUPPORTED_CONTRACT', 'CARD_BLOCK_ASSUMPTION',
})


@dataclass
class TransportObservation:
    """Per-attempt *observed application events*, not proof of network delivery.

    Usage is an allowlisted numeric subset of metadata, never a response body.
    """
    http_post_invocations: int = 0
    http_responses: int = 0
    usage: dict[str, int] = field(default_factory=dict)


def safe_usage(raw: object) -> dict[str, int]:
    if not isinstance(raw, dict):
        return {}
    return {
        name: raw[name]
        for name in ('prompt_tokens', 'completion_tokens', 'total_tokens')
        if type(raw.get(name)) is int and 0 <= raw[name] <= 1_000_000_000
    }


def mai_tls_context() -> ssl.SSLContext:
    """Use platform trust by default; optionally add only the project-local approved CA bundle."""
    bundle = os.getenv('MAI_CA_BUNDLE', '').strip()
    if not bundle:
        return ssl.create_default_context()
    expected = (ROOT / '.local' / 'mai-ca.pem').resolve()
    try:
        supplied = Path(bundle).expanduser().resolve(strict=True)
    except OSError:
        raise SafeError('TLS_CONFIG', 503) from None
    if supplied != expected or not supplied.is_file():
        raise SafeError('TLS_CONFIG', 503)
    try:
        return ssl.create_default_context(cafile=str(supplied))
    except (OSError, ssl.SSLError):
        raise SafeError('TLS_CONFIG', 503) from None


# Context-local to the current async turn. No change to provider_chat's API,
# no request contents, and no cross-session shared metrics.
ACTIVE_TRANSPORT: ContextVar[TransportObservation | None] = ContextVar(
    'cifroshield_transport_observation', default=None
)


class SafeError(Exception):
    def __init__(self, code: str, status: int = 502, *, retryable: bool = False,
                 retry_after: float = 0, repair_hint: str | None = None,
                 diagnostic_category: str | None = None):
        super().__init__(code)
        self.code, self.status = code, status
        self.retryable, self.retry_after = retryable, retry_after
        self.repair_hint = repair_hint
        candidate = diagnostic_category or repair_hint
        self.diagnostic_category = candidate if candidate in REJECTION_CATEGORIES else None


class Analysis(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    kind: Literal['clarify', 'final']
    risk: Literal['high', 'check', 'insufficient']
    summary: str = Field(min_length=1, max_length=600)
    clues: list[str] = Field(min_length=0, max_length=5)
    steps: list[str] = Field(min_length=2, max_length=5)
    question: str = Field(max_length=220)
    limitations: str = Field(min_length=1, max_length=250)

    @model_validator(mode='after')
    def validate_rules(self):
        if any(not x.strip() or len(x) > 180 for x in self.clues):
            raise ValueError('invalid_clues')
        if any(not x.strip() or len(x) > 220 for x in self.steps):
            raise ValueError('invalid_steps')
        if any('?' in x or '？' in x for x in [self.summary, *self.clues, *self.steps, self.limitations]):
            raise ValueError('question_outside_question')
        if self.kind == 'final' and self.question != '':
            raise ValueError('final_must_not_ask')
        if self.kind == 'clarify' and (not self.question.strip() or (self.question.count('?') + self.question.count('？')) != 1):
            raise ValueError('clarify_one_question')
        return self


def schema_for_turn(*, only_final: bool) -> dict:
    # Copy once per outgoing request; never modify source schema.
    schema = json.loads(json.dumps(BASE_SCHEMA, ensure_ascii=False))
    if only_final:
        schema['properties']['kind']['enum'] = ['final']
    return schema


def provider_schema(config: 'AIConfig', *, only_final: bool) -> dict:
    schema=schema_for_turn(only_final=only_final)
    if config.provider == 'mai':
        schema['properties']['summary']['maxLength']=350
        schema['properties']['clues']['maxItems']=3
        schema['properties']['clues']['items']['maxLength']=180
        schema['properties']['steps']['maxItems']=3
        schema['properties']['steps']['items']['maxLength']=220
        schema['properties']['question']['maxLength']=220
        schema['properties']['limitations']['maxLength']=250
    return schema


@dataclass
class MaskingState:
    """Only per-session keyed digests and counters persist; never source values."""
    salt: bytes = field(default_factory=lambda: secrets.token_bytes(32), repr=False)
    labels: dict[tuple[str, str], str] = field(default_factory=dict, repr=False)
    counters: dict[str, int] = field(default_factory=dict, repr=False)

    def clone(self) -> 'MaskingState':
        return MaskingState(salt=self.salt, labels=self.labels.copy(), counters=self.counters.copy())

    def label(self, kind: str, original: str) -> str:
        canonical = unicodedata.normalize('NFKC', original).casefold()
        if kind in ('PHONE', 'CARD', 'PASSPORT', 'OTP', 'SNILS', 'INN', 'DRIVER_LICENSE', 'FOREIGN_PASSPORT'):
            canonical = re.sub(r'[^0-9]', '', canonical)
            if kind == 'PHONE' and len(canonical) == 11 and canonical.startswith('8'):
                canonical = '7' + canonical[1:]
        elif kind == 'EMAIL':
            canonical = re.sub(r'\s*([@.])\s*', r'\1', canonical)
        elif kind in ('PERSON', 'ADDRESS'):
            canonical = re.sub(r'\s+', ' ', canonical).strip()
            if kind == 'PERSON':
                # Equivalent initials: 'Иванов И. И.' and 'Иванов И.И.'
                canonical = re.sub(r'(?<=\.)\s+(?=[а-яё]\.)', '', canonical)
        digest = hmac.new(self.salt, (kind + '\x00' + canonical).encode('utf-8'), hashlib.sha256).hexdigest()
        key = (kind, digest)
        if key not in self.labels:
            self.counters[kind] = self.counters.get(kind, 0) + 1
            self.labels[key] = f'[{kind}_{self.counters[kind]}]'
        return self.labels[key]


def _replace_urls(text: str, state: MaskingState) -> str:
    def replace(match: re.Match) -> str:
        raw = match.group()
        trimmed = raw.rstrip(URL_TRIM)
        trailing = raw[len(trimmed):]
        # Keep only a syntactically simple hostname as context (never any path,
        # query, userinfo, port, fragment or IP/long identifier subdomain).
        parsed = urllib.parse.urlsplit(trimmed if trimmed.lower().startswith('http') else 'https://' + trimmed)
        host = parsed.hostname or ''
        safe_host = bool(re.fullmatch(r'[a-zA-Z-]{2,24}(?:\.[a-zA-Z-]{2,24}){1,5}', host))
        label = state.label('URL', trimmed)
        return (f'{label} (домен: {host})' if safe_host else label) + trailing
    return URL.sub(replace, text)


def sanitized(text: str, *, state: MaskingState | None = None) -> str:
    """Mask supported formats, fail closed; mapping is per situation, RAM only.

    A standalone call uses a throwaway state, useful for secondary scans.
    On filter faults no caller should commit its cloned MaskingState.
    """
    if not isinstance(text, str):
        raise SafeError('FILTER_ERROR', 422)
    try:
        working = state if state is not None else MaskingState()
        result = unicodedata.normalize('NFKC', text).translate(ZERO_WIDTH).replace('\x00', ' ').replace('\r', ' ').strip()
        result = _replace_urls(result, working)
        for kind, pattern in LABELLED_PATTERNS:
            result = pattern.sub(
                lambda match, k=kind: (match.groupdict().get('prefix') or '') +
                working.label(k, match.group('value')), result)
        for kind, pattern in MASK_PATTERNS:
            result = pattern.sub(lambda match, k=kind: working.label(k, match.group()), result)
        return result
    except Exception:
        raise SafeError('FILTER_ERROR', 422) from None


def ensure_clean_history(messages: list[dict]) -> None:
    """Second, independent scan before provider; no raw secret-looking values allowed."""
    try:
        for item in messages:
            if item['role'] not in ('user', 'assistant'):
                raise ValueError('role')
            content = item['content']
            if not isinstance(content, str):
                raise ValueError('content')
            if sanitized(content) != content:
                raise ValueError('unmasked')
    except Exception:
        raise SafeError('FILTER_ERROR', 422) from None


def ensure_clean_payload(payload: dict) -> None:
    """Check the actual provider-bound JSON at the final network boundary."""
    try:
        messages = payload['messages']
        if not isinstance(messages, list) or not messages or messages[0]['role'] != 'system':
            raise ValueError('messages')
        ensure_clean_history(messages[1:])
        # Even trusted system content is scanned so the *entire* provider-bound
        # messages array is checked before the HTTP boundary.
        system_content = messages[0]['content']
        if not isinstance(system_content, str) or sanitized(system_content) != system_content:
            raise ValueError('system')
    except Exception:
        raise SafeError('FILTER_ERROR', 422) from None


def validate_model_reply(content: str, *, only_final: bool) -> Analysis:
    # Classification only: keep Pydantic's original model_validate_json contract.
    try:
        json.loads(content)
    except (TypeError, ValueError):
        raise SafeError('INVALID_RESPONSE', 502, retryable=True,
                        diagnostic_category='FORMAT_INVALID') from None
    try:
        reply = Analysis.model_validate_json(content)
        if only_final and reply.kind != 'final':
            raise ValueError('third_question')
    except Exception:
        raise SafeError('INVALID_RESPONSE', 502, retryable=True,
                        diagnostic_category='SCHEMA_INVALID') from None
    try:
        for value in (reply.summary, *reply.clues, *reply.steps, reply.question, reply.limitations):
            if ACTIVE_URL.search(value) or sanitized(value) != value:
                raise ValueError('unsafe_output')
    except Exception:
        raise SafeError('INVALID_RESPONSE', 502, retryable=True,
                        diagnostic_category='OUTPUT_SAFETY') from None
    return reply



# Phase 2 r3: bounded semantic guard for the *specific* paid-transfer scenario.
# Not a legal expert or general truthfulness detector: patterns deliberately
# require a scenario match and explicit unsupported assertions. No model calls.
_TRANSFER_IN = re.compile(
    r'(?:чуж(?:ие|их|ие\s+денежные)\s+(?:перевод|денежн|деньг|средств)|'
    r'(?:перевод|деньг|средств)\w*.{0,48}?(?:незнаком|чуж|третьих\s+лиц)|'
    r'(?:принима|получа|получит|прием|приём)\w*.{0,50}?(?:перевод|деньг|средств))', re.I)
_TRANSFER_OUT = re.compile(r'(?:пересыл|перевод|отправ|перечисл|перекидыв)\w*'
                           r'.{0,50}?(?:дальше|далее|другим|третьим|кому-то|обратно)|'
                           r'(?:пересылк|переотправк)\w*.{0,35}?(?:денег|средств)', re.I)
_TRANSFER_FEE = re.compile(r'(?:\b\d{1,3}(?:[.,]\d{1,2})?\s*%|процент\w*|'
                           r'вознагражден\w*|комисси\w*|за\s+плату)', re.I)

_LEGAL_ASSERT = re.compile(
    r'(?:\b(?:это|такая|данная|подобная|ваша|ваш|схема|классическая)\b.{0,90}?'
    r'\b(?:отмывани\w*|легализаци\w*|преступлени\w*|мошенничеств\w*)|'
    r'\b(?:вы|вас|вам)\b.{0,65}?\b(?:соучастник\w*|преступник\w*|мошенник\w*|виновн\w*|отмывани\w*|легализаци\w*|(?:совершаете|совершили|совершил)\s+преступлени\w*)|'
    r'\b(?:делает|сделает|становитесь|стали|занимаетесь)\b.{0,55}?'
    r'(?:соучастник\w*|преступник\w*|виновн\w*))', re.I)
_LEGAL_HEDGE = re.compile(
    r'(?:\b(?:риск\w*|признак\w*|возможн\w*|вероятн\w*|мож\w*|мог\w*|'
    r'похож\w*|подозрен\w*|предполож\w*|могли|могло|не\s+доказан\w*|'
    r'не\s+установлен\w*|нельзя\s+утверждать|не\s+означает|'
    r'не\s+следует\s+считать|не\s+является|не\s+доказывает)\b|'
    r'\bнет\s+основани\w*\s+(?:утверждать|считать|называть)|'
    r'\bэто\s+не\s+(?:отмывани\w*|легализаци\w*|преступлени\w*)|'
    r'\bесли\b|\bпри\s+условии\b)', re.I)
_CONTRACT_ASSERT = re.compile(
    r'(?:\b(?:отсутствие|отсутствует|нет|без|не\s+оформлен\w*|'
    r'не\s+заключен\w*|неофициальн\w*)\b.{0,60}?'
    r'(?:договор\w*|оформлен\w*|трудов\w*|работ\w*|трудоустр\w*)|'
    r'\b(?:договор|работа|подработка|трудов\w*\s+отношени\w*|оформлени\w*)'
    r'.{0,45}?\b(?:без\s+договор\w*|нет|отсутствует|не\s+заключен\w*|не\s+оформлен\w*)|'
    r'\bофициальн\w*\s+не\s+(?:оформлен\w*|трудоустроен\w*)|'
    r'\bофициальн\w*\s+(?:оформлени\w*|трудоустройств\w*)\s+(?:нет|отсутствует))', re.I)
_CONTRACT_HEDGE = re.compile(
    r'(?:\b(?:если|в\s+случае|при\s+условии|возможно|может|могут|'
    r'неизвестн\w*|неясн\w*|не\s+зна\w*|не\s+сообщ\w*|'
    r'не\s+указан\w*|не\s+установлен\w*|не\s+подтвержден\w*|'
    r'уточни\w*|провер\w*)\b|'
    r'\bнет\s+(?:сведени\w*|данных|информации|подтверждени\w*)|' 
    r'\bотсутств\w*\s+(?:сведени\w*|данных|информации|подтверждени\w*)|' 
    r'\b(?:без|отсутствие)\s+договор\w*\s+не\s+(?:доказан\w*|установлен\w*)|'
    r'\bнет\s+основани\w*\s+(?:утверждать|считать|полагать)|'
    r'\b(?:не\s+стоит|не\s+следует|не\s+доказывает|не\s+означает|нельзя)\b)', re.I)
_CONTRACT_USER_EVIDENCE = re.compile(
    r'(?:\bбез\s+(?:трудового\s+)?договор\w*|'
    r'\b(?:у\s+меня\s+|у\s+нас\s+)?нет\s+(?:трудового\s+)?договор\w*|'
    r'\b(?:договор|оформлени\w*)\s+(?:не\s+(?:заключен\w*|оформлен\w*)|отсутствует)|'
    r'\bотсутствие\s+(?:официальн\w*\s+)?(?:оформлени\w*|договор\w*)|'
    r'\b(?:официально\s+не\s+оформлен\w*|не\s+оформлен\w*\s+официально|'
    r'неофициальная\s+работа|работа\s+без\s+оформлени\w*|'
    r'официальн\w*\s+(?:трудоустройств\w*|оформлени\w*)\s+(?:нет|отсутствует)|'
    r'договор\w*\s+не\s+будет))', re.I)
# Narrow card-blocking *topic* check. In an offer-only transfer-for-fee
# scenario there is no evidence that a card incident has happened. Mentions of
# card blocking are irrelevant there, including questions, hypothetical advice,
# negations and descriptions. General bank safety advice remains permitted.
# Scope stays intentionally lexical: this is not a general semantic classifier.
_CARD_BLOCK = re.compile(
    r'(?:\b(?:за)?блокир\w*\b.{0,65}?\bкарт\w*|'
    r'\bкарт\w*.{0,65}?\b(?:за)?блокир\w*\b)', re.I)


_USER_RECEIVED = re.compile(
    r'(?:\b(?:я|мне|нам|мы)\b.{0,35}?(?:уже\s+)?(?:получил\w*|пришли|'
    r'поступил\w*|принял\w*)\s+(?:чужи\w*\s+)?(?:деньг\w*|перевод\w*|средств\w*)|'
    r'\b(?:деньг\w*|перевод\w*|средств\w*)\b.{0,22}?'
    r'(?:уже\s+)?(?:пришли|поступил\w*|зачислен\w*)|'
    r'\b(?:передал\w*|сообщил\w*|раскрыл\w*|отправил\w*)\b.{0,55}?'
    r'(?:реквизит\w*|номер\s+карт\w*|данн\w*\s+карт\w*|код\w*|парол\w*))', re.I)
_USER_RECEIVED_HYPOTHETICAL = re.compile(
    r'\b(?:если|допустим|предположим|что\s+если)\b', re.I)
_USER_RECEIVED_NEG = re.compile(r'(?:\bне\s+(?:получил\w*|передал\w*|сообщил\w*|'
                                r'отправил\w*|раскрыл\w*|поступил\w*)|'
                                r'\bничего\s+не\s+(?:получил\w*|передал\w*|сообщил\w*))', re.I)


def _semantic_clauses(text: str) -> list[str]:
    # Small clause boundaries stop an unrelated hedge elsewhere in a long field
    # from licensing an explicit assertion.
    text = unicodedata.normalize('NFKC', text).casefold().replace('ё', 'е')
    return [part.strip() for part in re.split(r'[.!?;\n]+|,\s+(?=(?:это|схема|вы|работа|отсутствие|нет|без|но)\b)', text) if part.strip()]


_LEGAL_DISCLAIMER_BEFORE = re.compile(
    r'(?:нет\s+основани\w*\s+(?:считать|утверждать|называть)|'
    r'нельзя\s+утверждать|не\s+следует\s+считать|'
    r'это\s+не\s+означает)\s*,?\s*(?:что\s*)?$', re.I)


def _legal_is_hedged(clause: str, assertion: re.Match[str]) -> bool:
    """Scope cautious language to this assertion, not an unrelated card risk."""
    matched = assertion.group(0)
    label = re.search(r'\b(?:отмывани\w*|легализаци\w*|преступлени\w*|'
                      r'мошенничеств\w*|соучастник\w*|преступник\w*|мошенник\w*|виновн\w*)', matched)
    if label is None:
        return False
    before = matched[:label.start()]
    # This disclaimer attaches directly to a subordinate "что" assertion.
    if _LEGAL_DISCLAIMER_BEFORE.search(clause[:assertion.start()]):
        return True
    if re.search(r'\b(?:это\s+(?:явно\s+)?не|не\s+связана\s+с|'
                 r'не\s+являетесь|не\s+является|не\s+означает)\b', before):
        return True
    # An unrelated "risk of account blocking" outside the current assertion
    # cannot be mistaken for a hedge about a criminal/legal qualification.
    before = re.sub(r'\bдаже\s+если\b', '', before)
    return _LEGAL_HEDGE.search(before) is not None


def validate_transfer_scenario(reply: Analysis, *, user_turns: list[str]) -> None:
    """Block known misleading claims in transfers-for-fee replies only.

    This cannot establish legal truth or detect every hallucination. It does not
    read raw identifiers, nor does it store text or generate a provider call.
    Raises retryable INVALID_RESPONSE with a fixed, safe correction tag.
    """
    user_clauses = [clause for turn in user_turns for clause in _semantic_clauses(turn)]
    situation = ' '.join(user_clauses)
    if not (_TRANSFER_IN.search(situation) and _TRANSFER_OUT.search(situation)
            and _TRANSFER_FEE.search(situation)):
        return
    contract_reported = any(_CONTRACT_USER_EVIDENCE.search(c) and not _CONTRACT_HEDGE.search(c)
                            for c in user_clauses)
    funds_or_secrets_received = any(_USER_RECEIVED.search(c) and
                                    not _USER_RECEIVED_NEG.search(c) and
                                    not _USER_RECEIVED_HYPOTHETICAL.search(c)
                                    for c in user_clauses)
    for field in (reply.summary, *reply.clues, *reply.steps, reply.limitations):
        for clause in _semantic_clauses(field):
            if any(not _legal_is_hedged(clause, assertion)
                   for assertion in _LEGAL_ASSERT.finditer(clause)):
                raise SafeError('INVALID_RESPONSE', retryable=True, repair_hint='LEGAL_CLAIM')
            if not contract_reported and _CONTRACT_ASSERT.search(clause) and not _CONTRACT_HEDGE.search(clause):
                raise SafeError('INVALID_RESPONSE', retryable=True, repair_hint='UNSUPPORTED_CONTRACT')
            # No card-blocking topic without a user-reported incident, even
            # in a negative/conditional/descriptive form.
            if not funds_or_secrets_received and _CARD_BLOCK.search(clause):
                raise SafeError('INVALID_RESPONSE', retryable=True, repair_hint='CARD_BLOCK_ASSUMPTION')


def estimate_tokens(messages: list[dict]) -> int:
    # Conservative bytes/3 and characters/2 estimate; actual usage is provider-reported.
    return sum(max(math.ceil(len(m['content'].encode('utf-8')) / 3),
                   math.ceil(len(m['content']) / 2)) + 8 for m in messages)


@dataclass(frozen=True)
class AIConfig:
    key: str
    folder: str
    model: str
    provider: str = 'yandex_openai'
    base_url: str = BASE_URL


def get_config() -> AIConfig | None:
    """No default credentials, provider, model, or URL. Exact-model allowlist."""
    provider = os.getenv('AI_PROVIDER', '')
    key = os.getenv('AI_API_KEY', '').strip()
    url = os.getenv('AI_BASE_URL', '').rstrip('/')
    folder = os.getenv('YANDEX_FOLDER_ID', '').strip()
    model = os.getenv('AI_MODEL', '').strip()
    if provider == 'yandex_openai':
        if (not key or url != BASE_URL or not re.fullmatch(r'[A-Za-z0-9_-]{8,64}', folder) or
                model != f'gpt://{folder}{MODEL_SUFFIX}'):
            return None
        return AIConfig(key, folder, model)
    if provider == 'mai':
        key = os.getenv('MAI_API_KEY', '').strip() or key
        url = (os.getenv('MAI_BASE_URL', '').rstrip('/') or url or MAI_BASE_URL)
        if not key or url != MAI_BASE_URL or model not in MAI_MODELS:
            return None
        return AIConfig(key, '', model, 'mai', MAI_BASE_URL)
    return None


def smoke_fingerprint(config: AIConfig) -> str:
    # Binds successful local smoke evidence to this model, prompt and schema.
    payload = json.dumps(provider_schema(config, only_final=False), ensure_ascii=False, sort_keys=True)
    provider_identity = (config.provider + '\n' + config.base_url + '\n') if config.provider == 'mai' else ''
    provider_overrides = (json.dumps(provider_model_overrides(config), sort_keys=True) if config.provider == 'mai' else '')
    prompt = PROMPT + ('\n' + MAI_PROMPT_SUPPLEMENT if config.provider == 'mai' else '')
    return hashlib.sha256((provider_identity + config.model + '\n' + prompt + '\n' + payload +
                           '\n' + REASONING_EFFORT + '\n' + str(MAX_OUTPUT_TOKENS) +
                           ('\n' + provider_overrides if provider_overrides else '')).encode('utf-8')).hexdigest()


def schema_smoke_passed(config: AIConfig) -> bool:
    try:
        return (ROOT / '.smoke_passed').read_text(encoding='utf-8').strip() == smoke_fingerprint(config)
    except (OSError, UnicodeError):
        return False


def provider_model_overrides(config: AIConfig) -> dict:
    """Only MAI Qwen models have a verified thinking-mode override."""
    if config.provider == 'mai' and config.model.casefold().startswith('qwen'):
        return {'chat_template_kwargs': {'enable_thinking': False}}
    return {}


def provider_payload(config: AIConfig, messages: list[dict], *, only_final: bool) -> dict:
    outgoing_messages=[dict(item) for item in messages]
    if config.provider == 'mai' and outgoing_messages and outgoing_messages[0].get('role') == 'system':
        outgoing_messages[0]['content']=outgoing_messages[0].get('content','')+'\n'+MAI_PROMPT_SUPPLEMENT
    return {
        'model': config.model,
        'messages': outgoing_messages,
        'stream': False,
        'temperature': 0.2,
        'max_tokens': MAX_OUTPUT_TOKENS,
        **({'reasoning_effort': REASONING_EFFORT} if config.provider == 'yandex_openai' else {}),
        **provider_model_overrides(config),
        'response_format': {'type': 'json_schema', 'json_schema': {
            'name': 'cifroshield_analysis', 'schema': provider_schema(config, only_final=only_final),
        }},
    }


async def provider_chat(config: AIConfig, messages: list[dict], *, only_final: bool) -> tuple[str, dict]:
    """Exactly one HTTP attempt, no automatic SDK retry or logging."""
    payload = provider_payload(config, messages, only_final=only_final)
    ensure_clean_payload(payload)  # Last gate, independent of server route, before HTTP.
    if config.provider == 'mai' and (config.base_url != MAI_BASE_URL or not config.base_url.startswith('https://api-ai.mai.ru/')):
        raise SafeError('PROVIDER_CONFIG', 502)
    endpoint = (config.base_url + '/chat/completions') if config.provider == 'mai' else ENDPOINT
    headers = {
        'Authorization': f'Bearer {config.key}' if config.provider == 'mai' else f'Api-Key {config.key}',
        'Content-Type': 'application/json',
        'x-data-logging-enabled': 'false',
    }
    if config.provider == 'yandex_openai':
        headers['OpenAI-Project'] = config.folder
    try:
        tls = mai_tls_context() if config.provider == 'mai' else True
        async with httpx.AsyncClient(timeout=httpx.Timeout(ATTEMPT_TIMEOUT), trust_env=False, verify=tls) as client:
            observation = ACTIVE_TRANSPORT.get()
            # A post invocation may fail *before* bytes reach the network.
            if observation is not None:
                observation.http_post_invocations += 1
            resp = await client.post(endpoint, headers=headers, json=payload)
            if observation is not None:
                observation.http_responses += 1
        if resp.status_code in (401, 403):
            raise SafeError('AUTH_' + str(resp.status_code), 502)
        if resp.status_code in (400, 404, 422):
            raise SafeError('PROVIDER_CONFIG_' + str(resp.status_code), 502)
        if resp.status_code == 429 or 500 <= resp.status_code <= 599:
            delay = 0.0
            try:
                delay = min(999.0, max(0.0, float(resp.headers.get('Retry-After', '0'))))
            except (ValueError, OverflowError):
                pass
            raise SafeError('PROVIDER_BUSY', 503, retryable=True, retry_after=delay)
        if not 200 <= resp.status_code < 300:
            raise SafeError('PROVIDER_ERROR', 502)
        raw = resp.json()
        # Capture numeric usage even when choices/finish_reason are invalid.
        # Do not retain any other provider metadata or response strings.
        if observation is not None and isinstance(raw, dict):
            observation.usage = safe_usage(raw.get('usage'))
        choice = raw['choices'][0]
        content = choice['message']['content']
        if choice.get('finish_reason') not in (None, 'stop') or not isinstance(content, str):
            raise SafeError('INVALID_RESPONSE', 502, retryable=True,
                            diagnostic_category='PROVIDER_RESPONSE_INVALID')
        usage = raw.get('usage') if isinstance(raw.get('usage'), dict) else {}
        return content, usage
    except SafeError:
        raise
    except (httpx.TimeoutException, httpx.NetworkError, httpx.TransportError):
        raise SafeError('NETWORK', 503, retryable=True) from None
    except (KeyError, IndexError, ValueError, TypeError, json.JSONDecodeError):
        raise SafeError('INVALID_RESPONSE', 502, retryable=True,
                        diagnostic_category='PROVIDER_RESPONSE_INVALID') from None
