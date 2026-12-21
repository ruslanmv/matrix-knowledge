import os
import tempfile
import unittest
from unittest.mock import patch

import httpx
from matrix_knowledge import Knowledge
from matrix_knowledge.sources import pages, repositories


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.kb = Knowledge(tmp.name+'/test.db')
        self.rows = [('first','https://example.org/a','alpha'),('second','https://example.org/b','beta')]
        self.kb.build(self.rows)

    def test_change_and_remove(self):
        self.assertEqual(self.kb.build(self.rows)['unchanged'],2)
        stats = self.kb.build([('first','https://example.org/a','gamma')])
        self.assertEqual(stats,dict(changed=1,removed=1,unchanged=0))
        self.assertFalse(self.kb.search('alpha beta'))
        self.assertEqual(self.kb.search('gamma')[0]['title'],'first')

    def test_rollback(self):
        def bad():
            yield ('first','https://example.org/a','changed')
            raise RuntimeError()
        with self.assertRaises(RuntimeError):
            self.kb.build(bad())
        with self.assertRaises(ValueError):
            self.kb.build([])
        self.assertTrue(self.kb.search('alpha'))

    def test_checks(self):
        cases = [dict(question='alpha',source=s) for s in ('first','second')]
        self.assertEqual([r['passed'] for r in self.kb.check(cases)],[True,False])

    def test_site(self):
        def route(r):
            if r.url.path=='/sitemap.xml':
                return httpx.Response(200,text='<urlset><url><loc>https://site.test/a</loc></url></urlset>')
            return httpx.Response(200,text='<nav>ignore</nav><main>Knowledge</main>')
        with httpx.Client(transport=httpx.MockTransport(route)) as client:
            self.kb.build(pages(client,'https://site.test'))
        self.assertFalse(self.kb.search('ignore'))
        self.assertEqual(self.kb.search('knowledge')[0]['url'],'https://site.test/a')

    def test_public_only(self):
        def route(r):
            return httpx.Response(200,json=[{'private':True},{'private':False,'visibility':'public',
                'size':0,'full_name':'owner/project'}])
        with httpx.Client(transport=httpx.MockTransport(route)) as client:
            self.assertEqual(len(list(repositories(client,'owner'))),1)
