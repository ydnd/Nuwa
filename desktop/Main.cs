using System;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Collections.Generic;
using System.Text;
using System.Threading.Tasks;
using System.Diagnostics;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Markup;
using System.Windows.Controls;
using Forms = System.Windows.Forms;

[assembly: AssemblyTitle("女娲")]
[assembly: AssemblyProduct("女娲")]
[assembly: AssemblyDescription("PDF 和照片转 Word")]
[assembly: AssemblyVersion("1.1.0.1")]
[assembly: AssemblyFileVersion("1.1.0.1")]
[assembly: AssemblyInformationalVersion("v1.1.0 beta")]

namespace PaperWord {
    public class Entry {
        public string Full { get; set; }
        public string Name { get { return Path.GetFileName(Full); } }
        public bool Photo {get{return !String.Equals(Path.GetExtension(Full),".pdf",StringComparison.OrdinalIgnoreCase);}}
        public string Kind {get{return Photo?L.T("图片"):"PDF";}}
        public string Background {get{return Photo?"#E4F1FC":"#FDEFEA";}}
        public string Foreground {get{return Photo?"#285D9C":"#AD4330";}}
        public bool Failed;
        string detail;
        internal Func<string> Summary;
        public string Detail { get{return Summary!=null?Summary():L.Label(detail);} set{Summary=null;detail=value;} }
        string state;
        public string State { get{return L.T(state);} set{state=value;} }
        public string Tint { get; set; }
        public string File, Notes, Report;
        public Project Bookmark;
        public Assessment Assessment;
    }

    public class RiskRow {
        public int index {get;set;}
        public int page {get;set;}
        public int score {get;set;}
        public Dictionary<string,int> issues {get;set;}
    }
    public class Assessment {
        public int score {get;set;}
        public RiskRow[] flagged {get;set;}
        public Dictionary<string,int> globalIssues {get;set;}
        public bool printed {get;set;}
        public int noText {get;set;}
        public int checkedScans {get;set;}
        public string[] profiles {get;set;}
    }
    public class Message {
        public Assessment assessment {get;set;}
        public bool gpuUsed {get;set;}
        public bool gpuFallback {get;set;}
        public string @event {get;set;}
        public int total {get;set;}
        public int done {get;set;}
        public string stage {get;set;}
        public int lines {get;set;}
        public int lineCount {get;set;}
        public int page {get;set;}
        public int count {get;set;}
        public int pages {get;set;}
        public double seconds {get;set;}
        public bool scanned {get;set;}
        public string message {get;set;}
        public string file {get;set;}
        public string notes {get;set;}
        public string report {get;set;}
        public string mode {get;set;}
        public string renderer {get;set;}
        public string quality {get;set;}
        public int imagesOnly {get;set;}
        public int pageConflicts {get;set;}
        public int[] crossPages {get;set;}
    }

