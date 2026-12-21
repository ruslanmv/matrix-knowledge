import os
import tempfile
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from matrix_knowledge.coordinator import create_app
from matrix_knowledge import Knowledge


class AgentTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.kb = Knowledge(tmp.name+'/example.db')
        self.client = self.enterContext(TestClient(create_app(self.kb,'x'*32)))
        self.admin = {'Authorization':'Bearer '+'x'*32}

    def session(self,name):
        response = self.client.post('/sessions',json={'sandbox':name},headers=self.admin).json()
        return response['id'],{'Authorization':'Bearer '+response['token']}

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
        self.assertEqual(c.post('/claim',headers=bob).json()['id'],1)

    def test_lease_timeout(self):
        c = self.client
        _,alice = self.session('first')
        _,bob = self.session('second')
        c.post('/tasks',headers=bob,json={'text':'check docs'})
        c.post('/claim',headers=alice)
        import time
        with patch('time.time',return_value=time.time()+301):
            self.assertEqual(c.post('/claim',headers=bob).json()['id'],1)
