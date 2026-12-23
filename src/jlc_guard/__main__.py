"""Module entrypoint for `python -m jlc_guard`."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
