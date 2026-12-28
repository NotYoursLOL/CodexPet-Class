"""Local, incremental timing ledger and empirical remaining-time predictor."""
import argparse
import ctypes
import json
import logging
import os
import re
import sqlite3
import statistics
import time
from datetime import datetime
from pathlib import Path
import task_progress

HERE = Path(__file__).resolve().parent
DATA = HERE / "timing"
DATA.mkdir(exist_ok=True)
SCHEMA = task_progress.SCHEMA + """
CREATE TABLE IF NOT EXISTS turn_types(turn TEXT PRIMARY KEY,kind TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, offset INTEGER, state TEXT);
CREATE TABLE IF NOT EXISTS turns(id TEXT PRIMARY KEY, session TEXT, project TEXT,
 started REAL, ended REAL, seconds REAL, wait_seconds REAL, outcome TEXT);
CREATE TABLE IF NOT EXISTS phases(turn TEXT, phase TEXT, active_at REAL, PRIMARY KEY(turn,phase));
CREATE TABLE IF NOT EXISTS turn_updates(
 turn TEXT, at REAL, state TEXT, tools INTEGER, returned INTEGER,
 PRIMARY KEY(turn,at,state,tools,returned));
CREATE TABLE IF NOT EXISTS sample_quality(turn TEXT PRIMARY KEY, eligible INTEGER NOT NULL, reason TEXT NOT NULL);
CREATE VIEW IF NOT EXISTS training_turns AS SELECT t.* FROM turns t
 JOIN sample_quality q ON q.turn=t.id WHERE q.eligible=1 AND t.outcome='completed';
CREATE INDEX IF NOT EXISTS by_phase ON phases(phase,turn);
CREATE INDEX IF NOT EXISTS by_end ON turns(ended);
CREATE TABLE IF NOT EXISTS predictions(turn TEXT, at REAL, phase TEXT, active REAL,
 low REAL, estimate REAL, high REAL, samples INTEGER, PRIMARY KEY(turn,at));
CREATE VIEW IF NOT EXISTS errors AS SELECT p.*, t.seconds-t.wait_seconds-p.active AS actual_remaining,
 abs(p.estimate-(t.seconds-t.wait_seconds-p.active)) AS absolute_error
 FROM predictions p JOIN turns t ON t.id=p.turn WHERE t.outcome='completed';
"""
STAGES = (
 ("test", r"正在(?:运行|执行)?(?:测试|验收|验证)|只剩.{0,6}(?:测试|验收)|running (?:the )?tests|pytest|dotnet test|npm test|-m unittest"),
 ("edit", r"正在(?:修改|实现|编辑)|implementing|apply_patch"),
 ("inspect", r"正在(?:检查|查找|定位|阅读)|search_query|rg --files|Get-Content"),
)
def stage(text):
    for label, pattern in STAGES:
        if re.search(pattern,text[:2048],re.I):
            return label

def elapsed(t, now):
    pending = now-t["wait"] if t.get("wait") else 0
    return max(0,now-t["start"]-t["waited"]-pending)

