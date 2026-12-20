"""Decoding incoming files: ``--encoding``, its error messages and its warnings.

Everything csvh stores and writes is UTF-8. Files from outside may come in
another encoding; they are decoded here, once, on input. There is no
detection: a non-UTF-8 file without an encoding is an error that says where
the first bad byte is, and a probably wrong encoding gives a warning.
"""

from __future__ import annotations

import codecs
from pathlib import Path

from .errors import CsvFormatError

UTF8 = "utf-8"
_LATIN1 = "iso8859-1"          # codecs' name for latin-1, latin1, ISO-8859-1, ...
_CHUNK = 1 << 20


def normalize_encoding(name: str | None) -> str:
    """The codec's canonical name (``latin1`` -> ``iso8859-1``); None means UTF-8."""
    if not name:
        return UTF8
    try:
        return codecs.lookup(name).name
    except LookupError:
        raise CsvFormatError(f"unknown encoding: {name}") from None


class _Sniffer:
    """Collects what the warnings need while the bytes go by."""

    def __init__(self, encoding: str):
        self.encoding = encoding
        self.non_ascii = False
        self.c1 = False
        self._utf8 = codecs.getincrementaldecoder(UTF8)()
        self.utf8_ok = True

    def feed(self, chunk: bytes, final: bool = False) -> None:
        if self.encoding == UTF8:
            return
        if not self.non_ascii and any(b >= 0x80 for b in chunk):
            self.non_ascii = True
        if not self.c1 and any(0x80 <= b <= 0x9F for b in chunk):
            self.c1 = True
        if self.utf8_ok:
            try:
                self._utf8.decode(chunk, final)
            except UnicodeDecodeError:
                self.utf8_ok = False

    def warnings(self, source: str) -> list[str]:
        out = []
        if self.encoding == UTF8:
            return out
        if self.non_ascii and self.utf8_ok:
            out.append(f"{source} is valid UTF-8; --encoding {self.encoding} is probably wrong")
        if self.encoding == _LATIN1 and self.c1:
            out.append(f"{source} has bytes 0x80-0x9F, which latin-1 decodes as control "
                       "characters; did you mean --encoding cp1252?")
        return out


class _Null:
    def __enter__(self) -> "_Null":
        return self

    def __exit__(self, *exc) -> None:
        pass

    def write(self, text: str) -> None:
        pass


def _error(source: str, encoding: str, offset: int, line: int) -> CsvFormatError:
    name = "UTF-8" if encoding == UTF8 else encoding
    hint = "; pass --encoding, e.g. --encoding cp1252" if encoding == UTF8 else ""
    return CsvFormatError(f"{source}: not valid {name} at byte {offset} (line {line}){hint}")


def _line_of(data: bytes, end: int, encoding: str, lines_before: int = 0) -> int:
    return lines_before + data[:end].decode(encoding, "replace").count("\n") + 1


def decode(data: bytes, source: str = "<csv>", encoding: str = UTF8) -> tuple[str, list[str]]:
    """Decode a whole incoming file. Returns the text and the warnings."""
    encoding = normalize_encoding(encoding)
    codec = "utf-8-sig" if encoding == UTF8 else encoding
    try:
        text = data.decode(codec)
    except UnicodeDecodeError as e:
        raise _error(source, encoding, e.start, _line_of(data, e.start, codec)) from None
    sniff = _Sniffer(encoding)
    sniff.feed(data, final=True)
    return text.removeprefix("﻿"), sniff.warnings(source)


def transcode(src: Path, dst: Path | None, encoding: str, source: str | None = None
              ) -> list[str]:
    """Stream ``src`` from ``encoding`` into ``dst`` as UTF-8. Returns the warnings.

    With ``dst`` None it only checks that ``src`` decodes.
    """
    encoding = normalize_encoding(encoding)
    source = source or str(src)
    codec = "utf-8-sig" if encoding == UTF8 else encoding
    dec = codecs.getincrementaldecoder(codec)()
    sniff = _Sniffer(encoding)
    offset = lines = 0
    try:
        with open(src, "rb") as fin, \
             (open(dst, "w", encoding=UTF8, newline="") if dst else _Null()) as fout:
            while True:
                chunk = fin.read(_CHUNK)
                final = not chunk
                try:
                    text = dec.decode(chunk, final)
                except UnicodeDecodeError as e:
                    raise _error(source, encoding, offset + e.start,
                                 _line_of(chunk, e.start, codec, lines)) from None
                sniff.feed(chunk, final)
                if offset == 0:
                    text = text.removeprefix("﻿")
                fout.write(text)
                offset += len(chunk)
                lines += text.count("\n")
                if final:
                    break
    except FileNotFoundError:
        raise CsvFormatError(f"file not found: {src}") from None
    except BaseException:
        if dst:
            dst.unlink(missing_ok=True)
        raise
    return sniff.warnings(source)
