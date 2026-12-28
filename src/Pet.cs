using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Windows.Forms;
using System.Web.Script.Serialization;
using System.Threading;
using System.Runtime.InteropServices;
using System.Drawing.Imaging;
using Map=System.Collections.Generic.Dictionary<string,object>;

class Session {
 public string FileName,Id="",Project="",Title="",State="等待活动",Step="",Pending="";
 public string ActivityLabel=""; public bool External; public string ReportedStatus="";
 public bool Active,Auxiliary; public int Done,Total; public long Offset; public DateTime Updated,Start,End;
 public DateTime PlanAdvanced,Eta,Earliest,Latest;
 // Four fixed buckets: other work, inspection, editing, verification.
 readonly double[] stepSeconds=new double[4];
 public int Phase,TestPercent=-1;
 public double PlanWeight,DoneWeight,CurrentWeight;
 DateTime stepSince;
 string testCall="";
 static readonly System.Text.RegularExpressions.Regex testCount=new System.Text.RegularExpressions.Regex(@"(?m)^.*?\b(Passed|Failed|Skipped)\s+.+?\[\s*(\d{1,3})%\]\s*$",System.Text.RegularExpressions.RegexOptions.IgnoreCase);
 public static int Kind(string text){
 string t=text.ToLowerInvariant();
 if(t.Contains("test")||t.Contains("验证")||t.Contains("测试")||t.Contains("检查结果")||t.Contains("build"))return 3;
 if(t.Contains("patch")||t.Contains("edit")||t.Contains("修改")||t.Contains("实现")||t.Contains("修复"))return 2;
 if(t.Contains("read")||t.Contains("search")||t.Contains("查看")||t.Contains("定位")||t.Contains("查找")||t.Contains("rg "))return 1;
 return 0;
 }
 void ObservePhase(int phase,DateTime time){
 if(phase==0)return;
 Phase=phase;

 }
 void UpdatePlan(IList list,DateTime time){
 if(Step!="")foreach(var entry in list){
 var item=entry as Map;
 if(Get(item,"step")==Step && Get(item,"status")=="completed"){
 int kind=Kind(Step);double duration=(time-stepSince).TotalSeconds;
 if(duration>0)stepSeconds[kind]=stepSeconds[kind]>0?0.7*stepSeconds[kind]+0.3*duration:duration;
 break;
 }}
 string prior=Step;Step="";Total=Done=0;PlanWeight=DoneWeight=CurrentWeight=0;
 double baseline=stepSeconds.Where(v=>v>0).DefaultIfEmpty(1).Average();
 foreach(var entry in list){
 var item=entry as Map;if(item==null)continue;
 string label=Get(item,"step"),status=Get(item,"status");
 double weight=stepSeconds[Kind(label)];if(weight<=0)weight=baseline;
 Total++;PlanWeight+=weight;
 if(status=="completed"){Done++;DoneWeight+=weight;}
 if(status=="in_progress"){Step=label;CurrentWeight=weight;}
 }
 if(prior!=Step)stepSince=time;
 }
 static JavaScriptSerializer json=new JavaScriptSerializer{MaxJsonLength=4000000};
 public static Map Parse(string s){return json.Deserialize<Map>(s);}
 public static string Get(Map m,string key){object v;return m!=null && m.TryGetValue(key,out v) && v!=null?v.ToString():"";}
 public string DisplayState {get{return Active && DateTime.UtcNow-Updated>TimeSpan.FromMinutes(20)?"近期无新活动":State;}}
 public string Caption {get{return Title!=""?Title:Project!=""?Project:"Codex 会话";}}
 public void Read(){
 if(Auxiliary)return;
 using(var f=new FileStream(FileName,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete)){
 if(f.Length<Offset){Offset=0;State="等待活动";Active=false;Total=Done=0;Step=Pending="";Array.Clear(stepSeconds,0,4);}
 if(f.Length==Offset)return;
 f.Position=Offset;
 using(var buf=new MemoryStream()){
 byte[] block=new byte[16384];int n;long pos=Offset;bool oversized=false;
 while((n=f.Read(block,0,block.Length))>0){int begin=0;for(int i=0;i<n;i++){if(block[i]!=10)continue;
 if(!oversized && buf.Length+i-begin<4000000){buf.Write(block,begin,i-begin);try{Apply(Parse(Encoding.UTF8.GetString(buf.GetBuffer(),0,(int)buf.Length)));}catch(ArgumentException){}catch(InvalidOperationException){}}
 if(Auxiliary)return; // The remaining bytes can include a complete copy of the parent's history.
 buf.SetLength(0);oversized=false;begin=i+1;Offset=pos+begin;}
 if(buf.Length+n-begin>=4000000)oversized=true;if(!oversized)buf.Write(block,begin,n-begin);pos+=n;}
 }}if(Updated==default(DateTime))Updated=File.GetLastWriteTimeUtc(FileName);
 }
 public void Apply(Map row){
 if(Auxiliary)return;
 object obj;if(!row.TryGetValue("payload",out obj))return;var p=obj as Map;if(p==null)return;
 string kind=Get(row,"type"),t=Get(p,"type"),name=Get(p,"name");DateTime time;
 if(!DateTime.TryParse(Get(row,"timestamp"),null,System.Globalization.DateTimeStyles.AdjustToUniversal,out time))time=DateTime.UtcNow;
 if(time>Updated)Updated=time;
 if(kind=="session_meta"){
  object source;var origin=p.TryGetValue("source",out source)?source as Map:null;
  string role=Get(p,"thread_source");
  Auxiliary=(origin!=null&&origin.ContainsKey("subagent"))||role=="subagent"||role=="guardian_review";
  Id=Get(p,"id");Project=Path.GetFileName(Get(p,"cwd").TrimEnd('\\','/'));return;}
 if(kind=="event_msg"){
 if(t=="task_started"||t=="turn_started"){Array.Clear(stepSeconds,0,4);Phase=0;ActivityLabel="";testCall="";TestPercent=-1;PlanWeight=DoneWeight=CurrentWeight=0;Active=true;Start=time;PlanAdvanced=time;State="思考中";Done=Total=0;Step=Pending="";}
 else if(t=="task_complete"||t=="turn_complete"||t=="turn_aborted"||t=="task_failed"){
 Active=false;End=time;Pending="";State=t=="turn_aborted"?"已中断":t=="task_failed"?"本轮失败":"本轮完成";}
 else if(Active && (t=="exec_approval_request"||t=="apply_patch_approval_request"||t=="request_permissions"))State="等待批准";
 else if(Active && t=="exec_command_output_delta" && testCall!="" && Get(p,"call_id")==testCall){
 string delta=Get(p,"delta");if(delta.Length<=8192 && delta.IndexOf('[')<0){try{delta=Encoding.UTF8.GetString(Convert.FromBase64String(delta));}catch(FormatException){}}if(delta.Length<=8192)foreach(System.Text.RegularExpressions.Match m in testCount.Matches(delta))
 TestPercent=Math.Max(TestPercent,Math.Min(100,int.Parse(m.Groups[2].Value)));
 }
 else if(Active && t=="exec_command_begin")State="运行命令";
 else if(Active && t=="exec_command_end")State="处理结果";
 return;}
 if(kind!="response_item"||!Active)return;
 if(t.EndsWith("call_output") && testCall!="" && Get(p,"call_id")==testCall){testCall="";TestPercent=-1;}
 if(t=="function_call"||t=="custom_tool_call"){
 Pending=Get(p,"call_id");
 int toolKind=Kind(name);
 string summary=name.Contains("update_running_summary")?Get(p,"arguments"):Get(p,"input");
 if(summary.Length<16000 && (name.Contains("update_running_summary") || summary.Contains("mcp__codex_app__update_running_summary"))){
 var hit=System.Text.RegularExpressions.Regex.Match(summary,@"(?:[""']?labels[""']?)\s*:\s*\[\s*[""']([^""'\r\n]{2,100})[""']");
 if(hit.Success)ActivityLabel=hit.Groups[1].Value;
 }
 if(name.EndsWith("exec_command")){
 string args=Get(p,"arguments");
 if(args.Length>0 && args.Length<8192)toolKind=Kind(Get(Parse(args),"cmd"));
 }
 if(name=="exec"||name=="functions.exec"){
 string input=Get(p,"input");
 if(input.Length>1024)input=input.Substring(0,1024);
 if(input.Contains("tools.apply_patch"))toolKind=2;
 else if(input.Contains("tools.exec_command"))toolKind=Kind(input);
 else if(input.Contains("search_query"))toolKind=1;
 }
 ObservePhase(toolKind,time);
 if(toolKind==3 && name.EndsWith("exec_command")){testCall=Pending;TestPercent=-1;}
 if(name.EndsWith("update_plan")){
 int previousDone=Done,previousTotal=Total;
 string args=Get(p,"arguments");if(args!=""){var plan=Parse(args);object list;if(plan.TryGetValue("plan",out list) && list is IList){UpdatePlan((IList)list,time);}}
 if(Done!=previousDone||Total!=previousTotal)PlanAdvanced=time;
 State="更新计划";}
 else if(name.Contains("request_user_input"))State="等待你的回复";
 else if(name.Contains("apply_patch"))State="编辑文件";
 else if(name.Contains("exec_command"))State="运行命令";
 else State="调用工具";
 }else if((t=="function_call_output"||t=="custom_tool_call_output") && Get(p,"call_id")==Pending){State="处理结果";Pending="";}
 else if(t=="reasoning" && Pending=="")State="思考中";
 }
}

