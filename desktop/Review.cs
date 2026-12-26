using System;
using System.IO;
using System.Text;
using System.Linq;
using System.Reflection;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Markup;
using System.Windows.Media.Imaging;
using System.Threading.Tasks;
using System.Diagnostics;
using System.Web.Script.Serialization;

namespace PaperWord {
    public class Field {
        public string key {get;set;}
        public string label {get;set;}
        public string text {get;set;}
        public string risk {get;set;}
        public bool priority {get;set;}
        public string suggestion {get;set;}
        public double[] anchor {get;set;}
        public string Display {get{return String.IsNullOrWhiteSpace(text)?L.T("（空白单元格）"):text;}}
    }
    public class Page {
        public int nextRisk {get;set;}
        public string error {get;set;}
        public string alert {get;set;}
        public string source {get;set;}
        public string output {get;set;}
        public string docx {get;set;}
        public string report {get;set;}
        public string label {get;set;}
        public int index {get;set;}
        public int physical {get;set;}
        public int sheet {get;set;}
        public int sheets {get;set;}
        public int printed {get;set;}
        public int total {get;set;}
        public int riskCount {get;set;}
        public int priorityCount {get;set;}
        public Field[] items {get;set;}
    }
    partial class Review {
        Window w;
        Entry item;
        Page data;
        Field pick;
        ListBox fields;
        TextBox edit,search,jump;
        ScrollViewer left,right;
        Process proc;
        StreamWriter input;
        bool busy,sync,resetting;
        double zoom=1;
        JavaScriptSerializer json=new JavaScriptSerializer{MaxJsonLength=33554432};
        T Get<T>(string n) where T:FrameworkElement{return (T)w.FindName(n);}
        Button B(string n){return Get<Button>(n);}
        TextBlock T(string n){return Get<TextBlock>(n);}
        bool Changed {get{return pick!=null && edit.Text!=pick.text;}}
        void Tell(string s){T("Notice").Text=s;T("Notice").ToolTip=s;}

