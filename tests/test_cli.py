import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from matrix_knowledge import Knowledge, __version__
from matrix_knowledge.__main__ import main

REPO = pathlib.Path(__file__).resolve().parent.parent


class CliTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = pathlib.Path(tmp.name)
        environment = patch.dict(os.environ,MATRIX_KNOWLEDGE_HOME=tmp.name)
        environment.start()
        self.addCleanup(environment.stop)
        for name in ('QDRANT_URL','MK_ADMIN_TOKEN'):
            os.environ.pop(name,None)

    def run_cli(self,*argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = main([str(a) for a in argv])
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def ok(self,*argv):
        code, out, err = self.run_cli(*argv)
        self.assertEqual(code,0,err)
        return out

    def test_quick_start(self):
        self.ok('create','demo')
        self.ok('add','demo','folder',REPO/'examples')
        self.assertEqual(json.loads(self.ok('build','demo'))['changed'],3)
        self.assertEqual(json.loads(self.ok('sync','demo','--strict'))['unchanged'],3)
        hits = json.loads(self.ok('search','demo','How do I install Matrix CLI?','--limit',1))
        self.assertEqual([h['title'] for h in hits],['install.md'])
        self.ok('check','demo',REPO/'examples'/'questions.json')
        cases = self.home/'cases.json'
        cases.write_text('\ufeff[{"question":"install","source":"search.md","top":1}]',encoding='utf-8')
        code, out, _ = self.run_cli('check','demo',cases)
        self.assertEqual((code,json.loads(out)[0]['passed']),(1,False))

    def test_manage_collections_and_sources(self):
        docs = self.home/'docs'
        docs.mkdir()
        (docs/'a.md').write_text('alpha')
        self.ok('create','one')
        self.ok('create','two')
        self.assertEqual(json.loads(self.ok('list')),['one','two'])
        self.ok('add','one','folder',docs)
        self.ok('add','one','github','owner/repo')
        status = json.loads(self.ok('status','one'))
        self.assertEqual([s['kind'] for s in status['sources']],['folder','github'])
        self.assertEqual(status['documents'],0)
        self.ok('remove','one','github','owner/repo')
        self.assertEqual(self.run_cli('remove','one','github','owner/repo')[0],2)
        self.ok('sync','one')
        self.assertEqual(json.loads(self.ok('status','one'))['documents'],1)
        self.assertEqual(self.run_cli('delete','one')[0],2)
        self.ok('delete','one','--yes')
        self.assertEqual(json.loads(self.ok('list')),['two'])
        self.assertFalse([p.name for p in self.home.iterdir() if p.name.startswith('one')])

    def test_errors_are_one_line(self):
        self.ok('create','demo')
        for argv in (('add','demo','folder',self.home/'missing'),
                     ('check','demo',self.home/'missing.json'),
                     ('sync','demo'),
                     ('serve','demo')):
            code, out, err = self.run_cli(*argv)
            self.assertEqual(code,2,argv)
            self.assertTrue(err.startswith('matrix-knowledge: error: '),err)
            self.assertNotIn('Traceback',err)
            self.assertEqual(len(err.strip().splitlines()),1,err)
        self.assertIn('Traceback',self.run_cli('--debug','sync','demo')[2])
        self.assertEqual(self.run_cli('search','nothere','x')[0],2)
        self.assertEqual(self.run_cli('search','bad/name','x')[0],2)
        self.assertEqual(self.run_cli('search','demo','x','--limit',0)[0],2)
        with patch.dict(os.environ,QDRANT_URL='http://127.0.0.1:9'):
            os.environ.pop('EMBED_MODEL',None)
            code, _, err = self.run_cli('search','demo','x')
            self.assertEqual(code,2)
            self.assertIn('EMBED_MODEL',err)

    def test_strict_sync_reports_skipped_documents(self):
        docs = self.home/'docs'
        docs.mkdir()
        (docs/'a.md').write_text('alpha')
        (docs/'big.md').write_bytes(b'word '*60000)
        self.ok('create','demo')
        self.ok('add','demo','folder',docs)
        with self.assertLogs('matrix_knowledge','WARNING'):
            self.assertEqual(json.loads(self.ok('sync','demo'))['skipped'],1)
            self.assertEqual(self.run_cli('sync','demo','--strict')[0],1)

    def test_version(self):
        code, out, _ = self.run_cli('--version')
        self.assertEqual((code,out.strip()),(0,'matrix-knowledge '+__version__))

    def test_output_is_utf8_when_piped(self):
        Knowledge(self.home/'demo.db').build([('Doc','u:doc','setup \u65e5\u672c\u8a9e guide')])
        environment = dict(os.environ,PYTHONPATH=str(REPO))
        for name in ('PYTHONIOENCODING','PYTHONUTF8'):
            environment.pop(name,None)
        done = subprocess.run([sys.executable,'-m','matrix_knowledge','search','demo','setup'],
                              env=environment,capture_output=True,cwd=self.home)
        self.assertEqual(done.returncode,0,done.stderr)
        self.assertIn('\u65e5\u672c\u8a9e',done.stdout.decode('utf-8'))


if __name__=='__main__':
    unittest.main()
