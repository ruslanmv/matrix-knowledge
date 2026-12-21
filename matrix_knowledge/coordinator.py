"""One private collaboration space per server, for externally managed workers."""
import hashlib
import secrets
import sqlite3
import time
from contextlib import contextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from pydantic import BaseModel, Field


class Registration(BaseModel):
    sandbox: str = Field(min_length=1,max_length=128)
    ttl: int = Field(default=3600,ge=60,le=86400)


class Text(BaseModel):
    text: str = Field(min_length=1,max_length=8000)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def create_app(kb, admin):
    if len(admin)<32:
        raise ValueError('Set MK_ADMIN_TOKEN to a random secret of at least 32 characters')
    api = FastAPI(title='Matrix Knowledge • agent coordination')

    @contextmanager
    def connect():
        db = sqlite3.connect(str(kb.path)+'.sessions',timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                db.execute('BEGIN IMMEDIATE')
                yield db
        finally:
            db.close()

    with connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS agents(id PRIMARY KEY,sandbox,token,expires);
        CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY,sender,recipient,text,
            stamp DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY,creator,text,worker,
            lease INTEGER DEFAULT 0,result,finished);
        """)

    def manager(authorization:str=Header('')):
        if not secrets.compare_digest(authorization.encode(),('Bearer '+admin).encode()):
            raise HTTPException(401,'Manager token required')

    def worker(authorization:str=Header('')):
        with connect() as db:
            row = db.execute('SELECT id FROM agents WHERE token=? AND expires>?',
                             (digest(authorization),time.time())).fetchone()
            if not row:
                raise HTTPException(401,'Invalid or expired session')
            return row['id']

    @api.post('/sessions',dependencies=[Depends(manager)])
    def register(data:Registration):
        sid, token = secrets.token_hex(12), secrets.token_urlsafe(32)
        expires = int(time.time())+data.ttl
        with connect() as db:
            db.execute('INSERT INTO agents VALUES(?,?,?,?)',
                       (sid,data.sandbox,digest('Bearer '+token),expires))
        return dict(id=sid,token=token,expires=expires)

    @api.delete('/sessions/{sid}',dependencies=[Depends(manager)])
    def revoke(sid:str):
        with connect() as db:
            db.execute('UPDATE agents SET expires=0 WHERE id=?',(sid,))
            db.execute('UPDATE jobs SET lease=0 WHERE worker=? AND result IS NULL',(sid,))
        return {'closed':sid}

    @api.get('/sessions')
    def sessions(me=Depends(worker)):
        with connect() as db:
            return [dict(r) for r in db.execute(
                'SELECT id,sandbox,expires FROM agents WHERE expires>?',(time.time(),))]

    @api.post('/messages/{recipient}')
    def send(recipient:str, data:Text, me=Depends(worker)):
        with connect() as db:
            if not db.execute('SELECT id FROM agents WHERE id=? AND expires>?',
                              (recipient,time.time())).fetchone():
                raise HTTPException(404,'Inactive recipient')
            return {'id':db.execute('INSERT INTO messages(sender,recipient,text) VALUES(?,?,?)',
                                    (me,recipient,data.text)).lastrowid}

    @api.get('/inbox')
    def inbox(after:int=0, me=Depends(worker)):
        with connect() as db:
            return [dict(r) for r in db.execute(
                'SELECT * FROM messages WHERE recipient=? AND id>? ORDER BY id LIMIT 100',(me,after))]

    @api.post('/tasks')
    def submit(data:Text, me=Depends(worker)):
        with connect() as db:
            return {'id':db.execute('INSERT INTO jobs(creator,text) VALUES(?,?)',
                                    (me,data.text)).lastrowid}

    @api.post('/claim')
    def claim(me=Depends(worker)):
        with connect() as db:
            now = time.time()
            row = db.execute("""SELECT id,text,creator FROM jobs WHERE result IS NULL
                             AND lease<=? ORDER BY id LIMIT 1""",(now,)).fetchone()
            if not row:
                return None
            expires = db.execute('SELECT expires FROM agents WHERE id=?',(me,)).fetchone()[0]
            lease = min(now+300,expires)
            db.execute('UPDATE jobs SET worker=?,lease=? WHERE id=?',(me,lease,row['id']))
            return dict(row,lease=lease)

    @api.post('/tasks/{job}/finish')
    def finish(job:int, data:Text, me=Depends(worker)):
        with connect() as db:
            now = time.time()
            updated = db.execute("""UPDATE jobs SET result=?,finished=? WHERE id=?
                AND worker=? AND lease>? AND result IS NULL""",(data.text,now,job,me,now))
            if not updated.rowcount:
                raise HTTPException(409,'No active lease for this session')
        return {'completed':job}

    @api.get('/tasks/{job}')
    def status(job:int, me=Depends(worker)):
        with connect() as db:
            row = db.execute('SELECT * FROM jobs WHERE id=?',(job,)).fetchone()
            if not row:
                raise HTTPException(404)
            return dict(row)

    @api.post('/search')
    def search(data:Text, me=Depends(worker)):
        with connect() as db:
            reports = [dict(r) for r in db.execute("""SELECT id,worker,text,result,finished
                FROM jobs WHERE result IS NOT NULL AND instr(lower(text||' '||result),lower(?))>0
                ORDER BY finished DESC LIMIT 10""",(data.text,))]
        return dict(sources=kb.search(data.text),unverified_reports=reports)

    return api
