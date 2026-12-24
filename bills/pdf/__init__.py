"""PDF -> Bill. Нов доставчик = нов модул с PROVIDER, matches() и parse(), добавен в PARSERS."""
from __future__ import annotations

from . import electrohold, sofiyska_voda, toplofikacia
from .common import ANNUAL, CREDIT_NOTE, DEBIT_NOTE, INVOICE, Bill, ParseError, extract_text

PARSERS = (electrohold, sofiyska_voda, toplofikacia)
VERSIONS = {p.PROVIDER: getattr(p, "VERSION", 1) for p in PARSERS}  # по-стар прочит се опреснява сам


def parse_text(text: str) -> Bill:
    if len(text.strip()) < 200:
        raise ParseError("PDF-ът няма текстов слой (сканиран е)")
    for parser in PARSERS:
        if parser.matches(text):
            try:
                bill = parser.parse(text)
            except ParseError:
                raise
            except Exception as exc:  # непредвиден формат: един файл не бива да спира останалите
                raise ParseError(f"непознат формат ({type(exc).__name__})") from exc
            bill.details["version"] = VERSIONS[parser.PROVIDER]
            return bill
    raise ParseError("непознат доставчик")


def parse_pdf(data: bytes) -> Bill:
    return parse_text(extract_text(data))


__all__ = [
    "ANNUAL",
    "CREDIT_NOTE",
    "DEBIT_NOTE",
    "INVOICE",
    "PARSERS",
    "VERSIONS",
    "Bill",
    "ParseError",
    "extract_text",
    "parse_pdf",
    "parse_text",
]
