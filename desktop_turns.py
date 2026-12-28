"""Local Work Mode lifecycle reader. Keep only timings and routing IDs, never log bodies."""
from datetime import datetime,timezone,timedelta
from pathlib import Path
import hashlib, re, sqlite3

UUID=re.compile(r'(?:local-chatgpt:|client-new-thread:)?[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\Z',re.I)
KEYS=re.compile(rb'\b(conversationId|ownerWebContentsId|rendererWebContentsId|statusAfter|asyncStatus|reason|currentNodeApplied|topicId)=([A-Za-z0-9:._-]{1,100})')
PREFIXES=(b'IAB_LIFECYCLE prepared local Work session route ',b'chatgpt_pubsub_topic_subscribed ',
          b'chatgpt_conversation_refetch_completed ',b'IAB_LIFECYCLE canceled local Work session route ')
def roots():
    local=Path.home()/'AppData/Local'
    return [local/'Codex/Logs',*(p/'LocalCache/Local/Codex/Logs' for p in (local/'Packages').glob('OpenAI.Codex_*'))]

def decode(line):
    if len(line)>4096 or b' info [' not in line[:64]:return
    k=next((i for i,x in enumerate(PREFIXES) if x in line[:145]),None)
    if k is None:return
    try:
        at=datetime.fromisoformat(line.split(b' ',1)[0].decode('ascii').replace('Z','+00:00')).timestamp()
    except (ValueError,UnicodeError,OverflowError):return
    f={k.decode():v.decode() for k,v in KEYS.findall(line)}
    cid=f.get('conversationId','')
    if k==1:
        cid=f.get('topicId','').removeprefix('conversation-turn-')
        if not f.get('topicId','').startswith('conversation-turn-'):return
    if not UUID.fullmatch(cid):return
    web=f.get('ownerWebContentsId',f.get('rendererWebContentsId',''))
    if k==2:
        state=f.get('statusAfter','')
        if state=='active-tpp-turn' or f.get('asyncStatus')=='3':k=4
        elif state=='idle' and f.get('asyncStatus')=='null':
            if f.get('reason')!='explicit_update' or f.get('currentNodeApplied')!='true':k=5
        elif state in ('error','interrupted','cancelled','canceled','failed'):k=6
        elif state in ('paused','waiting','awaiting-input'):k=7
        else:return
    return at,k,cid,web

class Monitor:
    def __init__(self,folders=None):
        self.folders=roots() if folders is None else folders
        self.files={};self.records=[];self.day=None
        self.known=set()
    def refresh(self,now):
        today=datetime.fromtimestamp(now,timezone.utc).date()
        if self.day!=today:
            self.day=today
            self.records=[e for e in self.records if now-e[0]<172800]
            self.files={p:v for p,v in self.files.items() if now-v[2]<172800}
        found=[]
        for folder in self.folders:
            for day in (today-timedelta(days=1),today):
                try:found.extend((folder/day.strftime('%Y/%m/%d')).glob('codex-desktop-*-t0-*.log'))
                except OSError:continue
        extra=[]
        for p in found:
            try:
                st=p.stat()
                off,ident,_=self.files.get(p,(0,0,0))
                if ident!=st.st_ino or st.st_size<off:off=0
                if st.st_size==off:continue
                stream=p.name.split('-t0-')[0]
                with p.open('rb') as file:
                    file.seek(off)
                    while True:
                        line=file.readline(65536)
                        if not line:break
                        if not line.endswith(b'\n'):
                            if len(line)<65536:break
                            while line and not line.endswith(b'\n'):line=file.readline(65536)
                            off=file.tell();continue
                        off=file.tell()
                        if len(line)>4096:continue
                        e=decode(line)
                        if e and 0<=now-e[0]<172800:extra.append((*e,stream))
                self.files[p]=(off,st.st_ino,st.st_mtime)
            except OSError:continue
        if extra:
            self.records=sorted(set(self.records).union(extra))[-8192:]
        return self.records