class IslandProgress{
 public int Percent=-1;
 public bool Estimated;
 public int Done,Total;
 public string Label="";
 public string Reporting="";
 public string Detail="等待任务";

 static readonly string predictionFile=Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"timing","live.json");
 static DateTime predictionWrite;
 static Map predictions;
 internal static Map CurrentPrediction(Session session,DateTime now){
 try{
 var written=File.GetLastWriteTimeUtc(predictionFile);
 if((now-written).TotalSeconds>30)return null;
 if(written!=predictionWrite){predictions=Session.Parse(File.ReadAllText(predictionFile));predictionWrite=written;}
 object value;if(predictions==null||!predictions.TryGetValue(session.Id,out value))return null;
 var p=value as Map;
 if(p==null||Math.Abs((session.Start.ToUniversalTime()-new DateTime(1970,1,1,0,0,0,DateTimeKind.Utc)).TotalSeconds-Convert.ToDouble(p["start"]))>1)return null;
 return p;
 }catch(IOException){return null;}catch(UnauthorizedAccessException){return null;}catch(ArgumentException){return null;}catch(InvalidOperationException){return null;}
 }
 void SetTime(double elapsed,double remaining,bool rough){
  elapsed=Math.Max(0,elapsed);
  if(remaining<=0){
   // Keep the clock running between collector updates, including the first poll.
   remaining=Math.Max(60-elapsed,Math.Sqrt(60*Math.Max(60,elapsed))/3);
   rough=true;
  }
  Estimated=true;
  Percent=Math.Min(99,(int)(100*elapsed/(elapsed+remaining)));
  int seconds=(int)Math.Ceiling(remaining);
  if(seconds<=120)Detail=(rough?"粗估 ":"剩余约 ")+seconds+" 秒";
  else Detail=(rough?"粗估 ":"剩余约 ")+(seconds/60)+"分"+(seconds%60).ToString("00")+"秒";
 }

 public static IslandProgress Read(Session s,DateTime now){
  var result=new IslandProgress();
  if(s==null)return result;
  if(s.State=="本轮完成"){result.Percent=100;result.Detail="已完成";return result;}
  if(!s.Active){
   if(s.Total>0){
    result.Percent=(int)Math.Floor(100.0*s.Done/s.Total);
    result.Detail=s.Done+"/"+s.Total+" "+s.State;
   }else if(s.ReportedStatus=="recent")result.Detail="更新于 "+s.Updated.ToLocalTime().ToString("HH:mm");
   else result.Detail=s.State;
   return result;
  }

  double elapsed=Math.Max(0,(now-s.Start).TotalSeconds);
  if(s.External){
   result.Reporting=s.Total>0?"步骤上报":"云端估时";
   double remaining=(s.Eta-now).TotalSeconds;
   bool uncertain=(s.Latest-s.Earliest).TotalSeconds>remaining*.5;
   result.SetTime(elapsed,remaining,uncertain);
   return result;
  }

  result.Reporting=s.Total>0?"任务计划":"自动跟踪";
  var learned=CurrentPrediction(s,now);
  double remainingSeconds=0;
  bool rough=false;
  if(learned!=null){
   bool waiting=Convert.ToBoolean(learned["wait"]);
   double sincePoll=(now-predictionWrite).TotalSeconds;
   if(learned.ContainsKey("estimated")){
    var epoch=new DateTime(1970,1,1,0,0,0,DateTimeKind.Utc);
    sincePoll=(now-epoch).TotalSeconds-Convert.ToDouble(learned["estimated"]);
   }
   sincePoll=waiting?0:Math.Max(0,sincePoll);
   if(learned.ContainsKey("active"))elapsed=Convert.ToDouble(learned["active"])+sincePoll;
   if(learned.ContainsKey("done")){
    result.Reporting="步骤上报";
    result.Label=Session.Get(learned,"label");
    result.Done=Convert.ToInt32(learned["done"]);
    result.Total=Convert.ToInt32(learned["total"]);
   }
   if(waiting)result.Label="等待你的回复";
   if(learned.ContainsKey("mid")){
    bool extrapolated=learned.ContainsKey("rough")&&Convert.ToBoolean(learned["rough"]);
    remainingSeconds=Convert.ToDouble(learned["mid"])-(extrapolated?0:sincePoll);
    rough=extrapolated || (learned.ContainsKey("low") && learned.ContainsKey("high") &&
     Convert.ToDouble(learned["high"])-Convert.ToDouble(learned["low"])>remainingSeconds*.5);
   }
  }
  if(s.State.StartsWith("等待"))result.Label=s.State;
 if(result.Total==0 && s.Total>0 && (learned==null || !learned.ContainsKey("workers"))){
   // Native plans can supply a measured pace before a skill report is available.
   if(s.Done==s.Total)result.Label="正在收尾";
   else if(s.Done>0){
    double fraction=s.PlanWeight>0?s.DoneWeight/s.PlanWeight:(double)s.Done/s.Total;
    double planTime=(s.PlanAdvanced-s.Start).TotalSeconds;
    if(s.TestPercent>=0 && Session.Kind(s.Step)==3 && s.PlanWeight>0){
     fraction+=s.CurrentWeight*s.TestPercent/100/s.PlanWeight;
     planTime=elapsed;
    }
    if(fraction>0 && planTime/fraction>elapsed){
     remainingSeconds=planTime/fraction-elapsed;
     rough=false;
    }
   }
  }
  result.SetTime(elapsed,remainingSeconds,rough);
  return result;
 }
}

