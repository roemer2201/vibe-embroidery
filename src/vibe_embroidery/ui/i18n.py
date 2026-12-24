"""Translations of the user interface.

The source code contains English texts in ASCII. Catalogues in the directory ``translations`` map
them to other languages. A test makes sure that no text is missing.
"""

from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources

from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator
from PySide6.QtWidgets import QApplication

from vibe_embroidery.core.errors import AppError

LANGUAGES = {"en": "English", "de": "Deutsch"}

_catalogue: dict[str, str] = {}
_language = "en"


@lru_cache(maxsize=4)
def load_catalogue(language: str) -> dict[str, str]:
    if language == "en":
        return {}
    source = resources.files("vibe_embroidery.ui") / "translations" / f"{language}.json"
    data: dict[str, str] = json.loads(source.read_text(encoding="utf-8"))
    return data


def system_language() -> str:
    code = QLocale.system().name().split("_")[0]
    return code if code in LANGUAGES else "en"


def install(application: QApplication, language: str) -> None:
    """Switch the language. An empty string follows the system."""
    global _catalogue, _language  # noqa: PLW0603
    _language = language if language in LANGUAGES else system_language()
    _catalogue = load_catalogue(_language)
    QLocale.setDefault(QLocale(_language))
    # Texts of standard dialogs come with Qt.
    translator = QTranslator(application)
    path = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    if translator.load(f"qtbase_{_language}", path):
        application.installTranslator(translator)


def language() -> str:
    return _language


def tr(text: str, **values: object) -> str:
    """Translate a text and fill in named values."""
    result = _catalogue.get(text, text)
    return result.format(**values) if values else result


def error_text(error: BaseException) -> str:
    """The message of an error in the language of the user."""
    if isinstance(error, AppError):
        text = tr(error.template, **error.values)
        return text[:1].upper() + text[1:]
    return str(error) or type(error).__name__


def number(value: float, decimals: int = 1) -> str:
    """A number with the decimal separator of the language."""
    return QLocale().toString(float(value), "f", decimals)


def integer(value: int) -> str:
    return QLocale().toString(int(value))
