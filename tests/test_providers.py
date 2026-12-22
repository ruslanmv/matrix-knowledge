import os
import tempfile
import unittest
from unittest.mock import patch
import httpx
from matrix_knowledge import Knowledge
from matrix_knowledge.sources import pages


class ProviderTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.kb = Knowledge(tmp.name+'/test.db')

    def test_history(self):
        self.kb.build([('Doc','url','first')])
        self.kb.build([('Doc','url','second')])
        self.kb.build([('Other','new','another')])
        self.assertEqual([r['body'] for r in self.kb.history('url')],[None,'second','first'])
        self.assertFalse(self.kb.search('second'))

    @patch.dict(os.environ,VISION_URL='https://model.test/v1/chat/completions',
                VISION_MODEL='vision',OLLABRIDGE_API_KEY='model-secret')
    def test_vision(self):
        def route(req):
            if req.url.host=='model.test':
                self.assertEqual(req.headers['authorization'],'Bearer model-secret')
                self.assertIn(b'data:image/png;base64,',req.content)
                return httpx.Response(200,json={'choices':[{'message':{'content':'volcano diagram'}}]})
            self.assertEqual(req.url.host,'site.test')
            self.assertNotIn('authorization',req.headers)
            if req.url.path=='/a.png':
                return httpx.Response(200,content=b'\x89PNG\r\n\x1a\nmock')
            return httpx.Response(200,text='<img src="/a.png" alt="mountain"><img src="https://other.test/x">')
        with httpx.Client(transport=httpx.MockTransport(route)) as client:
            self.kb.build(pages(client,'https://site.test/post',single=True))
        self.assertIn('mountain',self.kb.search('volcano')[0]['body'])

    @patch.dict(os.environ,QDRANT_URL='https://q.test',QDRANT_API_KEY='secret',
                EMBED_URL='https://model.test/ollama/api/embeddings',EMBED_MODEL='test')
    def test_vector_search_and_rollback(self):
        points = []
        def route(req):
            if req.url.host=='model.test':
                self.assertNotIn('api-key',req.headers)
                self.assertIn(b'"prompt"',req.content)
                return httpx.Response(200,json={'embedding':[1.,0.]})
            self.assertEqual(req.headers['api-key'],'secret')
            if req.url.path.endswith('/points/query'):
                return httpx.Response(200,json={'result':{'points':points}})
            if req.url.path.endswith('/points'):
                import json
                points.extend(json.loads(req.content)['points'])
            return httpx.Response(200,json={'result':True})
        transport = httpx.MockTransport(route)
        client = httpx.Client
        with patch('httpx.Client',side_effect=lambda **kw:client(transport=transport)):
            self.kb.build([('Weather','url','rainfall')])
            self.assertEqual(self.kb.search('precipitation')[0]['body'],'rainfall')
            with patch('matrix_knowledge.Vectors.publish',side_effect=RuntimeError):
                with self.assertRaises(RuntimeError):
                    self.kb.build([('Weather','url','changed')])
            self.assertEqual(self.kb.search('weather')[0]['body'],'rainfall')

    @patch.dict(os.environ,QDRANT_URL='https://q.test')
    def test_incomplete_vector_settings_are_explained(self):
        for name in ('EMBED_URL','EMBED_MODEL'):
            os.environ.pop(name,None)
        with self.assertRaisesRegex(ValueError,'EMBED_URL and EMBED_MODEL'):
            self.kb.search('rainfall')
