"""Portable full-text collections with source references."""
import hashlib
import logging
import os
import pathlib
import re
import sqlite3
from contextlib import closing, nullcontext

import httpx

from .chunker import MAX_FILE_BYTES, chunk_file
from .providers import Vectors
from .sources import TOO_LARGE, Skip, pages, repositories

__version__ = '0.3.0'
__all__ = ['Knowledge', 'Skip', 'documents']

log = logging.getLogger(__name__)
FOLDER_TYPES = {'.md', '.mdx', '.txt', '.rst', '.py'}
SCHEMA = 1


def documents(sources, client, captions=None):
    for kind, value in sources:
        if kind == 'website':
            yield from pages(client, value.rstrip('/'), captions=captions)
        elif kind == 'page':
            yield from pages(client, value, single=True, captions=captions)
        elif kind == 'github':
            yield from repositories(client, value)
        elif kind == 'folder':
            root = pathlib.Path(value).resolve(strict=True)
            for path in sorted(root.rglob('*')):
                inside = path.relative_to(root)
                if (path.suffix.lower() not in FOLDER_TYPES or not path.is_file()
                        or not path.resolve().is_relative_to(root)
                        or any(p.startswith('.') for p in inside.parts)):
                    continue
                # Forward slashes and UTF-8 on every platform, so one check file works everywhere.
                if path.stat().st_size > MAX_FILE_BYTES:
                    yield inside.as_posix(), path.as_uri(), Skip(TOO_LARGE)
                else:
                    yield (inside.as_posix(), path.as_uri(),
                           path.read_text(encoding='utf-8-sig', errors='replace'))
        else:
            raise ValueError('Unknown source type')


def slices(text, size=2400):
    """Cut long text at whitespace so that no word is split between two index rows."""
    while len(text) > size:
        cut = next((i for i in range(size, 0, -1) if text[i].isspace()), None)
        head, text = (text[:size], text[size:]) if cut is None else (text[:cut], text[cut+1:])
        if head.strip():
            yield head
    if text.strip():
        yield text


