using System;
using System.Runtime.InteropServices;

namespace PaperWord {
    internal static class Workspace {
        const string Lib="PaperWordUI.dll";
        [StructLayout(LayoutKind.Sequential)]
        internal struct Queue {
            public int Total, Complete, Failed, Pdfs, Selection, Running;
        }
        [StructLayout(LayoutKind.Sequential)]
        internal struct View {
            public int ShowQueue, ShowPdf, ShowImages, CanRun, CanEdit, CanRemove, ShowResults, ShowRetry, RemainingOnly;
        }
        [StructLayout(LayoutKind.Sequential)]
        internal struct Options {
            public int Mode, Ocr, Formula, Photo, CorrectImages;
        }
        [DllImport(Lib,CallingConvention=CallingConvention.Cdecl,ExactSpelling=true)]
        [DefaultDllImportSearchPaths(DllImportSearchPath.AssemblyDirectory|DllImportSearchPath.System32)]
        static extern int pw_view(Queue queue, out View view, [Out] ushort[] label);
        [DllImport(Lib,CallingConvention=CallingConvention.Cdecl,ExactSpelling=true)]
        [DefaultDllImportSearchPaths(DllImportSearchPath.AssemblyDirectory|DllImportSearchPath.System32)]
        static extern int pw_plan(Options options,[MarshalAs(UnmanagedType.LPWStr)] string text,
            int length,[Out] ushort[] buffer);
        static string Read(ushort[] buffer,int length){
            var text=new char[length];
            Buffer.BlockCopy(buffer,0,text,0,length*2);
            return new String(text);
        }
        internal static View Update(Queue queue,out string label){
            var buffer=new ushort[64];
            View next;
            int length=pw_view(queue,out next,buffer);
            if(length<0)throw new InvalidOperationException("无法读取队列状态");
            label=Read(buffer,length);
            return next;
        }
        internal static string Plan(Options options,string range){
            var buffer=new ushort[640];
            int length=pw_plan(options,range,range.Length,buffer);
            return length<0?null:Read(buffer,length);
        }
#if SOURCE || TESTING
        [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)]
        static extern IntPtr LoadLibrary(string name);
        internal static void Load(string directory){
            if(LoadLibrary(System.IO.Path.Combine(directory,Lib))==IntPtr.Zero)
                throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
        }
#endif
    }
}