partial class MonitorData{
 readonly string root; DateTime scan,indexWrite; Dictionary<string,string> titles=new Dictionary<string,string>(); Dictionary<string,Session> sessions=new Dictionary<string,Session>();
 class TailStamp { public long Length; public DateTime Write,Activity; }
 readonly Dictionary<string,TailStamp> stamps=new Dictionary<string,TailStamp>();
 static readonly System.Text.RegularExpressions.Regex timestamp=new System.Text.RegularExpressions.Regex(@"(?:^|\n)\{""timestamp""\s*:\s*""([^""]+)""");
 DateTime LastEvent(FileInfo file){
 TailStamp cached;if(stamps.TryGetValue(file.FullName,out cached)&&cached.Length==file.Length&&cached.Write==file.LastWriteTimeUtc)return cached.Activity;
 DateTime activity=file.LastWriteTimeUtc;
 try{using(var stream=new FileStream(file.FullName,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete)){
 long end=stream.Length;byte[] chunk=new byte[8192];string overlap="";
 while(end>0){int count=(int)Math.Min(chunk.Length,end);stream.Position=end-count;int read=stream.Read(chunk,0,count);
 string part=Encoding.UTF8.GetString(chunk,0,read)+overlap;var matches=timestamp.Matches(part);
 if(matches.Count>0&&DateTime.TryParse(matches[matches.Count-1].Groups[1].Value,null,System.Globalization.DateTimeStyles.AdjustToUniversal,out activity))break;
 overlap=part.Substring(0,Math.Min(128,part.Length));end-=count;}
 }}catch(IOException){return activity;}
 stamps[file.FullName]=new TailStamp{Length=file.Length,Write=file.LastWriteTimeUtc,Activity=activity};return activity;
 }
 public static List<Session> Drawer(List<Session> list){return list.Where(s=>s.Id!="").GroupBy(s=>s.Id).Select(g=>g.OrderByDescending(s=>s.Updated).First()).OrderByDescending(s=>s.Active && s.Updated>DateTime.UtcNow.AddMinutes(-20)).ThenByDescending(s=>s.Updated).Take(3).ToList();}
 public MonitorData(string path){root=path;}
 public List<Session> Refresh(){
 string index=Path.Combine(root,"session_index.jsonl");
 if(File.Exists(index)&&File.GetLastWriteTimeUtc(index)!=indexWrite){using(var f=new FileStream(index,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete))using(var rd=new StreamReader(f)){string l;while((l=rd.ReadLine())!=null){try{var m=Session.Parse(l);titles[Session.Get(m,"id")]=Session.Get(m,"thread_name");}catch(ArgumentException){}catch(InvalidOperationException){}}}indexWrite=File.GetLastWriteTimeUtc(index);}
 if(DateTime.UtcNow>=scan){scan=DateTime.UtcNow.AddSeconds(5);string folder=Path.Combine(root,"sessions");
 if(Directory.Exists(folder)){var files=new DirectoryInfo(folder).EnumerateFiles("rollout-*.jsonl",SearchOption.AllDirectories).Select(x=>new {File=x,Time=LastEvent(x)}).Where(x=>x.Time>DateTime.UtcNow.AddDays(-1)).OrderByDescending(x=>x.Time).Select(x=>x.File);
 var next=new Dictionary<string,Session>();int visible=0;
 foreach(var f in files){
  Session s;if(!sessions.TryGetValue(f.FullName,out s))s=new Session{FileName=f.FullName};
  try{s.Read();}catch(IOException){continue;}
  next[f.FullName]=s;if(!s.Auxiliary&&++visible==24)break;
 }sessions=next;}}
 foreach(var s in sessions.Values){try{s.Read();if(s.Auxiliary)continue;
 if(s.Active&&s.Updated<DateTime.UtcNow.AddMinutes(-19)){
  var prediction=IslandProgress.CurrentPrediction(s,DateTime.UtcNow);
  if(prediction!=null&&prediction.ContainsKey("workers"))s.Updated=DateTime.UtcNow;
 }
 string title;if(titles.TryGetValue(s.Id,out title))s.Title=title;}catch(IOException){}}
 return Merge(sessions.Values.ToList(),DateTime.UtcNow);}
}

