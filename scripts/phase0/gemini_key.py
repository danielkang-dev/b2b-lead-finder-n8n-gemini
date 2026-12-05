"""Reads the Gemini API key for the Phase 0 harness (decision 1, Daniel, 14 Oct 2026).

- Reads only the GEMINI_API_KEY line of ~/.config/lead-gen/.env, when the harness is about to call
  Gemini. The file is read line by line; every other line is passed over and not kept.
- Gives the key back to the caller, which puts it in the x-goog-api-key request header only:
  never in a web address, a file, a log line or printed output.
- A problem stops the run with a message that names the file and the problem, never the value.
"""

from pathlib import Path

ENV_FILE = Path.home() / ".config" / "lead-gen" / ".env"
NAME = "GEMINI_API_KEY"


class KeyProblem(Exception):
    """The key couldn't be read. The message never holds the key or any other line of the file."""


def read_key(env_file=ENV_FILE):
    found = []
    try:
        with open(env_file, encoding="utf-8") as f:
            for line in f:
                name, sep, value = line.strip().partition("=")
                if sep and name.strip() == NAME:
                    found.append(value.strip())
    except FileNotFoundError:
        raise KeyProblem(f"{env_file} not found") from None
    except (OSError, UnicodeDecodeError) as err:
        raise KeyProblem(f"{env_file} couldn't be read ({type(err).__name__})") from None
    if not found:
        raise KeyProblem(f"no {NAME} line in {env_file}")
    if len(found) > 1:
        raise KeyProblem(f"{len(found)} {NAME} lines in {env_file}: keep one")
    value = found[0]
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        value = value[1:-1]
    if not value:
        raise KeyProblem(f"{NAME} is empty in {env_file}")
    if not (20 <= len(value) <= 200 and value.isascii() and value.isprintable() and " " not in value):
        raise KeyProblem(f"{NAME} in {env_file} doesn't look like an API key "
                         "(20 to 200 plain characters, no spaces): check the line")
    return value