        readonly int? initialPage;
        public Review(Entry entry,int? start=null){
            initialPage=start;
            item=entry;
            using(var f=Assembly.GetExecutingAssembly().GetManifestResourceStream("Review.xaml"))
                w=(Window)XamlReader.Load(f);
            L.Bind(w);
            Desktop.FitWorkArea(w);
            left=Get<ScrollViewer>("Left");right=Get<ScrollViewer>("Right");
            fields=Get<ListBox>("Fields");edit=Get<TextBox>("Edit");search=Get<TextBox>("Filter");jump=Get<TextBox>("Jump");
            left.ScrollChanged+=(s,e)=>Link(left,right,e);
            right.ScrollChanged+=(s,e)=>Link(right,left,e);
            left.SizeChanged+=(s,e)=>Resize();
            Get<Image>("Source").SizeChanged+=(s,e)=>Highlight(false);
            B("Locate").Click+=(s,e)=>{
                zoom=Math.Max(zoom,2.25);Resize();left.UpdateLayout();Highlight(true);
            };
            B("NextField").Click+=(s,e)=>{
                var rows=fields.Items.Cast<Field>().ToArray();
                var f=rows.Skip(fields.SelectedIndex+1).Concat(rows).FirstOrDefault(x=>x.priority&&x!=pick);
                if(f!=null){fields.SelectedItem=f;fields.ScrollIntoView(f);}
            };
            B("Minus").Click+=(s,e)=>{zoom=Math.Max(1,zoom-.25);Resize();};
            B("Plus").Click+=(s,e)=>{zoom=Math.Min(4,zoom+.25);Resize();};
            B("Scale").Click+=(s,e)=>{zoom=1;Resize();};
            B("Prev").Click+=async(s,e)=>await Request(data.index-1,null,false);
            B("Next").Click+=async(s,e)=>await Request(data.index+1,null,false);
            B("NextRisk").Click+=async(s,e)=>await Request(data.nextRisk,null,false);
            B("More").Click+=async(s,e)=>await Request(data.index,(data.sheet+1)%data.sheets,false);
            B("Launch").Click+=(s,e)=>{
                try{if(!File.Exists(item.File))throw new IOException(L.T("找不到成稿"));
                    Process.Start(new ProcessStartInfo(item.File){UseShellExecute=true});}
                catch(Exception ex){Tell(ex.Message);}
            };
            jump.KeyDown+=async(s,e)=>{
                if(e.Key!=Key.Enter||busy||data==null)return;
                e.Handled=true;
                int n;
                if(Int32.TryParse(jump.Text,out n)&&n>=1&&n<=data.total)await Request(n-1,null,false);
                else{jump.Text=(data.index+1).ToString();Tell(L.F("页码范围为 1 至 {0}",data.total));}
            };
            search.TextChanged+=(s,e)=>Filter();
            Get<ComboBox>("Flags").SelectionChanged+=(s,e)=>Filter();
            fields.SelectionChanged+=(s,e)=>{if(!resetting){Choose(fields.SelectedItem as Field);Highlight(true);}};
            B("Save").Click+=async(s,e)=>await Request(data.index,null,true);
            w.PreviewKeyDown+=async(s,e)=>{
                if(e.Key==Key.S&&Keyboard.Modifiers==ModifierKeys.Control&&B("Save").IsEnabled){
                    e.Handled=true;await Request(data.index,null,true);
                }
            };
            B("Undo").Click+=(s,e)=>{if(pick!=null)edit.Text=pick.text;};
            B("Suggest").Click+=(s,e)=>{if(pick!=null)edit.Text=pick.suggestion;};
            edit.TextChanged+=(s,e)=>{if(!resetting)Refresh();};
            w.Closing+=(s,e)=>{
                if(busy){Tell(L.T("正在处理，请完成后关闭"));e.Cancel=true;}
                else if(Changed)e.Cancel=MessageBox.Show(w,L.T("当前文字尚未保存，确定放弃修改并关闭吗？"),"女娲",
                    MessageBoxButton.YesNo,MessageBoxImage.Question)!=MessageBoxResult.Yes;
            };
            w.Closed+=(s,e)=>Close();
            Refresh();
        }
        public void Show(Window owner){
            w.Owner=owner;
            w.Loaded+=async(s,e)=>await Resume();
            w.ShowDialog();
        }
        Task Resume(){
            if(initialPage.HasValue)return Request(initialPage.Value,null,false);
            var mark=item.Bookmark;
            return Request(mark==null?0:mark.Index,mark==null?null:mark.Sheet,false);
        }
        void Link(ScrollViewer a,ScrollViewer b,ScrollChangedEventArgs e){
            if(sync||Get<CheckBox>("Sync").IsChecked!=true)return;
            sync=true;
            try{
                if(e.VerticalChange!=0&&a.ScrollableHeight>0)b.ScrollToVerticalOffset(a.VerticalOffset*b.ScrollableHeight/a.ScrollableHeight);
                if(e.HorizontalChange!=0&&a.ScrollableWidth>0)b.ScrollToHorizontalOffset(a.HorizontalOffset*b.ScrollableWidth/a.ScrollableWidth);
            }finally{sync=false;}
        }
        void Resize(){
            var width=Math.Max(100,Math.Min(left.ActualWidth,right.ActualWidth)-SystemParameters.VerticalScrollBarWidth-1);
            Get<Image>("Source").Width=Get<Image>("Output").Width=T("Plain").Width=width*zoom;
            B("Scale").Content=zoom==1?L.T("适宽"):(int)(zoom*100)+"%";
            B("Minus").IsEnabled=zoom>1;B("Plus").IsEnabled=zoom<4;
        }
        void Highlight(bool center){
            var image=Get<Image>("Source");
            var marker=Get<System.Windows.Shapes.Rectangle>("Marker");
            var box=pick==null?null:pick.anchor;
            bool show=box!=null&&box.Length==4&&image.Source!=null;
            marker.Visibility=B("Locate").Visibility=show?Visibility.Visible:Visibility.Collapsed;
            if(!show)return;
            double x=box[0]*image.ActualWidth,y=box[1]*image.ActualHeight;
            marker.Width=(box[2]-box[0])*image.ActualWidth+8;
            marker.Height=(box[3]-box[1])*image.ActualHeight+4;
            Canvas.SetLeft(marker,x-4);Canvas.SetTop(marker,y-2);
            if(center){
                left.ScrollToHorizontalOffset(x+(marker.Width-left.ViewportWidth)/2-4);
                left.ScrollToVerticalOffset(y+(marker.Height-left.ViewportHeight)/2-2);
            }
        }
        void Refresh(){
            bool ready=data!=null&&!busy,free=ready&&!Changed;
            B("Prev").IsEnabled=free&&data.index>0;
            B("Next").IsEnabled=free&&data.index<data.total-1;
            B("NextRisk").IsEnabled=free&&data.nextRisk>=0;
            B("More").IsEnabled=jump.IsEnabled=search.IsEnabled=fields.IsEnabled=Get<ComboBox>("Flags").IsEnabled=free;
            B("Launch").IsEnabled=ready;
            B("Locate").IsEnabled=ready;
            B("NextField").IsEnabled=free&&fields.Items.Cast<Field>().Any(x=>x.priority&&x!=pick);
            B("Save").IsEnabled=B("Undo").IsEnabled=ready&&Changed;
            B("Suggest").IsEnabled=edit.IsEnabled=ready&&pick!=null;
            if(!busy&&data!=null)T("Stat").Text=Changed?L.T("先保存或还原，再切换位置"):L.F("优先复核 {0} 项  ·  常规数字 {1} 项",data.priorityCount,data.riskCount-data.priorityCount);
        }
        void Choose(Field f){
            resetting=true;pick=f;
            edit.Text=f==null?"":f.text;
            T("Selected").Text=f==null?L.T("选择文字或单元格"):L.T("修订")+" "+f.label;
            string risk=f!=null?f.risk:"";
            T("Reason").Text=risk;T("Reason").ToolTip=risk;
            T("Reason").Visibility=String.IsNullOrEmpty(risk)?Visibility.Collapsed:Visibility.Visible;
            B("Suggest").Visibility=f!=null&&!String.IsNullOrEmpty(f.suggestion)?Visibility.Visible:Visibility.Collapsed;
            if(f!=null)B("Suggest").Content=L.F("填入候选 {0}，请核对",f.suggestion);
            resetting=false;Refresh();Highlight(false);
        }
        void Filter(){
            if(resetting||data==null)return;
            string needle=search.Text.Trim();
            T("Placeholder").Visibility=needle==""?Visibility.Visible:Visibility.Hidden;
            int filter=Get<ComboBox>("Flags").SelectedIndex;
            bool flagged=filter>0;
            var rows=data.items.Where(f=>(!flagged||(filter==1?f.priority:f.risk!=""))&&(f.text+" "+f.label).IndexOf(needle,StringComparison.OrdinalIgnoreCase)>=0).ToList();
            T("Count").Text=L.T("修订文字")+"  "+rows.Count;
            T("Empty").Text=rows.Count>0?"":data.items.Length==0?L.T("本页没有可修订文字，请查看左侧原件。"):
                flagged?L.T("当前筛选下没有可修订的提示。请同时查看页面提示和清单。"):L.T("未找到可修订的文字");
            resetting=true;
            fields.ItemsSource=rows;
            fields.SelectedItem=rows.FirstOrDefault(f=>f.priority)??rows.FirstOrDefault(f=>f.risk!="")??rows.FirstOrDefault();
            if(fields.SelectedItem!=null)fields.ScrollIntoView(fields.SelectedItem);
            resetting=false;Choose(fields.SelectedItem as Field);Highlight(true);
        }
        BitmapImage ImageFrom(string path){
            if(String.IsNullOrEmpty(path))return null;
            var bmp=new BitmapImage();
            using(var stream=File.OpenRead(path)){
                bmp.BeginInit();bmp.CacheOption=BitmapCacheOption.OnLoad;bmp.StreamSource=stream;bmp.EndInit();bmp.Freeze();
            }
            return bmp;
        }
        void Display(Page p,bool saving){
            var a=ImageFrom(p.source);var b=ImageFrom(p.output);
            bool same=data!=null&&p.index==data.index;
            foreach(var f in p.items){f.label=L.Field(f.label);f.risk=L.Message(f.risk);}
            p.alert=L.Message(p.alert);
            data=p;item.File=p.docx;item.Report=p.report;
            Get<Image>("Source").Source=a;
            Get<Image>("Output").Source=b;
            var plain=T("Plain");
            plain.Visibility=b==null?Visibility.Visible:Visibility.Collapsed;
            plain.Text=b!=null?"":String.Join("\n",p.items.Select(f=>f.label+"   "+f.Display));
            T("Name").Text=Path.GetFileName(p.docx);T("Name").ToolTip=p.docx;
            T("Original").Text=L.F("第 {0} 页",p.physical);
            T("SourceLabel").Text=item.Photo?L.T("照片原件"):L.T("PDF 原件");
            T("Printed").Text=b==null?L.T("成稿文字 · 未回印"):L.T("成稿")+"  ·  "+p.label+"  "+L.F("第 {0} 页",p.printed);
            B("More").Visibility=p.sheets>1?Visibility.Visible:Visibility.Collapsed;
            B("More").Content=L.T("换页")+" "+(p.sheet+1)+"/"+p.sheets;
            jump.Text=(p.index+1).ToString();T("Total").Text="/ "+p.total;
            if(!same){
                resetting=true;search.Text="";Get<ComboBox>("Flags").SelectedIndex=0;resetting=false;
            }
            string key=saving&&pick!=null?pick.key:null;
            Filter();
            if(key!=null){
                var f=fields.Items.Cast<Field>().FirstOrDefault(x=>x.key==key);
                if(f!=null){fields.SelectedItem=f;fields.UpdateLayout();fields.ScrollIntoView(f);}
            }
            if(!same){left.ScrollToHome();right.ScrollToHome();}
            if(pick!=null && pick.anchor!=null)w.Dispatcher.BeginInvoke(
                System.Windows.Threading.DispatcherPriority.Loaded,new Action(()=>Highlight(true)));
            Resize();Tell(String.IsNullOrEmpty(p.alert)?L.T("请对照原件核实金额和表格归属。选中右侧文字即可修改。"):p.alert);
        }
        void Connect(){
            string args="--studio "+Desktop.Quote(item.Full)+" "+Desktop.Quote(item.File)+" "+Desktop.Quote(item.Report);
            var config=Desktop.Engine(args);
            config.RedirectStandardInput=true;
            proc=Process.Start(config);
            proc.BeginErrorReadLine();
            input=new StreamWriter(proc.StandardInput.BaseStream,new UTF8Encoding(false)){AutoFlush=true};
        }
        void Close(){
            if(proc==null)return;
            if(data!=null&&item.Bookmark!=null){
                try{item.Bookmark.Remember(data.index,data.sheet);}
                catch(Exception ex){MessageBox.Show(L.T("成稿已保留，未能记住本次页码。")+ex.Message,"女娲");}
            }
            try{input.Dispose();}catch(IOException){}
            var child=proc;proc=null;
            Task.Run(()=>{using(child){child.WaitForExit();}});
        }
        async Task Request(int index,int? sheet,bool save){
            if(busy||(!save&&Changed))return;
            busy=true;Refresh();T("Stat").Text=L.T("本机处理");
            Tell(save?L.T("正在另存和检查分页…"):L.T("正在读取页面，首次对照会调用本机排版软件…"));
            try{
                var req=save?new {op="save",index,changes=new[]{new {key=pick.key,before=pick.text,after=edit.Text}}} as object:
                                new {op="page",index,sheet};
                if(proc==null)Connect();
                string jsonLine=json.Serialize(req);
                var p=await Task.Run(()=>{
                    input.WriteLine(jsonLine);
                    string line;
                    while((line=proc.StandardOutput.ReadLine())!=null)
                        if(line.StartsWith("{"))return json.Deserialize<Page>(line);
                    throw new IOException(L.T("对照引擎已退出，请重新打开"));
                });
                if(!String.IsNullOrEmpty(p.error))throw new InvalidOperationException(L.T(p.error));
                Display(p,save);
                if(save){
                    var warning=await Task.Run(()=>Project.Create(item,p.index,p.sheet));
                    if(warning!=null)Tell(warning);
                }
            }catch(Exception e){
                Tell(e.GetBaseException().Message);
                T("Stat").Text=L.T("未完成，悬停查看详情");
                if(proc!=null&&proc.HasExited)Close();
            }finally{busy=false;Refresh();}
        }
    }
}
