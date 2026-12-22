"""Run the local extraction worker or schedule recovery for a failed job."""
import argparse
from functools import partial
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import time

from . import ollama
from .proposals import evaluate, migrate, process_one, recover
from .server import connection


def run(db, work=process_one, sleep=time.sleep):
    busy = 0
    while True:
        try:
            processed = work(db)
        except sqlite3.OperationalError as exc:
            code = getattr(exc, 'sqlite_errorcode', 0) & 255
            if code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or busy >= 5:
                raise
            busy += 1
            sleep(min(.25 * 2**(busy-1), 4))
            continue
        busy = 0
        if not processed:
            sleep(.5)


def model_work(key, observe=None):
    adapter = partial(ollama.generate,key,observe=observe)
    return partial(process_one,evaluator=partial(evaluate,adapter=adapter))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--db', required=True, type=Path)
    parser.add_argument('--recover', type=int, metavar='SEQ', help='requeue a failed job and its subsequent revisions, then exit')
    parser.add_argument('--model', choices=(*ollama.MODELS, 'fixed'), default='jp',
                        help='local extraction model (default: jp); fixed uses trial responses')
    args = parser.parse_args()
    if not args.db.is_file():
        parser.error('初期化済みのDBを指定してください。')
    try:
        with closing(connection(args.db)) as db:
            with db:
                migrate(db)
            if args.recover is not None:
                if not recover(db,args.recover):
                    parser.error('恒久失敗のジョブ番号を指定してください。')
                return
            run(db,process_one if args.model == 'fixed' else model_work(args.model))
    except sqlite3.DatabaseError as exc:
        sys.exit('保存先を確認してください。 ' + getattr(exc,'sqlite_errorname','database_error'))


if __name__ == '__main__':
    main()
