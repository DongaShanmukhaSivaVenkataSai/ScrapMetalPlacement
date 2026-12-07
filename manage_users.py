#!/usr/bin/env python3
"""
Local user administration for the Yard Operations dashboard.
Runs directly against problem2/data/users.json (requires shell access to the server),
so it doubles as the recovery path if every admin password is lost.

Examples:
  python3 problem2/manage_users.py list
  python3 problem2/manage_users.py create shift.lead --role admin
  python3 problem2/manage_users.py reset-password shift.lead
  python3 problem2/manage_users.py set-role crane.op operator
  python3 problem2/manage_users.py delete crane.op

Restart the dashboard server after changes so it reloads the user file.
"""

import argparse
import getpass
import sys
from pathlib import Path

root_dir = str(Path(__file__).resolve().parent.parent)
if root_dir not in sys.path:
    sys.path.insert(0, root_dir)

from problem2.core.auth import DEFAULT_USERS_FILE, AuthError, Role, UserStore

ROLE_CHOICES = [r.value for r in Role]


def prompt_password() -> str:
    pw = getpass.getpass("Password (min 8 chars): ")
    if pw != getpass.getpass("Confirm password: "):
        raise AuthError("Passwords do not match.")
    return pw


def main() -> int:
    parser = argparse.ArgumentParser(description="Manage dashboard user accounts")
    parser.add_argument("--file", default=str(DEFAULT_USERS_FILE), help="Path to users.json")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="List all users")

    p_create = sub.add_parser("create", help="Create a user (prompts for password)")
    p_create.add_argument("username")
    p_create.add_argument("--role", choices=ROLE_CHOICES, default=Role.OPERATOR.value)
    p_create.add_argument("--display-name", default="")

    p_reset = sub.add_parser("reset-password", help="Set a new password (prompts)")
    p_reset.add_argument("username")

    p_role = sub.add_parser("set-role", help="Change a user's role")
    p_role.add_argument("username")
    p_role.add_argument("role", choices=ROLE_CHOICES)

    p_delete = sub.add_parser("delete", help="Delete a user")
    p_delete.add_argument("username")

    args = parser.parse_args()
    store = UserStore(path=args.file)

    try:
        if args.command == "list":
            users = store.list_users()
            if not users:
                print("No users. Open the dashboard on http://localhost to create the first admin,")
                print("or run: python3 problem2/manage_users.py create <username> --role admin")
            for u in users:
                print(f"{u.username:<24} {u.role.value:<9} {u.display_name}")
        elif args.command == "create":
            rec = store.create_user(args.username, prompt_password(), Role(args.role), args.display_name)
            print(f"Created {rec.username} ({rec.role.value}).")
        elif args.command == "reset-password":
            if store.get(args.username) is None:
                raise AuthError(f"User '{args.username}' not found.")
            store.set_password(args.username, prompt_password())
            print(f"Password updated for {args.username}.")
        elif args.command == "set-role":
            store.set_role(args.username, Role(args.role))
            print(f"{args.username} is now {args.role}.")
        elif args.command == "delete":
            store.delete_user(args.username)
            print(f"Deleted {args.username}.")
    except AuthError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
