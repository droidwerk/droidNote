"""Linha de ata sem marcação de markdown. Puro: o store e as regras do Conselheiro usam o mesmo corte."""

from __future__ import annotations

import re

_LEAD = re.compile(r"^\s*(#+|[-*]|\d+\.)\s*")


def clean_line(raw: str) -> str:
    """Uma linha: sem "#", "-", "*" ou "1." no começo, sem "**" e sem crase, espaços juntados."""
    return " ".join(_LEAD.sub("", raw).replace("`", "").replace("**", "").split())


def clean_text(markdown: str) -> str:
    return "\n".join(clean_line(line) for line in markdown.splitlines())
