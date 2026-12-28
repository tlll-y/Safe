"""Provisional MAI OpenAI-compatible voice adapter; no provider data is logged."""
from __future__ import annotations
import os
import re
from html import escape
from xml.etree import ElementTree
import httpx
from ai_core import SafeError, MAI_BASE_URL, mai_tls_context

TRANSCRIBE_PATH = '/audio/transcriptions'
SPEECH_PATH = '/audio/speech'
MAX_AUDIO_BYTES = 12 * 1024 * 1024
MAX_TEXT_CHARS = 4000
TIMEOUT = httpx.Timeout(30.0)
_AUDIO_EXTENSIONS = {'audio/wav':'wav','audio/x-wav':'wav','audio/webm':'webm',
                     'audio/mp4':'mp4','audio/ogg':'ogg','audio/mpeg':'mp3'}
_PLACEHOLDER = re.compile(r'\[(?:PHONE|EMAIL|PERSON|ADDRESS|CARD|PASSPORT|SNILS|INN|URL|API_KEY|OTP|BEARER|QUERY_SECRET|PATH_ID|DRIVER_LICENSE|FOREIGN_PASSPORT)(?:_\d+)?\]',re.I)
_URL = re.compile(r'(?i)(?:https?://|www\.)\S+')
TTS_PRONUNCIATION_VERSION = 'ru-3-baya-prosody'
DEFAULT_VOICE = 'baya'
_NOMERU = re.compile(r'(?i)(?<![а-яё])номеру(?![а-яё])')
_YANDEX_MARKET = re.compile(r'(?i)(?<![а-яё])Яндекс\s+Маркета(?![а-яё])')
_PROSODY_PHRASES = (
    'пытались списать деньги',
    'код из SMS',
    'безопасный счёт',
    'подтверждения получения',
    'получения оплаченной посылки',
    'выбрать время доставки',
    'обновления данных',
)
_PROSODY_PATTERN = re.compile(
    r'(?i)(?<![а-яё])(?:' + '|'.join(re.escape(p) for p in sorted(_PROSODY_PHRASES,key=len,reverse=True)) + r')(?![а-яё])'
)
_SENTENCE_PAUSE_MS = 210

def prepare_speech_text(text: str) -> str:
    """Apply one Silero stress hint to the known word whose TTS stress is wrong."""
    def stress(match):
        word=match.group(0)
        if word.isupper():
            return 'Н+ОМЕРУ'
        if word[0].isupper():
            return 'Н+омеру'
        return 'н+омеру'
    text=_NOMERU.sub(stress,text)
    return _YANDEX_MARKET.sub('+Яндекс М+аркета',text)

def prepare_speech_markup(text: str) -> str:
    """Create escaped speech-only SSML with subtle emphasis and sentence pauses."""
    if not isinstance(text,str):
        raise SafeError('VOICE_INPUT',422)
    speech_text=prepare_speech_text(text)
    is_delivery=bool(re.search(r'(?i)(?:Яндекс\s+Маркета|служба доставки|посылк|доставк)',text))
    prosody_rate='medium' if is_delivery else 'slow'
    # Escape every source span; only matched, fixed phrases receive trusted tags.
    marked=[]
    position=0
    count=0
    for match in _PROSODY_PATTERN.finditer(speech_text):
        marked.append(escape(speech_text[position:match.start()]))
        if count<2:
            marked.append(f'<prosody rate="{prosody_rate}">'+escape(match.group(0))+'</prosody>')
            count+=1
        else:
            marked.append(escape(match.group(0)))
        position=match.end()
    marked.append(escape(speech_text[position:]))
    safe_markup=''.join(marked)
    parts=re.split(r'([.!?…]+)(\s*)',safe_markup)
    spoken=[]
    for index in range(0,len(parts),3):
        spoken.append(parts[index])
        if index+1<len(parts):
            spoken.append(parts[index+1])
            whitespace=parts[index+2] if index+2<len(parts) else ''
            if whitespace:
                spoken.append(f'<break time="{_SENTENCE_PAUSE_MS}ms"/>')
                spoken.append(whitespace)
    markup='<speak>'+''.join(spoken)+'</speak>'
    try:
        ElementTree.fromstring(markup)
    except ElementTree.ParseError:
        raise SafeError('VOICE_INPUT',422) from None
    return markup

