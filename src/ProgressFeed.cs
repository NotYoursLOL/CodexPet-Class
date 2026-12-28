using System;
using System.IO;
using System.Linq;
using System.Collections;
using System.Collections.Generic;
using System.Web.Script.Serialization;
using System.Reflection;
[assembly:AssemblyVersion("0.1.1.0")]
[assembly:AssemblyFileVersion("0.1.1.0")]
[assembly:AssemblyInformationalVersion("0.1.1")]
[assembly:AssemblyProduct("Codex Pet")]
[assembly:AssemblyDescription("Codex Pet · 同学版 · 任务进度与估时反馈")]
partial class MonitorData {
 readonly Dictionary<string,Session> extras=new Dictionary<string,Session>();
 readonly string feed=Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"timing","activity.json");
 readonly DateTime epoch=new DateTime(1970,1,1,0,0,0,DateTimeKind.Utc);
 DateTime feedTime;
 public class Item { public string id,title,status; public int done,total; public double start,at,eta,estimated,low,high; }
 void ReadActivity(DateTime now){
  try {
   DateTime write=File.GetLastWriteTimeUtc(feed);
   if((now-write).TotalSeconds>35){extras.Clear();return;}
   if(write==feedTime)return;
   Item[] items=new JavaScriptSerializer{MaxJsonLength=64000}.Deserialize<Item[]>(File.ReadAllText(feed));
   if(items==null)return;
   var seen=new HashSet<string>();
   foreach(var i in items.Take(12)){
    if(i==null||String.IsNullOrEmpty(i.id)||!seen.Add(i.id))continue;
    Session s;
    if(!extras.TryGetValue(i.id,out s))extras[i.id]=s=new Session{Id=i.id};
    s.Title=i.title??"桌面任务";s.Updated=epoch.AddSeconds(i.at);s.Start=epoch.AddSeconds(i.start);
    s.Eta=i.eta>0?epoch.AddSeconds(i.eta):DateTime.MinValue;s.Active=i.status=="active";s.Done=i.done;s.Total=i.total;
    s.Earliest=i.estimated>0?epoch.AddSeconds(i.estimated+i.low):DateTime.MinValue;
    s.Latest=i.estimated>0?epoch.AddSeconds(i.estimated+i.high):DateTime.MinValue;
    s.State=i.status=="complete"?"本轮完成":i.status=="failed"?"任务未完成":i.status=="paused"?"已暂停":i.status=="recent"?"最近活动":"任务进行中";
    s.ActivityLabel=s.Title;s.External=true;s.ReportedStatus=i.status;
   }
   foreach(var key in extras.Keys.Where(k=>!seen.Contains(k)).ToArray())extras.Remove(key);
   feedTime=write;
  }catch(IOException){}catch(UnauthorizedAccessException){}catch(ArgumentException){}catch(InvalidOperationException){}
 }
 public List<Session> Merge(List<Session> original,DateTime now){
  ReadActivity(now);
  original=original.Where(s=>!s.Auxiliary).ToList();
  // Desktop heartbeats are newer than rollout events, but have no plan or tool data.
  var local=new HashSet<string>(original.Where(s=>s.Active && s.Updated>now.AddMinutes(-20)).Select(s=>s.Id));
  var all=original.Concat(extras.Values.Where(s=>!local.Contains(s.Id))).Where(x=>x.Id!="").ToList();
  // Live sources outrank historical cards. A catalogue update alone is not a completed turn.
  return all.OrderByDescending(x=>x.Active&&x.Updated>now.AddMinutes(-20))
    .ThenByDescending(x=>x.Active&&x.ReportedStatus=="active"&&x.Total>0)
    .ThenByDescending(x=>x.Updated).GroupBy(x=>x.Id).Select(g=>g.First()).ToList();
 }
}
