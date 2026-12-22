import pathlib
import sqlite3
import tempfile
import unittest
from contextlib import closing

import httpx
from matrix_knowledge import Knowledge, Skip, slices
from matrix_knowledge.sources import pages, repositories


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.kb = Knowledge(tmp.name+'/test.db')
        self.rows = [('first','https://example.org/a','alpha'),('second','https://example.org/b','beta')]
        self.kb.build(self.rows)

    def fresh(self, name='fresh'):
        return Knowledge(f'{self.tmp}/{name}.db')

    def test_change_and_remove(self):
        self.assertEqual(self.kb.build(self.rows)['unchanged'],2)
        stats = self.kb.build([('first','https://example.org/a','gamma')])
        self.assertEqual(stats,dict(changed=1,removed=1,unchanged=0,skipped=0))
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
        for bad in ([],{'question':'alpha'},[{'question':'alpha'}],[{'source':'first'}]):
            with self.assertRaises(ValueError):
                list(self.kb.check(bad))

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

    def test_only_the_changed_document_is_replaced(self):
        kb = self.fresh()
        rows = [(f'd{i}',f'u:{i}',f'body{i} shared\n'*60) for i in range(50)]
        kb.build(rows)
        excerpts = kb.status()['excerpts']
        rows[10] = ('d10','u:10','fresh shared')
        stats = kb.build(rows[:40])
        self.assertEqual(stats,dict(changed=1,unchanged=39,removed=10,skipped=0))
        self.assertFalse(kb.search('body10')+kb.search('body45'))
        self.assertEqual([h['id'] for h in kb.search('fresh')],['u:10'])
        self.assertEqual(len(kb.search('shared',limit=100)),40)
        status = kb.status()
        self.assertEqual(status['documents'],40)
        self.assertEqual(status['excerpts'],(excerpts//50)*39+1)

    def test_upgrade_from_0_2(self):
        path = self.tmp+'/old.db'
        with closing(sqlite3.connect(path)) as db, db:
            # The 0.2 layout. Rows of one document are deliberately not adjacent.
            db.executescript("""
                CREATE TABLE files(id TEXT PRIMARY KEY,digest TEXT);
                CREATE VIRTUAL TABLE chunks USING fts5(id UNINDEXED,title,url UNINDEXED,body);
                INSERT INTO files VALUES('u:a','x'),('u:b','y');
                INSERT INTO chunks VALUES('u:a','A','u:a','apple one'),('u:b','B','u:b','banana'),
                    ('u:a','A','u:a','apple two');
            """)
        kb = Knowledge(path)
        self.assertEqual(len(kb.search('banana')),1)
        kb.build([('A','u:a','cherry'),('B','u:b','banana')])
        self.assertFalse(kb.search('apple'))
        self.assertEqual(len(kb.search('banana')),1)
        self.assertEqual(kb.status()['excerpts'],2)
        with closing(sqlite3.connect(path)) as db:
            self.assertFalse(db.execute('SELECT 1 FROM files WHERE first IS NULL').fetchall())

    def test_folder_is_utf8_with_portable_titles(self):
        root = pathlib.Path(self.tmp,'docs')
        (root/'guide').mkdir(parents=True)
        (root/'guide'/'setup.md').write_bytes('\ufeffcaf\u00e9 \u65e5\u672c\u8a9e setup'.encode())
        (root/'big.md').write_bytes(b'word '*60000)
        (root/'.private.md').write_text('secret')
        kb = self.fresh()
        kb.add('folder',str(root))
        with self.assertLogs('matrix_knowledge','WARNING') as logs:
            stats = kb.sync()
        self.assertEqual(stats,dict(changed=1,unchanged=0,removed=0,skipped=1))
        self.assertIn('big.md',logs.output[0])
        hit = kb.search('caf\u00e9')[0]
        self.assertEqual(hit['title'],'guide/setup.md')
        self.assertEqual(hit['body'],'caf\u00e9 \u65e5\u672c\u8a9e setup')
        self.assertFalse(kb.search('secret'))
        self.assertTrue(kb.remove('folder',str(root)))
        with self.assertRaises(ValueError):
            kb.sync()

    def test_unindexable_document_is_reported(self):
        huge = 'word '*60000
        with self.assertLogs('matrix_knowledge','WARNING') as logs:
            stats = self.kb.build([('first','https://example.org/a',huge),self.rows[1],
                                   ('empty','https://example.org/c','')])
        self.assertEqual(stats,dict(changed=0,unchanged=1,removed=1,skipped=2))
        self.assertIn('larger than 256 KiB',logs.output[0])
        self.assertIn('empty or binary',logs.output[1])

    def test_slices_keep_words_whole(self):
        text = ' '.join(f'word{i}' for i in range(3000))
        parts = list(slices(text))
        self.assertGreater(len(parts),1)
        self.assertTrue(all(len(p)<=2400 for p in parts))
        self.assertEqual(' '.join(parts).split(),text.split())
        self.assertEqual([len(p) for p in slices('x'*5000)],[2400,2400,200])
        kb = self.fresh()
        kb.build([('Doc','u:doc',text)])
        for word in ('word0','word345','word1500','word2999'):
            self.assertTrue(kb.search(word),word)

    def test_temporary_failure_keeps_the_indexed_version(self):
        a,b = 'https://example.org/a','https://example.org/b'
        with self.assertLogs('matrix_knowledge','WARNING'):
            stats = self.kb.build([('first',a,Skip('HTTP 503',keep=True)),self.rows[1]])
        self.assertEqual(stats,dict(changed=0,unchanged=1,removed=0,skipped=1))
        self.assertTrue(self.kb.search('alpha'))
        with self.assertLogs('matrix_knowledge','WARNING'):
            stats = self.kb.build([('first',a,Skip('HTTP 404')),self.rows[1]])
        self.assertEqual(stats,dict(changed=0,unchanged=1,removed=1,skipped=1))
        self.assertFalse(self.kb.search('alpha'))
        with self.assertLogs('matrix_knowledge','WARNING'), self.assertRaises(ValueError):
            self.kb.build([('second',b,Skip('HTTP 503',keep=True))])
        self.assertTrue(self.kb.search('beta'))

    def test_failed_repository_or_long_page_keeps_all_its_documents(self):
        kb = self.fresh()
        repo = 'https://github.com/o/r'
        kb.build([('o/r',repo,'description'),('o/r/a.md',repo+'/blob/main/a.md','apple'),
                  ('o/x/b.md','https://github.com/o/x/blob/main/b.md','banana'),
                  ('Long','https://s.test/p','part one'),('Long','https://s.test/p#part-60000','part two')])
        with self.assertLogs('matrix_knowledge','WARNING'):
            stats = kb.build([('o/r',repo,'description'),('o/r',repo,Skip('timeout',keep=True,tree=True)),
                              ('Long','https://s.test/p',Skip('HTTP 500',keep=True))])
        self.assertEqual(stats,dict(changed=0,unchanged=1,removed=1,skipped=2))
        self.assertTrue(kb.search('apple'))
        self.assertEqual(len(kb.search('part',limit=10)),2)
        self.assertFalse(kb.search('banana'))


if __name__=='__main__':
    unittest.main()
