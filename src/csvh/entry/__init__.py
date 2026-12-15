"""L5 entry points: the command line and the commands git calls."""

from .cli import build_parser, main

__all__ = ["build_parser", "main"]