def quantiles(values):
    a = sorted(values)
    n = len(a)
    return [a[(n-1)//4], statistics.median(a), a[3*(n-1)//4]]

def task_category(text):
    # Retain a coarse class only, never the user's prompt.
    text = text.split("</environment_context>")[-1].split("## My request:")[-1].strip()[:1024]
    if not text:
        return None
    for category, pattern in (
        ("debug", r"修复|报错|排查|故障|bug|debug|\bfix\b"),
        ("research", r"调研|查资料|搜索|搜一下|research|look up"),
        ("review", r"审查|检查|验证|测试|查看|分析|review|verify"),
        ("code", r"修改|实现|开发|重构|代码|编译|脚本|implement|refactor|build"),
        ("content", r"绘制|图片|写作|撰写|生成|动画|画一|illustrat|write a"),
    ):
        if re.search(pattern, text, re.I):
            return category
    return "other"

def calibrated_range(db, phase, now, age, mid, low, high):
    """Compare the nearest age in each past turn, never just its final prediction."""
    errors = db.execute("""SELECT e.actual_remaining/e.estimate, e.turn, e.active FROM errors e
        JOIN training_turns t ON t.id=e.turn JOIN turn_types k ON k.turn=t.id
        WHERE t.ended<=? AND e.estimate>0 AND e.actual_remaining>=0
        AND ((?='cloud' AND k.kind='cloud_chat') OR
             (e.phase LIKE 'step:%:' || ?))
        ORDER BY t.ended DESC,e.at DESC LIMIT 512""", (now, phase, phase))
    ratios = {}
    for ratio, turn, active in errors:
        distance = abs(age-active)
        if distance <= max(60, age/3) and (turn not in ratios or distance < ratios[turn][0]):
            ratios[turn] = distance, ratio
    if len(ratios) < 8:
        return low, high
    lower, _, upper = quantiles(ratio for _, ratio in ratios.values())
    return min(low, mid * lower), max(high, mid * upper)

def forecast(db,t,now):
    age=elapsed(t,now)
    if t.get("trigger")=="guardian_review":
        from timing_neighbors import estimate
        prediction=estimate(db,t,now,age)
        if prediction:return prediction
    for phase in dict.fromkeys((t["phase"],"start")):
        spent=age-t["marks"][phase]
        if t.get("trigger")=="cloud_chat":
            # Foreground chats have no phase events. Do not mix in automated reviews.
            rows=db.execute("""SELECT seconds-wait_seconds-active_at-?,session,tt.kind FROM phases
             JOIN training_turns ON training_turns.id=phases.turn
             JOIN turn_types tt ON tt.turn=training_turns.id
             WHERE phase=? AND ended<=? AND seconds-wait_seconds-active_at>?
             AND tt.kind IN ('composer','remote_android','edit_user_message','queue','cloud_chat')
             ORDER BY ended DESC LIMIT 256""",(spent,phase,now,spent)).fetchall()
            if len(rows)<5:return None
            # Shrink each more specific median toward its parent when data is scarce.
            # Only finished rounds that lasted at least this long were selected.
            general=[v for v,_,kind in rows if kind!='cloud_chat']
            cloud=[v for v,_,kind in rows if kind=='cloud_chat']
            thread=[v for v,s,kind in rows if kind=='cloud_chat' and s==t.get('session')]
            # The source is most informative at startup. As a turn ages, restore
            # the ordinary survivor distribution, which already includes new work.
            pooled=quantiles(v for v,_,_ in rows)
            result=quantiles(general or cloud)
            for values,prior in ((cloud,8),(thread,4)):
                if not values:continue
                n=len(values)
                result=[(x*prior+y*n)/(prior+n) for x,y in zip(result,quantiles(values))]
            weight=max(0,min(1.0,(120-spent)/60))
            low,mid,high=[a*(1-weight)+b*weight for a,b in zip(pooled,result)]
            low,high=calibrated_range(db,"cloud",now,age,mid,low,high)
            return [low,mid,high,len(rows)]
        rows=db.execute("""SELECT seconds-wait_seconds-active_at-?,project,p.category,p.model,p.effort FROM phases
         JOIN training_turns ON training_turns.id=phases.turn
         LEFT JOIN task_profiles p ON p.turn=training_turns.id
         WHERE phase=? AND ended<=? AND outcome='completed'
         AND NOT EXISTS(SELECT 1 FROM turn_types k WHERE k.turn=training_turns.id AND k.kind='cloud_chat')
         AND seconds-wait_seconds-active_at>? ORDER BY ended DESC LIMIT 256""",
         (spent,phase,now,spent)).fetchall()
        local=[r for r in rows if r[1]==t["project"]]
        values=local if len(local)>=8 else rows
        if len(values)>=5:
            category=t.get("category")
            result=quantiles(r[0] for r in values)
            if category and category!="other":
                similar=[r for r in values if r[2]==category]
                exact=[r for r in similar if r[3:]==(t.get("model"),t.get("effort"))]
                neighbors=exact if len(exact)>=5 else similar
                n=len(neighbors)
                if n>=5:
                    match=quantiles(r[0] for r in neighbors)
                    result=[(v*8+w*n)/(8+n) for v,w in zip(result,match)]
            return result+[len(values)]
    return None

PAUSE_REQUEST = re.compile(
    r"^(?:请|麻烦)?(?:先)?(?:暂停(?:一下|当前任务|这个任务|任务)?|等我(?:一下|一会儿?)?|"
    r"先别继续|停止当前任务|等我回来再继续|pause(?: this task| for now)?|hold on)"
    r"(?:[，,。.!！；; ]*(?:等我(?:回来|通知)(?:再继续)?|稍后继续))?[。.!！ ]*$", re.I)

def pause_signal(kind,tag,p):
    if kind=="event_msg" and tag in ("turn_paused","task_paused","user_pause","user_interrupt"):
        return True
    if kind=="response_item" and tag=="message" and p.get("role")=="user":
        parts=[v.get("text","") for v in p.get("content",[]) if isinstance(v,dict)]
        text=" ".join(parts).strip()
    elif kind=="event_msg" and tag=="user_message":
        text=p.get("message","")
    else:
        return False
    return isinstance(text,str) and len(text)<160 and bool(PAUSE_REQUEST.fullmatch(text.strip()))

def quality(t,now,outcome,duration,waited):
    if outcome!="completed":return 0,outcome
    if t.get("paused"):return 0,"pause_observed"
    if t.get("ambiguous_wait"):return 0,"ambiguous_wait"
    if t.get("wait") is not None:return 0,"unclosed_wait"
    if now<=t["start"] or duration<=waited:return 0,"invalid_duration"
    if "parent_session" in t:return 0,"subagent"
    return 1,("wait_deducted" if waited else "completed")

def record_quality(db,key,started,ended,outcome,eligible,reason):
    # A fork may replay a turn ID with different timestamps.
    db.execute("""INSERT INTO sample_quality SELECT id,?,? FROM turns
        WHERE id=? AND started=? AND ended=? AND outcome=?
        ON CONFLICT(turn) DO UPDATE SET eligible=0,reason=excluded.reason
        WHERE eligible=1 AND excluded.eligible=0""",(eligible,reason,key,started,ended,outcome))

def merge_quality(db,source):
    for row in source.execute("SELECT id,started,ended,outcome,eligible,reason FROM turns JOIN sample_quality ON turn=id"):
        record_quality(db,*row)

def report_event(db,t,at,state):
    # Write actual events even for a short task completed between two UI polls.
    db.execute("INSERT OR IGNORE INTO turn_updates VALUES(?,?,?,?,?)",
               (t["id"],at,state,t.get("tools",0),t.get("returned",0)))

def finish(db,t,now,outcome,ms):
    duration=ms/1000 if isinstance(ms,(int,float)) and ms>0 else max(0,now-t["start"])
    waited=min(duration,t["waited"]+(max(0,now-t["wait"]) if t.get("wait") else 0))
    db.execute("INSERT OR IGNORE INTO turns VALUES(?,?,?,?,?,?,?,?)",
        (t["id"],t["session"],t["project"],t["start"],now,duration,waited,outcome))
    recovered=False
    if "parent_session" in t:
        # Correct older rows only when the original child event itself matches.
        db.execute("UPDATE turns SET session=? WHERE id=? AND started=? AND ended=? AND session=?",
                   (t["session"],t["id"],t["start"],now,t["parent_session"]))
    elif outcome=="completed" and t.get("trigger"):
        # Old forks could close the real turn before its owner did. Only replace
        # a sub-second abort completely inside the same owner's completed span.
        recovered=db.execute("""UPDATE turns SET started=?,ended=?,seconds=?,wait_seconds=?,outcome='completed'
            WHERE id=? AND session=? AND outcome='aborted' AND seconds<1 AND started>? AND ended<=?""",
            (t["start"],now,duration,waited,t["id"],t["session"],t["start"],now)).rowcount>0
    eligible,reason=quality(t,now,outcome,duration,waited)
    if recovered:
        db.execute("UPDATE sample_quality SET eligible=?,reason=? WHERE turn=?",(eligible,reason,t["id"]))
        db.execute("DELETE FROM phases WHERE turn=?",(t["id"],))
        db.execute("DELETE FROM task_profiles WHERE turn=?",(t["id"],))
    record_quality(db,t["id"],t["start"],now,outcome,eligible,reason)
    db.executemany("INSERT OR IGNORE INTO phases VALUES(?,?,?)",
        ((t["id"],p,a) for p,a in t["marks"].items()))
    if t.get("trigger"):
        report_event(db,t,now,outcome)
        key=t["id"]
        plan=db.execute("SELECT category FROM step_plans WHERE turn=?",(key,)).fetchone()
        category=plan[0] if plan else t.get("category")
        rework=t.get("rework",0)
        if plan:
            rework=db.execute("""SELECT count(*) FROM step_runs WHERE turn=? AND stage='rework'
                                 AND (began IS NOT NULL OR finished IS NOT NULL)""",(key,)).fetchone()[0]
            if eligible:
                db.execute("""UPDATE step_runs SET finished=? WHERE turn=? AND began IS NOT NULL
                    AND finished IS NULL AND position=(SELECT max(position) FROM step_runs WHERE turn=?)""",
                    (duration-waited,key,key))
        db.execute("INSERT OR IGNORE INTO task_profiles VALUES(?,?,?,?,?,?)",
                   (key,category,t.get("model"),t.get("effort"),t.get("tools",0),rework))

def worker_parent(meta):
    source=meta.get("source")
    agent=source.get("subagent") if isinstance(source,dict) else None
    spawn=agent.get("thread_spawn") if isinstance(agent,dict) else None
    if isinstance(spawn,dict) or meta.get("thread_source")=="subagent":
        return (spawn or {}).get("parent_thread_id") or meta.get("parent_thread_id") or ""
    return None


def skip_inherited(state):
    # A fork starts with its own header followed by copied parent events,
    # including session_meta and a synthetic turn_aborted for the parent.
    if not state.get("inherited"):return False
    state["inherited"]-=1
    return True


def event(db,state,row):
    if skip_inherited(state):return
    p=row.get("payload",{}); tag=p.get("type"); kind=row.get("type")
    if kind=="session_meta":
        if "parent_session" in state:return
        state.update(session=p.get("id",""),project=p.get("cwd","").casefold())
        parent=worker_parent(p)
        if parent is not None:
            state.update(parent_session=parent,inherited=max(0,int(p.get("subagent_history_start_ordinal") or 0)-1))
        return
    if kind=="turn_context":
        current=state.get("turn")
        if current and p.get("turn_id")==current["id"]:
            current.update(model=p.get("model"),effort=p.get("effort"))
        return
    if kind not in ("response_item","event_msg"): return
    now=datetime.fromisoformat(row["timestamp"].replace("Z","+00:00")).timestamp()
    t=state.get("turn")
    if kind=="event_msg" and tag in ("task_started","turn_started"):
        key=p.get("turn_id") or (state.get("session","")+"@"+str(now))
        attribution=p.get("turn_attribution") or {}
        worker="parent_session" in state
        if worker and not attribution.get("parent_turn_id"):return
        if t and t["id"]==key:return
        if t:finish(db,t,now,"incomplete",None)
        trigger="subagent" if worker else attribution.get("turn_trigger") or "unknown"
        db.execute("INSERT OR IGNORE INTO turn_types VALUES(?,?)",(key,trigger))
        state["turn"]=dict(id=key,trigger=trigger,session=state.get("session",""),project=state.get("project",""),
            start=now,waited=0,wait=None,phase="start",marks={"start":0},last=now)
        if worker:
            state["turn"].update(parent_session=state["parent_session"],parent_turn=attribution["parent_turn_id"])
            db.execute("UPDATE turn_types SET kind='subagent' WHERE turn=?", (key,))
        report_event(db,state["turn"],now,"start")
        return
    if not t:return
    if p.get("turn_id") and p["turn_id"]!=t["id"]:return
    if pause_signal(kind,tag,p):
        t["paused"]=True
        report_event(db,t,now,"paused")
    if not t.get("category") and tag=="message" and p.get("role")=="user":
        t["category"]=task_category(" ".join(x.get("text","") for x in p.get("content",[]) if isinstance(x,dict)))
    t["last"]=now
    if kind=="event_msg" and tag in ("task_complete","turn_complete","turn_aborted","task_failed"):
        if p.get("turn_id",t["id"])!=t["id"]:return
        finish(db,t,now,{"turn_aborted":"aborted","task_failed":"failed"}.get(tag,"completed"),p.get("duration_ms"))
        state.pop("turn");return
    name=p.get("name","")
    if tag in ("exec_approval_request","apply_patch_approval_request","request_permissions") or (tag in ("function_call","custom_tool_call") and name.endswith("request_user_input")):
        if t["wait"] is None:
            t["wait"]=now
            t["wait_id"]=p.get("call_id")
            report_event(db,t,now,"waiting")
        elif t.get("wait_id")!=p.get("call_id"):t["ambiguous_wait"]=True
    elif t["wait"] is not None and (tag in ("user_message","exec_approval_response","apply_patch_approval_response","user_input_response") or
        (tag in ("function_call_output","custom_tool_call_output","exec_command_begin") and p.get("call_id") and p.get("call_id")==t.get("wait_id"))):
        t["waited"]+=max(0,now-t["wait"]);t["wait"]=None
        report_event(db,t,now,"resumed")
    if kind=="response_item" and tag in ("function_call_output","custom_tool_call_output"):
        t["returned"]=t.get("returned",0)+1
        report_event(db,t,now,"result")
    label=None
    if tag=="message" and p.get("role")=="assistant" and p.get("phase")=="commentary":
        label=stage(" ".join(x.get("text","")[:2048] for x in p.get("content",[]) if isinstance(x,dict)))
    elif tag in ("function_call","custom_tool_call"):
        t["tools"]=t.get("tools",0)+1
        command=name+" "+str(p.get("input") or p.get("arguments",""))[:2048]
        if "task_progress.py" not in command:
            label="edit" if "apply_patch" in command[:120] else stage(command)
        report_event(db,t,now,label or "tool")
    if label:
        if t["phase"]=="test" and label=="edit":
            t["rework"]=t.get("rework",0)+1
        t["phase"]=label;t["marks"].setdefault(label,elapsed(t,now))

def collect(db,path):
    key=str(path); row=db.execute("SELECT offset,state FROM files WHERE path=?",(key,)).fetchone()
    offset,state=(row[0],json.loads(row[1])) if row else (0,{})
    size=path.stat().st_size
    # Older caches may still identify a worker file as its parent, even when
    # the file has not grown since the update. Check only mismatched names.
    if offset and not state.get("owner_checked") and not path.stem.endswith(state.get("session","")):
        with path.open("rb") as stream:
            try:header=json.loads(stream.readline(4_000_001))
            except ValueError:header={}
        if header.get("type")=="session_meta" and worker_parent(header["payload"]) is not None:
            offset,state=0,{}
        else:
            state["owner_checked"]=True
            with db:db.execute("UPDATE files SET state=? WHERE path=?",(json.dumps(state),key))
    if size==offset:return state
    if size<offset:offset,state=0,{}
    with path.open("rb") as f,db:
        f.seek(offset)
        while f.tell()<size:
            line=f.readline(4_000_001)
            if not line.endswith(b"\n"):
                if len(line)<=4_000_000:break
                while line and not line.endswith(b"\n"):line=f.readline(65536)
                if not line:break
                skip_inherited(state)
            elif len(line)<=4_000_000 and not skip_inherited(state):
                try:event(db,state,json.loads(line))
                except (ValueError,KeyError,TypeError):pass
            offset=f.tell()
        db.execute("INSERT OR REPLACE INTO files VALUES(?,?,?)",(key,offset,json.dumps(state)))
    return state

def parallel_work(db,turns,now):
    """Map each live root to the longest concurrent path, never the sum of sibling times."""
    children={}
    for child in turns:
        if child.get("parent_turn"):
            children.setdefault((child["parent_session"],child["parent_turn"]),[]).append(child)
    if not children:return {}
    durations=[r[0] for r in db.execute("""SELECT t.seconds FROM turns t
        JOIN sample_quality q ON q.turn=t.id WHERE q.reason='subagent'
        AND t.outcome='completed' AND t.wait_seconds=0 AND t.ended<=?
        ORDER BY t.ended DESC LIMIT 128""",(now,))]

    def branches(parent,ancestors):
        count=0
        longest=0
        for child in children.get((parent["session"],parent["id"]),()):
            if child["start"]<parent["start"] or child["id"] in ancestors:continue
            nested,tail=branches(child,ancestors|{child["id"]})
            if not nested and now-child["last"]>=1200:continue
            age=elapsed(child,now)
            detail={}
            plan=task_progress.planned_forecast(db,child,age,now,detail)
            if plan:
                left=plan[0]+max(0,tail-detail["current_seconds"])
            else:
                survivors=[seconds-age for seconds in durations if seconds>age]
                left=statistics.median(survivors) if len(survivors)>=5 else task_progress.remaining_in_step(
                    statistics.median(durations) if durations else 60,age,1,durations)
                left=max(left,tail)
            count+=1+nested
            longest=max(longest,left)
        return count,longest

    return {t["id"]:branches(t,{t["id"]}) for t in turns if "parent_session" not in t}


def parallel_adjustment(entry,mid,work,previous):
    count,longest=work
    # The current stage can proceed concurrently. Downstream stages are still owed.
    target=max(0,longest-entry.get("current_seconds",mid))
    if count:entry["workers"]=count
    if previous and previous.get("start")==entry["start"]:
        prior=previous.get("parallel_seconds",0)
        # Blend just the overlap correction, not the parent's measured plan.
        delta=min(10,max(0,entry["active"]-previous["active"]))
        limit=delta*min(3,(entry["active"]+mid+prior)*.006)
        # Release a large obsolete estimate progressively after a branch closes.
        release=max(limit,prior*min(1,delta/15))
        target=prior+max(-release,min(limit,target-prior))
    if target>0:
        entry["parallel_seconds"]=target
        entry["rough"]=True
    return target


def predict_live(db,t,now,work=(0,0),previous=None):
    age=elapsed(t,now)
    entry=dict(start=t["start"],active=age,estimated=now,wait=t["wait"] is not None,report="auto",
               tools=t.get("tools",0),returned=t.get("returned",0),phase=t["phase"])
    planned=task_progress.planned_forecast(db,t,age,now,entry)
    if "done" in entry:
        entry["report"]="plan"
    phase=entry["phase"]
    if planned:
        mid,n=planned
        lo,hi=calibrated_range(db,phase.split(":")[-1],now,age,mid,mid,mid)
    else:
        pred=forecast(db,t,now)
        if pred:
            lo,mid,hi,n=pred
        else:
            # A new installation or an unusually long turn may have no matching history.
            lo=mid=hi=task_progress.remaining_in_step(60,age,1,[])
            n=0
            entry["rough"]=True
    extra=parallel_adjustment(entry,mid,work,previous)
    lo,mid,hi=lo+extra,mid+extra,hi+extra
    entry["percent"]=task_progress.time_percent(age,mid)
    entry.update(low=lo,mid=mid,high=hi,samples=n,total_seconds=age+mid)
    if entry["wait"]:
        return entry
    prev=db.execute("SELECT at,phase FROM predictions WHERE turn=? ORDER BY at DESC LIMIT 1",(t["id"],)).fetchone()
    if not prev or prev[1]!=phase or now-prev[0]>=60:
        db.execute("INSERT OR IGNORE INTO predictions VALUES(?,?,?,?,?,?,?,?)",
                   (t["id"],now,phase,age,lo,mid,hi,n))
    return entry

def live_roots(db,active,now,previous):
    work=parallel_work(db,active,now)
    live={}
    for t in sorted(active,key=lambda item:item["start"]):
        if "parent_session" in t or t.get("trigger")=="guardian_review":continue
        branches=work.get(t["id"],(0,0))
        if now-t["last"]>=1200 and not branches[0]:continue
        live[t["session"]]=predict_live(db,t,now,branches,previous.get(t["session"]))
    return live


def cycle(db,root):
    active=[]; now=time.time()
    for folder in ("sessions","archived_sessions"):
        for path in (root/folder).rglob("rollout-*.jsonl"):
            try:t=collect(db,path).get("turn")
            except (PermissionError,FileNotFoundError):continue
            if t:active.append(t)
    try:previous=json.loads((DATA/"live.json").read_text(encoding="utf-8"))
    except (OSError,ValueError):previous={}
    with db:
        live=live_roots(db,active,now,previous)
    temp=DATA/"live.tmp";temp.write_text(json.dumps(live),encoding="utf-8");os.replace(temp,DATA/"live.json")

if __name__=="__main__":
    ap=argparse.ArgumentParser();ap.add_argument("root",type=Path);ap.add_argument("--parent",type=int)
    args=ap.parse_args()
    db=sqlite3.connect(DATA/"turns.sqlite3",timeout=10)
    db.execute("PRAGMA journal_mode=WAL");db.execute("PRAGMA cache_size=-1024");db.executescript(SCHEMA)
    parent=ctypes.windll.kernel32.OpenProcess(0x100000,False,args.parent) if args.parent else None
    import sys
    from desktop_turns import Monitor
    monitor=Monitor()
    next_cycle=0
    while True:
        try:
            from pet_progress import snapshot
            snapshot(args.root,time.time(),ledger=db,monitor=monitor)
            if time.monotonic()>=next_cycle:
                next_cycle=time.monotonic()+5
                cycle(db,args.root)
        except PermissionError:
            # A concurrent desktop read may briefly lock the destination on Windows.
            if not args.parent:raise
        except Exception:
            logging.basicConfig(filename=DATA/"collector-errors.log");logging.exception("Timing collection")
            if not args.parent:raise
        if not parent or ctypes.windll.kernel32.WaitForSingleObject(parent,1000)!=258:break
