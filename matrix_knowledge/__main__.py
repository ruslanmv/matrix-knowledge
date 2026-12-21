import argparse
import json
import os
from pathlib import Path
import re

from . import Knowledge


def main():
    parser = argparse.ArgumentParser(prog='matrix-knowledge')
    subs = parser.add_subparsers(dest='command',required=True)
    for cmd in ('create','add','build','sync','search','check','history','serve','versions','retire'):
        sub = subs.add_parser(cmd)
        sub.add_argument('collection')
        if cmd=='retire':
            sub.add_argument('version')
        elif cmd in ('build','sync'):
            sub.add_argument('--force',action='store_true',help='Recreate missing or stale remote vectors')
        elif cmd=='add':
            sub.add_argument('kind',choices=['github','website','folder','page'])
            sub.add_argument('value')
        elif cmd=='search':
            sub.add_argument('question')
        elif cmd=='history':
            sub.add_argument('url')
        elif cmd=='serve':
            sub.add_argument('--host',default='127.0.0.1')
            sub.add_argument('--port',default=8765,type=int)
        elif cmd=='check':
            sub.add_argument('cases',type=Path)
    args = parser.parse_args()
    if not re.fullmatch('[a-zA-Z0-9_-]+',args.collection):
        parser.error('Invalid collection name')
    root = Path(os.getenv('MATRIX_KNOWLEDGE_HOME',Path.home()/'.matrix-knowledge'))
    root.mkdir(exist_ok=True,parents=True)
    path = root/(args.collection+'.db')
    if not path.exists() and args.command!='create':
        parser.error('Create the collection first')
    kb = Knowledge(path)
    if args.command=='create':
        print(path)
    elif args.command=='add':
        kb.add(args.kind,args.value)
    elif args.command in ('build','sync'):
        print(json.dumps(kb.sync(force=args.force)))
    elif args.command=='versions':
        print(json.dumps(kb.versions(),indent=2))
    elif args.command=='retire':
        kb.retire(args.version)
    elif args.command=='history':
        print(json.dumps(kb.history(args.url),indent=2,ensure_ascii=False))
    elif args.command=='serve':
        from .coordinator import create_app
        import uvicorn
        uvicorn.run(create_app(kb,os.getenv('MK_ADMIN_TOKEN','')),host=args.host,port=args.port)
    elif args.command=='search':
        print(json.dumps(kb.search(args.question),indent=2,ensure_ascii=False))
    else:
        results = list(kb.check(json.loads(args.cases.read_text())))
        print(json.dumps(results,indent=2))
        return int(not all(r['passed'] for r in results))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