    public partial class Desktop {
#if SOURCE
        static string sourceRoot;
        public static void RunSource(string root, bool check){
            sourceRoot=Path.GetFullPath(root);
            Workspace.Load(Path.Combine(sourceRoot,".lab","ui"));
            if(check){
                var test=new Desktop();
                test.Init(new string[0]);
                test.CheckWorkspace();
                test.w.Close();
                foreach(var name in new[]{"Main.xaml","Review.xaml"}){
                    using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream(name)){
                        var window=(Window)XamlReader.Load(stream);
                        window.Close();
                    }
                }
                using(var p=Process.Start(Engine("--help"))){
                    var errors=p.StandardError.ReadToEndAsync();
                    string help=p.StandardOutput.ReadToEnd();
                    p.WaitForExit();
                    if(p.ExitCode!=0||!help.Contains("--mode"))throw new Exception(errors.Result);
                }
                return;
            }
            Main(new string[0]);
        }
#endif
        Window w;
        ListBox queue;
        TextBlock status;
        ProgressBar bar;
        bool busy, stop;
        string folder;
        string[] info={
          "无需 Office。直接生成可编辑文档并核对内容，适合批量处理。",
          "使用本机 LibreOffice 回印校正。用 Word 打开时分页可能变化。",
          "后台调用桌面 Word 回印校正。无需安装插件，适合日常材料。",
          "后台调用桌面 Word 比较多种版式，适合重要表单。无需安装插件。",
          "优先使用 Word 快速精校。启动失败时尝试 LibreOffice，均不可用时本地转换。",
          "用 Word 和 LibreOffice 分别检查同一份成稿，耗时较长。缺少软件时使用可用模式，完成后显示实际模式。"};
        T Ctrl<T>(string name) where T:FrameworkElement { return (T)w.FindName(name); }
        Button Btn(string name) {return Ctrl<Button>(name);}
        Entry Selected {get{return queue.SelectedItem as Entry;}}
        void Tell(string s){
            status.Text=s;status.ToolTip=s;
            status.Visibility=String.IsNullOrEmpty(s)?Visibility.Collapsed:Visibility.Visible;
        }
        internal static bool Supports(string path) {
            return !String.IsNullOrEmpty(path) && new[]{".pdf",".jpg",".jpeg",".png"}
                .Contains(Path.GetExtension(path),StringComparer.OrdinalIgnoreCase);
        }
        static string Models {
            get {
#if SOURCE
                return Path.Combine(sourceRoot,".lab","models");
#else
                return Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"PaperWordEngine","_internal","models");
#endif
            }
        }

        [STAThread]
        static void Main(string[] args) {
            try {
                var app=new Application();
                var desktop=new Desktop();
                desktop.Init(args);
                app.Run(desktop.w);
            } catch(Exception e) {
                MessageBox.Show(e.GetBaseException().Message,"女娲");
            } finally {Project.Cleanup();}
        }
        void Init(string[] args) {
            using (var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("Main.xaml"))
                w=(Window)XamlReader.Load(stream);
            FitWorkArea(w);
#if NUWA_CPU
            Ctrl<CheckBox>("Gpu").Visibility=Visibility.Collapsed;
#endif
            Btn("Options").Click+=(s,e)=>SettingsVisible(Ctrl<Border>("OptionsCard").Visibility!=Visibility.Visible);
            Btn("CloseSettings").Click+=(s,e)=>SettingsVisible(false);
            queue=Ctrl<ListBox>("Queue");
            status=Ctrl<TextBlock>("Status");
            bar=Ctrl<ProgressBar>("Progress");
            w.DragOver+=(s,e)=>{
                e.Effects=!busy && e.Data.GetDataPresent(DataFormats.FileDrop)?DragDropEffects.Copy:DragDropEffects.None;
                e.Handled=true;
            };
            w.Drop+=(s,e)=>{if(!busy && e.Data.GetDataPresent(DataFormats.FileDrop)) Add((string[])e.Data.GetData(DataFormats.FileDrop));};
            Btn("AddMore").Click+=(s,e)=>Btn("Add").RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            Btn("Add").Click+=(s,e)=>{
                var dialog=new Microsoft.Win32.OpenFileDialog{
                    Filter=L.T("PDF 和照片")+"|*.pdf;*.jpg;*.jpeg;*.png|"+L.T("PDF 文件")+"|*.pdf|"+L.T("照片和截图")+"|*.jpg;*.jpeg;*.png",Multiselect=true};
                if(dialog.ShowDialog(w)==true) Add(dialog.FileNames);
            };
            w.PreviewKeyDown+=(s,e)=>{
                if(e.Key==System.Windows.Input.Key.Escape&&Ctrl<Border>("OptionsCard").Visibility==Visibility.Visible){
                    SettingsVisible(false);e.Handled=true;return;
                }
                if(!busy&&e.Key==System.Windows.Input.Key.Delete&&queue.IsKeyboardFocusWithin&&Selected!=null){
                    e.Handled=true;Btn("Remove").RaiseEvent(new RoutedEventArgs(Button.ClickEvent));return;
                }
                if(!busy && e.Key==System.Windows.Input.Key.O &&
                   System.Windows.Input.Keyboard.Modifiers==System.Windows.Input.ModifierKeys.Control){
                    e.Handled=true;Btn("Add").RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                }
            };
            Btn("Location").Click+=(s,e)=>{
                try{
                    var dir=Path.GetDirectoryName(Selected.File);
                    if(!Directory.Exists(dir))throw new DirectoryNotFoundException(L.T("成稿目录已移动"));
                    Process.Start(new ProcessStartInfo(dir){UseShellExecute=true});
                }catch(Exception ex){Tell(ex.Message);}
            };
            Btn("Resume").Click+=async(s,e)=>{
                var dialog=new Microsoft.Win32.OpenFileDialog{Title=L.T("选择要继续修订的 Word 成稿"),Filter=L.T("Word 成稿")+" (*.docx)|*.docx|"+L.T("旧版修订记录")+" (*.paperword)|*.paperword"};
                if(folder!=null)dialog.InitialDirectory=folder;
                if(dialog.ShowDialog(w)!=true)return;
                busy=true;Refresh();Btn("Run").IsEnabled=false;
                try{
                    var restored=await Task.Run(()=>Project.Load(dialog.FileName));
                    var current=queue.Items.Cast<Entry>().FirstOrDefault(x=>x.File==restored.File);
                    new Review(restored).Show(w);
                    if(current!=null && current.File!=restored.File){
                        current.File=restored.File;current.Report=restored.Report;current.Bookmark=restored.Bookmark;
                        Draw(current,"已修订",Path.GetFileName(current.File),"#00796B");
                    }
                    Tell(L.T("当前成稿")+"  "+restored.File);
                }catch(Exception ex){MessageBox.Show(w,ex.GetBaseException().Message,L.T("无法继续修订"));}
                finally{busy=false;Refresh();}
            };
            Btn("Clear").Click+=(s,e)=>{queue.Items.Clear();Idle();};
            Btn("Remove").Click+=(s,e)=>{
                int i=queue.SelectedIndex;
                if(i>=0) queue.Items.RemoveAt(i);
                queue.SelectedIndex=Math.Min(i,queue.Items.Count-1);
                Idle();
            };
            Btn("Browse").Click+=(s,e)=>{
                using(var picker=new Forms.FolderBrowserDialog()){
                    picker.Description=L.T("选择转换文件保存位置");
                    if(folder!=null)picker.SelectedPath=folder;
                    if(picker.ShowDialog()==Forms.DialogResult.OK) Destination(picker.SelectedPath);
                }
            };
            Btn("Reset").Click+=(s,e)=>Destination(null);
            Btn("Open").Click+=(s,e)=>Open(Selected.File);
            Btn("Inspect").Click+=(s,e)=>Inspect(Selected,null);
            Ctrl<ComboBox>("Goal").SelectionChanged+=(s,e)=>Tips();
            Btn("Notes").Click+=(s,e)=>ShowNotes(Selected);
            queue.SelectionChanged+=(s,e)=>Refresh();
            queue.MouseDoubleClick+=(s,e)=>{
                if(busy||Selected==null||ItemsControl.ContainerFromElement(queue,e.OriginalSource as DependencyObject)==null)return;
                if(Selected.Failed)MessageBox.Show(w,Selected.Detail,Selected.Name,MessageBoxButton.OK,MessageBoxImage.Information);
                else if(Btn("Inspect").IsEnabled)Btn("Inspect").RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            };
            Ctrl<ComboBox>("Mode").SelectionChanged+=(s,e)=>Hint();
            var ocr=Ctrl<ComboBox>("Ocr");
            if(!File.Exists(Path.Combine(Models,"PP-OCRv6_rec_tiny.onnx"))){
                for(int k=3;k<=4;k++){
                    var option=(ComboBoxItem)ocr.Items[k];
                    option.IsEnabled=false;
                    option.Content=(k==3?"快速草稿":"智能加速")+" · 需安装 Tiny 模型";
                }
            }
            var sourceLanguage=Ctrl<ComboBox>("OcrLanguage");
            var profiles=new[]{"ch","eslav","korean"};
            for(int i=0;i<profiles.Length;i++){
                var item=(ComboBoxItem)sourceLanguage.Items[i+1];
                if(!File.Exists(Path.Combine(Models,profiles[i]+"_PP-OCRv5_rec_mobile.onnx"))){
                    item.IsEnabled=false;
                    item.ToolTip="未安装该语言模型";
                    ToolTipService.SetShowOnDisabled(item,true);
                }
            }
            if(!sourceLanguage.Items.Cast<ComboBoxItem>().Skip(1).Take(3).Any(item=>item.IsEnabled)){
                ((ComboBoxItem)sourceLanguage.Items[4]).IsEnabled=false;
                sourceLanguage.SelectedIndex=0;
            }
            bool hasTiny=((ComboBoxItem)ocr.Items[3]).IsEnabled;
            sourceLanguage.SelectionChanged+=(s,e)=>{
                bool general=sourceLanguage.SelectedIndex==0 || sourceLanguage.SelectedIndex==4;
                if(sourceLanguage.SelectedIndex!=0 && ocr.SelectedIndex>=3)ocr.SelectedIndex=0;
                for(int k=3;k<=4;k++)((ComboBoxItem)ocr.Items[k]).IsEnabled=general && hasTiny;
                Tips();Refresh();
            };
            var translate=L.Bind(w);
            var languages=Ctrl<ComboBox>("Languages");
            languages.ItemsSource=L.Names;
            languages.SelectedIndex=L.Index;
            languages.SelectionChanged+=(s,e)=>{
                if(languages.SelectedIndex<0)return;
                L.Select(languages.SelectedIndex,true);
                translate();
                var selection=Selected;
                queue.Items.Refresh();
                if(selection!=null)queue.SelectedItem=selection;
                Tell("");Destination(folder);Hint();Tips();Refresh();
            };
            ocr.SelectionChanged+=(s,e)=>{
                if(ocr.SelectedIndex>=3 && sourceLanguage.SelectedIndex==4)sourceLanguage.SelectedIndex=0;
                Tips();Refresh();
            };
            Ctrl<ComboBox>("Formula").SelectionChanged+=(s,e)=>Tips();
            Ctrl<CheckBox>("Photo").Checked+=(s,e)=>Tips();
            Ctrl<CheckBox>("Photo").Unchecked+=(s,e)=>Tips();
            Ctrl<CheckBox>("NativeChart").Checked+=(s,e)=>Ctrl<CheckBox>("ChartData").IsChecked=false;
            Ctrl<CheckBox>("ChartData").Checked+=(s,e)=>Ctrl<CheckBox>("NativeChart").IsChecked=false;
            Ctrl<CheckBox>("CorrectImages").Checked+=(s,e)=>Tips();
            Ctrl<CheckBox>("CorrectImages").Unchecked+=(s,e)=>Tips();
            Tips();
            Btn("Run").Click+=async(s,e)=>{
                if(busy){ stop=true;Refresh();Tell(L.T("本份完成后停止，已生成的文件会保留"));return; }
                await Start(null);
            };
            Btn("Retry").Click+=async(s,e)=>{if(!busy && Selected!=null)await Start(Selected);};
            w.Closing+=(s,e)=>{if(busy){ e.Cancel=true;Tell(L.T("正在转换。可点右下角按钮，在本份完成后停止。"));}};
            Hint();Refresh();
            if(args.Length>0)Add(args);
        }
        internal static void FitWorkArea(Window window){
            var area=SystemParameters.WorkArea;
            window.MinHeight=Math.Min(window.MinHeight,area.Height);
            window.Height=Math.Min(window.Height,area.Height);
            window.MinWidth=Math.Min(window.MinWidth,area.Width);
            window.Width=Math.Min(window.Width,area.Width);
        }
        void Open(string file){
            try{
                if(!File.Exists(file))throw new FileNotFoundException(L.T("文件已移动或删除，请重新转换"));
                Process.Start(new ProcessStartInfo(file){UseShellExecute=true});
            }catch(Exception e){Tell(e.Message);}
        }
        void Inspect(Entry item,int? index){
            var initial=item.File;
            try {new Review(item,index).Show(w);}
            catch(Exception ex){Tell(ex.GetBaseException().Message);}
            if(initial!=item.File){
                Draw(item,"已修订",Path.GetFileName(item.File),"#00796B");
                Tell(L.T("已另存，复核清单仍对应初稿"));
            }
        }
        static string IssueText(Dictionary<string,int> issues){
            var names=new Dictionary<string,string>{
                {"missing",L.T("疑似内容遗漏")},{"amount",L.T("金额或小数点待核")},
                {"table",L.T("表格位置或内容待核")},{"overflow",L.T("分页变化或溢页")},
                {"overlap",L.T("疑似截字或重叠")},{"image",L.T("仅图片")},
                {"formula",L.T("公式待核")},{"photo",L.T("照片或手写")},
                {"seal",L.T("印章遮挡")},{"ocr",L.T("文字待核")}};
            return String.Join("   ·   ",issues.Select(pair=>
                (names.ContainsKey(pair.Key)?names[pair.Key]:pair.Key)+" × "+pair.Value));
        }
        void ShowNotes(Entry item){
            try{
                var text=new TextBox{Text=L.Checklist(File.ReadAllText(item.Notes,Encoding.UTF8)),IsReadOnly=true,
                    TextWrapping=TextWrapping.Wrap,VerticalScrollBarVisibility=ScrollBarVisibility.Auto,
                    BorderThickness=new Thickness(0),Padding=new Thickness(20,14,20,18),FontSize=14};
                var dialog=new Window{Title=L.T("初稿复核清单")+" · "+item.Name,Owner=w,
                    WindowStartupLocation=WindowStartupLocation.CenterOwner,Width=680,Height=580,
                    MinWidth=420,MinHeight=300,FontFamily=w.FontFamily,Background=w.Background};
                FitWorkArea(dialog);
                var buttons=new StackPanel{Orientation=Orientation.Horizontal,
                    HorizontalAlignment=HorizontalAlignment.Right,Margin=new Thickness(12)};
                var save=new Button{Content=L.T("另存清单…"),Style=Btn("Notes").Style};
                var close=new Button{Content=L.T("关闭"),IsCancel=true,Style=Btn("Notes").Style,
                    Margin=new Thickness(10,0,0,0),Background=Btn("Run").Background,Foreground=Btn("Run").Foreground};
                save.Click+=(s,e)=>{
                    var picker=new Microsoft.Win32.SaveFileDialog{Filter=L.T("文本文件")+" (*.txt)|*.txt",
                        FileName=Path.GetFileNameWithoutExtension(item.Full)+" - "+L.T("复核清单")+".txt"};
                    if(picker.ShowDialog(dialog)!=true)return;
                    try{File.WriteAllText(picker.FileName,text.Text,new UTF8Encoding(true));}
                    catch(Exception ex){MessageBox.Show(dialog,ex.Message,L.T("无法保存清单"));}
                };
                buttons.Children.Add(save);buttons.Children.Add(close);
                var panel=new DockPanel();
                DockPanel.SetDock(buttons,Dock.Bottom);
                panel.Children.Add(buttons);
                int? jump=null;
                var a=item.Assessment;
                if(a!=null){
                    var header=new StackPanel{Margin=new Thickness(18,14,18,6)};
                    var risks=a.flagged??new RiskRow[0];
                    header.Children.Add(new TextBlock{Text=L.F("初稿评分 {0}/100",a.score)+"    ·    "+
                        L.F("{0} 页待核",risks.Length),FontSize=19,FontWeight=FontWeights.SemiBold});
                    string summary=L.T("按检测到的风险扣分，分数不代表识别准确率。")+" "+
                        (a.printed?L.T("已核验分页"):L.T("未核验分页"));
                    if(a.noText>0)summary+="  "+L.F("{0} 页没有原始文字层",a.noText);
                    if(a.checkedScans>0)summary+="  "+L.F("已比对 {0} 页识别稿与成稿",a.checkedScans);
                    if(a.profiles!=null&&a.profiles.Length>0)
                        summary+="\n"+L.T("实际使用的识别模型")+"  "+String.Join(" · ",a.profiles);
                    if(a.globalIssues!=null&&a.globalIssues.Count>0)
                        summary+="\n"+L.T("全文待核")+"   "+IssueText(a.globalIssues);
                    header.Children.Add(new TextBlock{Text=summary,TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,6,0,6)});
                    DockPanel.SetDock(header,Dock.Top);panel.Children.Add(header);
                    if(risks.Length>0){
                        var list=new StackPanel{Margin=new Thickness(12,0,12,6)};
                        foreach(var row in risks){
                            var label=L.F("第 {0} 页",row.page)+"    "+row.score+"/100     "+IssueText(row.issues);
                            var action=new Button{Content=new TextBlock{Text=label,TextWrapping=TextWrapping.Wrap},
                                Style=Btn("Notes").Style,HorizontalContentAlignment=HorizontalAlignment.Left,
                                MinHeight=35,Height=Double.NaN,Padding=new Thickness(10,6,10,6),Margin=new Thickness(0,2,0,2),
                                Foreground=Btn("Inspect").Foreground,Background=Btn("Inspect").Background};
                            System.Windows.Automation.AutomationProperties.SetAutomationId(action,"RiskPage"+row.page);
                            action.Click+=(s,e)=>{jump=row.index;dialog.Close();};
                            list.Children.Add(action);
                        }
                        var scroll=new ScrollViewer{Content=list,MaxHeight=165,VerticalScrollBarVisibility=ScrollBarVisibility.Auto};
                        DockPanel.SetDock(scroll,Dock.Top);panel.Children.Add(scroll);
                    }
                }
                panel.Children.Add(text);
                dialog.Content=panel;dialog.ShowDialog();
                if(jump.HasValue)Inspect(item,jump);
            }catch(Exception ex){Tell(ex.GetBaseException().Message);}
        }
        void Destination(string dir){
            folder=dir;
            var target=Ctrl<TextBlock>("Folder");
            target.ToolTip=target.Text=dir??L.T("原文件夹");
            Refresh();
        }
        void Tips(){
            Ctrl<TextBlock>("GoalTip").Text=Ctrl<ComboBox>("Goal").SelectedIndex==1?
                L.T("正文自然换行，表格随内容增高。复杂图层保留定位，分页可能改变。"):
                L.T("优先保留原件的换行、间距和图文位置。");
            int ocr=Ctrl<ComboBox>("Ocr").SelectedIndex;
            bool math=Ctrl<ComboBox>("Formula").SelectedIndex==1;
            bool photo=Ctrl<CheckBox>("Photo").IsChecked==true && queue.Items.Cast<Entry>().Any(i=>!i.Photo);
            string text=null;
            bool pictures=queue.Items.Cast<Entry>().Any(i=>i.Photo);
            if(ocr==1)
                text=L.T("OCR 已关闭。扫描页和照片将保留为图片，正文不可编辑。");
            else if(ocr==3)text=L.T("草稿可能漏字或串列。重要金额请使用自动识别。");
            else if((math||photo||pictures) && !File.Exists(Path.Combine(Models,"PP-DocLayoutV4_onnx","inference.onnx")))
                text=L.T("未安装增强版面模型，使用基础识别。请检查分栏和公式。");
            var tips=Ctrl<TextBlock>("Tips");
            tips.Foreground=new System.Windows.Media.SolidColorBrush((System.Windows.Media.Color)
                System.Windows.Media.ColorConverter.ConvertFromString(text!=null?"#904523":"#5A7280"));
            tips.Text=text??(ocr==4?L.T("先快速识别，再复读数字和低置信行。密集数字页可能更慢。"):
                pictures||photo?L.T("请拍全四边，避开反光。转换后请核对小字、金额和页边。"):
                L.T("只输出 Word 成稿，同名文件自动编号。继续修订时直接选择成稿。"));
            tips.ToolTip=tips.Text;
        }
        void Hint(){
            int i=Ctrl<ComboBox>("Mode").SelectedIndex;
            if(i<0 || i>=info.Length)return;
            string text=L.T(info[i]);
            if(i==2 || i==3){
                try {
                    if(Type.GetTypeFromProgID("Word.Application",false)==null)
                        text=L.T("未检测到桌面 Word。可选自动选择或本地转换。网页版无法用于本机精校。");
                } catch(Exception){ /* Actual startup remains the authoritative check. */ }
            }
            Ctrl<TextBlock>("Hint").Text=text;
            Ctrl<ComboBox>("Mode").ToolTip=text;
        }
        void SettingsVisible(bool visible){
            Ctrl<Border>("OptionsCard").Visibility=visible?Visibility.Visible:Visibility.Collapsed;
            Btn("Options").Background=visible?System.Windows.Media.Brushes.AliceBlue:System.Windows.Media.Brushes.Transparent;
            if(!visible)Btn("Options").Focus();
        }
        void Add(string[] names){
            int added=0,duplicates=0,skipped=0;
            foreach(var arg in names){
                if(!Supports(arg)||!File.Exists(arg)){skipped++;continue;}
                var path=Path.GetFullPath(arg);
                if(queue.Items.Cast<Entry>().Any(i=>String.Equals(path,i.Full,StringComparison.OrdinalIgnoreCase))){duplicates++;continue;}
                var entry=new Entry{Full=path,State="等待转换",Tint="#526E7A"};
                entry.Detail=entry.Photo?"单独生成一份 Word":Path.GetDirectoryName(path);
                queue.Items.Add(entry);
                added++;
            }
            if(added>0){queue.SelectedIndex=queue.Items.Count-added;queue.ScrollIntoView(Selected);}
            Idle();
            if(skipped+duplicates>0)Tell(L.F("已添加 {0} 份",added)+(duplicates>0?" · "+L.F("重复 {0} 份",duplicates):"")+
                (skipped>0?" · "+L.F("无法添加 {0} 份。支持 PDF、JPG、PNG",skipped):""));
        }
        void Idle(){
            bar.Value=0;
            Tell("");
            Tips();Refresh();
        }
        static Visibility Show(bool visible){return visible?Visibility.Visible:Visibility.Collapsed;}
        Workspace.View State(out string caption){
            var rows=queue.Items.Cast<Entry>().ToArray();
            return Workspace.Update(new Workspace.Queue{
                Total=rows.Length, Complete=rows.Count(i=>i.File!=null), Failed=rows.Count(i=>i.Failed),
                Pdfs=rows.Count(i=>!i.Photo), Running=busy?(stop?2:1):0,
                Selection=Selected==null?0:Selected.Failed?3:Selected.File!=null?2:1
            },out caption);
        }
        void Refresh(){
            string caption;
            var state=State(out caption);
            bool any=state.ShowQueue!=0, edit=state.CanEdit!=0, ready=state.ShowResults!=0;
            Ctrl<TextBlock>("Count").Text=L.F("{0} 份",queue.Items.Count);
            Btn("Add").Visibility=Show(!any);
            Ctrl<Grid>("FileList").Visibility=Show(any);
            Ctrl<StackPanel>("Private").Visibility=Show(!any);
            Ctrl<StackPanel>("ResultActions").Visibility=Show(ready);
            Btn("Run").Visibility=Show(any);
            bar.Visibility=Show(any && (busy || bar.Value>0));
            foreach(var name in new[]{"Add","AddMore","Mode","Range","Ocr","Formula","Browse","Resume","Options","Languages"})
                Ctrl<Control>(name).IsEnabled=edit;
            bool read=Ctrl<ComboBox>("Ocr").SelectedIndex!=1;
            Ctrl<ComboBox>("Goal").IsEnabled=edit;
            Ctrl<CheckBox>("Gpu").IsEnabled=edit&&read;
            Ctrl<ComboBox>("OcrLanguage").IsEnabled=edit&&read;
            Ctrl<TextBox>("Range").IsEnabled=edit && state.ShowPdf!=0;
            Ctrl<CheckBox>("Photo").IsEnabled=edit&&read;
            Ctrl<CheckBox>("CorrectImages").IsEnabled=edit&&read;
            Ctrl<StackPanel>("PageSettings").Visibility=Ctrl<CheckBox>("Photo").Visibility=Show(state.ShowPdf!=0);
            Ctrl<StackPanel>("ImageSettings").Visibility=Show(state.ShowImages!=0);
            Ctrl<TextBlock>("ImageHint").Visibility=Show(state.ShowPdf==0);
            Btn("Reset").Visibility=Show(folder!=null);
            Btn("Reset").IsEnabled=edit;
            Btn("Remove").IsEnabled=state.CanRemove!=0;
            Btn("Clear").IsEnabled=edit && any;
            Btn("Run").IsEnabled=state.CanRun!=0;
            Btn("Run").Content=L.Label(caption);
            Btn("Retry").Visibility=Show(state.ShowRetry!=0);
            Btn("Retry").Content=Selected!=null&&Selected.Failed?L.T("重试此项"):L.T("重转此项");
            Btn("Location").IsEnabled=Btn("Open").IsEnabled=ready;
            Btn("Notes").IsEnabled=ready && Selected.Notes!=null;
            Btn("Inspect").IsEnabled=ready && Selected.Report!=null;
        }