partial class Island:Form{
 public Session Current; public bool Edge;
 public IslandProgress Progress=new IslandProgress();
 public bool LeftDock; public Action<Point> DockRequest; public Action<Point> Home;
 Point press,baseLocation; bool tracking,moved,homed; long atTop;
 readonly Stopwatch gestureClock=Stopwatch.StartNew();
 readonly System.Windows.Forms.Timer gesture=new System.Windows.Forms.Timer{Interval=50};
 public ScaleGrip Grip;int sideHeight=323;
 float zoom {get{return Grip==null?1:Grip.Value;}}
 const int PillWidth=231,PillHeight=74; int animatedWidth=PillWidth;
 int logicalWidth{get{return Side?268:Edge?Rail:animatedWidth;}}
 void ApplySize(){ClientSize=new Size((int)Math.Round(logicalWidth*zoom),(int)Math.Round((Side?sideHeight:Edge?144:PillHeight)*zoom));Round();Invalidate();}
 public void SyncScale(){if(Grip!=null)Grip.Reload();}
 public const int Rail=80;
 public void PlaceDock(){var a=Screen.FromPoint(new Point(Left+Width/2,Top+Height/2)).WorkingArea;
 Location=new Point(LeftDock?a.Left:a.Right-Width,Math.Max(a.Top,Math.Min(a.Bottom-Height,Top)));}
 void GestureMove(){
 if(!tracking||homed)return;var c=Cursor.Position;int dx=c.X-press.X,dy=c.Y-press.Y;
 if(!moved && Math.Abs(dx)+Math.Abs(dy)<5)return;moved=true;
 var a=Screen.FromPoint(c).WorkingArea;
 if(c.Y<=a.Top+5){if(atTop<0)atTop=gestureClock.ElapsedMilliseconds;
 if(gestureClock.ElapsedMilliseconds-atTop>=2000){homed=true;tracking=false;gesture.Stop();Capture=false;Home(c);return;}}
 else atTop=-1;
 if(Edge){Top=Math.Max(a.Top,Math.Min(a.Bottom-Height,baseLocation.Y+dy));}
 else Location=new Point(Math.Max(a.Left,Math.Min(a.Right-Width,baseLocation.X+dx)),Math.Max(a.Top,Math.Min(a.Bottom-Height,baseLocation.Y+dy)));
 }
  public bool Side; public List<Session> Rows=new List<Session>();public Action<int> Hit;int scroll;
 static Color ink=Theme.Dock,muted=Theme.MutedLight;
 readonly ToolTip tips=new ToolTip();
 Font small=new Font("Microsoft YaHei UI",12,GraphicsUnit.Pixel),large=new Font("Microsoft YaHei UI",15,FontStyle.Bold,GraphicsUnit.Pixel);
 public Island(bool side,bool edge=false){Edge=edge;Side=side;AutoScaleMode=AutoScaleMode.None;FormBorderStyle=FormBorderStyle.None;ShowInTaskbar=false;TopMost=true;BackColor=ink;DoubleBuffered=true;StartPosition=FormStartPosition.Manual;Size=side?new Size(268,323):edge?new Size(Rail,143):new Size(PillWidth,PillHeight);

 if(!Side&&!Edge)tips.SetToolTip(this,"点头像查看估时与反馈，滚轮或点圆环切换任务，点卡片看项目");Disposed+=(o,e)=>{tips.Dispose();small.Dispose();large.Dispose();gesture.Dispose();};
 if(!Side&&!Edge)InitCards();
 Grip=new ScaleGrip(this,Side||Edge?"sidebar":"island",Side||Edge?1.25f:1.65f,n=>ApplySize(),()=>Edge&&!LeftDock);ApplySize();gesture.Tick+=(o,e)=>GestureMove();
 MouseDown+=(o,e)=>{if(Side||e.Button!=MouseButtons.Left)return;tracking=true;moved=homed=false;atTop=-1;press=Cursor.Position;baseLocation=Location;Capture=true;gesture.Start();};
 MouseMove+=(o,e)=>GestureMove();
 MouseCaptureChanged+=(o,e)=>{if(!Capture){tracking=false;gesture.Stop();}};
 MouseUp+=(o,e)=>{if(e.Button!=MouseButtons.Left)return;tracking=false;gesture.Stop();Capture=false;
 if(homed)return;if(moved&&!Side){var c=Cursor.Position;var a=Screen.FromPoint(c).WorkingArea;
 if(!Edge && (c.X<=a.Left+16||c.X>=a.Right-17))DockRequest(c);return;}
 int mx=(int)(e.X/zoom),my=(int)(e.Y/zoom);if(!Side&&!Edge && mx>=RingStart && cards.Count>0){int slot=Math.Min(VisibleRings-1,(mx-RingStart)/RingPitch);SelectCard(FirstRing+slot,1);return;}if(!Side&&!Edge&&mx<74){if(Hit!=null)Hit(-5);return;}if(Edge){
 if(Hit!=null && my<134)Hit(my<74?-5:-4);
 return;}
 if(Hit!=null)Hit(!Side?-1:my<48?-2:my>=90?(my-90)/38+scroll:-3);};
 MouseWheel+=(o,e)=>{if(!Side&&!Edge){if(cards.Count>1)SelectCard((index-Math.Sign(e.Delta)+cards.Count)%cards.Count,-Math.Sign(e.Delta));return;}scroll=Math.Max(0,Math.Min(Math.Max(0,Rows.Count-6),scroll-Math.Sign(e.Delta)));Invalidate();};}
 protected override void WndProc(ref Message m){if(m.Msg==0x21){m.Result=(IntPtr)3;return;}base.WndProc(ref m);}
 bool alphaIsland;
 AlphaSurface layer;
 protected override CreateParams CreateParams{get{var cp=base.CreateParams;if(alphaIsland)cp.ExStyle|=0x80000;return cp;}}
 protected override void OnShown(EventArgs e){base.OnShown(e);if(alphaIsland)PresentLayer();}
 void PresentLayer(){
 if(!IsHandleCreated || Width<1 || Height<1)return;
 if(layer==null || layer.Size!=Size){if(layer!=null)layer.Dispose();layer=new AlphaSurface(Size);}
 layer.Draw(Handle,Location,PaintIslandFrame);
 }
 protected override bool ShowWithoutActivation{get{return true;}}
 public void FitRows(){int h=96+38*Math.Max(1,Math.Min(6,Rows.Count));if(Side && sideHeight!=h){sideHeight=h;ApplySize();}}
 void Round(){
 if(!Side&&!Edge){
 using(var path=Theme.Round(new Rectangle(75,14,logicalWidth-75,48),18))
 using(var perch=new GraphicsPath())
 using(var scale=new Matrix()){
 perch.AddRectangle(new Rectangle(0,0,75,74));
 scale.Scale(zoom,zoom);path.Transform(scale);perch.Transform(scale);
 var shape=new Region(path);shape.Union(perch);var previous=Region;Region=shape;if(previous!=null)previous.Dispose();
 }return;}
 int d=Edge?24:Side?24:Height-1;using(var p=new GraphicsPath()){p.AddArc(0,0,d,d,180,90);p.AddArc(Width-d,0,d,d,270,90);p.AddArc(Width-d,Height-d,d,d,0,90);p.AddArc(0,Height-d,d,d,90,90);p.CloseFigure();var old=Region;Region=new Region(p);if(old!=null)old.Dispose();}}
 void Txt(Graphics g,string text,int x,int y,int w,bool bold,Color c){using(var brush=new SolidBrush(c))using(var fmt=new StringFormat{Trimming=StringTrimming.EllipsisCharacter,FormatFlags=StringFormatFlags.NoWrap})g.DrawString(text,bold?large:small,brush,new RectangleF(x+2,y+1,w,bold?26:22),fmt);}
 void RailLabel(Graphics g){
 using(var brush=new SolidBrush(Theme.MutedLight))
 using(var format=new StringFormat{Alignment=StringAlignment.Center,LineAlignment=StringAlignment.Center})
 g.DrawString("反馈",small,brush,new RectangleF(0,55,Rail,20),format);
 }
 protected override void OnPaint(PaintEventArgs e){PaintIslandFrame(e.Graphics);}
 void PaintIslandFrame(Graphics g){var save=g.Save();g.ScaleTransform(zoom,zoom);PaintBody(g);g.Restore(save);Grip.Draw(g);}
 void PaintBody(Graphics g){int Width=logicalWidth,Height=(int)(ClientSize.Height/zoom);g.SmoothingMode=SmoothingMode.AntiAlias;var s=Current;var color=s!=null&&s.State.StartsWith("等待")?Color.Wheat:s!=null&&!s.Active?Color.LightSteelBlue:Theme.Lilac;
 g.InterpolationMode=InterpolationMode.HighQualityBicubic;
 int pose=s==null?0:s.Active?(s.State.StartsWith("等待")?2:1):s.State=="本轮完成"&&DateTime.UtcNow-s.Updated<TimeSpan.FromSeconds(45)?3:0;
 if(Edge){
 Theme.Draw(g,new Rectangle((Rail-49)/2,5,49,49),pose,true);RailLabel(g);
 var circle=new Rectangle((Rail-50)/2,82,50,50);
 using(var pen=new Pen(Theme.Track,5))g.DrawEllipse(pen,circle);
 var dockProgress=IslandProgress.Read(s,DateTime.UtcNow);
 if(dockProgress.Percent>0)using(var grad=new LinearGradientBrush(circle,Theme.Glow,Color.FromArgb(167,179,238),60))using(var pen=new Pen(grad,5)){pen.StartCap=pen.EndCap=LineCap.Round;g.DrawArc(pen,circle,-90,3.6f*dockProgress.Percent);}
 string dockText=dockProgress.Estimated?dockProgress.Percent+"%":s!=null&&s.Total>0?s.Done+"/"+s.Total:"·";
 using(var b=new SolidBrush(Color.White))using(var fmt=new StringFormat{Alignment=StringAlignment.Center,LineAlignment=StringAlignment.Center})g.DrawString(dockText,large,b,circle,fmt);
 return;}
 if(!Side){
 DrawCards(g);return;
 }
 int x=14,y=39;
 Txt(g,"项目进度",12,8,160,true,Color.White);using(var rule=new Pen(Theme.Track))g.DrawLine(rule,16,35,Width-15,35);Txt(g,"收起 ›",209,10,54,false,muted);
 bool finished=s!=null && s.State=="本轮完成";
 string state=s==null?"Codex":s.DisplayState;
 Txt(g,Side&&s!=null?s.Caption:state,x,y,Width-x-62,true,Color.White);
 int w=Width-x-15;
 var progress=IslandProgress.Read(s,DateTime.UtcNow);
 bool measured=s!=null && (s.Total>0||progress.Total>0);
 var meter=new Rectangle(x+3,y+29,w-4,5);
 if(progress.Estimated||measured||finished){
 string number=progress.Total>0?progress.Done+"/"+progress.Total:measured?s.Done+"/"+s.Total:finished?"✓":progress.Percent+"%";
 using(var fmt=new StringFormat(StringFormat.GenericTypographic){Alignment=StringAlignment.Far,LineAlignment=StringAlignment.Center})
 using(var brush=new SolidBrush(color))g.DrawString(number,small,brush,new RectangleF(Width-64,y+1,48,22),fmt);
 Theme.Meter(g,meter,progress.Percent,100,Theme.Track,finished?Theme.Success:Theme.Glow);
 }else{
 string detail=s==null?"等待本地会话":s.Active?progress.Detail:"暂无步骤数据";
 Txt(g,detail,x,y+22,w,false,muted);
 }
 scroll=Math.Min(scroll,Math.Max(0,Rows.Count-6));
 for(int j=0;j<6 && j+scroll<Rows.Count;j++){var row=Rows[j+scroll];int top=90+38*j;if(row==s)using(var b=new SolidBrush(Color.FromArgb(54,65,88)))g.FillRectangle(b,9,top,Width-18,37);
 Txt(g,row.Caption,16,top+1,Width-34,false,Color.White);
 var metric=row==s?progress:IslandProgress.Read(row,DateTime.UtcNow);
 string source=metric.Reporting==""?row.DisplayState:metric.Reporting;
 string desc=source+"  ·  "+(row.Active?metric.Detail:row.Updated.ToLocalTime().ToString("HH:mm"));
 string action=metric.Label!=""?metric.Label:row.Step;
 if(action!="")desc+="  ·  "+action;
 Txt(g,desc,16,top+18,Width-34,false,muted);}
 }
}

