using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Windows.Forms;
static class Theme {
 static readonly Image sheet=new Bitmap(typeof(Theme).Assembly.GetManifestResourceStream("whale.png"));
 static readonly Image islandSheet=LoadIslandSheet();
 static Image LoadIslandSheet(){
 var clean=new Bitmap(sheet.Width,sheet.Height,System.Drawing.Imaging.PixelFormat.Format32bppArgb);
 using(var g=Graphics.FromImage(clean)){g.CompositingMode=CompositingMode.SourceCopy;g.DrawImageUnscaled(sheet,0,0);}
 var data=clean.LockBits(new Rectangle(Point.Empty,clean.Size),System.Drawing.Imaging.ImageLockMode.ReadWrite,clean.PixelFormat);
 try{
 var pixels=new byte[data.Stride*clean.Height];System.Runtime.InteropServices.Marshal.Copy(data.Scan0,pixels,0,pixels.Length);
 for(int i=3;i<pixels.Length;i+=4)if(pixels[i]<=7)pixels[i]=0;
 System.Runtime.InteropServices.Marshal.Copy(pixels,0,data.Scan0,pixels.Length);
 }finally{clean.UnlockBits(data);}
 return clean;
 }
 // The dock is dark enough to keep its silhouette on either desktop theme.
 public static readonly Color Dock=Color.FromArgb(34,44,64),Ink=Color.FromArgb(36,42,59),
  Paper=Color.FromArgb(255,249,243),Lilac=Color.FromArgb(243,240,251),Rose=Color.FromArgb(94,96,116),
  Accent=Color.FromArgb(92,77,153),Glow=Color.FromArgb(197,186,249),Mist=Color.FromArgb(236,232,248),
  Line=Color.FromArgb(218,216,227),Track=Color.FromArgb(72,82,103),MutedLight=Color.FromArgb(192,202,220),
  Success=Color.FromArgb(147,214,189);
 public static void Surface(Graphics g,Rectangle r,Color color,int diameter){
  if(r.Width<1||r.Height<1)return;using(var p=Round(r,diameter))using(var b=new SolidBrush(color))g.FillPath(b,p);}
 public static void Meter(Graphics g,Rectangle r,int done,int total,Color track,Color fill){
  if(total<1)return;Surface(g,r,track,r.Height);int w=(int)Math.Round((double)r.Width*Math.Max(0,Math.Min(done,total))/total);
  if(w>0)Surface(g,new Rectangle(r.X,r.Y,w,r.Height),fill,r.Height);}
 public static void Draw(Graphics g,Rectangle box,int pose,bool animate,bool island=false){
 int tick=(Environment.TickCount&0x7fffffff)%2800;
 int frame=!animate||!SystemInformation.IsMenuAnimationEnabled?0:tick<1450?0:tick<1820?1:tick<2150?2:3;
 int side=Math.Min(box.Width,box.Height);var fit=new Rectangle(box.X+(box.Width-side)/2,box.Y+(box.Height-side)/2,side,side);g.InterpolationMode=InterpolationMode.HighQualityBicubic;g.DrawImage(island?islandSheet:sheet,fit,new Rectangle(frame*96,pose*96,96,96),GraphicsUnit.Pixel);}
 public static GraphicsPath Round(Rectangle r,int d){
 var p=new GraphicsPath();d=Math.Min(d,Math.Min(r.Width,r.Height));p.AddArc(r.X,r.Y,d,d,180,90);p.AddArc(r.Right-d,r.Y,d,d,270,90);p.AddArc(r.Right-d,r.Bottom-d,d,d,0,90);p.AddArc(r.X,r.Bottom-d,d,d,90,90);p.CloseFigure();return p;}
}
