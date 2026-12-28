"""One approved, static, offline scenario; deliberately no fuzzy intent detection.

This module neither imports the provider adapter nor stores user input. It only
matches a complete sanitized first turn and returns a new copy of fixed text.
"""
from __future__ import annotations

import re
import unicodedata

_CONTROL = 'Нужно принимать чужие переводы на карту и пересылать дальше, 10% мои.'


def _limited_normalize(value: str) -> str:
    """NFKC, case, spaces and ordinary punctuation; never delete words.

    No stemming, substring matching, synonym dictionaries or model classifier.
    """
    value = unicodedata.normalize('NFKC', value).casefold().replace('ё', 'е')
    # Punctuation only separates words; this keeps all semantic word tokens.
    value = re.sub(r'[.,!?;:«»"“”„]+', ' ', value)
    value = re.sub(r'\s+', ' ', value).strip()
    return value


_CONTROL_NORMALIZED = _limited_normalize(_CONTROL)


def matches_first_turn(cleaned: str, *, has_history: bool) -> bool:
    """Never use the template for subsequent turns or extra circumstances."""
    return not has_history and _limited_normalize(cleaned) == _CONTROL_NORMALIZED


def approved_reply() -> dict:
    """Return an isolated dict: no dynamic fields and no personal data."""
    return {
        'kind': 'final',
        'risk': 'high',
        'summary': 'Предложение принимать и пересылать чужие деньги за 10% связано с высоким риском.',
        'clues': [
            'Предлагают принимать чужие переводы на свою карту.',
            'Просят пересылать деньги дальше.',
            'Обещают вознаграждение 10%.',
        ],
        'consequences': [
            'Человека могут использовать для перевода денег, полученных обманным путём.',
            'Возможны финансовые потери.',
            'Возможны правовые последствия и разбирательства.',
        ],
        'steps': [
            'Отказаться от предложения.',
            'Не принимать и не пересылать чужие деньги за вознаграждение.',
            'Не передавать посторонним банковские коды и пароли.',
        ],
        'question': '',
        'limitations': 'По одному описанию нельзя установить происхождение денег или сделать вывод о совершении преступления.',
        'source': 'verified',
    }
