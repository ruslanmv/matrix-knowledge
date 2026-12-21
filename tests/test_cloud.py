import os
import importlib.util
import tempfile
import unittest
from unittest.mock import patch

import httpx

from matrix_knowledge import Knowledge
from matrix_knowledge.backends import make_store, provider
from matrix_knowledge.postgres import PgVectorStore
from matrix_knowledge.providers import Embeddings


class Selection(unittest.TestCase):
    def test_explicit_and_legacy(self):
        with patch.dict(os.environ, {'QDRANT_URL': 'https://q.test'}, clear=True):
            self.assertEqual(provider(), 'qdrant')
            os.environ['MK_VECTOR_PROVIDER'] = 'sqlite'
            self.assertEqual(provider(), 'sqlite')
            os.environ['MK_VECTOR_PROVIDER'] = 'typo'
            with self.assertRaises(ValueError):
                provider()

    @unittest.skipUnless(importlib.util.find_spec("psycopg"), "requires pgvector extra")
    def test_managed_postgres_tls(self):
        for key in ('neon', 'supabase'):
            for mode, expected in [('disable', 'require'), ('verify-full', 'verify-full')]:
                uri = f'postgresql://user:pw@db.test/db?sslmode={mode}&connect_timeout=8'
                with patch.dict(os.environ, MK_VECTOR_PROVIDER=key, MK_POSTGRES_URL=uri):
                    with patch('psycopg.connect', side_effect=RuntimeError('offline')) as connect:
                        with self.assertRaisesRegex(RuntimeError, 'offline'):
                            make_store(None).health()
                        self.assertEqual(connect.call_args.kwargs['sslmode'], expected)
                        self.assertEqual(connect.call_args.kwargs['connect_timeout'], '8')

    def test_reject_insecure_cloud_configuration(self):
        with patch.dict(os.environ, MK_VECTOR_PROVIDER='zilliz',
                        MILVUS_URL='http://db.test', MILVUS_TOKEN='secret'):
            with self.assertRaises(ValueError):
                make_store(None)
        with patch.dict(os.environ, MK_VECTOR_PROVIDER='qdrant',
                        QDRANT_URL='https://user:secret@db.test'):
            with self.assertRaises(ValueError):
                make_store(None)

    def test_postgres_aliases(self):
        for key in ('neon', 'supabase'):
            with patch.dict(os.environ, MK_VECTOR_PROVIDER=key,
                            MK_POSTGRES_URL='postgresql://user:password@db.test/db'):
                store = make_store(None)
                self.assertIsInstance(store, PgVectorStore)
                self.assertNotIn('password', store.base)
                self.assertTrue(store.remote)
                with self.assertRaises(ValueError):
                    store._table('invalid')

    @patch.dict(os.environ, MK_VECTOR_PROVIDER='zilliz', MILVUS_URL='https://cloud.test',
                MILVUS_TOKEN='test-only')
    def test_cloud_errors(self):
        def route(req):
            self.assertEqual(req.headers['authorization'], 'Bearer test-only')
            self.assertNotIn('api-key', req.headers)
            return httpx.Response(200, json={'code': 1100, 'message': 'invalid'})
        with httpx.Client(transport=httpx.MockTransport(route)) as client:
            with self.assertRaisesRegex(RuntimeError, '1100'):
                make_store(client).health()


class LiveStores(unittest.TestCase):
    @unittest.skipUnless(os.getenv('MK_TEST_POSTGRES_URL'), 'requires disposable PostgreSQL')
    def test_postgres(self):
        with patch.dict(os.environ, MK_VECTOR_PROVIDER='pgvector',
                        MK_POSTGRES_URL=os.environ['MK_TEST_POSTGRES_URL']):
            self.exercise()

    @unittest.skipUnless(os.getenv('MK_TEST_MILVUS_URL'), 'requires disposable Milvus')
    def test_milvus(self):
        with patch.dict(os.environ, MK_VECTOR_PROVIDER='milvus', MILVUS_TOKEN='',
                        MILVUS_URL=os.environ['MK_TEST_MILVUS_URL']):
            self.exercise()

    def exercise(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        kb = Knowledge(folder+'/test.db')
        store = make_store(self.enterContext(httpx.Client(timeout=60)))
        self.assertTrue(store.health())
        self.enterContext(patch.dict(os.environ, EMBED_URL='https://unused.invalid', EMBED_MODEL='fixture'))
        def fixed(text):
            return [1.,0.,0.,0.] if 'water' in text or 'rain' in text else [0.,1.,0.,0.]
        embed = self.enterContext(patch.object(Embeddings, 'embed', side_effect=fixed))
        rows = [('A','a','water'), ('B','b','fire')]
        try:
            kb.build(rows)
            old = kb.versions()[0]['name']
            self.assertTrue(store.describe(old))
            self.assertEqual(kb.search('rain')[0]['id'], 'a')
            embed.reset_mock()
            kb.build(rows)
            embed.assert_not_called()
            self.assertEqual(len(kb.versions()), 1)
            with self.assertRaises(ValueError):
                kb.retire(old)
            kb.build([('B','b','fire changed')])
            self.assertEqual([r['id'] for r in kb.search('rain')], ['b'])
            store.delete(old, [1])
            self.assertEqual(store.query(old, fixed('rain'), 2), [2])
            kb.retire(old)
            self.assertEqual(len(kb.versions()), 1)
        finally:
            for row in kb.versions():
                store.retire_version(row['name'])
