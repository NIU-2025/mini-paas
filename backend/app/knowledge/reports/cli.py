import argparse
from datetime import date, timedelta

from app.core.config import settings
from app.db.session import SessionLocal
from .periods import today, relative, PLATFORM_WEEK, MONTH
from .service import enqueue


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['enqueue-snapshot','enqueue-weekly','enqueue-monthly'])
    parser.add_argument('--date', type=date.fromisoformat)
    parser.add_argument('--week-start', type=date.fromisoformat)
    parser.add_argument('--month')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    if not settings.knowledge_report_enabled and not args.dry_run:
        print('Reports disabled')
        return
    if args.action=='enqueue-monthly':
        kind, start = MONTH, date.fromisoformat(args.month+'-01') if args.month else relative('last_month')[0]
    elif args.action=='enqueue-weekly':
        kind, start = PLATFORM_WEEK, args.week_start or relative('last_week')[0]
    else:
        kind, start = 'snapshot', args.date or today()-timedelta(days=1)
    with SessionLocal.begin() as db:
        result = enqueue(db, kind, start, args.dry_run)
    print(result)


if __name__ == '__main__':
    main()