class Pet:ApplicationContext{
 Island pill,side,edge;MonitorData data;System.Windows.Forms.Timer timer=new System.Windows.Forms.Timer();DateTime nextPoll;string pin="";
 System.Diagnostics.Process trainer;
 void StartTrainer(string root){
 if(trainer!=null&&!trainer.HasExited)return;
 if(trainer!=null){trainer.Dispose();trainer=null;}
 string script=Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"timing_model.py");
 if(!File.Exists(script))return;
 string python="pythonw.exe";
 try{
  string cfg=Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"runtime.json");
  if(File.Exists(cfg)){
   string bin=Session.Get(Session.Parse(File.ReadAllText(cfg)),"python");
   if(!String.IsNullOrEmpty(bin)&&Path.IsPathRooted(bin)){
    string quiet=Path.Combine(Path.GetDirectoryName(bin),"pythonw.exe");
    if(File.Exists(quiet))python=quiet;
   }
  }
 }catch(IOException){}catch(ArgumentException){}catch(InvalidOperationException){}catch(UnauthorizedAccessException){}
 try{trainer=Process.Start(new ProcessStartInfo(python,"\""+script+"\" \""+root+"\" --parent "+Process.GetCurrentProcess().Id){UseShellExecute=false,CreateNoWindow=true});}
 catch(System.ComponentModel.Win32Exception){}
 }
 public EventWaitHandle Wake;
 Feedback feedback;
 void ShowFeedback(){
  if(feedback==null||feedback.IsDisposed){feedback=new Feedback();feedback.Show();}
  else {feedback.WindowState=FormWindowState.Normal;feedback.Activate();}
 }
 public Pet(string root){data=new MonitorData(root);StartTrainer(root);var supervisor=new System.Windows.Forms.Timer{Interval=60000};supervisor.Tick+=(o,e)=>StartTrainer(root);supervisor.Start();timer.Interval=350;timer.Tick+=(o,e)=>Tick();timer.Start();}
 bool docked; bool placed;
 void Toggle(){if(side.Visible)side.Hide();else {side.SyncScale();side.Show();}}
 void Restore(Point point){var a=Screen.FromPoint(point).WorkingArea;docked=false;edge.Hide();side.Hide();pill.Location=new Point(a.Left+(a.Width-pill.Width)/2,a.Top);pill.Show();}
 void DockAt(Point point){var a=Screen.FromPoint(point).WorkingArea;docked=true;edge.SyncScale();pill.Hide();side.Hide();edge.LeftDock=point.X<a.Left+a.Width/2;edge.Location=new Point(edge.LeftDock?a.Left:a.Right-Island.Rail,Math.Max(a.Top,Math.Min(a.Bottom-edge.Height,point.Y-edge.Height/2)));edge.PlaceDock();edge.Show();}

 void Tick(){
 var now=DateTime.UtcNow;
 if(Wake!=null && Wake.WaitOne(0) && pill!=null)Restore(Cursor.Position);
 timer.Interval=350;if(pill==null){pill=new Island(false);side=new Island(true);edge=new Island(false,true);pill.Home=edge.Home=Restore;pill.DockRequest=DockAt;
 edge.Hit=i=>{if(i==-5)ShowFeedback();else Toggle();};
 pill.Hit=i=>{if(i==-5)ShowFeedback();else {side.Current=pill.Current;Toggle();}};
 side.Hit=i=>{if(i==-2)Toggle();else if(i>=0 && i<side.Rows.Count){pin=side.Rows[i].Id;nextPoll=DateTime.MinValue;}};
 var menu=new ContextMenuStrip();
 menu.Items.Add("估时统计与反馈…",null,(o,e)=>ShowFeedback());
 menu.Items.Add(new ToolStripSeparator());
 menu.Items.Add("回到顶部中央",null,(o,e)=>Restore(Cursor.Position));menu.Items.Add("贴到屏幕右侧",null,(o,e)=>{var a=Screen.FromPoint(Cursor.Position).WorkingArea;DockAt(new Point(a.Right-1,a.Top+a.Height/2));});menu.Items.Add("自动跟随活跃会话",null,(o,e)=>{pin="";nextPoll=DateTime.MinValue;});menu.Items.Add("展开 / 收起侧边栏",null,(o,e)=>Toggle());menu.Items.Add("退出桌宠",null,(o,e)=>ExitThread());pill.ContextMenuStrip=menu;side.ContextMenuStrip=edge.ContextMenuStrip=menu;}
 var area=Screen.FromControl(docked?edge:pill).WorkingArea;if(!placed){Restore(Screen.PrimaryScreen.Bounds.Location);placed=true;}
 side.Location=new Point(area.Right-side.Width-10,area.Top+84);if(docked){if(!edge.Visible)edge.Show();}else if(!pill.Visible)pill.Show();
 if(now>=nextPoll){nextPoll=now.AddSeconds(1);try{var list=data.Refresh();var selected=list.FirstOrDefault(s=>pin!=""&&s.Id==pin)??list.FirstOrDefault();side.Rows=list;side.FitRows();pill.UpdateCards(list,selected,pin,now);side.Current=pill.Current;edge.Current=selected;}catch(IOException){}catch(UnauthorizedAccessException){}pill.Invalidate();side.Invalidate();edge.Invalidate();}
 else {if(side.Visible && side.Current!=pill.Current){side.Current=pill.Current;side.Invalidate();}if(pill.Visible)pill.Invalidate();if(edge.Visible)edge.Invalidate();}
 }
 [System.Runtime.InteropServices.DllImport("user32")] static extern bool SetProcessDpiAwarenessContext(IntPtr context);
 [STAThread] static int Main(string[] args){try{SetProcessDpiAwarenessContext((IntPtr)(-4));}catch(EntryPointNotFoundException){}string root=Environment.GetEnvironmentVariable("CODEX_HOME");if(string.IsNullOrEmpty(root)){string cfg=Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"data-root.txt");root=File.Exists(cfg)?File.ReadAllText(cfg).Trim():Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),".codex");}
 if(args.Length==2 && (args[0]=="--probe"||args[0]=="--probe-drawer")){var rows=new MonitorData(args[1]).Refresh();if(args[0]=="--probe-drawer")rows=MonitorData.Drawer(rows);foreach(var s in rows)Console.WriteLine("{0} {1}/{2} {3}",s.State,s.Done,s.Total,s.Id);return rows.Count==0?1:0;}
 bool first;
 using(var mutex=new Mutex(true,@"Local\CodexPetClass",out first))
 using(var wake=new EventWaitHandle(false,EventResetMode.AutoReset,@"Local\CodexPetClassWake")){
  if(!first){wake.Set();return 0;}
  Application.EnableVisualStyles();
  Application.Run(new Pet(root){Wake=wake});
 }
 return 0;
 }
}

