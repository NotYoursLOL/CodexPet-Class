"""Local, read-only activity sources. Never promotes a catalogue timestamp to progress."""
import argparse
import json
import os
import sqlite3
import time
import uuid
from pathlib import Path

HOME=Path(__file__).resolve().parent
DATA=HOME/'timing'

def report(key,label,done,total,status='active',base=DATA):
    """Publish a measured work count. A short lease prevents abandoned work appearing busy."""
    if not key or not isinstance(label,str) or not label.strip() or len(label)>60:raise ValueError('需要简短的进度说明')
    if type(done)!=int or type(total)!=int or not 0<=done<=total or not 0<total<=10000:raise ValueError('进度数量无效')
    if status not in ('active','complete','paused','failed') or (status=='complete' and done!=total):raise ValueError('进度状态无效')
    import hashlib
    code=hashlib.sha256(key.encode()).hexdigest()[:24]
    folder=base/'reports'
    folder.mkdir(parents=True,exist_ok=True)
    dest=folder/(code+'.json')
    now=time.time()
    start=now
    try:
        old=json.loads(dest.read_text('utf8'))
        if old['status']=='active' and now-old['at']<600 and done>=old['done']:start=old['start']
    except (OSError,ValueError,KeyError):pass
    save(dest,dict(id='job-'+code,title=label.strip(),done=done,total=total,status=status,start=start,at=now))

def save(path,data):
    temp=path.with_suffix('.'+uuid.uuid4().hex+'.tmp')
    try:
        temp.write_text(json.dumps(data,ensure_ascii=False),'utf8')
        os.replace(temp,path)
    finally:temp.unlink(missing_ok=True)

def activity(root,now):
    path=root/'sqlite'/'codex.db'
    if not path.is_file():return []
    db=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=.15)
    try:
        db.execute('pragma query_only=on')
        db.execute('pragma cache_size=-384')
        active={}
        try:
            active=dict(db.execute('select thread_id,max(observed_at_ms)/1000.0 from active_chat_turns where observed_at_ms>? group by thread_id order by 2 desc limit 8',((now-900)*1000,)))
        except sqlite3.Error:pass
        result=[]
        try:
            fields={r[1] for r in db.execute('pragma table_info(local_thread_catalog)')}
            # active_chat_turns also contains local Codex threads, tracked via their rollouts.
            if active and 'source_kind' in fields:
                placeholders=','.join('?' for _ in active)
                local=db.execute(f"SELECT thread_id FROM local_thread_catalog WHERE thread_id IN ({placeholders}) AND source_kind='vscode'",tuple(active))
                for tid, in local:
                    active.pop(tid,None)
            status='chatgpt_async_status' if 'chatgpt_async_status' in fields else 'null'
            sql='select thread_id,substr(display_title,1,60),source_updated_at,'+status+" from local_thread_catalog where source_kind='chatgpt' and source_updated_at>? order by "+("case when chatgpt_async_status in (3,'3','running','in_progress','streaming') then 0 else 1 end," if status!='null' else "")+"source_updated_at desc limit 24"
            for tid,title,stamp,flag in db.execute(sql,(now-86400,)):
                if not tid or not isinstance(stamp,(int,float)) or stamp>now+30:continue
                flag=str(flag).replace('_','').lower()
                at=active.pop(tid,None)
                # A live desktop chat has numeric status 3, cleared on completion.
                if at is not None or (flag in ('3','inprogress','running','streaming','processing') and stamp>=now-7200):
                    state='active'
                elif flag in ('completed','finished','succeeded'):state='complete'
                elif flag in ('failed','error','cancelled','interrupted'):state='failed'
                else:state='recent'
                result.append(dict(id=tid,title=title or '云端会话',status=state,at=at or stamp,start=at or stamp,done=0,total=0))
        except sqlite3.Error:pass
        result.extend(dict(id=tid,title='云端会话',status='active',at=at,start=at,done=0,total=0) for tid,at in active.items())
        return result
    finally:db.close()

def estimate_remaining(db,item,now):
    """Reuse eligible historical rounds, conditional on still running at this age."""
    elapsed=max(0,now-item['start'])
    if item['total']>0 and 0<item['done']<item['total'] and item['at']>item['start']:
        from task_progress import remaining_in_step
        pace=(item['at']-item['start'])/item['done']
        current=remaining_in_step(pace,max(0,now-item['at']),1,[])
        return current + pace*(item['total']-item['done']-1)
    if db is None:return None
    from timing_model import forecast
    task=dict(start=item['start'],waited=0,phase='start',marks={'start':0},project='',session=item.get('id'),trigger='cloud_chat')
    pred=forecast(db,task,now)
    if pred:
        item.update(samples=pred[3],low=pred[0],high=pred[2])
        return pred[1]

def snapshot(root,now,base=DATA,ledger=None,monitor=None):
    rows=[]
    try:rows=activity(root,now)
    except (OSError,sqlite3.Error):pass
    if monitor is not None:
        import desktop_turns
        try:desktop_turns.merge(rows,root,now,monitor,ledger)
        except (sqlite3.Error,OSError):
            import logging
            logging.exception('Could not update turn ledger')
            desktop_turns.merge(rows,root,now,monitor,None)
    for path in (base/'reports').glob('*.json'):
        try:
            if not now-600<=path.stat().st_mtime<=now+30 or path.stat().st_size>2048:continue
            item=json.loads(path.read_text('utf8'))
            if not isinstance(item,dict) or not isinstance(item.get('at'),(float,int)):continue
            if now-item['at']<=(600 if item.get('status')=='active' else 90):rows.append(item)
        except (OSError,ValueError):pass
    previous={}
    path=base/'activity.json'
    try:
        if 0<=now-path.stat().st_mtime<40:
            previous={x['id']:x for x in json.loads(path.read_text('utf8')) if x.get('status')=='active'}
    except (ValueError,TypeError,OSError,KeyError,AttributeError):pass
    for item in rows:
        if item['status']!='active':continue
        old=previous.get(item['id'])
        if not item['total']:
            if old and 'work' not in item and 0<=now-old['start']<7200:
                item['start']=min(item['start'],old['start'])
            item['at']=now
        if (old and not item['total'] and old.get('start')==item['start'] and old.get('work')==item.get('work')
                and old.get('eta',0)>now+1 and 0<=now-old.get('estimated',0)<30):
            item.update({k:old[k] for k in ('samples','low','high','eta','estimated') if k in old})
            continue
        try:seconds=estimate_remaining(ledger,item,now)
        except sqlite3.Error:seconds=None
        if seconds and seconds>0:
            item['eta']=now+seconds
            item['estimated']=now
            if monitor is not None and ledger is not None:
                try:desktop_turns.log_estimate(ledger,item,now)
                except sqlite3.Error:pass
    rows.sort(key=lambda x:(x['status']=='active',x.get('total',0)>0,x['at']),reverse=True)
    save(base/'activity.json',rows[:12])

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('label');ap.add_argument('done',type=int);ap.add_argument('total',type=int)
    ap.add_argument('--status',default='active');ap.add_argument('--job')
    a=ap.parse_args()
    report(a.job or os.environ.get('CODEX_THREAD_ID') or 'local',a.label,a.done,a.total,a.status)
