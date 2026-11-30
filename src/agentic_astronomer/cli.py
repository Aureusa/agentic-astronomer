"""``agentic-astronomer`` command-line interface.

Exposes the same library functions as the MCP server, for humans and scripts. The
``login`` / ``logout`` / ``auth-status`` commands are for people: they prompt for
secrets in the terminal so that passwords never pass through an AI agent.
"""

from __future__ import annotations

import argparse
import getpass
import json
import sys
from collections.abc import Callable, Sequence

from agentic_astronomer import __version__
from agentic_astronomer.archives import archive_names, get_archive
from agentic_astronomer.core.auth import AuthMethod, Credentials, CredentialStore
from agentic_astronomer.core.errors import AgenticAstronomerError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agentic-astronomer",
        description="Retrieve astronomical data from telescope archives.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    login = sub.add_parser(
        "login",
        help="store credentials for an archive (prompts for the password)",
        description="Store credentials for an archive. The password or token is read from "
        "the terminal (or stdin with --stdin), checked against the archive, then saved in "
        "the system keyring if one is available, otherwise in "
        "~/.config/agentic-astronomer/credentials.netrc (mode 600).",
    )
    login.add_argument("archive")
    login.add_argument("-u", "--username", help="username or e-mail (prompted if omitted)")
    login.add_argument(
        "--stdin", action="store_true", help="read the password/token from stdin (for scripts)"
    )
    login.add_argument(
        "--no-verify", action="store_true", help="save without test-logging in to the archive"
    )
    login.add_argument(
        "--store", choices=["auto", "keyring", "file"], default="auto", help="where to save"
    )

    logout = sub.add_parser("logout", help="delete stored credentials for an archive")
    logout.add_argument("archive")

    status = sub.add_parser(
        "auth-status", help="show which archives need a login and whether credentials exist"
    )
    status.add_argument("archive", nargs="?")
    return parser


def _read_secret(prompt: str, from_stdin: bool) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\n")
    return getpass.getpass(prompt)


def cmd_login(args: argparse.Namespace, store: CredentialStore) -> int:
    archive = get_archive(args.archive)
    if archive.auth_method is AuthMethod.NONE:
        print(f"Archive '{archive.name}' does not need a login.")
        return 0
    if archive.auth_method is AuthMethod.TOKEN:
        if archive.auth_signup_url:
            print(f"Create a token at {archive.auth_signup_url}")
        creds = Credentials(token=_read_secret("API token: ", args.stdin))
    else:
        username = args.username or input("Username or e-mail: ").strip()
        creds = Credentials(username, _read_secret(f"Password for {username}: ", args.stdin))
    if not creds.satisfies(archive.auth_method):
        print("Nothing entered; credentials not saved.", file=sys.stderr)
        return 1
    if not args.no_verify:
        archive.login(creds)  # raises AuthenticationFailedError with a clear message
        print(f"Logged in to '{archive.name}'.")
    where = store.save(archive.name, creds, prefer=args.store)
    print(f"Credentials saved to {where}.")
    return 0


def cmd_logout(args: argparse.Namespace, store: CredentialStore) -> int:
    archive = get_archive(args.archive)
    archive.logout()
    removed = store.delete(archive.name)
    print(f"Removed credentials from: {', '.join(removed)}." if removed else "Nothing stored.")
    return 0


def cmd_auth_status(args: argparse.Namespace, store: CredentialStore) -> int:
    names = [args.archive] if args.archive else archive_names()
    statuses = [get_archive(n).auth_status(store=store) for n in names]
    if not args.archive:
        statuses = [s for s in statuses if s["auth_method"] != AuthMethod.NONE.value]
    print(json.dumps(statuses, indent=2) if statuses else "No registered archive needs a login.")
    return 0


COMMANDS: dict[str, Callable[[argparse.Namespace, CredentialStore], int]] = {
    "login": cmd_login,
    "logout": cmd_logout,
    "auth-status": cmd_auth_status,
}


def main(argv: Sequence[str] | None = None, *, store: CredentialStore | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    try:
        return COMMANDS[args.command](args, store or CredentialStore())
    except AgenticAstronomerError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\naborted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
