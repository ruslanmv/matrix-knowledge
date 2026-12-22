"""One private collaboration space per server, for externally managed workers."""
import hashlib
import secrets
import sqlite3
import time
from contextlib import contextmanager
from typing import Literal, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from pydantic import BaseModel, Field

from . import __version__


class Registration(BaseModel):
    sandbox: str = Field(min_length=1,max_length=128)
    ttl: int = Field(default=3600,ge=60,le=86400)


class Text(BaseModel):
    text: str = Field(min_length=1,max_length=8000)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def create_app(kb, admin, lease=300, attempts=5):
    """lease is the seconds a claim lasts. attempts is the number of claims before failure."""
    if len(admin)<32:
        raise ValueError('Set MK_ADMIN_TOKEN to a random secret of at least 32 characters')
    if lease<1 or attempts<1:
        raise ValueError('Lease seconds and maximum attempts must be positive')
    api = FastAPI(title='Matrix Knowledge • agent coordination',version=__version__)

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
        db.execute('CREATE TABLE IF NOT EXISTS agents(id PRIMARY KEY,sandbox,token,expires)')
        db.execute("""CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY,sender,recipient,
            text,stamp DEFAULT CURRENT_TIMESTAMP)""")
        db.execute("""CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY,creator,text,worker,
            lease INTEGER DEFAULT 0,result,finished)""")
        # Columns added after 0.2. Existing queues keep their tasks.
        present = {row['name'] for row in db.execute('PRAGMA table_info(jobs)')}
        for column in ('attempts INTEGER DEFAULT 0','error','cancelled INTEGER DEFAULT 0'):
            if column.split()[0] not in present:
                db.execute('ALTER TABLE jobs ADD COLUMN '+column)

    # Each status as SQL over (now, now, attempts), for filtering and for the single-task view.
    STATUS = """CASE WHEN result IS NOT NULL THEN 'done' WHEN cancelled THEN 'cancelled'
        WHEN lease>? THEN 'claimed' WHEN attempts>=? THEN 'failed' ELSE 'pending' END"""
    TASK = f'SELECT id,creator,text,worker,lease,attempts,result,error,finished,{STATUS} status FROM jobs'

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

    def reserve(db, me, now):
        """A lease never outlives the session that holds it."""
        expires = db.execute('SELECT expires FROM agents WHERE id=?',(me,)).fetchone()[0]
        return min(now+lease,expires)

    def held(db, job, me, now, change, values=()):
        """Apply a change only while this session holds an unexpired lease on an open task."""
        updated = db.execute(f"""UPDATE jobs SET {change} WHERE id=? AND worker=? AND lease>?
            AND result IS NULL AND cancelled=0""",(*values,job,me,now))
        if not updated.rowcount:
            raise HTTPException(409,'No active lease for this session')

    @api.get('/health')
    def health():
        return {'status':'ok','version':__version__}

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
            if not db.execute('UPDATE agents SET expires=0 WHERE id=?',(sid,)).rowcount:
                raise HTTPException(404,'Unknown session')
            # The interrupted claim does not count against the task.
            db.execute("""UPDATE jobs SET lease=0,attempts=max(attempts-1,0)
                WHERE worker=? AND lease>? AND result IS NULL""",(sid,time.time()))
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

    @api.get('/tasks')
    def tasks(status:Optional[Literal['pending','claimed','done','failed','cancelled']]=None,
              after:int=0, limit:int=Query(50,ge=1,le=200), me=Depends(worker)):
        with connect() as db:
            rows = db.execute(f"""SELECT * FROM ({TASK}) WHERE id>? AND (? IS NULL OR status=?)
                ORDER BY id LIMIT ?""",(time.time(),attempts,after,status,status,limit))
            return [dict(r) for r in rows]

    @api.post('/claim')
    def claim(me=Depends(worker)):
        with connect() as db:
            now = time.time()
            row = db.execute("""SELECT id,text,creator,attempts FROM jobs WHERE result IS NULL
                AND cancelled=0 AND lease<=? AND attempts<? ORDER BY id LIMIT 1""",
                             (now,attempts)).fetchone()
            if not row:
                return None
            until = reserve(db,me,now)
            db.execute('UPDATE jobs SET worker=?,lease=?,attempts=attempts+1 WHERE id=?',
                       (me,until,row['id']))
            return dict(row,lease=until,attempts=row['attempts']+1)

    @api.post('/tasks/{job}/renew')
    def renew(job:int, me=Depends(worker)):
        with connect() as db:
            now = time.time()
            until = reserve(db,me,now)
            held(db,job,me,now,'lease=?',(until,))
        return {'id':job,'lease':until}

    @api.post('/tasks/{job}/finish')
    def finish(job:int, data:Text, me=Depends(worker)):
        with connect() as db:
            now = time.time()
            held(db,job,me,now,'result=?,finished=?',(data.text,now))
        return {'completed':job}

    @api.post('/tasks/{job}/fail')
    def fail(job:int, data:Text, me=Depends(worker)):
        with connect() as db:
            now = time.time()
            held(db,job,me,now,'lease=0,error=?',(data.text,))
            return dict(db.execute(TASK+' WHERE id=?',(now,attempts,job)).fetchone())

    @api.post('/tasks/{job}/cancel')
    def cancel(job:int, me=Depends(worker)):
        with connect() as db:
            row = db.execute('SELECT creator,result,cancelled FROM jobs WHERE id=?',(job,)).fetchone()
            if not row:
                raise HTTPException(404)
            if row['creator']!=me:
                raise HTTPException(403,'Only the creator can cancel a task')
            if row['result'] is not None or row['cancelled']:
                raise HTTPException(409,'Task already closed')
            db.execute('UPDATE jobs SET cancelled=1,lease=0,finished=? WHERE id=?',(time.time(),job))
        return {'cancelled':job}

    @api.get('/tasks/{job}')
    def status(job:int, me=Depends(worker)):
        with connect() as db:
            row = db.execute(TASK+' WHERE id=?',(time.time(),attempts,job)).fetchone()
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
