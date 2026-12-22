import argparse
import json
import logging
import os
from pathlib import Path
import re
import sys
import traceback

from . import Knowledge, __version__

COMMANDS = dict(
    create='Create an empty collection and print its path',
    list='List collections',
    add='Register a source',
    remove='Unregister a source. Its documents leave the index on the next sync',
    status='Show sources and index size',
    build='Same as sync',
    sync='Read every source and update the index',
    search='Print matching excerpts as JSON',
    check='Test that questions still find their expected sources',
    history='Print stored revisions of one document',
    delete='Delete a collection with its history and coordinator data',
    serve='Run the agent coordinator. Needs the server extra',
)
KINDS = ['github','website','folder','page']


def parse(argv):
    parser = argparse.ArgumentParser(prog='matrix-knowledge')
    parser.add_argument('--version',action='version',version='matrix-knowledge '+__version__)
    parser.add_argument('--debug',action='store_true',help='show a traceback on errors')
    subs = parser.add_subparsers(dest='command',required=True)
    for cmd,text in COMMANDS.items():
        sub = subs.add_parser(cmd,help=text,description=text)
        if cmd=='list':
            continue
        sub.add_argument('collection')
        if cmd in ('add','remove'):
            sub.add_argument('kind',choices=KINDS)
            sub.add_argument('value',help='owner or owner/repo, site URL, folder path or page URL')
        elif cmd in ('build','sync'):
            sub.add_argument('--strict',action='store_true',
                             help='exit with 1 when any document was skipped')
        elif cmd=='search':
            sub.add_argument('question')
            sub.add_argument('--limit',default=5,type=int,help='number of documents, default 5')
        elif cmd=='history':
            sub.add_argument('url')
        elif cmd=='delete':
            sub.add_argument('--yes',action='store_true',help='confirm the deletion')
        elif cmd=='serve':
            sub.add_argument('--host',default='127.0.0.1')
            sub.add_argument('--port',default=8765,type=int)
            sub.add_argument('--lease',default=300,type=int,
                             help='seconds a claimed task stays reserved, default 300')
            sub.add_argument('--max-attempts',default=5,type=int,
                             help='claims before a task is marked failed, default 5')
        elif cmd=='check':
            sub.add_argument('cases',type=Path)
    args = parser.parse_args(argv)
    if args.command!='list' and not re.fullmatch('[a-zA-Z0-9_-]+',args.collection):
        parser.error('Invalid collection name')
    return parser, args


def show(value):
    print(json.dumps(value,indent=2,ensure_ascii=False))


def run(parser, args):
    root = Path(os.getenv('MATRIX_KNOWLEDGE_HOME',Path.home()/'.matrix-knowledge'))
    root.mkdir(exist_ok=True,parents=True)
    if args.command=='list':
        show(sorted(p.stem for p in root.glob('*.db')))
        return 0
    path = root/(args.collection+'.db')
    if not path.exists() and args.command!='create':
        parser.error('Create the collection first')
    if args.command=='delete':
        if not args.yes:
            parser.error(f'Pass --yes to delete {args.collection} with its history')
        for suffix in ('','.sessions'):
            for extra in ('','-wal','-shm','-journal'):
                Path(str(path)+suffix+extra).unlink(missing_ok=True)
        return 0
    kb = Knowledge(path)
    if args.command=='create':
        print(path)
    elif args.command=='add':
        kb.add(args.kind,args.value)
    elif args.command=='remove':
        if not kb.remove(args.kind,args.value):
            parser.error('No such source. Run status to see registered sources')
    elif args.command=='status':
        show(kb.status())
    elif args.command in ('build','sync'):
        counts = kb.sync()
        print(json.dumps(counts))
        return int(args.strict and counts['skipped']>0)
    elif args.command=='history':
        show(kb.history(args.url))
    elif args.command=='serve':
        try:
            from .coordinator import create_app
            import uvicorn
        except ImportError as error:
            raise RuntimeError('The coordinator needs extra packages. Run: '
                               'pip install "matrix-knowledge[server]"') from error
        app = create_app(kb,os.getenv('MK_ADMIN_TOKEN',''),lease=args.lease,
                         attempts=args.max_attempts)
        uvicorn.run(app,host=args.host,port=args.port)
    elif args.command=='search':
        if args.limit<1:
            parser.error('--limit must be at least 1')
        show(kb.search(args.question,args.limit))
    else:
        results = list(kb.check(json.loads(args.cases.read_text(encoding='utf-8-sig'))))
        show(results)
        return int(not all(r['passed'] for r in results))
    return 0


def main(argv=None):
    """Exit codes: 0 success, 1 a failed check or strict sync, 2 an error."""
    for stream in (sys.stdout,sys.stderr):
        # JSON output is UTF-8 on every platform, also when piped on Windows.
        if hasattr(stream,'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    logging.basicConfig(format='%(levelname)s: %(message)s',level=logging.WARNING)
    parser, args = parse(argv)
    try:
        return run(parser,args)
    except KeyboardInterrupt:
        return 130
    except Exception as error:
        if args.debug:
            traceback.print_exc()
        detail = str(error) if isinstance(error,(ValueError,RuntimeError,OSError)) and str(error) \
            else f'{type(error).__name__}: {error}'
        print(f'matrix-knowledge: error: {detail}',file=sys.stderr)
        return 2


if __name__=='__main__':
    raise SystemExit(main())
