using System;
using System.Drawing;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using System.Diagnostics;
using System.Windows.Forms;

sealed class Feedback : Form {
    readonly string home = AppDomain.CurrentDomain.BaseDirectory;
    readonly TextBox notes = new TextBox(), stats = new TextBox();
    readonly ComboBox kind = new ComboBox();
    readonly CheckBox attach = new CheckBox();
    readonly Label hint = new Label();
    static readonly Color Teal = Color.FromArgb(10,107,100);

    T Place<T>(T c,int x,int y,int width,int height,string text) where T : Control {
        c.SetBounds(x,y,width,height);
        c.Text=text;
        Controls.Add(c);
        return c;
    }
    Button ActionButton(int x,int w,string label,EventHandler click,bool main){
        var b=Place(new Button(),x,435,w,38,label);
        b.FlatStyle=FlatStyle.Flat;
        b.FlatAppearance.BorderSize=0;
        b.ForeColor=main?Color.White:Teal;
        b.BackColor=main?Teal:Color.FromArgb(226,243,240);
        b.Cursor=Cursors.Hand;
        b.Click+=click;
        return b;
    }
    public Feedback(){
        Text="CodexPet  ·  估时统计与反馈";
        Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        Font=new Font("Microsoft YaHei UI",9.5f);
        AutoScaleDimensions=new SizeF(96,96);
        AutoScaleMode=AutoScaleMode.Dpi;
        FormBorderStyle=FormBorderStyle.FixedDialog;
        MaximizeBox=false;
        StartPosition=FormStartPosition.CenterScreen;
        BackColor=Color.White;
        ForeColor=Theme.Ink;
        ClientSize=new Size(550,492);
        var portrait=Place(new PictureBox(),22,18,51,51,"");
        portrait.Paint+=(sender,e)=>Theme.Draw(e.Graphics,portrait.ClientRectangle,0,false);
        Place(new Label{Font=new Font(Font.FontFamily,14,FontStyle.Bold)},86,16,440,30,"我的估时表现");
        Place(new Label{ForeColor=Teal},87,47,450,24,"最近 100 轮内的有效首次预测，已扣除可识别的等待时间");
        stats.Multiline=stats.ReadOnly=true;
        stats.ScrollBars=ScrollBars.Vertical;
        stats.BackColor=Color.FromArgb(245,249,250);
        stats.BorderStyle=BorderStyle.None;
        Place(stats,24,83,502,123,"正在读取本机统计…");
        Place(new Label(),24,227,85,25,"反馈类型");
        kind.DropDownStyle=ComboBoxStyle.DropDownList;
        Place(kind,112,223,202,29,"");
        kind.Items.AddRange(new object[]{"估时偏短","估时偏长","任务分类有误","程序故障","功能建议","其他反馈"});
        kind.SelectedIndex=0;
        attach.Enabled=false;
        Place(attach,334,222,194,30,"附上上方统计");
        Place(new Label(),24,265,500,23,"你在做什么任务？遇到了什么问题？请勿填写隐私信息。");
        notes.Multiline=true;
        notes.ScrollBars=ScrollBars.Vertical;
        notes.MaxLength=3000;
        Place(notes,24,293,502,84,"");
        hint.ForeColor=Teal;
        Place(hint,24,387,505,45,"复制反馈或保存文件后，请自行发给邀请你测试的同学。");
        ActionButton(24,130,"复制反馈",Copy,true);
        ActionButton(166,125,"另存为…",Save,false);
        var link=Path.Combine(home,"issues.txt");
        var page=File.Exists(link)?File.ReadAllText(link).Trim():"";
        if(Regex.IsMatch(page,@"\Ahttps://github\.com/[A-Za-z0-9-]+/[A-Za-z0-9_.-]+/issues/new\z")){
            ActionButton(305,221,"复制并打开 GitHub 反馈页",(s,e)=>{
                if(!CopyReport())return;
                string form=kind.SelectedIndex<3?"prediction":kind.SelectedIndex==3?"bug":"suggestion";
                try{
                    Process.Start(new ProcessStartInfo(page+"?template="+form+".md"){UseShellExecute=true});
                    hint.Text="已复制。请在网页中粘贴并核对内容，填写标题后自行提交。";
                }
                catch(Exception){hint.Text="打开失败，请复制反馈后手动发送。";}
            },false);
            hint.Text="GitHub 反馈对仓库读者可见。请自行粘贴并提交，或保存文件私发给作者。";
        }
        Shown+=(s,e)=>LoadStats();
    }
    void LoadStats(){
        try {
            var cfg=Session.Parse(File.ReadAllText(Path.Combine(home,"runtime.json")));
            var start=new ProcessStartInfo(Session.Get(cfg,"python"),"-I -X utf8 \""+Path.Combine(home,"feedback.py")+"\""){
                UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,StandardOutputEncoding=Encoding.UTF8};
            using(var p=Process.Start(start)){
                string value=p.StandardOutput.ReadToEnd().Trim();
                p.WaitForExit();
                if(p.ExitCode!=0)throw new IOException();
                attach.Enabled=value.Length>0;
                stats.Text=attach.Enabled?value.Replace("\r\n","\n").Replace("\n",Environment.NewLine):
                    "暂时没有有效样本。保持桌宠运行，在 Codex 完成任务后再打开这里。";
            }
        }catch(Exception){stats.Text="暂时无法读取本机统计，仍可提交文字反馈。";}
    }
    internal string Report(){
        return "CodexPet "+Application.ProductVersion+" · "+kind.Text+"\r\n"+notes.Text.Trim()+
            (attach.Enabled&&attach.Checked?"\r\n\r\n首次预测（实际剩余时间已扣除可识别的等待）\r\n"+stats.Text:"");
    }
    bool CopyReport(){
        try {Clipboard.SetText(Report());hint.Text="已复制，请检查内容后粘贴给邀请你测试的同学。";return true;}
        catch(Exception){hint.Text="剪贴板暂时不可用，请重试或另存为文件。";return false;}
    }
    void Copy(object sender,EventArgs args){CopyReport();}
    void Save(object sender,EventArgs args){
        using(var dialog=new SaveFileDialog{Filter="文本文件 (*.txt)|*.txt",FileName="CodexPet-反馈.txt"}){
            if(dialog.ShowDialog(this)!=DialogResult.OK)return;
            try{File.WriteAllText(dialog.FileName,Report(),Encoding.UTF8);hint.Text="已保存到本机，请将文件发给邀请你测试的同学。";}
            catch(Exception){hint.Text="保存失败，请选择其他位置。";}
        }
    }
}
