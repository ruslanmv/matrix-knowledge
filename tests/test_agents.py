import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from unittest.mock import patch
from fastapi.testclient import TestClient
from matrix_knowledge.coordinator import create_app
from matrix_knowledge import Knowledge, __version__


class AgentTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.kb = Knowledge(tmp.name+'/example.db')
        self.admin = {'Authorization':'Bearer '+'x'*32}
        self.client = self.serve()

    def serve(self, **options):
        return self.enterContext(TestClient(create_app(self.kb,'x'*32,**options)))

    def session(self,name,client=None,**options):
        response = (client or self.client).post('/sessions',json={'sandbox':name,**options},
                                                headers=self.admin).json()
        return response['id'],{'Authorization':'Bearer '+response['token']}

    def later(self, seconds):
        return patch('time.time',return_value=time.time()+seconds)

    def test_collaboration(self):
        c = self.client
        self.assertEqual(c.get('/inbox').status_code,401)
        a,alice = self.session('reader')
        b,bob = self.session('reviewer')
        self.assertEqual(c.post('/sessions',headers=bob,json={'sandbox':'x'}).status_code,401)
        c.post('/messages/'+b,headers=alice,json={'text':'please review'}).raise_for_status()
        self.assertFalse(c.get('/inbox',headers=alice).json())
        self.assertEqual(c.get('/inbox',headers=bob).json()[0]['sender'],a)
        c.post('/tasks',headers=alice,json={'text':'verify caption'}).raise_for_status()
        self.assertEqual(c.post('/claim',headers=bob).json()['id'],1)
        self.assertIsNone(c.post('/claim',headers=alice).json())
        path = '/tasks/1/finish'
        data = {'text':'verified diagram'}
        self.assertEqual(c.post(path,headers=alice,json=data).status_code,409)
        c.post(path,headers=bob,json=data).raise_for_status()
        self.assertEqual(c.post(path,headers=bob,json=data).status_code,409)
        _,later = self.session('new session')
        r = c.post('/search',headers=later,json={'text':'diagram'}).json()
        self.assertEqual(r['unverified_reports'][0]['worker'],b)
        self.assertFalse(r['sources'])

    def test_reassign(self):
        c = self.client
        a,alice = self.session('first')
        _,bob = self.session('second')
        c.post('/tasks',headers=bob,json={'text':'check docs'})
        c.post('/claim',headers=alice)
        c.delete('/sessions/'+a,headers=self.admin).raise_for_status()
        self.assertEqual(c.get('/inbox',headers=alice).status_code,401)
        claimed = c.post('/claim',headers=bob).json()
        # The revoked claim is not counted against the task.
        self.assertEqual((claimed['id'],claimed['attempts']),(1,1))
        self.assertEqual(c.delete('/sessions/unknown',headers=self.admin).status_code,404)

    def test_lease_timeout(self):
        c = self.client
        _,alice = self.session('first')
        _,bob = self.session('second')
        c.post('/tasks',headers=bob,json={'text':'check docs'})
        c.post('/claim',headers=alice)
        with self.later(301):
            self.assertEqual(c.post('/claim',headers=bob).json()['id'],1)

    def test_long_task_renews_its_lease(self):
        c = self.client
        _,alice = self.session('worker')
        _,bob = self.session('other')
        c.post('/tasks',headers=alice,json={'text':'a job that takes ten minutes'})
        c.post('/claim',headers=alice)
        for minutes in (4,8):
            with self.later(minutes*60):
                self.assertEqual(c.post('/tasks/1/renew',headers=bob).status_code,409)
                c.post('/tasks/1/renew',headers=alice).raise_for_status()
                self.assertIsNone(c.post('/claim',headers=bob).json())
        with self.later(600):
            c.post('/tasks/1/finish',headers=alice,json={'text':'done'}).raise_for_status()
            self.assertEqual(c.post('/tasks/1/renew',headers=alice).status_code,409)
            task = c.get('/tasks/1',headers=bob).json()
        self.assertEqual((task['status'],task['attempts'],task['result']),('done',1,'done'))

    def test_lease_ends_with_the_session(self):
        c = self.client
        _,brief = self.session('brief',ttl=60)
        _,bob = self.session('other')
        c.post('/tasks',headers=bob,json={'text':'job'})
        self.assertLessEqual(c.post('/claim',headers=brief).json()['lease'],time.time()+60)
        with self.later(61):
            self.assertEqual(c.get('/inbox',headers=brief).status_code,401)
            self.assertEqual(c.post('/claim',headers=bob).json()['attempts'],2)

    def test_task_fails_after_repeated_timeouts(self):
        c = self.serve(lease=30,attempts=2)
        _,alice = self.session('worker',c)
        c.post('/tasks',headers=alice,json={'text':'never finishes'})
        for attempt in (1,2):
            with self.later(attempt*100):
                self.assertEqual(c.post('/claim',headers=alice).json()['attempts'],attempt)
                self.assertEqual(c.get('/tasks/1',headers=alice).json()['status'],'claimed')
            with self.later(attempt*100+31):
                late = c.post('/tasks/1/finish',headers=alice,json={'text':'late'})
                self.assertEqual(late.status_code,409)
        with self.later(1000):
            self.assertIsNone(c.post('/claim',headers=alice).json())
            self.assertEqual(c.get('/tasks/1',headers=alice).json()['status'],'failed')
            self.assertEqual([t['id'] for t in c.get('/tasks?status=failed',headers=alice).json()],[1])
            self.assertFalse(c.get('/tasks?status=pending',headers=alice).json())

    def test_fail_cancel_and_list(self):
        c = self.client
        _,alice = self.session('creator')
        _,bob = self.session('worker')
        for text in ('one','two','three'):
            c.post('/tasks',headers=alice,json={'text':text})
        c.post('/claim',headers=bob)
        self.assertEqual(c.post('/tasks/1/fail',headers=alice,json={'text':'x'}).status_code,409)
        released = c.post('/tasks/1/fail',headers=bob,json={'text':'missing input'}).json()
        self.assertEqual((released['status'],released['error']),('pending','missing input'))
        self.assertEqual(c.post('/tasks/2/cancel',headers=bob).status_code,403)
        c.post('/tasks/2/cancel',headers=alice).raise_for_status()
        self.assertEqual(c.post('/tasks/2/cancel',headers=alice).status_code,409)
        self.assertEqual(c.post('/tasks/9/cancel',headers=alice).status_code,404)
        self.assertEqual(c.post('/claim',headers=bob).json()['id'],1)
        self.assertEqual(c.post('/claim',headers=bob).json()['id'],3)
        c.post('/tasks/3/finish',headers=bob,json={'text':'ok'}).raise_for_status()
        listing = c.get('/tasks',headers=alice).json()
        self.assertEqual([t['status'] for t in listing],['claimed','cancelled','done'])
        self.assertEqual(len(c.get('/tasks?after=1&limit=1',headers=alice).json()),1)
        self.assertEqual(c.get('/tasks?status=unknown',headers=alice).status_code,422)
        self.assertEqual(c.get('/tasks').status_code,401)

    def test_health_needs_no_token(self):
        self.assertEqual(self.client.get('/health').json(),{'status':'ok','version':__version__})

    def test_upgrade_from_0_2(self):
        kb = Knowledge(str(self.kb.path)+'.old')
        with closing(sqlite3.connect(str(kb.path)+'.sessions')) as db, db:
            db.executescript("""CREATE TABLE jobs(id INTEGER PRIMARY KEY,creator,text,worker,
                lease INTEGER DEFAULT 0,result,finished);
                INSERT INTO jobs(creator,text) VALUES('gone','queued before the upgrade');""")
        c = self.enterContext(TestClient(create_app(kb,'x'*32)))
        _,alice = self.session('worker',c)
        self.assertEqual(c.post('/claim',headers=alice).json()['text'],'queued before the upgrade')
        self.enterContext(TestClient(create_app(kb,'x'*32)))

    def test_configuration(self):
        for options in (dict(lease=0),dict(attempts=0)):
            with self.assertRaises(ValueError):
                create_app(self.kb,'x'*32,**options)
        with self.assertRaises(ValueError):
            create_app(self.kb,'short')


if __name__=='__main__':
    unittest.main()
