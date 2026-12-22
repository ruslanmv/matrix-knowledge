import gzip
import io
import os
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import httpx
from matrix_knowledge import Knowledge, Skip
from matrix_knowledge.sources import pages, repositories


def sitemap(*paths, kind='urlset'):
    item = 'sitemap' if kind=='sitemapindex' else 'url'
    return (f'<{kind} xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            +''.join(f'<{item}><loc> https://site.test{p} </loc></{item}>' for p in paths)+f'</{kind}>')


def crawl(route, site='https://site.test', **options):
    with httpx.Client(transport=httpx.MockTransport(route)) as client:
        return list(pages(client,site,**options))


def archive(files):
    data = io.BytesIO()
    with tarfile.open(fileobj=data,mode='w:gz') as tar:
        for name,body in files.items():
            info = tarfile.TarInfo('project-main/'+name)
            info.size = len(body)
            tar.addfile(info,io.BytesIO(body))
    return data.getvalue()


class WebsiteTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.kb = Knowledge(tmp.name+'/test.db')

    def test_one_bad_page_does_not_abort_the_site(self):
        state = {'/down':200,'/gone':200}
        def route(r):
            if r.url.path=='/sitemap.xml':
                return httpx.Response(200,text=sitemap('/a','/down','/gone'))
            return httpx.Response(state.get(r.url.path,200),text='<main>page '+r.url.path[1:]+'</main>')
        with httpx.Client(transport=httpx.MockTransport(route)) as client:
            self.assertEqual(self.kb.build(pages(client,'https://site.test'))['changed'],3)
            state.update({'/down':503,'/gone':404})
            with self.assertLogs('matrix_knowledge','WARNING') as logs:
                stats = self.kb.build(pages(client,'https://site.test'))
        self.assertEqual(stats,dict(changed=0,unchanged=1,removed=1,skipped=2))
        self.assertTrue(self.kb.search('down'))
        self.assertFalse(self.kb.search('gone'))
        self.assertIn('HTTP 503',logs.output[0])
        self.assertIn('keeping the indexed version',logs.output[0])

    def test_title_and_unclosed_tags(self):
        html = ('<html><head><title> Install\n Guide </title><style>p{}</style></head><body>'
                '<nav><ul><li>Home<li>About<main><p>Real <b>content</b><br>here'
                '<svg><title>icon</title></svg><img src="/x.png" alt="diagram"></main>'
                '<footer>legal</body></html>')
        rows = crawl(lambda r: httpx.Response(200,text=html),'https://site.test/install',single=True)
        self.assertEqual(rows,[('Install Guide','https://site.test/install',
                                'Real content here Image alt: diagram')])
        rows = crawl(lambda r: httpx.Response(200,text='<header><nav>menu</header><p>Body text'),
                     'https://site.test/plain',single=True)
        self.assertEqual(rows,[('/plain','https://site.test/plain','Body text')])

    def test_sitemap_index_and_gzip(self):
        def route(r):
            if r.url.path=='/sitemap.xml':
                return httpx.Response(200,text=sitemap('/pages.xml.gz','/sitemap.xml',kind='sitemapindex'))
            if r.url.path=='/pages.xml.gz':
                return httpx.Response(200,content=gzip.compress(sitemap('/a','/b','/a').encode()))
            return httpx.Response(200,text='<main>text</main>')
        self.assertEqual([url for _,url,_ in crawl(route)],['https://site.test/a','https://site.test/b'])

    def test_redirects_stay_on_the_host(self):
        def route(r):
            if r.url.path=='/sitemap.xml':
                return httpx.Response(200,text=sitemap('/moved','/away')
                                      .replace('</urlset>','<url><loc>https://other.test/x</loc></url></urlset>'))
            if r.url.path=='/moved':
                return httpx.Response(301,headers={'location':'/new'})
            if r.url.path=='/away':
                return httpx.Response(302,headers={'location':'https://other.test/away'})
            self.assertEqual(r.url.host,'site.test')
            return httpx.Response(200,text='<main>arrived</main>')
        rows = crawl(route)
        self.assertEqual(rows[0],('/moved','https://site.test/moved','arrived'))
        self.assertEqual(rows[1][2],Skip('HTTP 302'))
        self.assertEqual(rows[2][2],Skip('Outside configured site'))

    def test_download_limit(self):
        rows = crawl(lambda r: httpx.Response(200,content=b'x'*8000001),'https://site.test/big',single=True)
        self.assertEqual(rows,[('/big','https://site.test/big',Skip('Download too large'))])

    def test_network_error_keeps_the_page(self):
        def route(r):
            raise httpx.ConnectTimeout('timed out')
        (_,_,skip), = crawl(route,'https://site.test/slow',single=True)
        self.assertTrue(skip.keep)


class VisionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.kb = Knowledge(tmp.name+'/test.db')
        self.kb.add('page','https://site.test/post')
        self.calls = 0
        self.page = '<main>stable text</main><img src="/a.png"><img src="/missing.png">'
        self.provider = 200
        environment = patch.dict(os.environ,VISION_URL='https://model.test/v1/chat/completions',
                                 VISION_MODEL='vision')
        environment.start()
        self.addCleanup(environment.stop)
        client = httpx.Client
        transport = httpx.MockTransport(self.route)
        clients = patch('httpx.Client',side_effect=lambda **kw:client(transport=transport))
        clients.start()
        self.addCleanup(clients.stop)

    def route(self, req):
        if req.url.host=='model.test':
            self.calls += 1
            wording = {'choices':[{'message':{'content':f'chart, wording {self.calls}'}}]}
            return httpx.Response(self.provider,json=wording)
        if req.url.path=='/a.png':
            return httpx.Response(200,content=b'\x89PNG\r\n\x1a\nmock')
        if req.url.path=='/b.png':
            return httpx.Response(200,content=b'\x89PNG\r\n\x1a\nother')
        if req.url.path=='/missing.png':
            return httpx.Response(404)
        return httpx.Response(200,text=self.page)

    def test_descriptions_are_paid_for_once(self):
        with self.assertLogs('matrix_knowledge','WARNING') as logs:
            self.assertEqual(self.kb.sync()['changed'],1)
        self.assertIn('missing.png',logs.output[0])
        with self.assertLogs('matrix_knowledge','WARNING'):
            self.assertEqual(self.kb.sync(),dict(changed=0,unchanged=1,removed=0,skipped=0))
            self.assertEqual(self.kb.sync()['unchanged'],1)
        self.assertEqual(self.calls,1)
        self.assertEqual(len(self.kb.history('https://site.test/post')),1)
        self.assertIn('wording 1',self.kb.search('chart')[0]['body'])

    def test_provider_failure_keeps_the_page(self):
        with self.assertLogs('matrix_knowledge','WARNING'):
            self.kb.sync()
        self.page = '<main>edited text</main><img src="/b.png">'
        self.provider = 500
        with self.assertLogs('matrix_knowledge','WARNING') as logs, self.assertRaises(ValueError):
            self.kb.sync()
        self.assertIn('vision provider failed',logs.output[0])
        self.assertTrue(self.kb.search('stable'))


class GitHubTest(unittest.TestCase):
    files = {'README.md':b'# Project\nintro','src/app.py':b'print(1)','node_modules/x.js':b'x',
             'logo.png':b'\x89PNG','docs/big.md':b'word '*60000,'LICENSE':b'text'}

    def route(self, req):
        self.requests.append(str(req.url))
        repo = lambda name,**extra: dict(private=False,visibility='public',size=1,
                                         default_branch='main',full_name=name,**extra)
        if req.url.host=='codeload.github.com':
            if '/owner/broken/' in req.url.path:
                return httpx.Response(500)
            return httpx.Response(200,content=archive(self.files))
        if req.url.path=='/users/owner/repos':
            return httpx.Response(200,json=[repo('owner/project',description='A tool'),
                                            repo('owner/copy',fork=True),repo('owner/broken')])
        if req.url.path=='/repos/owner/copy':
            return httpx.Response(200,json=repo('owner/copy',fork=True))
        return httpx.Response(404)

    def collect(self, value):
        self.requests = []
        with httpx.Client(transport=httpx.MockTransport(self.route)) as client:
            return list(repositories(client,value))

    def test_owner(self):
        rows = self.collect('owner')
        base = 'https://github.com/owner/project'
        self.assertEqual(rows[:4],[
            ('owner/project',base,'A tool'),
            ('owner/project/README.md',base+'/blob/main/README.md','# Project\nintro'),
            ('owner/project/src/app.py',base+'/blob/main/src/app.py','print(1)'),
            ('owner/project/docs/big.md',base+'/blob/main/docs/big.md',Skip('larger than 256 KiB'))])
        self.assertEqual(rows[4],('owner/broken','https://github.com/owner/broken','owner/broken'))
        self.assertEqual(rows[5][:2],('owner/broken','https://github.com/owner/broken'))
        self.assertTrue(rows[5][2].keep and rows[5][2].tree)
        self.assertEqual(len(rows),6)
        self.assertFalse([r for r in self.requests if 'copy' in r])

    def test_single_repository(self):
        rows = self.collect('owner/copy')
        self.assertEqual(rows[0][0],'owner/copy')
        self.assertEqual(len(rows),4)
        self.assertEqual(self.requests[0],'https://api.github.com/repos/owner/copy')
        for bad in ('owner/../x','a/b/c','bad name','owner/..'):
            with self.assertRaises((ValueError,httpx.HTTPError)):
                self.collect(bad)
            self.assertFalse([r for r in self.requests if '..' in r])


if __name__=='__main__':
    unittest.main()