partial class Island {
 const int RingStart=190,RingPitch=34;
 readonly List<Session> cards=new List<Session>();
 readonly Dictionary<Session,IslandProgress> metrics=new Dictionary<Session,IslandProgress>();
 readonly Stopwatch cardClock=Stopwatch.StartNew();
 readonly System.Windows.Forms.Timer cardTimer=new System.Windows.Forms.Timer();
 Font ringFont;
 int index,slideDirection;long rotateAt,slideAt;Session outgoing;string lastPin="";
 int ringCapacity=1;
 int VisibleRings{get{return Math.Min(ringCapacity,cards.Count);}}
 int FirstRing{get{return Math.Max(0,index+1-VisibleRings);}}
 int TargetWidth{get{return PillWidth+Math.Max(0,VisibleRings-1)*RingPitch;}}
 static readonly Color CardPaper=Color.FromArgb(255,253,243),CardInk=Color.FromArgb(38,51,63),CardMuted=Color.FromArgb(72,88,93),CardTrack=Color.FromArgb(210,216,202);
 static readonly Color[] CardColors={Color.FromArgb(109,83,154),Color.FromArgb(53,115,96),Color.FromArgb(43,103,154),Color.FromArgb(164,88,48)};
 Color CardColor(int position){return CardColors[position%CardColors.Length];}
 void InitCards(){
 alphaIsland=true;
 MouseDown+=(o,e)=>{if(e.Button==MouseButtons.Left && e.X<74*zoom){petPressed=true;Invalidate();}};
 MouseUp+=(o,e)=>ReleasePet();
 MouseCaptureChanged+=(o,e)=>{if(!Capture)ReleasePet();};
 ringFont=new Font("Segoe UI",9,FontStyle.Bold,GraphicsUnit.Pixel);
 cardTimer.Interval=30;cardTimer.Tick+=(o,e)=>CardTick();
 VisibleChanged+=(o,e)=>{if(Visible){rotateAt=cardClock.ElapsedMilliseconds+3000;cardTimer.Start();}else cardTimer.Stop();};
 Disposed+=(o,e)=>{cardTimer.Dispose();ringFont.Dispose();if(layer!=null)layer.Dispose();};
 }
 public void UpdateCards(List<Session> rows,Session selected,string pin,DateTime now){
 int available=(int)(Screen.FromControl(this).WorkingArea.Width/zoom);
 ringCapacity=1+Math.Max(0,available-PillWidth)/RingPitch;
 var live=rows.Where(r=>r.Active && r.Id!="" && now-r.Updated<TimeSpan.FromMinutes(20)).GroupBy(r=>r.Id).Select(g=>g.First()).ToList();

 if(selected!=null && (live.Count==0 || (pin!="" && !live.Any(r=>r.Id==selected.Id))))live.Insert(0,selected);
 var before=Current;int oldCount=cards.Count;
 // Poll ordering follows recent activity. Keep existing slots stable across polls.
 var next=cards.Select(r=>live.FirstOrDefault(s=>s.Id==r.Id)).Where(r=>r!=null).ToList();
 next.AddRange(live.Where(r=>!next.Any(s=>s.Id==r.Id)));
 cards.Clear();cards.AddRange(next);
 index=Math.Max(0,cards.FindIndex(s=>before!=null && s.Id==before.Id));
 if(pin!=lastPin && selected!=null)index=Math.Max(0,cards.IndexOf(selected));
 lastPin=pin;Current=cards.Count==0?null:cards[index];
 metrics.Clear();foreach(var s in cards)metrics[s]=IslandProgress.Read(s,now);
 if(Current!=before||oldCount<2){outgoing=null;rotateAt=cardClock.ElapsedMilliseconds+3000;}
 if(outgoing!=null&&!metrics.ContainsKey(outgoing))outgoing=null;
 Progress=Current==null?new IslandProgress():metrics[Current];
 }
 void CardTick(){
 long now=cardClock.ElapsedMilliseconds;
 AnimateCompanion(now,PointToClient(Cursor.Position));
 if(animatedWidth!=TargetWidth){
 int d=TargetWidth-animatedWidth;animatedWidth+=Math.Sign(d)*Math.Min(Math.Abs(d),Math.Max(2,Math.Abs(d)/3));ApplySize();
 var area=Screen.FromControl(this).WorkingArea;if(Right>area.Right)Left=Math.Max(area.Left,area.Right-Width);
 }
 if(cards.Count>1 && now>=rotateAt && !tracking && (ContextMenuStrip==null||!ContextMenuStrip.Visible))SelectCard((index+1)%cards.Count,1);
 if(outgoing!=null){if(now-slideAt>=210)outgoing=null;Invalidate();}
 if(Visible)PresentLayer();
 }
 void SelectCard(int target,int direction){
 if(target<0||target>=cards.Count)return;
 long now=cardClock.ElapsedMilliseconds;rotateAt=now+3000;
 if(target==index)return;
 outgoing=SystemInformation.IsMenuAnimationEnabled?Current:null;slideDirection=direction;slideAt=now;
 index=target;Current=cards[index];Progress=metrics[Current];nodAt=now;Invalidate();
 }
 string ActionText(Session s){
 if(s==null)return "等待任务";if(s.External&&s.Active&&s.ReportedStatus=="active")return s.Title;if(s.External&&s.ReportedStatus=="recent")return "最近活动";
 if(!s.Active||s.DisplayState.StartsWith("等待")||s.DisplayState=="近期无新活动")return s.DisplayState;
 if(s.Step!="")return s.Step;
 if(s.ActivityLabel!="")return s.ActivityLabel;
 if(s.State=="处理结果"||s.State=="调用工具"||s.State=="运行命令"){
 if(s.Phase==1)return "查看文件";if(s.Phase==2)return "编辑文件";if(s.Phase==3)return "检查运行结果";
 if(s.Caption!="Codex 会话")return s.Caption;
 }return s.DisplayState;
 }
 static readonly System.Text.RegularExpressions.Regex filler=new System.Text.RegularExpressions.Regex(@"^(?:正在|开始|继续|准备|已开始|我会|我将|目前正在|接下来将|先)+|[。！!…]+$|\.{3,}",System.Text.RegularExpressions.RegexOptions.Compiled);
 static string CompactAction(Graphics g,string source,Font font,int width,string fallback){
 string text=filler.Replace((source??"").Trim(),"").Replace("…","").Trim();
 Func<string,bool> fits=v=>v.Length>0 && g.MeasureString(v,font,Int32.MaxValue,StringFormat.GenericTypographic).Width<=width;
 if(fits(text))return text;
 string lower=text.ToLowerInvariant();
 string verb="",noun="";
 foreach(var term in ActionVerbs){if(term.Value.Any(lower.Contains)){verb=term.Key;break;}}
 foreach(var term in ActionObjects){if(term.Value.Any(lower.Contains)){noun=term.Key;break;}}
 if(noun!="" && verb!="" && !verb.EndsWith(noun) && fits(verb+noun))return verb+noun;
 if(noun!="" && fits(noun+"处理"))return noun+"处理";
 foreach(string part in System.Text.RegularExpressions.Regex.Split(text,"[，,。；;：:、]|并且|同时|然后|以及|并")){
 string phrase=filler.Replace(part.Trim(),"");if(fits(phrase))return phrase;
 }
 if(verb!="")return verb+"中";return fallback;
 }
 static KeyValuePair<string,string[]> Terms(string word,params string[] matches){return new KeyValuePair<string,string[]>(word,matches);}
 static readonly KeyValuePair<string,string[]>[] ActionVerbs={
 Terms("检查","核对","检查","验证","verify","inspect"),Terms("修复","修复","修正","fix"),Terms("运行","运行","执行","run"),
 Terms("测试","测试","test"),Terms("更新","更新","修改","调整","改进","替换","update","edit"),Terms("构建","编译","构建","build"),
 Terms("整理","整理","汇总","总结","梳理"),Terms("读取","读取","阅读","read"),Terms("查找","搜索","查找","search"),Terms("生成","生成","创建","制作","generate")};
 static readonly KeyValuePair<string,string[]>[] ActionObjects={
 Terms("布局测试","布局测试","layout test"),Terms("截图","截图","快照","screenshot"),Terms("动画","动画","动效","animation"),Terms("布局","布局","排版","layout"),
 Terms("进度条","进度条"),Terms("任务卡","任务卡"),Terms("配置","配置","config"),Terms("会话","会话","session"),Terms("数据","数据","dataset"),
 Terms("代码","代码","源码","code"),Terms("文件","文件","file"),Terms("测试","测试","test"),Terms("项目","项目","project")};
 void DrawCard(Graphics g,Session s,int y,int position){
 IslandProgress p;if(s==null||!metrics.TryGetValue(s,out p))p=Progress;
 string detail=p.Detail;
 var clip=g.Save();g.TranslateTransform(0,y);
 const int width=99;
 string fallback=s!=null&&s.Active?"任务进行中":"等待任务";
 string title=CompactAction(g,p.Label!=""?p.Label:ActionText(s),large,width,fallback);
 Font titleFont=large;
 if(s!=null&&s.External&&s.ReportedStatus=="active"&&!String.IsNullOrWhiteSpace(s.Title)){
  title=s.Title;
  if(g.MeasureString(title,large,Int32.MaxValue,StringFormat.GenericTypographic).Width>width)titleFont=small;
  if(g.MeasureString(title,titleFont,Int32.MaxValue,StringFormat.GenericTypographic).Width>width){
   var parts=System.Globalization.StringInfo.ParseCombiningCharacters(title);
   int count=Math.Min(15,parts.Length-1);
   while(count>1&&g.MeasureString(title.Substring(0,parts[count])+"…",titleFont,Int32.MaxValue,StringFormat.GenericTypographic).Width>width)count--;
   if(count>0)title=title.Substring(0,parts[count])+"…";
  }
 }
 if(g.MeasureString(detail,small).Width>width)detail=detail.Replace("剩余约 ","约 ");
 if(g.MeasureString(detail,small).Width>width)detail=detail.Replace("粗估 ","约").Replace(" ","");
 using(var ink=new SolidBrush(CardInk))g.DrawString(title,titleFont,ink,0,titleFont==large?0:2,StringFormat.GenericTypographic);
 using(var ink=new SolidBrush(CardMuted))g.DrawString(detail,small,ink,0,18,StringFormat.GenericTypographic);
 Theme.Meter(g,new Rectangle(0,36,93,3),Math.Max(0,p.Percent),100,CardTrack,CardColor(position));
 g.Restore(clip);
 }
 // Pointer proximity is sampled without activating the floating window.
 bool petPressed;
 double attention,velocity,lean,compression;
 long nodAt=-2000,lastMotion;
 void ReleasePet(){if(petPressed){petPressed=false;Invalidate();}}
 internal void AnimateCompanion(long now,Point mouse){

 double dx=mouse.X/zoom-38,dy=mouse.Y/zoom-36;
 double target=Math.Max(0,1-Math.Sqrt(dx*dx+dy*dy)/92);
 double aim=target*Math.Max(-1,Math.Min(1,dx/24));
 double dt=Math.Min(.045,Math.Max(.001,(now-lastMotion)/1000.0));lastMotion=now;
 double old=attention,oldLean=lean,oldPress=compression;
 double press=petPressed?1:0;
 if(SystemInformation.IsMenuAnimationEnabled){
 velocity+=(130*(target-attention)-17*velocity)*dt;
 attention+=velocity*dt;lean+=(aim-lean)*Math.Min(1,dt*14);
 compression+=(press-compression)*Math.Min(1,dt*19);
 }else{attention=target>.2?1:0;velocity=0;lean=0;compression=press;}
 if(SystemInformation.IsMenuAnimationEnabled || Math.Abs(attention-old)+Math.Abs(lean-oldLean)+Math.Abs(compression-oldPress)>.001 || now-nodAt<420)
 Invalidate(new Rectangle(0,0,(int)Math.Ceiling(76*zoom),Height));
 }
 enum SwingState{Idle,Working,Finished}
 SwingState swingState;long swingStart;
 SwingState SwingMode(){
 if(Current==null)return SwingState.Idle;
 if(Current.State=="本轮完成")return SwingState.Finished;
 if(!Current.Active || Current.DisplayState.StartsWith("等待") || Current.DisplayState=="近期无新活动" || Progress.Detail.StartsWith("等待"))return SwingState.Idle;
 return SwingState.Working;
 }
 void DrawSlip(Graphics g,float x,float y,bool stamped){
 var r=new RectangleF(x-5,y-4,10,8);
 using(var b=new SolidBrush(CardPaper))g.FillRectangle(b,r);
 using(var p=new Pen(CardMuted,1))g.DrawRectangle(p,r.X,r.Y,r.Width,r.Height);
 using(var p=new Pen(stamped?CardColor(1):CardMuted,1.2f)){
 if(stamped)g.DrawLines(p,new[]{new PointF(x-3,y),new PointF(x-1,y+2),new PointF(x+3,y-2)});else g.DrawLine(p,x-3,y,x+3,y);}
 }
 void DrawCompanion(Graphics g){
 SwingState mode=SwingMode();long now=cardClock.ElapsedMilliseconds;
 if(mode!=swingState){swingStart=now;swingState=mode;}
 bool animate=SystemInformation.IsMenuAnimationEnabled;
 double t=animate?(now-swingStart)/1000.0:0,work=t%4.4/4.4,celebrate=t%5.6;
 double phase=work*2*Math.PI;
 double sway=mode==SwingState.Working?-Math.Cos(phase)*.22:Math.Sin(t*1.25)*(mode==SwingState.Idle?.085:.055);
 float x=37+(float)(50*Math.Sin(sway)),seat=65+(float)(50*(Math.Cos(sway)-1));
 using(var rope=new Pen(Color.FromArgb(111,105,128),1.4f)){
 g.DrawLine(rope,22,0,x-14,seat);g.DrawLine(rope,51,0,x+14,seat);}
 using(var plank=new Pen(Color.FromArgb(139,119,143),3))g.DrawLine(plank,x-17,seat,x+17,seat);
 double hop=0;
 if(mode==SwingState.Finished){
 if(celebrate<1.25)hop=-8*Math.Pow(Math.Sin(celebrate*Math.PI/.625),2);
 var bell=g.Save();g.TranslateTransform(59,14);g.RotateTransform(animate?(float)(25*Math.Sin(t*17)*Math.Exp(-Math.Max(0,celebrate-.55)*3)):0);
 using(var p=new Pen(CardMuted,1.3f))g.DrawLine(p,0,-15,0,1);
 var points=new[]{new Point(-2,0),new Point(2,0),new Point(5,8),new Point(-5,8)};
 using(var b=new SolidBrush(Color.FromArgb(239,190,92)))g.FillPolygon(b,points);
 using(var p=new Pen(CardMuted,1))g.DrawPolygon(p,points);g.Restore(bell);
 }else if(mode==SwingState.Working){DrawSlip(g,7,65,false);DrawSlip(g,67,64,true);}
 var body=g.Save();g.TranslateTransform(x+(float)lean*2,seat+(float)hop);
 g.RotateTransform((float)(-sway*22+lean*4));g.ScaleTransform((float)(1+.07*compression),(float)(1-.14*compression));
 int pose=mode==SwingState.Finished||petPressed?3:mode==SwingState.Working?(work<.55?1:2):0;
 Theme.Draw(g,new Rectangle(-28,-54,56,56),pose,animate,true);g.Restore(body);
 if(mode==SwingState.Working && work>.08 && work<.58)DrawSlip(g,x+10,seat-8,work>.48);
 if(mode==SwingState.Idle){float rise=(float)(t%4/4);using(var pen=new Pen(CardMuted,1))g.DrawEllipse(pen,x+16+rise*3,seat-38-rise*8,2+rise*3,2+rise*3);}
 }
 public int CardCount{get{return cards.Count;}}
 public int RingCount{get{return VisibleRings;}}
 public int SelectedIndex{get{return index;}}
 void DrawCards(Graphics g){
 DrawCompanion(g);
 Theme.Surface(g,new Rectangle(75,14,logicalWidth-75,48),CardPaper,18);
 g.TranslateTransform(0,18);
 var clip=g.Save();g.TranslateTransform(89,0);g.SetClip(new Rectangle(0,0,100,39));
 int offset=0;
 if(outgoing!=null && metrics.ContainsKey(outgoing)){
 double t=Math.Min(1,(cardClock.ElapsedMilliseconds-slideAt)/210.0);offset=(int)Math.Round(47*Math.Pow(1-t,2))*slideDirection;
 DrawCard(g,outgoing,offset-47*slideDirection,cards.IndexOf(outgoing));
 }
 DrawCard(g,Current,offset,index);g.Restore(clip);
 if(cards.Count==0)return;

 for(int j=0;j<VisibleRings;j++){
 int n=FirstRing+j;var p=metrics[cards[n]];int x=RingStart+6+j*RingPitch;var box=new Rectangle(x,7,23,23);
 using(var pen=new Pen(CardTrack,2.5f))g.DrawEllipse(pen,box);
 if(p.Percent<0&&cards[n].Active)using(var brushPen=new Pen(CardColor(n),2.5f))g.DrawArc(brushPen,box,(float)(cardClock.ElapsedMilliseconds%1700)*360f/1700,92);
 if(p.Percent>0)using(var pen=new Pen(CardColor(n),2.5f)){pen.StartCap=pen.EndCap=LineCap.Round;g.DrawArc(pen,box,-90,Math.Min(100,p.Percent)*3.6f);}
 using(var brush=new SolidBrush(CardInk))using(var fmt=new StringFormat{Alignment=StringAlignment.Center,LineAlignment=StringAlignment.Center})g.DrawString(p.Percent<0?"—":p.Percent.ToString(),ringFont,brush,box,fmt);
 if(n==index && cards.Count>1)using(var dot=new SolidBrush(CardColor(n)))g.FillEllipse(dot,x+10,33,4,3);
 }
 }
}
sealed class AlphaSurface:IDisposable {
 [StructLayout(LayoutKind.Sequential)] struct Header{
 public uint bytes;public int width,height;public ushort planes,bits;public uint compression,imageBytes;public int xppm,yppm;public uint colors,important;
 }
 [StructLayout(LayoutKind.Sequential,Pack=1)] struct Blend{public byte op,flags,opacity,format;}
 [DllImport("gdi32")]static extern IntPtr CreateCompatibleDC(IntPtr dc);
 [DllImport("gdi32")]static extern IntPtr CreateDIBSection(IntPtr dc,ref Header header,uint usage,out IntPtr bits,IntPtr section,uint offset);
 [DllImport("gdi32")]static extern IntPtr SelectObject(IntPtr dc,IntPtr obj);
 [DllImport("gdi32")]static extern bool DeleteDC(IntPtr dc);
 [DllImport("gdi32")]static extern bool DeleteObject(IntPtr obj);
 [DllImport("user32",SetLastError=true)]static extern bool UpdateLayeredWindow(IntPtr wnd,IntPtr destDC,ref Point dest,ref Size size,IntPtr srcDC,ref Point source,uint key,ref Blend blend,uint flags);
 IntPtr dc,dib,previous;
 Bitmap bitmap;
 public Size Size{get;private set;}
 public AlphaSurface(Size size){
 Size=size;
 try{
 dc=CreateCompatibleDC(IntPtr.Zero);if(dc==IntPtr.Zero)throw new OutOfMemoryException();
 var header=new Header{bytes=40,width=size.Width,height=-size.Height,planes=1,bits=32};
 IntPtr pixels;dib=CreateDIBSection(dc,ref header,0,out pixels,IntPtr.Zero,0);
 if(dib==IntPtr.Zero)throw new OutOfMemoryException();
 previous=SelectObject(dc,dib);
 bitmap=new Bitmap(size.Width,size.Height,size.Width*4,PixelFormat.Format32bppPArgb,pixels);
 }catch{Dispose();throw;}
 }
 public void Draw(IntPtr window,Point location,Action<Graphics> paint){
 using(var g=Graphics.FromImage(bitmap)){g.Clear(Color.Transparent);g.TextRenderingHint=System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;paint(g);}
 var origin=Point.Empty;var size=Size;var blend=new Blend{opacity=255,format=1};
 if(!UpdateLayeredWindow(window,IntPtr.Zero,ref location,ref size,dc,ref origin,0,ref blend,2))
 throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
 }
 public void Dispose(){
 if(bitmap!=null){bitmap.Dispose();bitmap=null;}
 if(previous!=IntPtr.Zero){SelectObject(dc,previous);previous=IntPtr.Zero;}
 if(dib!=IntPtr.Zero){DeleteObject(dib);dib=IntPtr.Zero;}
 if(dc!=IntPtr.Zero){DeleteDC(dc);dc=IntPtr.Zero;}
 }
}
