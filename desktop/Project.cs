using System;
using System.IO;
using System.IO.Compression;
using System.Security.Cryptography;
using System.Text;
using System.Web.Script.Serialization;

namespace PaperWord {
    // The only persistent state is a compressed, DPAPI-protected bookmark
    // per output path. The Word document never contains review data.
    public sealed class Project {
        public string Pdf {get;set;}
        public string Word {get;set;}
        public string ReportHash {get;set;}
        public int Index {get;set;}
        public int? Sheet {get;set;}
        public string Detail {get;set;}
        string path,stamp;
        const int MaxRecord=64*1024*1024;
        static readonly Lazy<string> workspace=new Lazy<string>(()=>{
            string folder=Path.Combine(Path.GetTempPath(),"PaperWord-"+Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(folder);
            return folder;
        });
        internal static string Session {get{return workspace.Value;}}
        internal static void Cleanup(){
            if(!workspace.IsValueCreated)return;
            try{
                var dir=new DirectoryInfo(Session);
                if(!dir.Exists||(dir.Attributes&FileAttributes.ReparsePoint)!=0)return;
                foreach(var file in dir.GetFiles("pw-*")){
                    if(file.Extension==".json"||file.Extension==".txt"||file.Extension==".pdf"){
                        try{file.Delete();}catch(IOException){}catch(UnauthorizedAccessException){}
                    }
                }
                dir.Delete(false);
            }catch(IOException){}catch(UnauthorizedAccessException){}
        }
        internal static string Record(string word){
            var root=Environment.GetEnvironmentVariable("LOCALAPPDATA");
            if(String.IsNullOrEmpty(root)||!Path.IsPathRooted(root))
                root=Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            if(String.IsNullOrEmpty(root))throw new IOException(L.T("无法访问本机应用数据目录。"));
            var name=Encoding.UTF8.GetBytes(Path.GetFullPath(word).ToUpperInvariant());
            using(var sha=SHA256.Create()){
                var id=BitConverter.ToString(sha.ComputeHash(name)).Replace("-","");
                return Path.Combine(root,"PaperWord","Review",id+".paperword");
            }
        }
        static string Compress(string file){
            using(var data=new MemoryStream()){
                using(var gz=new GZipStream(data,CompressionMode.Compress,true))
                using(var stream=File.OpenRead(file))stream.CopyTo(gz);
                return Convert.ToBase64String(data.ToArray());
            }
        }
        string Extract(){
            var file=Path.Combine(Session,"pw-"+Guid.NewGuid().ToString("N")+".json");
            using(var data=new MemoryStream(Convert.FromBase64String(Detail)))
            using(var gz=new GZipStream(data,CompressionMode.Decompress))
            using(var output=new FileStream(file,FileMode.CreateNew,FileAccess.Write,FileShare.None))
                gz.CopyTo(output);
            return file;
        }
        static JavaScriptSerializer Serializer(){
            return new JavaScriptSerializer{MaxJsonLength=MaxRecord};
        }
        static readonly byte[] Purpose=Encoding.UTF8.GetBytes("PaperWord review 1");
        static string Hash(Stream stream){
            using(var sha=SHA256.Create())return Convert.ToBase64String(sha.ComputeHash(stream));
        }
        static string Fingerprint(string file){
            using(var stream=File.OpenRead(file))return Hash(stream);
        }
        static byte[] Bytes(string file){
            using(var stream=File.OpenRead(file)){
                if(stream.Length==0 || stream.Length>MaxRecord)throw new InvalidDataException(L.T("修订记录无效"));
                using(var reader=new BinaryReader(stream))return reader.ReadBytes((int)stream.Length);
            }
        }
        byte[] Pack(){
            var json=Serializer().Serialize(this);
            var raw=ProtectedData.Protect(Encoding.UTF8.GetBytes(json),Purpose,DataProtectionScope.CurrentUser);
            if(raw.Length>MaxRecord)throw new IOException(L.T("本次修订记录过大。"));
            return raw;
        }
        public static Entry Load(string file){
            string selected=null;
            if(String.Equals(Path.GetExtension(file),".docx",StringComparison.OrdinalIgnoreCase)){
                selected=Path.GetFullPath(file);
                file=Record(selected);
                // Before 0.19, resume files and reports lived next to the Word document.
                if(!File.Exists(file))file=Path.ChangeExtension(selected,".paperword");
                if(!File.Exists(file))throw new FileNotFoundException(L.T("没有找到这份成稿的本机修订记录。请用原账户选择未移动、未改名的成稿。"));
            }
            var raw=Bytes(file);
            Project project;
            try{
                var clear=ProtectedData.Unprotect(raw,Purpose,DataProtectionScope.CurrentUser);
                project=Serializer().Deserialize<Project>(Encoding.UTF8.GetString(clear));
            }catch(CryptographicException){
                throw new InvalidDataException(L.T("记录已损坏或来自其他 Windows 用户，请在原电脑、原账户打开。"));
            }
            if(project==null||project.Index<0||project.Sheet<0||
               !String.Equals(Path.GetExtension(file),".paperword",StringComparison.OrdinalIgnoreCase)||
               !Desktop.Supports(project.Pdf)||
               (selected!=null&&!String.Equals(Path.GetFullPath(project.Word),selected,StringComparison.OrdinalIgnoreCase))||
               !String.Equals(Path.GetExtension(project.Word),".docx",StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException(L.T("修订记录格式无效"));
            string report=project.Detail==null?Path.ChangeExtension(project.Word,".json"):project.Extract();
            foreach(string f in new[]{project.Pdf,project.Word,report})
                if(!File.Exists(f))throw new FileNotFoundException(L.T("文件已移动或删除，请放回原位置。")+f);
            if(Fingerprint(report)!=project.ReportHash)
                throw new InvalidDataException(L.T("检测明细已变化，无法按旧位置继续修订。"));
            project.path=file;
            project.Detail=null;
            project.stamp=Hash(new MemoryStream(raw));
            return new Entry{Full=project.Pdf,File=project.Word,Report=report,Bookmark=project};
        }
        // A deleted output may be generated again at the same path. Update
        // only its private record, never an adjacent file.
        public static string Create(Entry item,int index=0,int? sheet=null){
            item.Bookmark=null;
            try{
                string file=Record(item.File);
                Directory.CreateDirectory(Path.GetDirectoryName(file));
                var p=new Project{Pdf=item.Full,Word=item.File,ReportHash=Fingerprint(item.Report),
                                  Detail=Compress(item.Report),Index=index,Sheet=sheet,path=file};
                var raw=p.Pack();
                string tmp=file+"."+Guid.NewGuid().ToString("N")+".tmp";
                try{
                    using(var stream=new FileStream(tmp,FileMode.CreateNew,FileAccess.Write,FileShare.None))
                        stream.Write(raw,0,raw.Length);
                    if(File.Exists(file))File.Replace(tmp,file,null);
                    else File.Move(tmp,file);
                }finally{File.Delete(tmp);}
                p.stamp=Hash(new MemoryStream(raw));
                // The queue can contain many large documents. Only keep the
                // payload in memory while writing it or updating a bookmark.
                p.Detail=null;
                item.Bookmark=p;
                return null;
            }catch(Exception e){return L.T("已保留成稿，未能创建续修记录。")+e.Message;}
        }
        public void Remember(int index,int sheet){
            if(index==Index&&sheet==Sheet)return;
            string tmp=path+"."+Guid.NewGuid().ToString("N")+".tmp";
            byte[] prior=Bytes(path);
            if(Hash(new MemoryStream(prior))!=stamp)throw new IOException(L.T("记录已由其他窗口更新"));
            var clear=ProtectedData.Unprotect(prior,Purpose,DataProtectionScope.CurrentUser);
            var next=Serializer().Deserialize<Project>(Encoding.UTF8.GetString(clear));
            next.Index=index;next.Sheet=sheet;
            byte[] raw=next.Pack();
            using(var stream=new FileStream(tmp,FileMode.CreateNew,FileAccess.Write,FileShare.None))
                stream.Write(raw,0,raw.Length);
            try{
                if(Hash(new MemoryStream(Bytes(path)))!=stamp)
                    throw new IOException(L.T("记录已由其他窗口更新"));
                File.Replace(tmp,path,null);
                stamp=Hash(new MemoryStream(raw));
                Index=index;Sheet=sheet;
            }finally{File.Delete(tmp);}
        }
    }
}
