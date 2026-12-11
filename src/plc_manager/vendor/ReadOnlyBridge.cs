// 仅桥接已核对的设备信息、备份目录和文件上载接口；不提供下载、恢复或备份创建入口。
using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using Inovance.InoTools.InoProTool.InoProShopTool.Communication;

public static class Entry
{
    public static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
    public static void Emit(object value) { Console.WriteLine(Json.Serialize(value)); Console.Out.Flush(); }

    public static int Main(string[] args)
    {
        Console.InputEncoding = new UTF8Encoding(false);
        Console.OutputEncoding = new UTF8Encoding(false);
        try
        {
            if (args.Length != 1) throw new Exception("缺少本机 InoProShopTool 安装目录");
            string vendor = Path.GetFullPath(args[0]);
            AppDomain.CurrentDomain.AssemblyResolve += delegate(object sender, ResolveEventArgs e) {
                string file = Path.Combine(vendor, new AssemblyName(e.Name).Name + ".dll");
                return File.Exists(file) ? Assembly.LoadFrom(file) : null;
            };
            Run(Json.Deserialize<Dictionary<string, string>>(Console.ReadLine()));
            return 0;
        }
        catch (Exception ex) { Emit(new { type = "error", message = ex.Message }); return 1; }
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    private static void Run(Dictionary<string, string> request) { Reader.Run(request); }
}

internal static class Reader
{
    private static void Check(Tuple<CommResultGroup, CommResult> result, string action)
    {
        if (result.Item2 != CommResult.Successful)
            throw new Exception(action + "失败：" + result.Item1 + "/" + result.Item2);
    }

    public static void Run(Dictionary<string, string> request)
    {
        string mode = request["mode"];
        if (mode != "inspect" && mode != "upload") throw new Exception("仅支持读取和上载");
        var comm = CommunicationController.Singleton;
        try
        {
            comm.SetCommConfig(new TCPCommConfig {
                IP = request["ip"], strCurNetAdapterIP = "0.0.0.0", CommunicationType = CommunicationType.Network
            });
            PLCNodeInfo node;
            Check(comm.GetDeviceInfo(out node), "读取设备身份");
            Entry.Emit(new { type = "identity", model = node.PLCType, name = node.NodeName,
                mac = node.MacAddress, protocol = node.nVersion });
            if (node.PLCType != "AM521" && !node.PLCType.StartsWith("AM521-", StringComparison.Ordinal))
                throw new Exception("实际设备型号不是 AM521，已停止上载：" + node.PLCType);
            comm._nVersion = node.nVersion;
            string username;
            if (request.TryGetValue("username", out username) && !String.IsNullOrEmpty(username))
                Check(comm.UserLoggin(username, request["password"]), "用户认证");
            byte types, dlLen, omLen, maLen;
            byte[] dlTime, omTime, maTime;
            string dlInfo, omInfo, maInfo;
            Check(comm.ReadRestoreInformation(out types, out dlTime, out dlLen, out dlInfo,
                out omTime, out omLen, out omInfo, out maTime, out maLen, out maInfo), "读取已有备份信息");
            Entry.Emit(new { type = "backups", flags = types, download = dlInfo, online = omInfo,
                manual = maInfo, download_time = dlTime, online_time = omTime, manual_time = maTime });
            if (mode == "inspect") { Entry.Emit(new { type = "complete" }); return; }
            string kind = request["kind"];
            List<string> files;
            if (kind == "download") Check(comm.GetDLbackupFileList(out files), "读取下载备份目录");
            else if (kind == "online") Check(comm.GetOMbackupFileList(out files), "读取在线修改备份目录");
            else if (kind == "manual") Check(comm.GetMAbackupList(out files), "读取已有手动备份目录");
            else throw new Exception("未知备份类型");
            if (files == null || files.Count == 0) throw new Exception("PLC 中没有所选类型的已有备份");
            if (files.Count > 255) throw new Exception("备份文件数量超出限制");
            Entry.Emit(new { type = "files", count = files.Count });
            Directory.CreateDirectory(request["output"]);
            for (int index = 0; index < files.Count; index++)
                ReadFile(comm, files[index], Path.Combine(request["output"], index.ToString("D3") + ".bin"), index);
            Entry.Emit(new { type = "complete" });
        }
        finally { comm.CommClose(); }
    }

    private static void ReadFile(CommunicationController comm, string remote, string local, int index)
    {
        using (var completed = new ManualResetEvent(false))
        {
            Exception failure = null;
            byte[] content = null;
            uint expectedCrc = 0;
            int lastPercent = -1;
            Check(comm.UploadFile(remote, delegate(object sender, TaskProcessingEventBaseArgs args) {
                try
                {
                    var upload = (FileUploadProcessgingArgs)args;
                    Check(upload.CommunicationResult, "文件上载");
                    long size = 0;
                    if (upload.UploadData != null)
                        foreach (var block in upload.UploadData) size += block.DataLen;
                    if (size > 256L * 1024 * 1024) throw new Exception("单文件超过 256 MiB 上载限制");
                    int step = (int)(size / (1024 * 1024));
                    if (step != lastPercent) { lastPercent = step;
                        Entry.Emit(new { type = "progress", index = index, bytes = size }); }
                    if (upload.UploadProgress == FileUploadProgress.EndFileUpload)
                    {
                        using (var stream = new MemoryStream())
                        {
                            if (upload.UploadData != null)
                                foreach (var block in upload.UploadData) stream.Write(block.FileData, 0, block.DataLen);
                            content = stream.ToArray();
                        }
                        expectedCrc = upload.CRCValue;
                        if (Common.Crc32(content, (uint)content.Length) != expectedCrc)
                            throw new Exception("PLC 文件 CRC32 校验失败");
                        completed.Set();
                    }
                }
                catch (Exception ex) { failure = ex; completed.Set(); }
            }), "启动文件上载");
            if (!completed.WaitOne(TimeSpan.FromMinutes(5))) throw new Exception("只读文件上载超时");
            if (failure != null) throw failure;
            using (var stream = new FileStream(local, FileMode.CreateNew, FileAccess.Write))
                stream.Write(content, 0, content.Length);
            Entry.Emit(new { type = "file", index = index, remote = remote, size = content.Length, crc32 = expectedCrc });
        }
    }
}
