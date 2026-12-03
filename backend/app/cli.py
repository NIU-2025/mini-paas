import argparse
from sqlalchemy import select
from app.db.session import SessionLocal
from app.models import User
from app.services.namespace_service import provision_user_namespace


def main(argv=None):
    parser = argparse.ArgumentParser(description='Mini-PaaS 管理工具')
    commands = parser.add_subparsers(dest='command', required=True)
    provision = commands.add_parser('provision-namespace')
    provision.add_argument('--username', required=True)
    args = parser.parse_args(argv)
    with SessionLocal() as db:
        user = db.scalars(select(User).where(User.username == args.username)).first()
        if user is None:
            print('用户不存在')
            return 1
        if user.namespace_name != user.username:
            print('Namespace 与用户名不一致')
            return 1
        if not provision_user_namespace(db, user):
            print('Namespace 初始化失败，请检查日志')
            return 1
        print('Namespace 初始化完成')
        return 0


if __name__ == '__main__':
    raise SystemExit(main())