class Knowledge:
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path, timeout=30)) as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS vector_state(slot PRIMARY KEY,name,model,base);
                CREATE TABLE IF NOT EXISTS revisions(
                    version INTEGER PRIMARY KEY,stamp DEFAULT CURRENT_TIMESTAMP,
                    url,title,digest,body);
                CREATE TABLE IF NOT EXISTS sources(kind,value,PRIMARY KEY(kind,value));
                CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY,digest TEXT,
                    first INTEGER,last INTEGER);
                CREATE TABLE IF NOT EXISTS captions(key TEXT PRIMARY KEY,text TEXT);
                CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(
                    id UNINDEXED,title,url UNINDEXED,body);
            """)
            if db.execute('PRAGMA user_version').fetchone()[0] < SCHEMA:
                self.migrate(db)

    @staticmethod
    def migrate(db):
        """Record which index rows belong to each document, for databases made by 0.2."""
        with db:
            db.execute('BEGIN IMMEDIATE')
            if 'first' not in {row[1] for row in db.execute('PRAGMA table_info(files)')}:
                db.execute('ALTER TABLE files ADD COLUMN first INTEGER')
                db.execute('ALTER TABLE files ADD COLUMN last INTEGER')
            spans = db.execute('SELECT min(rowid),max(rowid),id FROM chunks GROUP BY id').fetchall()
            db.executemany('UPDATE files SET first=?,last=? WHERE id=?', spans)
            db.execute(f'PRAGMA user_version={SCHEMA}')

    def add(self, kind, value):
        if kind == 'folder':
            value = str(pathlib.Path(value).resolve(strict=True))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT OR IGNORE INTO sources VALUES(?,?)',(kind,value))

    def remove(self, kind, value):
        """Unregister a source. Its documents leave the index on the next sync."""
        values = {value}
        if kind == 'folder':
            values.add(str(pathlib.Path(value).resolve()))
        with closing(sqlite3.connect(self.path)) as db, db:
            return sum(db.execute('DELETE FROM sources WHERE kind=? AND value=?',(kind,v)).rowcount
                       for v in values)

    def status(self):
        with closing(sqlite3.connect(self.path)) as db:
            count = lambda table: db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
            vectors = db.execute('SELECT name,model FROM vector_state').fetchone()
            return dict(
                path=str(self.path),
                sources=[dict(kind=k,value=v) for k,v in
                         db.execute('SELECT kind,value FROM sources ORDER BY kind,value')],
                documents=count('files'), excerpts=count('chunks'), revisions=count('revisions'),
                vectors=dict(collection=vectors[0],model=vectors[1]) if vectors else None)

    def sync(self):
        with closing(sqlite3.connect(self.path)) as db:
            sources = db.execute('SELECT kind,value FROM sources').fetchall()
            captions = dict(db.execute('SELECT key,text FROM captions'))
        if not sources:
            raise ValueError('No sources registered. Add one first.')
        known = set(captions)
        try:
            if all(kind == "folder" for kind, _ in sources):
                return self.build(documents(sources, None))
            agent = {'User-Agent':'MatrixKnowledge/'+__version__}
            with httpx.Client(timeout=60, headers=agent) as client:
                return self.build(documents(sources,client,captions))
        finally:
            # Image descriptions are paid for once, even when the build itself fails.
            fresh = [(key,text) for key,text in captions.items() if key not in known and text]
            if fresh:
                with closing(sqlite3.connect(self.path,timeout=30)) as db, db:
                    db.executemany('INSERT OR REPLACE INTO captions VALUES(?,?)',fresh)

    def build(self, rows):
        counts = dict(changed=0, unchanged=0, removed=0, skipped=0)
        seen, kept, trees = set(), set(), []
        with closing(sqlite3.connect(self.path,timeout=30)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            prior = {key:(digest,first,last) for key,digest,first,last
                     in db.execute('SELECT id,digest,first,last FROM files')}

            def drop(key):
                # The id column is not indexed. The stored row range avoids a scan of the table.
                _,first,last = prior[key]
                if first is None:
                    db.execute('DELETE FROM chunks WHERE id=?',(key,))
                else:
                    db.execute('DELETE FROM chunks WHERE rowid BETWEEN ? AND ? AND id=?',
                               (first,last,key))

            def skip(url, reason, keep=False):
                counts['skipped'] += 1
                log.warning('Skipped %s (%s)%s',url,reason,
                            ', keeping the indexed version' if keep and url in prior else '')

            for title,url,body in rows:
                key = url
                if isinstance(body,Skip) and body.tree:
                    trees.append(url+'/')
                    skip(url,body.reason,body.keep)
                    continue
                if key in seen or key in kept:
                    continue
                if isinstance(body,Skip):
                    skip(url,body.reason,body.keep)
                    if body.keep:
                        kept.add(key)
                    continue
                digest = hashlib.sha256((title+'\0'+body).encode(errors='replace')).hexdigest()
                if key in prior and prior[key][0]==digest:
                    counts['unchanged'] += 1
                    seen.add(key)
                    continue
                parts = []
                for part in chunk_file(title, body):
                    link = url
                    if url.startswith('https://github.com/') and '/blob/' in url:
                        link += f'#L{part.start_line}-L{part.end_line}'
                    parts += [(link,text) for text in slices(part.text)]
                if not parts:
                    large = len(body.encode(errors='replace'))>MAX_FILE_BYTES
                    skip(url,TOO_LARGE if large else 'empty or binary')
                    continue
                seen.add(key)
                if key in prior:
                    drop(key)
                db.execute('INSERT INTO revisions(url,title,digest,body) VALUES(?,?,?,?)',
                           (url,title,digest,body))
                rowids = [db.execute('INSERT INTO chunks VALUES(?,?,?,?)',
                                     (key,title,link,text)).lastrowid for link,text in parts]
                db.execute('REPLACE INTO files VALUES(?,?,?,?)',(key,digest,min(rowids),max(rowids)))
                counts['changed'] += 1
            if not seen:
                raise ValueError('No indexable documents. Previous index retained.')
            for key in prior.keys()-seen-kept:
                if key.partition('#part-')[0] in kept or key.startswith(tuple(trees)):
                    continue
                drop(key)
                db.execute('DELETE FROM files WHERE id=?',(key,))
                db.execute('INSERT INTO revisions(url) VALUES(?)',(key,))
                counts['removed'] += 1
            if os.getenv('QDRANT_URL'):
                with httpx.Client(timeout=90) as client:
                    Vectors(client).publish(db)
            elif counts['removed'] or counts['changed']:
                db.execute('DELETE FROM vector_state')
        return counts

    def history(self, url):
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute(
                'SELECT * FROM revisions WHERE url=? ORDER BY version DESC',(url,))]

    def search(self, question, limit=5):
        if not os.getenv('QDRANT_URL') or not question.strip():
            return self.lexical(question,limit)
        with closing(sqlite3.connect(self.path)) as db, httpx.Client(timeout=90) as client:
            db.row_factory = sqlite3.Row
            db.execute('BEGIN')
            semantic = Vectors(client).search(db,question,limit*2)
            lexical = self.lexical(question,limit*2,db)
        scores, hits = {}, {}
        for group in (lexical,semantic):
            for rank,row in enumerate(group,1):
                key = row['id']
                scores[key] = scores.get(key,0)+1/(60+rank)
                hits.setdefault(key,row)
        return [hits[key] for key in sorted(scores,key=scores.get,reverse=True)[:limit]]

    def lexical(self, question, limit=5, connection=None):
        stop = set('how do i is a in and it the an to of can what for on with'.split())
        terms = [t for t in re.findall(r'[^\W_]+',question.lower()) if t not in stop]
        query = ' OR '.join('"'+t+'"' for t in dict.fromkeys(terms[:32]))
        if not query:
            return []
        with (nullcontext(connection) if connection else closing(sqlite3.connect(self.path))) as db:
            db.row_factory = sqlite3.Row
            results = {}
            for row in db.execute("""SELECT id,title,url,body FROM chunks WHERE chunks MATCH ?
                                  ORDER BY bm25(chunks,0,2,0,1),rowid""",(query,)):
                results.setdefault(row['id'],dict(row))
                if len(results)>=limit:
                    break
            return list(results.values())

    def check(self, cases):
        if not cases or not isinstance(cases,list):
            raise ValueError('Supply a list with at least one test question')
        for case in cases:
            if not isinstance(case,dict) or not case.get('question') or not case.get('source'):
                raise ValueError('Each case needs a question and an expected source')
            k = int(case.get('top',3))
            if k<1:
                raise ValueError('Expected source and positive top count required')
            hits = self.search(case['question'],k)
            rank = next((i for i,h in enumerate(hits,1)
                         if case['source'] in (h['title'],h['id'],h['url'])),None)
            yield dict(**case,rank=rank,passed=rank is not None)
