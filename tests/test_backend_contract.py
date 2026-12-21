"""Offline publication checks and an opt-in real Qdrant integration test."""
import os
import sqlite3
import tempfile
import time
import unittest
import uuid
from contextlib import closing
from unittest.mock import patch

import httpx

from matrix_knowledge import Knowledge
from matrix_knowledge.backends import QdrantStore
from matrix_knowledge.providers import Embeddings


class Publication(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.kb = Knowledge(folder.name + '/test.db')
        self.enterContext(patch.dict(os.environ, QDRANT_URL='https://q.test',
                                     EMBED_URL='https://embed.test', EMBED_MODEL='fixture'))
        self.enterContext(patch.object(QdrantStore, 'create_version'))
        self.retire = self.enterContext(patch.object(QdrantStore, 'retire_version'))
        self.upsert = self.enterContext(patch.object(QdrantStore, 'upsert'))
        self.embed = self.enterContext(patch.object(Embeddings, 'embed', return_value=[1., 0.]))
        self.enterContext(patch('httpx.Client', autospec=True))
        self.kb.build([('Page', 'url', 'old'), ('Gone', 'removed', 'obsolete')])

    def active(self):
        with closing(sqlite3.connect(self.kb.path)) as db:
            return db.execute('SELECT name FROM vector_state').fetchone()[0]

    def test_noop_force_and_retirement(self):
        rows = [('Page', 'url', 'old'), ('Gone', 'removed', 'obsolete')]
        old = self.active()
        self.embed.reset_mock()
        self.kb.build(rows)
        self.embed.assert_not_called()
        self.kb.build(rows, force=True)
        self.assertNotEqual(old, self.active())
        self.assertEqual(self.embed.call_count, 2)
        with self.assertRaises(ValueError):
            self.kb.retire(self.active())
        with patch.dict(os.environ, QDRANT_URL='https://other.test'):
            with self.assertRaises(ValueError):
                self.kb.retire(old)
        self.retire.assert_not_called()
        self.kb.retire(old)
        self.retire.assert_called_once_with(old)
        self.assertEqual(len(self.kb.versions()), 1)

    def test_provider_and_revision_change(self):
        self.embed.reset_mock()
        with patch.dict(os.environ, MK_VECTOR_PROVIDER='neon',
                        MK_POSTGRES_URL='postgresql://user:pw@db.test/db'):
            with self.assertRaisesRegex(ValueError, 'backend'):
                self.kb.search('old')
        with patch.dict(os.environ, EMBED_REVISION='new'):
            with self.assertRaisesRegex(ValueError, 'revision'):
                self.kb.search('old')
        self.embed.assert_not_called()

    def test_timeout_preserves_previous_snapshot(self):
        previous = self.active()
        self.upsert.side_effect = httpx.ReadTimeout('fixture')
        with self.assertRaises(httpx.ReadTimeout):
            self.kb.build([('Page', 'url', 'changed')])
        self.retire.assert_called_once()
        self.assertNotEqual(self.retire.call_args.args[0], previous)
        self.assertEqual(self.active(), previous)
        self.assertTrue(self.kb.lexical('old'))
        self.assertTrue(self.kb.lexical('obsolete'))
        self.assertEqual(len(self.kb.history('url')), 1)

    def test_wrong_model_rejected_before_embedding(self):
        self.embed.reset_mock()
        with patch.dict(os.environ, EMBED_MODEL='different'):
            with self.assertRaisesRegex(ValueError, 'model'):
                self.kb.search('old')
        self.embed.assert_not_called()

    def test_mixed_dimensions_roll_back(self):
        previous = self.active()
        self.embed.side_effect = [[1., 0.], [1., 0., 0.]]
        with self.assertRaisesRegex(ValueError, 'dimension'):
            self.kb.build([('Page', 'url', 'changed'), ('New', 'new', 'new')])
        self.assertEqual(self.active(), previous)


@unittest.skipUnless(os.getenv('MK_TEST_QDRANT_URL'), 'requires disposable Qdrant')
class LiveQdrant(unittest.TestCase):
    def test_store_and_hybrid_publication(self):
        self.enterContext(patch.dict(os.environ, QDRANT_URL=os.environ['MK_TEST_QDRANT_URL'],
                                     QDRANT_API_KEY='', EMBED_URL='https://unused.invalid',
                                     EMBED_MODEL='fixed'))
        store = QdrantStore(self.enterContext(httpx.Client(timeout=5)))
        for _ in range(30):
            try:
                if store.health():
                    break
            except httpx.TransportError:
                pass
            time.sleep(1)
        self.assertTrue(store.health())
        name = 'test_' + uuid.uuid4().hex
        store.create_version(name, 2)
        self.addCleanup(store.retire_version, name)
        store.upsert(name, [dict(id=1, vector=[1., 0.]), dict(id=2, vector=[0., 1.])])
        self.assertEqual(store.query(name, [0., 1.], 1), [2])
        self.assertEqual(store.describe(name)['config']['params']['vectors']['size'], 2)
        store.delete(name, [2])
        self.assertEqual(store.query(name, [0., 1.], 2), [1])

        tmp = self.enterContext(tempfile.TemporaryDirectory())
        kb = Knowledge(tmp + '/index.db')
        def fixed(text):
            return [1., 0.] if 'water' in text or 'rain' in text else [0., 1.]

        with patch.object(Embeddings, 'embed', side_effect=fixed):
            for rows in ([('A','a','water'), ('B','b','fire')], [('A','a','water changed')]):
                kb.build(rows)
                with closing(sqlite3.connect(kb.path)) as db:
                    active = db.execute('SELECT name FROM vector_state').fetchone()[0]
                self.addCleanup(store.retire_version, active)
                self.assertEqual(kb.search('rain')[0]['id'], 'a')
            self.assertEqual([r['body'] for r in kb.search('rain')], ['water changed'])
            self.assertFalse(kb.lexical('fire'))
