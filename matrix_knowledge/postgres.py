"""Neon, Supabase and PostgreSQL with the vector extension installed."""
import hashlib
import json
import os
import re
from contextlib import contextmanager
from urllib.parse import urlsplit


class PgVectorStore:
    def __init__(self, provider='pgvector'):
        self.dsn = os.environ['MK_POSTGRES_URL']
        url = urlsplit(self.dsn)
        if url.scheme not in ('postgresql', 'postgres') or not url.hostname:
            raise ValueError('MK_POSTGRES_URL must be a PostgreSQL connection URI')
        self.remote = provider != 'pgvector' or url.hostname not in ('127.0.0.1', 'localhost', '::1')
        # Include the login because hosted poolers can route tenants by username.
        identity = [url.hostname, url.port or 5432, url.username, url.path]
        self.base = 'pgvector:' + hashlib.sha256(json.dumps(identity).encode()).hexdigest()

    @contextmanager
    def _db(self):
        try:
            import psycopg
            from psycopg.conninfo import conninfo_to_dict
        except ImportError as exc:
            raise RuntimeError('Install matrix-knowledge[pgvector] to use PostgreSQL') from exc
        options = conninfo_to_dict(self.dsn)
        if self.remote and options.get('sslmode') not in ('verify-ca', 'verify-full'):
            options['sslmode'] = 'require'
        options.setdefault('connect_timeout', '10')
        with psycopg.connect(**options, prepare_threshold=None) as conn:
            conn.execute("SET LOCAL statement_timeout = '30s'")
            # Supabase commonly installs vector under extensions, Neon under public.
            schema = conn.execute("""SELECT n.nspname FROM pg_extension e JOIN pg_namespace n
                ON n.oid=e.extnamespace WHERE e.extname='vector'""").fetchone()
            if not schema:
                raise RuntimeError('Enable the vector extension in the target database first')
            conn.execute(psycopg.sql.SQL('SET LOCAL search_path TO pg_catalog, {}').format(
                psycopg.sql.Identifier(schema[0])))
            yield conn

    @staticmethod
    def _table(name):
        if not re.fullmatch(r'mk_[a-f0-9]{32}', name):
            raise ValueError('Invalid vector version name')
        return 'matrix_knowledge.' + name

    def create_version(self, name, dimensions):
        if not 1 <= int(dimensions) <= 16000:
            raise ValueError('Invalid vector dimension')
        with self._db() as conn:
            conn.execute('CREATE SCHEMA IF NOT EXISTS matrix_knowledge')
            conn.execute(f'CREATE TABLE {self._table(name)} '
                         f'(id bigint PRIMARY KEY, embedding vector({int(dimensions)}) NOT NULL)')

    def upsert(self, name, points):
        with self._db() as conn, conn.cursor() as cur:
            cur.executemany(f'INSERT INTO {self._table(name)} VALUES (%s, %s::vector) '
                            'ON CONFLICT (id) DO UPDATE SET embedding=EXCLUDED.embedding',
                            [(p['id'], json.dumps(p['vector'], allow_nan=False)) for p in points])

    def query(self, name, vector, limit):
        with self._db() as conn:
            rows = conn.execute(f'SELECT id FROM {self._table(name)} '
                                'ORDER BY embedding <=> %s::vector, id LIMIT %s',
                                (json.dumps(vector, allow_nan=False), limit))
            return [r[0] for r in rows]

    def delete(self, name, ids):
        with self._db() as conn:
            conn.execute(f'DELETE FROM {self._table(name)} WHERE id = ANY(%s)', (ids,))

    def describe(self, name):
        with self._db() as conn:
            row = conn.execute(f'SELECT count(*) FROM {self._table(name)}').fetchone()
            return dict(name=name, points=row[0])

    def health(self):
        with self._db() as conn:
            return conn.execute('SELECT 1').fetchone()[0] == 1

    def retire_version(self, name):
        with self._db() as conn:
            conn.execute(f'DROP TABLE {self._table(name)}')
