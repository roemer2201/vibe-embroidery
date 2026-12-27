"""The common base of all errors that are meant for the user."""

from __future__ import annotations


class AppError(Exception):
    """An error with a fixed text and separate values, so that it can be translated."""

    def __init__(self, template: str, **values: object) -> None:
        self.template = template
        self.values = values
        super().__init__(template.format(**values) if values else template)
