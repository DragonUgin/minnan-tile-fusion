import argparse
import getpass
import sys
from collections.abc import Sequence

from app.core.config import get_settings
from app.core.errors import AppError
from app.db.session import SessionLocal
from app.services.audit import AuditService
from app.services.auth import AuthService


def create_admin(args: argparse.Namespace) -> None:
    if not args.interactive:
        raise AppError(400, "VALIDATION_ERROR", "初始管理员只能通过交互方式创建")
    username = args.username or input("管理员用户名: ").strip()
    display_name = args.display_name or input("显示名: ").strip()
    if not display_name:
        raise AppError(400, "VALIDATION_ERROR", "显示名不能为空")
    password = getpass.getpass("管理员密码: ")
    confirmation = getpass.getpass("再次输入管理员密码: ")
    if password != confirmation:
        raise AppError(400, "VALIDATION_ERROR", "两次输入的密码不一致")
    service = AuthService(get_settings(), AuditService())
    with SessionLocal() as session:
        user = service.create_initial_admin(session, username, display_name, password)
    print(f"管理员已创建: {user.username} ({user.id})")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    admin = commands.add_parser("create-admin")
    admin.add_argument("--interactive", action="store_true")
    admin.add_argument("--username")
    admin.add_argument("--display-name")
    admin.set_defaults(handler=create_admin)
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.handler(args)
    except AppError as exc:
        print(f"{exc.code}: {exc.message}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()