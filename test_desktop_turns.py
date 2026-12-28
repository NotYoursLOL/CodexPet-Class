"""Regression cases for the desktop activity feed. All sample ledgers are isolated."""
import datetime as dt
import json, sqlite3, tempfile, time, unittest
from pathlib import Path
from uuid import uuid4
import desktop_turns as desktop
import timing_model as model
import pet_progress as pet

class DesktopTiming(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.at=int(time.time())-150
        self.folder=self.root/'sqlite'
        self.folder.mkdir()
        self.a,self.b=str(uuid4()),str(uuid4())
        db=sqlite3.connect(self.folder/'codex.db')
        db.execute("create table local_thread_catalog(thread_id,display_title,source_kind,source_updated_at,chatgpt_async_status)")
        db.executemany("insert into local_thread_catalog values (?,?,'chatgpt',?,null)",[(self.a,"Session A",self.at-250),(self.b,"Session B",self.at-420)])
        db.commit();db.close()
        self.ledger=sqlite3.connect(':memory:')
        self.addCleanup(self.ledger.close)
        self.ledger.executescript(model.SCHEMA)
        for i in range(5):
            self.ledger.execute("insert into turns values(?,?,?,?,?,?,?,?)",(i,"old","",self.at-120,self.at-20,100,0,'completed'))
            self.ledger.execute("insert into sample_quality values(?,?,?)",(i,1,'completed'))
            self.ledger.execute("insert into phases values(?,?,?)",(i,'start',0))
            self.ledger.execute("insert into turn_types values(?,?)",(i,'composer'))
        self.m=desktop.Monitor([self.root])
    def emit(self,sec,payload):
        stamp=dt.datetime.fromtimestamp(self.at+sec,dt.timezone.utc)
        folder=self.root/stamp.strftime('%Y/%m/%d')
        folder.mkdir(parents=True,exist_ok=True)
        path=folder/'codex-desktop-demo-t0-i1-000000-0.log'
        with path.open('a',encoding='utf8') as f:f.write(stamp.isoformat()+' info [browser-session-registry] '+payload+'\n')
    def start(self,t,cid,w='1'):
        self.emit(t,'IAB_LIFECYCLE prepared local Work session route conversationId='+cid+' ownerWebContentsId='+w)
        token='chatgpt_pubsub_topic_subscribed rendererWebContentsId='+w+' topicId=conversation-turn-'+str(uuid4())
        self.emit(t+1,token)
        return token
    def end(self,t,cid,reason='explicit_update',status='idle'):
        self.emit(t,'chatgpt_conversation_refetch_completed asyncStatus=null conversationId='+cid+' rendererWebContentsId=1 currentNodeApplied=true reason='+reason+' statusAfter='+status)
    def read(self,t):
        pet.snapshot(self.root,self.at+t,self.root,self.ledger,self.m)
        return {r['id']:r for r in json.loads((self.root/'activity.json').read_text('utf8')) if r['status']=='active'}
    def count(self,query):
        return self.ledger.execute(query).fetchone()[0]
    def test_stale_catalogue_live_ends_training_and_reopen(self):
        self.start(0,self.a)
        self.start(6,self.b)
        rows=self.read(9)
        self.assertEqual({i['title'] for i in rows.values()},{'Session A','Session B'})
        self.assertEqual(rows[self.a]['eta']-self.at,100)
        self.assertEqual(rows[self.b]['eta']-self.at,106)
        self.assertEqual(self.count('select count(*) from predictions'),2)
        self.end(29,self.a)
        self.assertEqual(set(self.read(30)),{self.b})
        self.assertEqual(self.count('select count(*) from training_turns'),6)
        self.assertEqual(self.count('select actual_remaining from errors'),20)
        self.assertEqual(self.count('select absolute_error from errors'),71)
        self.m=desktop.Monitor([self.root])
        self.read(31)
        self.assertEqual(self.count('select count(*) from training_turns'),6)
        self.start(35,self.a)
        rows=self.read(38)
        self.assertEqual(rows[self.a]['samples'],6)
        self.assertEqual(rows[self.a]['start'],self.at+35)
        self.assertEqual(self.count('select count(*) from predictions'),3)
    def test_cancel_stale_reconnect_and_failed_turn_not_trained(self):
        token=self.start(0,self.a)
        self.emit(3,token)
        self.assertIn(self.a,self.read(6))
        self.end(18,self.a,'missed_messages')
        self.assertFalse(self.read(19))
        self.start(21,self.a)
        self.end(30,self.a,status='error')
        self.start(40,self.b)
        self.emit(50,'IAB_LIFECYCLE canceled local Work session route conversationId='+self.b+' ownerWebContentsId=1')
        self.assertFalse(self.read(68))
        self.assertEqual(self.count('select count(*) from training_turns'),5)
    def test_wrong_window_and_unrelated_route_do_not_create_active_turn(self):
        self.emit(0,'IAB_LIFECYCLE captured session route conversationId='+self.a+' ownerWebContentsId=1')
        self.emit(2,'IAB_LIFECYCLE prepared local Work session route conversationId='+self.b+' ownerWebContentsId=2')
        self.emit(3,'chatgpt_pubsub_topic_subscribed rendererWebContentsId=1 topicId=conversation-turn-'+str(uuid4()))
        self.assertFalse(self.read(28))
        self.end(34,self.b)
        self.assertFalse(self.read(35))
        self.assertEqual(self.count('select count(*) from training_turns'),5)
    def test_returning_route_does_not_disappear_after_twenty_seconds(self):
        self.start(0,self.a)
        self.end(6,self.a)
        self.emit(10,'IAB_LIFECYCLE prepared local Work session route conversationId='+self.a+' ownerWebContentsId=1')
        self.start(12,self.b,'2')
        self.assertEqual(set(self.read(55)),{self.a,self.b})
        self.end(60,self.a)
        self.assertEqual(set(self.read(62)),{self.b})
        self.assertEqual(self.count('select count(*) from training_turns'),6)
    def test_local_thread_is_not_promoted_to_cloud(self):
        with sqlite3.connect(self.folder/'codex.db') as db:
            self.addCleanup(db.close)
            db.execute("update local_thread_catalog set source_kind='vscode' where thread_id=?",(self.a,))
            db.execute("create table active_chat_turns(thread_id,observed_at_ms)")
            db.executemany("insert into active_chat_turns values(?,?)",[(k,self.at*1000) for k in (self.a,self.b)])
        self.assertEqual(set(self.read(10)),{self.b})
    def test_unfinished_and_paused_round_not_trained(self):
        self.start(0,self.a)
        self.end(8,self.a,status='waiting')
        self.end(19,self.a)
        self.start(20,self.b)
        self.assertEqual(set(self.read(26)),{self.b})
        self.assertEqual(self.count('select count(*) from training_turns'),5)
    def test_only_activity_no_text(self):
        self.emit(0,'IAB_LIFECYCLE received browser sidebar owner sync conversationId='+self.a)
        self.assertFalse(self.read(1))
        self.assertFalse(self.m.records)