#if SOURCE
        void CheckWorkspace(){
            if(w.Title!="女娲" || Ctrl<ComboBox>("Languages").Items.Count!=5 || Btn("Run").IsEnabled || w.FindName("Feedback")!=null || Btn("Add").Visibility!=Visibility.Visible)
                throw new Exception("Unexpected empty state");
            Btn("Options").RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            if(Ctrl<Border>("OptionsCard").Visibility!=Visibility.Visible)throw new Exception("Settings");
            SettingsVisible(false);
            var options=new Workspace.Options{Mode=3,CorrectImages=1};
            if(Workspace.Plan(options,"1， 3-5")!="--mode calibrate --ocr auto --pages 1,3-5"||
                Workspace.Plan(options,"1 2")!=null)throw new Exception("Rust option mapping");
            options.Mode=5;
            if(Ctrl<ComboBox>("Mode").Items.Count!=6 || Workspace.Plan(options,"")!="--mode cross --ocr auto")
                throw new Exception("Cross-check mode mapping");
        }
#endif
        void Draw(Entry item,string state,string detail,string color,Func<string> summary=null){
            item.State=state;item.Detail=detail;item.Summary=summary;item.Tint=color;
            var selected=Selected;
            queue.Items.Refresh();
            queue.SelectedItem=selected??item;
            Refresh();
        }
        internal static string Quote(string s){
            return "\""+s+new string('\\',s.Length-s.TrimEnd('\\').Length)+"\"";
        }
        async Task Start(Entry single){
            try {await ConvertQueue(single);}
            catch(Exception ex){Tell(ex.GetBaseException().Message);}
            finally {busy=stop=false;Refresh();}
        }
        async Task ConvertQueue(Entry single=null){
            string caption;
            var plan=State(out caption);
            var list=single==null?queue.Items.Cast<Entry>().Where(i=>plan.RemainingOnly==0||i.File==null).ToArray():new[]{single};
            if(list.Length==0)return;
            var options=new Workspace.Options{
                Mode=Ctrl<ComboBox>("Mode").SelectedIndex, Ocr=Ctrl<ComboBox>("Ocr").SelectedIndex,
                Formula=Ctrl<ComboBox>("Formula").SelectedIndex,Photo=Ctrl<CheckBox>("Photo").IsChecked==true?1:0,
                CorrectImages=Ctrl<CheckBox>("CorrectImages").IsChecked==true?1:0
            };
            string range=list.Any(i=>!i.Photo)?Ctrl<TextBox>("Range").Text:"";
            string suffix=Workspace.Plan(options,range);
            if(suffix==null){
                SettingsVisible(true);Tell(L.T("请输入有效页码，如 1,3-6"));Ctrl<TextBox>("Range").Focus();return;
            }
            var profile=(ComboBoxItem)Ctrl<ComboBox>("OcrLanguage").SelectedItem;
            if(Ctrl<ComboBox>("Goal").SelectedIndex==1)suffix+=" --goal editable";
            if(options.Ocr!=1&&Ctrl<CheckBox>("Gpu").IsChecked==true)suffix+=" --gpu";
            if(Ctrl<CheckBox>("NativeChart").IsChecked==true)suffix+=" --native-chart";
            if(Ctrl<CheckBox>("InplaceCharts").IsChecked==true)suffix+=" --inplace-charts";
            else if(Ctrl<CheckBox>("ChartData").IsChecked==true)suffix+=" --chart-data";
            if(options.Ocr!=1 && (string)profile.Tag!="zh")suffix+=" --ocr-language "+(string)profile.Tag;
            SettingsVisible(false);
            busy=true;stop=false;bar.Value=0;
            int good=0,failed=0;
            Refresh();
            using(var session=new QueueWorker(suffix)){
            for(int i=0;i<list.Length&&!stop;i++){
                var item=list[i];
                item.Failed=false;
                item.File=item.Notes=item.Report=null;item.Assessment=null;
                item.Bookmark=null;
                queue.SelectedItem=item;queue.ScrollIntoView(item);
                string label=String.Format("{0}/{1}   ",i+1,list.Length);
                Draw(item,"读取中",L.T("正在准备转换引擎"),"#11746C");Tell(label+item.Name);
                string target=folder??Path.GetDirectoryName(item.Full);
                var clock=Stopwatch.StartNew();
                var ticker=new System.Windows.Threading.DispatcherTimer{Interval=TimeSpan.FromSeconds(1)};
                string stage=L.T("准备转换");
                bar.IsIndeterminate=true;
                Func<string> stateText=()=>label+stage+"   ·   "+L.F("{0} 秒",(int)clock.Elapsed.TotalSeconds);
                ticker.Tick+=(s,e)=>Tell(stateText());
                ticker.Start();
                try {
                    var result=await Task.Run(()=>session.ConvertFile(item.Full,target,p=>w.Dispatcher.Invoke(new Action(()=>{
                        if(p.total<1)return;
                        double part=0, fraction=0;
                        switch(p.stage){
                            case "page":stage=L.F("正在解析第 {0} 页",p.page);part=.06;break;
                            case "detect":stage=L.T("正在定位文字");part=.17;break;
                            case "language":stage=L.T("正在判断原文语言");part=.26;break;
                            case "lines":
                                stage=L.F("已识别 {0} / {1} 行",p.lines,p.lineCount);
                                part=.30+.47*p.lines/Math.Max(1,p.lineCount);break;
                            case "layout":stage=L.T("正在还原表格和插图");part=.80;break;
                            case "compose":stage=L.T("正在生成文档并核对内容");fraction=.81;break;
                            case "proof":stage=L.T("正在回印和校正排版");fraction=.85;break;
                            case "audit":stage=L.T("正在核对内容");fraction=.91;break;
                            case "save":stage=L.T("正在写入 Word");fraction=.95;break;
                            case "review":stage=L.T("正在保存修订记录");fraction=.98;break;
                            default:stage=p.@event=="start"?L.T("准备转换"):
                                L.F(p.scanned?"已识别扫描页 {0}":"已解析第 {0} 页",p.page);break;
                        }
                        if(fraction==0)fraction=.03+.76*(p.done+part)/p.total;
                        bar.IsIndeterminate=false;
                        bar.Value=Math.Max(bar.Value,100.0*(i+fraction)/list.Length);
                        Draw(item,p.done+" / "+p.total,stage,"#00796B");
                        Tell(stateText());
                    }))));
                    item.File=result.file;item.Notes=result.notes;item.Report=result.report;
                    item.Assessment=result.assessment;
                    string warning=await Task.Run(()=>Project.Create(item));
                    bool quality=!String.IsNullOrWhiteSpace(result.quality);
                    string state=warning!=null?"未存记录":result.imagesOnly==result.total?"仅图片":
                        result.imagesOnly>0?"部分仅图片":quality?"请核对照片":"已完成";
                    Func<string> summary=()=>{
                        if(warning!=null)return warning;
                        string desc=L.F("{0} 页",result.total)+"   ·   "+L.F("{0} 秒",result.seconds.ToString("0.0"));
                        if(result.crossPages!=null && result.crossPages.Length==2){
                            desc=L.F("Word {0} 页，LibreOffice {1} 页",result.crossPages[0],result.crossPages[1])+"   ·   "+desc;
                            if(result.pageConflicts>0)desc=L.F("{0} 处分页差异",result.pageConflicts)+"   ·   "+desc;
                        }else{
                            if((options.Mode==4||options.Mode==5)&&result.renderer!=null)desc=L.T(result.renderer)+"   ·   "+desc;
                            if(result.pages!=0)desc+="   ·   "+L.F("回印 {0} 页",result.pages);
                        }
                        desc+="   ·   "+(result.count>0?L.F("复核 {0} 项",result.count):L.T("无优先复核项"));
                        if(result.assessment!=null){
                            var a=result.assessment;
                            desc=L.F("初稿评分 {0}/100",a.score)+"   ·   "+L.F("{0} 页待核",a.flagged.Length)+"   ·   "+desc;
                        }
                        if(result.gpuUsed||result.gpuFallback)desc=(result.gpuFallback?L.T("已切回 CPU"):"DirectML")+"  ·  "+desc;
                        if(quality)desc=L.Message(result.quality)+"  "+desc;
                        else if(result.imagesOnly>0)desc=L.F("{0} 页正文不可编辑",result.imagesOnly)+"  ·  "+desc;
                        return desc;
                    };
                    bool flagged=result.assessment!=null&&result.assessment.score<100;
                    Draw(item,state,"",warning==null&&!quality&&!flagged&&result.imagesOnly==0?"#00796B":"#914C1C",summary);good++;
                }catch(Exception e){failed++;item.Failed=true;Draw(item,"转换失败",e.GetBaseException().Message,"#BA4425");}
                finally{ticker.Stop();clock.Stop();bar.IsIndeterminate=false;}
                bar.Value=100.0*(i+1)/list.Length;
            }
            await Task.Run(()=>session.Dispose());
            }
            Tell((stop?L.T("已停止")+"   ":"")+L.F("已完成 {0} 份",good)+" · "+
                (failed>0?L.F("失败 {0} 份，双击查看详情",failed):L.T("双击查看对照")));
        }
        internal static ProcessStartInfo Engine(string args){
#if SOURCE
            var root=sourceRoot;
            var engine=Path.Combine(root,".venv","Scripts","python.exe");
            if(!File.Exists(engine))throw new FileNotFoundException(L.T("请先在项目目录创建 .venv 并安装依赖。"));
            args="-B -X utf8 -m desktop.worker "+args;
#else
            var root=AppDomain.CurrentDomain.BaseDirectory;
#if TESTING
            root=TestRoot;
#endif
            var engine=Path.Combine(root,"PaperWordEngine","PaperWordEngine.exe");
            if(!File.Exists(engine))throw new FileNotFoundException(L.T("找不到转换引擎。请将 PaperWordEngine 文件夹放回 女娲.exe 所在目录。"));
#endif
            var config=new ProcessStartInfo(engine,args){UseShellExecute=false,CreateNoWindow=true,WorkingDirectory=root,
                StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8,
                RedirectStandardOutput=true,RedirectStandardError=true};
            if(!args.EndsWith("--help",StringComparison.Ordinal))
                config.EnvironmentVariables["PAPERWORD_SESSION_DIR"]=Project.Session;
            return config;
        }
        // Own one child per queue. Only send the next path after the current
        // document has finished, so the stop button never starts another file.
        sealed class QueueWorker : IDisposable {
            readonly string options;
            readonly JavaScriptSerializer json=new JavaScriptSerializer();
            Process proc;
            Task<string> errors;
            internal QueueWorker(string options){ this.options=options; }
            internal Message ConvertFile(string source,string target,Action<Message> update){
                if(proc!=null && proc.HasExited)Dispose();
                if(proc==null){
                    var config=Engine("--batch "+options);
                    config.RedirectStandardInput=true;
                    proc=Process.Start(config);
                    errors=proc.StandardError.ReadToEndAsync();
                }
                var bytes=Encoding.UTF8.GetBytes(json.Serialize(new[]{source,target})+"\n");
                var input=proc.StandardInput.BaseStream;
                input.Write(bytes,0,bytes.Length);
                input.Flush();
                string line;
                while((line=proc.StandardOutput.ReadLine())!=null){
                    if(!line.StartsWith("{"))continue;
                    var msg=json.Deserialize<Message>(line);
                    if(msg.@event=="progress" || msg.@event=="stage" || msg.@event=="start")update(msg);
                    if(msg.@event=="error")throw new Exception(msg.message);
                    if(msg.@event=="done"){
                        if(!File.Exists(msg.file)||!File.Exists(msg.notes)||!File.Exists(msg.report))
                            throw new Exception(L.T("缺少输出文件，请检查目标目录。"));
                        return msg;
                    }
                }
                throw new Exception(L.T("引擎未完成转换。")+errors.Result.Trim());
            }
            public void Dispose(){
                var p=proc;
                proc=null;
                if(p==null)return;
                using(p){
                    try{p.StandardInput.Close();}catch(IOException){}
                    p.WaitForExit(20000);
                }
            }
        }
    }
}