def validate_russian_transcript(text: str) -> str:
    """Reject likely autodetected non-Russian sentences while allowing short replies/code-switches."""
    if not isinstance(text,str) or not text.strip() or len(text)>MAX_TEXT_CHARS:
        raise SafeError('VOICE_NOT_UNDERSTOOD',422)
    sample=_URL.sub(' ',_PLACEHOLDER.sub(' ',text))
    letters=[ch for ch in sample if ch.isalpha()]
    cyrillic=sum('\u0400' <= ch <= '\u052f' for ch in letters)
    if len(letters)>=8 and cyrillic/len(letters)<0.25:
        raise SafeError('VOICE_NOT_UNDERSTOOD',422)
    return text.strip()

def _settings():
    base = os.getenv('MAI_BASE_URL', MAI_BASE_URL).rstrip('/')
    key = os.getenv('MAI_API_KEY', '').strip() or os.getenv('AI_API_KEY', '').strip()
    if base != MAI_BASE_URL:
        raise SafeError('VOICE_CONFIG', 503)
    if not key:
        raise SafeError('VOICE_UNAVAILABLE', 503)
    return base, key

def voice_configuration_status() -> dict:
    configured = bool(os.getenv('MAI_API_KEY', '').strip() or os.getenv('AI_API_KEY', '').strip())
    return {'configured': configured,
            'trusted_endpoint': os.getenv('MAI_BASE_URL', MAI_BASE_URL).rstrip('/') == MAI_BASE_URL,
            'transcription_available': configured,
            'speech_available': configured}

async def transcribe_audio(data: bytes, content_type: str) -> str:
    if not isinstance(data, bytes) or not data or len(data) > MAX_AUDIO_BYTES:
        raise SafeError('VOICE_INPUT', 413)
    if not isinstance(content_type, str):
        raise SafeError('VOICE_INPUT', 415)
    mime=content_type.split(';',1)[0].strip().lower()
    extension=_AUDIO_EXTENSIONS.get(mime)
    if extension is None:
        raise SafeError('VOICE_INPUT', 415)
    base, key = _settings()
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, trust_env=False, verify=mai_tls_context()) as client:
            response = await client.post(base + TRANSCRIBE_PATH,
                headers={'Authorization': f'Bearer {key}'},
                data={'model': 'whisper-large-v3','language':'ru','response_format':'json'},
                files={'file': (f'recording.{extension}', data, mime)})
        if response.status_code != 200:
            raise SafeError('VOICE_PROVIDER', 502)
        text = response.json().get('text')
        if not isinstance(text, str):
            raise SafeError('VOICE_RESPONSE', 502)
        if not re.search(r'[А-Яа-яЁёA-Za-z0-9]', text):
            raise SafeError('VOICE_NO_SPEECH', 422)
        return validate_russian_transcript(text)
    except SafeError: raise
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        raise SafeError('VOICE_NETWORK', 503) from None

async def synthesize_speech(text: str) -> tuple[bytes, str]:
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT_CHARS:
        raise SafeError('VOICE_INPUT', 422)
    base, key = _settings()
    voice = os.getenv('MAI_SILERO_VOICE', DEFAULT_VOICE).strip()
    if not voice or len(voice) > 64 or not voice.replace('-', '').replace('_', '').isalnum():
        raise SafeError('VOICE_CONFIG', 503)
    model = os.getenv('MAI_SILERO_MODEL', 'silero-tts').strip()
    if model not in {'silero-tts', 'silero-tts-accented'}:
        raise SafeError('VOICE_CONFIG', 503)
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, trust_env=False, verify=mai_tls_context()) as client:
            response = await client.post(base + SPEECH_PATH,
                headers={'Authorization': f'Bearer {key}'},
                json={'model': model, 'voice': voice, 'input': prepare_speech_markup(text)})
        if response.status_code != 200 or not response.content or len(response.content) > MAX_AUDIO_BYTES:
            raise SafeError('VOICE_PROVIDER', 502)
        content_type = response.headers.get('content-type', '').split(';', 1)[0].lower()
        if not content_type.startswith('audio/'):
            raise SafeError('VOICE_RESPONSE', 502)
        return response.content, content_type
    except SafeError: raise
    except httpx.HTTPError:
        raise SafeError('VOICE_NETWORK', 503) from None
