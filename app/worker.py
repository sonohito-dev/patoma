"""Local fixture worker. The web server can also run without this process."""
import argparse
from contextlib import closing
from pathlib import Path
import time

from .proposals import migrate, process_one
from .server import connection


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--db', required=True, type=Path)
    args = parser.parse_args()
    if not args.db.is_file():
        parser.error('初期化済みのDBを指定してください。')
    with closing(connection(args.db)) as db:
        with db:
            migrate(db)
        while True:
            if not process_one(db):
                time.sleep(.5)


if __name__ == '__main__':
    main()
