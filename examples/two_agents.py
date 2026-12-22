"""Supervisor demo. Pass only each short-lived token to its respective worker."""
import os
import time
import httpx

base = os.getenv('MK_SERVER','http://127.0.0.1:8765')
admin = {'Authorization':'Bearer '+os.environ['MK_ADMIN_TOKEN']}

for _ in range(40):
    try:
        httpx.get(base+'/health',timeout=5,trust_env=base!='http://127.0.0.1:8765').raise_for_status()
        break
    except httpx.HTTPError:
        time.sleep(0.5)
else:
    raise SystemExit('No coordinator at '+base+'. Start it with: matrix-knowledge serve demo')


def call(path, auth, data=None, method='POST'):
    response = httpx.request(method,base+path,headers=auth,json=data,timeout=60,
                             trust_env=base!='http://127.0.0.1:8765')
    response.raise_for_status()
    return response.json()


sessions = []
def register(name):
    session = call('/sessions',admin,{'sandbox':name})
    sessions.append(session['id'])
    return session['id'],{'Authorization':'Bearer '+session['token']}


try:
    planner, first = register('planner')
    reviewer, second = register('reviewer')
    job = call('/tasks',first,{'text':'Find the Matrix CLI installation source'})
    task = call('/claim',second)
    if not task or task['id']!=job['id']:
        raise RuntimeError('Run the demo on an empty queue')
    sources = call('/search',second,{'text':'Install Matrix CLI'})['sources']
    if not sources:
        raise RuntimeError('Build the demo collection first')
    call('/tasks/'+str(job['id'])+'/finish',second,{'text':'Installation source '+sources[0]['url']})
    call('/messages/'+planner,second,{'text':'Review complete'})
    print(call('/inbox',first,method='GET'))
    print(call('/tasks/'+str(job['id']),first,method='GET'))
finally:
    for sid in sessions:
        call('/sessions/'+sid,admin,method='DELETE')
