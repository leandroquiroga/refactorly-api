from __future__ import annotations

import re

# "### [ISSUE-1] L3-L5 · blocking · Title". Only these tokens are parsed, and the
# prompt asks the model to keep them in English.
_ISSUE_HEADER = re.compile(
    r"^\s*#{1,6}\s*\**\[ISSUE-(?P<number>\d+)\]\**\s*"
    r"L(?P<line>\d+)(?:\s*[-–]\s*L?\d+)?(?P<rest>.*)$",
    re.MULTILINE,
)
_LANGUAGE_NOTE = re.compile(r"\A\s*<!--\s*language:\s*(?P<name>[^>]*?)\s*-->\s*")
# Same characters ReviewRequest.language accepts: the name comes from the model
# and is stored and returned to clients.
_LANGUAGE_NAME = re.compile(r"[A-Za-z0-9+#. -]{1,30}")

# (prefix, suffix) of a line comment. Languages not listed use "//".
_HASH = ("#", "")
_DASH = ("--", "")
_XML = ("<!--", " -->")
_COMMENT_STYLES: dict[str, tuple[str, str]] = {
    **dict.fromkeys(
        ["python", "py", "ruby", "rb", "shell", "bash", "sh", "yaml", "yml",
         "toml", "r", "perl", "dockerfile", "makefile", "powershell", "elixir"],
        _HASH,
    ),
    **dict.fromkeys(["sql", "lua", "haskell"], _DASH),
    **dict.fromkeys(["html", "xml", "markdown"], _XML),
    "css": ("/*", " */"),
}


class ResponseParser:
    """Turns an LLM review into (annotated_code, explanation).

    The model only lists issues with their line numbers. The annotated code is
    built here from the original code, so the model never has to echo it.
    """

    def parse(self, raw: str, code: str, language: str | None) -> tuple[str, str]:
        note = _LANGUAGE_NOTE.match(raw)
        if note:
            language = language or note.group("name")
            raw = raw[note.end():]
        explanation = raw.strip()
        return self._annotate(code, language, explanation), explanation

    def detect_language(self, raw: str) -> str | None:
        """Language named by the model when the request did not send one."""
        note = _LANGUAGE_NOTE.match(raw)
        if not note:
            return None
        name = note.group("name")
        return name if _LANGUAGE_NAME.fullmatch(name) else None

    def _annotate(self, code: str, language: str | None, explanation: str) -> str:
        prefix, suffix = _COMMENT_STYLES.get((language or "").lower(), ("//", ""))
        lines = code.split("\n")
        notes: dict[int, list[str]] = {}

        for match in _ISSUE_HEADER.finditer(explanation):
            index = int(match.group("line")) - 1
            if not 0 <= index < len(lines):
                continue
            title = match.group("rest").split("·")[-1].strip(" *:-")
            notes.setdefault(index, []).append(
                f"[ISSUE-{match.group('number')}] {title}".strip()
            )

        for index, tags in notes.items():
            lines[index] = f"{lines[index]}  {prefix} {'; '.join(tags)}{suffix}"
        return "\n".join(lines)
