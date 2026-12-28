import statistics

def category(trigger):
    if trigger in ("composer","edit_user_message","remote_android","queue"):
        return "conversation"
    return trigger or "unknown"

def estimate(db,t,now,age):
    """Use only completed examples that were observable at prediction time."""
    if not t.get("trigger") or t["trigger"]=="unknown":return None
    kind=category(t["trigger"])
    for phase in dict.fromkeys((t["phase"],"start")):
        spent=age-t["marks"][phase]
        rows=db.execute("""SELECT seconds-wait_seconds-active_at-?,project,session,k.kind
          FROM training_turns AS turns JOIN phases ON phases.turn=turns.id JOIN turn_types k ON k.turn=turns.id
          WHERE phase=? AND ended<=? AND outcome='completed' AND seconds-wait_seconds-active_at>?
          ORDER BY ended DESC,turns.id LIMIT 1024""",
          (spent,phase,now,spent))
        same_chat=[];same_project=[];same_kind=[]
        for remaining,project,session,trigger in rows:
            if category(trigger)!=kind:continue
            if len(same_kind)<32:same_kind.append(remaining)
            if project==t["project"] and len(same_project)<24:same_project.append(remaining)
            if session==t["session"] and len(same_chat)<8:same_chat.append(remaining)
            if len(same_chat)==8:break
        values=next((v for v,n in ((same_chat,3),(same_project,5),(same_kind,8)) if len(v)>=n),None)
        if values:
            v=sorted(values);n=len(v)
            return [v[(n-1)//4],statistics.median(v),v[3*(n-1)//4],n]
    return None
