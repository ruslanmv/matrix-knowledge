"""Portable full-text collections with source references."""
import hashlib
import os
from .providers import Vectors
from .backends import make_store, provider
import pathlib
import re
import sqlite3
from contextlib import closing, nullcontext

import httpx

from .chunker import chunk_file
from .sources import pages, repositories


def documents(sources, client):
    for kind, value in sources:
        if kind == 'website':
            yield from pages(client, value.rstrip('/'))
        elif kind == 'page':
            yield from pages(client,value,single=True)
        elif kind == 'github':
            yield from repositories(client, value)
        elif kind == 'folder':
            root = pathlib.Path(value).resolve(strict=True)
            for path in sorted(root.rglob('*')):
                if (path.suffix.lower() in {'.md', '.mdx', '.txt', '.rst', '.py'}
                        and path.is_file() and path.resolve().is_relative_to(root)
                        and not any(p.startswith('.') for p in path.relative_to(root).parts)
                        and path.stat().st_size <= 262144):
                    yield str(path.relative_to(root)), path.as_uri(), path.read_text(errors='replace')
        else:
            raise ValueError('Unknown source type')


class Knowledge:
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS vector_state(slot PRIMARY KEY,name,model,base);
                CREATE TABLE IF NOT EXISTS vector_versions(
                    name TEXT PRIMARY KEY,base TEXT,fingerprint TEXT,dimensions INTEGER,
                    created DEFAULT CURRENT_TIMESTAMP);
                CREATE TABLE IF NOT EXISTS revisions(
                    version INTEGER PRIMARY KEY,stamp DEFAULT CURRENT_TIMESTAMP,
                    url,title,digest,body);
                CREATE TABLE IF NOT EXISTS sources(kind,value,PRIMARY KEY(kind,value));
                CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY,digest TEXT);
                CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(
                    id UNINDEXED,title,url UNINDEXED,body);
            """)

    def add(self, kind, value):
        if kind == 'folder':
            value = str(pathlib.Path(value).resolve(strict=True))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT OR IGNORE INTO sources VALUES(?,?)',(kind,value))

    def sync(self, *, force=False):
        with closing(sqlite3.connect(self.path)) as db:
            sources = db.execute('SELECT kind,value FROM sources').fetchall()
        if all(kind == "folder" for kind, _ in sources):
            return self.build(documents(sources, None), force=force)
        with httpx.Client(timeout=60, headers={'User-Agent':'MatrixKnowledge/0.1'}) as client:
            return self.build(documents(sources,client), force=force)

    def build(self, rows, *, force=False):
        counts = dict(changed=0, unchanged=0, removed=0)
        seen = set()
        with closing(sqlite3.connect(self.path,timeout=30)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            prior = dict(db.execute('SELECT id,digest FROM files'))
            for title,url,body in rows:
                key = url
                if key in seen:
                    continue
                digest = hashlib.sha256((title+'\0'+body).encode()).hexdigest()
                if prior.get(key)==digest:
                    counts['unchanged'] += 1
                    seen.add(key)
                    continue
                chunks = chunk_file(title, body)
                if not chunks:
                    continue
                seen.add(key)
                db.execute('DELETE FROM chunks WHERE id=?',(key,))
                db.execute('INSERT INTO revisions(url,title,digest,body) VALUES(?,?,?,?)',
                           (url,title,digest,body))
                db.execute('REPLACE INTO files VALUES(?,?)',(key,digest))
                for part in chunks:
                    link = url
                    if url.startswith('https://github.com/') and '/blob/' in url:
                        link += f'#L{part.start_line}-L{part.end_line}'
                    for pos in range(0,len(part.text),2400):
                        db.execute('INSERT INTO chunks VALUES(?,?,?,?)',
                                   (key,title,link,part.text[pos:pos+2400]))
                counts['changed'] += 1
            if not seen:
                raise ValueError('No indexable documents. Previous index retained.')
            for key in prior.keys()-seen:
                db.execute('DELETE FROM chunks WHERE id=?',(key,))
                db.execute('DELETE FROM files WHERE id=?',(key,))
                db.execute('INSERT INTO revisions(url) VALUES(?)',(key,))
                counts['removed'] += 1
            if provider() != 'sqlite':
                with httpx.Client(timeout=90) as client:
                    vectors = Vectors(client)
                    if force or counts['removed'] or counts['changed'] or not vectors.matches(db):
                        vectors.publish(db)
            elif counts['removed'] or counts['changed']:
                db.execute('DELETE FROM vector_state')
        return counts

    def versions(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute("""
                SELECT name, dimensions, created, name IN (SELECT name FROM vector_state) AS active
                FROM vector_versions ORDER BY rowid DESC""")]

    def retire(self, name):
        if not re.fullmatch('mk_[a-f0-9]{32}', name):
            raise ValueError('Invalid version')
        with closing(sqlite3.connect(self.path)) as db, db, httpx.Client(timeout=30) as client:
            db.execute('BEGIN IMMEDIATE')
            store = make_store(client)
            row = db.execute("""SELECT name FROM vector_versions WHERE name=? AND base=?
                              AND name NOT IN (SELECT name FROM vector_state)""",
                             (name, store.base)).fetchone()
            if not row:
                raise ValueError('Cannot retire active, foreign or unknown version')
            store.retire_version(name)
            db.execute('DELETE FROM vector_versions WHERE name=?', (name,))

    def history(self, url):
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute(
                'SELECT * FROM revisions WHERE url=? ORDER BY version DESC',(url,))]

    def search(self, question, limit=5):
        if provider() == 'sqlite' or not question.strip():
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
        if not cases:
            raise ValueError('Supply at least one test question')
        for case in cases:
            k = int(case.get('top',3))
            if k<1 or not case['source']:
                raise ValueError('Expected source and positive top count required')
            hits = self.search(case['question'],k)
            rank = next((i for i,h in enumerate(hits,1)
                         if case['source'] in (h['title'],h['id'],h['url'])),None)
            yield dict(**case,rank=rank,passed=rank is not None)
