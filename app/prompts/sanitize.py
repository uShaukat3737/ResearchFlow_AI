"""Escaping for untrusted text interpolated inside prompt delimiters (ADR-008)."""


def escape_prompt_delimiters(text: str) -> str:
    """Neutralise angle brackets so untrusted text cannot open or close a delimiter tag."""
    return str(text).replace("<", "&lt;").replace(">", "&gt;")