def replay(events,now):
    live={};closed=[];last={};pending={};topics=set()
    observed_routes=set()
    def close(cid,at,reason):
        t=live.pop(cid,None)
        last[cid]=(at,reason)
        if t:closed.append((t,at,reason))
    for at,k,cid,web,stream in events:
        owner=stream,web
        if k==0:
            if cid in live:close(cid,at,'replaced')
            # A subsequent turn can reuse an existing subscription in the same window.
            t=dict(start=at,session=cid,stream=stream,topic='',returning=(cid,owner) in observed_routes,
                   key='work:'+hashlib.sha256((cid+str(at)).encode()).hexdigest()[:32])
            live[cid]=t
            pending[owner]=t
        elif k==1:
            if cid in topics:continue
            topics.add(cid)
            t=pending.get(owner)
            if t and web and not t['topic'] and 0<=at-t['start']<20:t['topic']=cid
        elif k==4:
            if cid in live:live[cid]['seen']=True
            else:
                live[cid]=dict(start=at,session=cid,stream=stream,topic='',key='',seen=True)
        elif k==7:
            if cid in live:live[cid]['paused']=True
        elif k==3:
            # The desktop also closes a route just before a normal completion.
            if cid in live:live[cid]['release']=at
        elif k in (2,5,6):
            if k==2 and web:
                observed_routes.add((cid,owner))
            close(cid,at,{2:'observed',5:'resync',6:'failed'}[k])
    for cid,t in list(live.items()):
        if 'release' in t and now-t['release']>=12:close(cid,t['release'],'released')
        elif now-t['start']>10800:close(cid,t['start']+10800,'timeout')
    return live,closed,last

def titles(root,ids):
    if not ids:return {}
    path=root/'sqlite'/'codex.db'
    if not path.is_file():return {}
    db=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=.12)
    try:
        return dict(db.execute("select thread_id,substr(display_title,1,60) from local_thread_catalog where thread_id in ("+','.join('?' for _ in ids)+')',list(ids)))
    finally:db.close()

def merge(rows,root,now,monitor,ledger=None):
    active,finished,last=replay(monitor.refresh(now),now)
    if ledger is not None:learn(ledger,monitor,finished)
    index={r['id']:r for r in rows}
    try:names=titles(root,[key for key in active if key not in index][:24])
    except sqlite3.Error:names={}
    for cid,(at,reason) in last.items():
        if cid not in index or cid in active:continue
        r=index[cid]
        if r['at']>at+2:continue
        r.update(status='failed' if reason=='failed' else 'recent',at=at)
    for cid,t in active.items():
        if not(t.get('seen') or t['topic'] or t.get('returning') or now-t['start']<20):continue
        r=index.get(cid)
        if r is None:
            r=dict(id=cid,title=names.get(cid) or '云端会话',done=0,total=0)
            rows.append(r)
        r.update(status='paused' if t.get('paused') else 'active',start=t['start'],at=now,work=t['key'],source='desktop')
    return rows

def learn(db,monitor,finished):
    from timing_model import finish
    for t,at,reason in finished:
        key=t['key']
        if not key or key in monitor.known:continue
        span=at-t['start']
        if reason=='observed' and t['topic'] and not t.get('paused') and 2<=span<=7200:
            outcome='completed'
        else:outcome='work_'+('uncertain' if reason=='observed' else reason)
        with db:
            db.execute("INSERT OR IGNORE INTO turn_types VALUES(?,?)",(key,'cloud_chat'))
            finish(db,dict(id=key,session=t['session'],project='',start=t['start'],waited=0,marks={'start':0}),at,outcome,None)
        monitor.known.add(key)

def log_estimate(db,item,now):
    if not item.get('work') or not item.get('samples'):return
    last=db.execute('SELECT 1 FROM predictions WHERE turn=? AND at>? LIMIT 1',(item['work'],now-59)).fetchone()
    if last:return
    with db:
        db.execute("INSERT OR IGNORE INTO predictions VALUES(?,?,?,?,?,?,?,?)",
                   (item['work'],now,'start',now-item['start'],item['low'],item['eta']-now,item['high'],item['samples']))
