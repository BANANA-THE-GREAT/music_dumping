using System;
using System.Diagnostics;
using System.IO;
using System.Text;

internal static class Launcher
{
    private static int Main(string[] args)
    {
        Console.OutputEncoding = Encoding.UTF8;
        Console.Title = "拾音 · Vocal Score Studio";

        string baseDir = AppDomain.CurrentDomain.BaseDirectory;
        string pythonExe = Path.Combine(baseDir, "runtime", "python.exe");
        string scriptPath = Path.Combine(baseDir, "app", "scripts", "launch-portable.py");

        if (!File.Exists(pythonExe))
        {
            Console.Error.WriteLine("[错误] 未找到内置 Python 运行时: " + pythonExe);
            Console.Error.WriteLine("请确认已完整解压便携包，不要把 拾音.exe 单独移出目录。");
            Pause();
            return 1;
        }
        if (!File.Exists(scriptPath))
        {
            Console.Error.WriteLine("[错误] 未找到启动脚本: " + scriptPath);
            Pause();
            return 1;
        }

        var argBuilder = new StringBuilder();
        argBuilder.Append("-s \"");
        argBuilder.Append(scriptPath);
        argBuilder.Append("\" --root \"");
        argBuilder.Append(baseDir.TrimEnd('\\'));
        argBuilder.Append("\"");
        foreach (string a in args)
        {
            argBuilder.Append(" \"");
            argBuilder.Append(a.Replace("\"", "\\\""));
            argBuilder.Append("\"");
        }

        var info = new ProcessStartInfo
        {
            FileName = pythonExe,
            Arguments = argBuilder.ToString(),
            WorkingDirectory = baseDir,
            UseShellExecute = false
        };
        info.EnvironmentVariables["PYTHONUTF8"] = "1";
        info.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";

        try
        {
            using (Process proc = Process.Start(info))
            {
                if (proc == null)
                {
                    Console.Error.WriteLine("[错误] 无法启动本地服务进程。");
                    Pause();
                    return 1;
                }
                proc.WaitForExit();
                if (proc.ExitCode != 0)
                {
                    Console.Error.WriteLine("\n服务已异常退出，退出码: " + proc.ExitCode);
                    Pause();
                }
                return proc.ExitCode;
            }
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine("[错误] 启动失败: " + ex.Message);
            Pause();
            return 1;
        }
    }

    private static void Pause()
    {
        Console.WriteLine("\n按任意键关闭窗口...");
        try
        {
            Console.ReadKey(true);
        }
        catch
        {
            // Non-interactive console
        }
    }
}
