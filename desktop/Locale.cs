using System;
using System.IO;
using System.Reflection;
using System.Text;
using System.Text.RegularExpressions;
using System.Collections.Generic;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Automation;
using System.Windows.Media;
using System.Globalization;

namespace PaperWord {
    // The first column is the original UI string. Never pass document text into a lookup.
    internal static class L {
        internal static readonly string[] Codes={"zh","en","ja","ru","ko"};
        internal static readonly string[] Names={"简体中文","English","日本語","Русский","한국어"};
        static readonly string[] Fonts={"Microsoft YaHei UI","Segoe UI","Yu Gothic UI","Segoe UI","Malgun Gothic"};
        static readonly Dictionary<string,string[]> Terms=new Dictionary<string,string[]>(StringComparer.Ordinal);
        static string Preference {
            get {
                string root=Environment.GetEnvironmentVariable("LOCALAPPDATA");
                if(String.IsNullOrEmpty(root)||!Path.IsPathRooted(root))
                    root=Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
                if(String.IsNullOrEmpty(root))throw new IOException();
                return Path.Combine(root,"PaperWord","language.txt");
            }
        }
        internal static int Index {get; private set;}
        static L(){
            using(var source=Assembly.GetExecutingAssembly().GetManifestResourceStream("strings.tsv"))
            using(var reader=new StreamReader(source,Encoding.UTF8)){
                string line;
                while((line=reader.ReadLine())!=null){
                    if(line.Length==0)continue;
                    var cells=line.Split('\t');
                    if(cells.Length!=Codes.Length || cells.Any(String.IsNullOrEmpty))throw new InvalidDataException(line);
                    Terms.Add(cells[0],cells);
                }
            }
            int n=Array.IndexOf(Codes,CultureInfo.CurrentUICulture.TwoLetterISOLanguageName);
            Index=n<0?1:n;
            try{
                if(File.Exists(Preference) && new FileInfo(Preference).Length<32){
                    n=Array.IndexOf(Codes,File.ReadAllText(Preference).Trim());
                    if(n>=0)Index=n;
                }
            }catch(IOException){}catch(UnauthorizedAccessException){}
        }
        internal static void Select(int index,bool remember){
            if(index<0||index>=Codes.Length)return;
            Index=index;
            if(!remember)return;
            try{
                string path=Preference;
                Directory.CreateDirectory(Path.GetDirectoryName(path));
                File.WriteAllText(path,Codes[index],new UTF8Encoding(false));
            }catch(IOException){}catch(UnauthorizedAccessException){}
        }
        internal static string T(string key){
            string[] row;
            return key!=null && Terms.TryGetValue(key,out row)?row[Index]:key;
        }
        internal static string F(string key,params object[] args){
            return String.Format(CultureInfo.CurrentCulture,T(key),args);
        }
        // Compile each template once. Only match whole engine-generated labels.
        static readonly string[] Patterns={
            "页码应在 1 至 {0} 之间且按升序填写","重试失败 {0} 份","转换剩余 {0} 份","正文 {0}","表 {0}　{1} 行 {2} 列","第{0}段","第 {0} 页",
            "编辑后 {0} 页，重排后 {1} 页。","回印有 {0} 项待复核。",
            "当前表 {0} 第 {1} 行数量、单价和合计不符，请核对折扣和舍入。",
            "识别提示中优先复核 {0} 项，常规数字 {1} 项。常规项在清单末尾。"
        };
        static readonly Regex[] Templates=Patterns.Select(p=>new Regex("^"+Regex.Escape(p)
            .Replace(@"\{0}","([0-9]+)").Replace(@"\{1}","([0-9]+)").Replace(@"\{2}","([0-9]+)")+"$")).ToArray();
        internal static string Label(string key){
            if(String.IsNullOrEmpty(key)||Index==0)return key;
            if(Terms.ContainsKey(key))return T(key);
            for(int i=0;i<Templates.Length;i++){
                var m=Templates[i].Match(key);
                if(m.Success)return F(Patterns[i],m.Groups.Cast<Group>().Skip(1).Select(g=>g.Value).ToArray());
            }
            return key;
        }
        internal static string Message(string s){
            if(String.IsNullOrEmpty(s)||Index==0)return s;
            return String.Join(" ",Regex.Split(s,@"(?<=。)\s*|[；;　]\s*").Where(x=>x!="").Select(Label));
        }
        internal static string Field(string label){
            if(Index==0||String.IsNullOrEmpty(label))return label;
            return String.Join(" ",Regex.Split(label,@"\s+(?=第\d+段$)").Select(Label));
        }
        internal static string Checklist(string text){
            if(Index==0)return text.StartsWith("PaperWord 复核清单")?"女娲"+text.Substring(9):text;
            var lines=text.Replace("\r\n","\n").Split('\n');
            for(int i=0;i<lines.Length;i++){
                if(i==1)continue; // original file name
                string line=lines[i];
                if(i==0){lines[i]="女娲 · "+T("复核清单");continue;}
                var entry=Regex.Match(line,@"^(第 \d+ 页)?  (.+?)(?:（左 (-?\d+)，上 (-?\d+) 磅）)?  (.*)$");
                if(entry.Success){
                    var g=entry.Groups;
                    string pos=g[3].Success?F("（左 {0}，上 {1} 磅）",g[3].Value,g[4].Value):"";
                    lines[i]=Label(g[1].Value)+"  "+T(g[2].Value)+" "+pos+"  "+g[5].Value;
                }else if(line.StartsWith("本次自动选择了")&&line.EndsWith("。")){
                    lines[i]=T("排版方式")+" · "+T(line.Substring(7,line.Length-8));
                }else lines[i]=Label(line);
            }
            return String.Join(Environment.NewLine,lines);
        }

        // Bind static XAML captions once, before any paths or user content are displayed.
        // This preserves focus, queue selection and settings when switching languages.
        internal static Action Bind(Window window){
            var setters=new List<Action>();
            Capture(window,setters);
            string title=window.Title;
            Action apply=()=>{
                window.Title=T(title);
                window.FontFamily=new FontFamily(Fonts[Index]+", Microsoft YaHei UI, Yu Gothic UI, Malgun Gothic");
                window.Language=System.Windows.Markup.XmlLanguage.GetLanguage(Codes[Index]=="zh"?"zh-CN":Codes[Index]);
                foreach(var set in setters)set();
            };
            apply();
            return apply;
        }
        static void Capture(DependencyObject node,List<Action> setters){
            var element=node as FrameworkElement;
            if(element==null)return;
            string tip=element.ToolTip as string;
            if(tip!=null&&Terms.ContainsKey(tip))setters.Add(()=>element.ToolTip=T(tip));
            string accessible=AutomationProperties.GetName(node);
            if(!String.IsNullOrEmpty(accessible)&&Terms.ContainsKey(accessible))
                setters.Add(()=>AutomationProperties.SetName(node,T(accessible)));
            var text=node as TextBlock;
            if(text!=null){
                var value=text.Text;
                if(Terms.ContainsKey(value))setters.Add(()=>text.Text=T(value));
                return;
            }
            var content=node as ContentControl;
            if(content!=null && content.Content is string){
                var value=(string)content.Content;
                if(Terms.ContainsKey(value))setters.Add(()=>content.Content=T(value));
                return;
            }
            foreach(var child in LogicalTreeHelper.GetChildren(node)){
                var c=child as DependencyObject;
                if(c!=null)Capture(c,setters);
            }
        }
    }
}
