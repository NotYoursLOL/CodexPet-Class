using System;
using System.IO;
using System.Drawing;
using System.Globalization;
using System.Windows.Forms;
class ScaleGrip:IMessageFilter,IDisposable {
 readonly Form form;readonly string group;readonly Action<float> changed;
 readonly Func<bool> rightFixed;bool resizing;Point start;Rectangle initial;float original;
 public float Value{get;private set;}
 public static string FileFor(string group){return Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"size-"+group+".txt");}
 public static float Read(string group,float fallback){
 float n;try{if(float.TryParse(File.ReadAllText(FileFor(group)),NumberStyles.Float,CultureInfo.InvariantCulture,out n)&&n>=0.8f&&n<=3)return n;}catch(IOException){}return fallback;}
 public ScaleGrip(Form form,string group,float fallback,Action<float> changed,Func<bool> rightFixed=null){
 this.form=form;this.group=group;this.changed=changed;this.rightFixed=rightFixed;Value=Read(group,fallback);
 Application.AddMessageFilter(this);form.Disposed+=(o,e)=>Dispose();}
 public void Reload(){float n=Read(group,Value);if(n!=Value){Value=n;changed(n);}}
 public void Dispose(){Application.RemoveMessageFilter(this);}
 Rectangle Zone(){if(group=="island")return new Rectangle(form.ClientSize.Width-(int)(16*Value),(int)(52*Value),(int)(12*Value),(int)(7*Value));int dx=Math.Min(28,form.Width/4),dy=Math.Min(14,form.Height/4);return new Rectangle(form.ClientSize.Width-dx-11,form.ClientSize.Height-dy-4,dx+4,dy+4);}
 public void Draw(Graphics g){var r=Zone();var gs=g.Save();g.ResetTransform();using(var pen=new Pen(Color.FromArgb(210,173,147,175),1.8f)){
 for(int i=0;i<(group=="island"?2:3);i++){int x=r.Right-(group=="island"?5:10)-i*4,y=r.Bottom-(group=="island"?1:5);g.DrawLine(pen,x,y,x+4,y-4);}}g.Restore(gs);}
 public bool PreFilterMessage(ref Message m){
 if(!form.IsHandleCreated||m.HWnd!=form.Handle)return false;
 if(m.Msg==0x215){if(resizing){resizing=false;Persist();}return false;}
 if(m.Msg!=0x200&&m.Msg!=0x201&&m.Msg!=0x202)return false;
 long data=m.LParam.ToInt64();Point local=new Point((short)data,(short)(data>>16));var screen=form.PointToScreen(local);
 if(m.Msg==0x201&&Zone().Contains(local)){resizing=true;original=Value;initial=form.Bounds;start=screen;form.Capture=true;return true;}
 if(!resizing){if(m.Msg==0x200){form.Cursor=Zone().Contains(local)?Cursors.SizeNWSE:Cursors.Default;}return false;}
 if(m.Msg==0x200){var a=Screen.FromRectangle(initial).WorkingArea;
 float dx=(screen.X-start.X)/(float)initial.Width,dy=(screen.Y-start.Y)/(float)initial.Height;
 float delta=Math.Abs(dx)>Math.Abs(dy)?dx:dy;
 float limit=Math.Min(3f,Math.Min(original*a.Width/initial.Width,original*a.Height/initial.Height));
 Value=Math.Max(0.8f,Math.Min(limit,original*(1+delta)));changed(Value);
 if(rightFixed!=null&&rightFixed())form.Left=initial.Right-form.Width;
 form.Location=new Point(Math.Max(a.Left,Math.Min(a.Right-form.Width,form.Left)),Math.Max(a.Top,Math.Min(a.Bottom-form.Height,form.Top)));form.Invalidate();return true;}
 if(m.Msg==0x202){resizing=false;form.Capture=false;Persist();return true;}return true;}
 void Persist(){var f=FileFor(group);var tmp=f+"."+Guid.NewGuid()+".tmp";File.WriteAllText(tmp,Value.ToString("0.000",CultureInfo.InvariantCulture));if(File.Exists(f))File.Replace(tmp,f,null);else File.Move(tmp,f);}
}
