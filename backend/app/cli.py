import argparse
import asyncio
import sys
from sqlalchemy import select
from app.db.session import SessionLocal
from app.models import User
from app.services.namespace_service import provision_user_namespace


def main(argv=None):
    parser = argparse.ArgumentParser(description='Mini-PaaS 管理工具')
    commands = parser.add_subparsers(dest='command', required=True)
    provision = commands.add_parser('provision-namespace')
    provision.add_argument('--username', required=True)
    commands.add_parser('provision-all-user-namespaces')
    commands.add_parser('reconcile-instances')
    commands.add_parser('migrate-checkpoints')
    commands.add_parser('recover-agent-runs')
    commands.add_parser('evaluate-system-alerts')
    commands.add_parser('cleanup-system-logs')
    args = parser.parse_args(argv)
    if args.command in ('evaluate-system-alerts','cleanup-system-logs'):
        from app.services.system_alerts import evaluate, cleanup
        try:
            return evaluate() if args.command == 'evaluate-system-alerts' else cleanup()
        except Exception as exc:
            print(f'日志任务未完成，请检查数据库和迁移状态：{type(exc).__name__}')
            return 1
    if args.command == 'recover-agent-runs':
        from app.agent.recovery import recover_agent_runs
        try:
            asyncio.run(recover_agent_runs())
            return 0
        except Exception as error:
            print(f'Agent 恢复失败：{type(error).__name__}')
            return 1
    if args.command == 'migrate-checkpoints':
        from app.agent.checkpoints import migrate_checkpoints
        try:
            asyncio.run(migrate_checkpoints())
            return 0
        except Exception as error:
            print(f'Checkpoint 迁移失败：{type(error).__name__}')
            return 1
    if args.command == 'reconcile-instances':
        from app.services.instance_reconciler import reconcile_instances
        try:
            reconcile_instances()
            return 0
        except Exception:
            print('协调任务暂不可用，请检查集群连接和配置')
            return 1
    with SessionLocal() as db:
        if args.command == 'provision-all-user-namespaces':
            ids = list(db.scalars(select(User.id).order_by(User.id)).all())
            success = failed = 0
            for user_id in ids:
                try:
                    user = db.get(User, user_id)
                    if user and provision_user_namespace(db, user):
                        success += 1
                    else:
                        failed += 1
                except Exception:
                    db.rollback()
                    failed += 1
            print(f'Namespace 初始化：成功 {success}，失败 {failed}')
            return 1 if failed else 0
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
    # Psycopg async connections need a selector event loop on Windows.
    if sys.platform == 'win32':
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    raise SystemExit(main())
