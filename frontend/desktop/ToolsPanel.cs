using Microsoft.Win32;
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using System.Windows;

namespace LiveScan.Desktop;

public partial class MainWindow
{
    private bool toolBusy, installing;
    private readonly Stopwatch installationTime = new();
    private bool gettingWeights;
    private long lastWeightMb;
    private void ShowInstallProgress()
    {
        string text = ToolTipLine.Text;
        if (gettingWeights)
        {
            try
            {
                long bytes = 0;
                var models = new DirectoryInfo(Path.Combine(project, "models"));
                if (models.Exists)
                    foreach (var file in models.EnumerateFiles("*.part")) bytes += file.Length;
                long mb = bytes / 1048576;
                if (mb > 0) text = $"模型下载中 · 当前临时文件 {mb} MiB";
                if (mb >= lastWeightMb + 10) { lastWeightMb = mb; Log("环境", text); }
                if (mb < lastWeightMb) lastWeightMb = 0;
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException) { }
        }
        Footer.Text = $"安装用时 {(int)installationTime.Elapsed.TotalSeconds} 秒  ·  {text}";
    }
    private readonly HashSet<string> available = new();

    private void UpdateTools()
    {
        bool idle = !toolBusy && !executing && !changing && !settingQuality;
        ToolRefresh.IsEnabled = idle;
        InstallCpu.IsEnabled = InstallGpu.IsEnabled = idle && host?.Kind is "offline" or "setup" or "foreign" or null;
        SelectFfmpeg.IsEnabled = idle && status?.PcInput?.Active != true;
        CheckGpu.IsEnabled = idle && service.HasRuntime;
        ToolProgress.Visibility = ShowIf(toolBusy);
        ToolProgress.IsIndeterminate = toolBusy;
        if (section != ToolsTab) return;
        string Flag(string key, string no = "未检测到") => available.Contains(key) ? "已就绪" : no;
        ToolStatus.Text = $"Python 3.12    {Flag("python_ok")}      项目环境    {Flag("venv_ok")}\n" +
            $"运行依赖    {Flag("dependencies_ok")}      模型    {Flag("model_ok")}\n" +
            $"CUDA 包    {Flag("gpu_installed","未安装")}      原生库    {Flag("native_ok","NumPy")}\n" +
            $"FFmpeg    {Flag("ffmpeg_ok")}";
    }

    private async void RunTool(object sender, RoutedEventArgs e)
    {
        if (toolBusy) return;
        if (sender == InstallCpu || sender == InstallGpu)
        {
            bool cuda = sender == InstallGpu;
            Confirm(cuda ? "安装 CUDA 组件？" : "安装基础环境？",
                (cuda ? "会下载数 GB 文件，更新本项目的推理组件并验证 CUDA。" :
                 "会在本目录准备 Python 环境、安装依赖并下载模型。") +
                " 需要联网，安装期间请保持窗口打开。不会启动或重启扫描服务。",
                "确认安装", () => Tool(cuda ? "cuda" : "base"));
            return;
        }
        await Tool(sender == CheckGpu ? "gpu" : "inspect");
    }

    private static (string Text, int Rank) ToolMessage(string code) => code switch {
        "busy" => ("本目录仍有运行中的服务，本次安装已取消。可解压到其他目录。",1),
        "venv" => ("正在创建项目 Python 环境",0), "packages" => ("正在安装基础依赖",0),
        "cuda_packages" => ("正在下载并校验 CUDA 组件，请保留充足磁盘空间",0),
        "runtime" => ("正在安装 ONNX Runtime 和推理依赖",0),
        "weights" => ("正在下载、校验模型并测试推理",0),
        "cpu_ok" => ("基础环境与模型测试通过，可在总览启动服务",0),
        "cuda_ok" => ("CUDA 推理测试通过，请在启动服务前开启 CUDA",0),
        "checking_gpu" => ("正在用独立合成帧验证 OpenGL 渲染和融合",0),
        "gpu_ok" => ("显卡与合成帧渲染自检通过",0),
        "gpu_filter_on" => ("GPU 降噪可用",0), "gpu_clean_on" => ("GPU 复扫可用",0),
        "gpu_order_on" => ("GPU 排序可用",0), "native_fusion_on" => ("原生融合可用",0),
        "gpu_filter_off" => ("GPU 降噪未启用",1), "gpu_clean_off" => ("GPU 复扫未启用",1),
        "gpu_order_off" => ("GPU 排序未启用",1), "native_fusion_off" => ("当前使用 NumPy 融合",1),
        "features_fallback" => ("XFeat 下载失败，可使用 ORB",1), "metric_fallback" => ("Metric3D 下载失败，可使用备用估深模型",1),
        "gpu_unavailable" => ("CUDA 不可用，请检查驱动或改用 CPU",2),
        "disk" => ("磁盘可用空间不足",2), "permission" => ("目录不可写，或依赖正在被其他进程使用",2),
        "network" => ("依赖或模型下载失败，请检查网络后重试",2),
        _ => ("",0)
    };

    private async Task Tool(string task)
    {
        if (toolBusy || changing || executing || lifetime.IsCancellationRequested) return;
        toolBusy = true;
        bool inspect = task == "inspect";
        installing = task is "base" or "cuda";
        if (installing) installationTime.Restart();
        UpdateWorkspace();
        if (inspect) available.Clear();
        ToolTipLine.Text = inspect ? "正在检测本机依赖…" : "正在执行，请查看运行日志。";
        bool succeeded = false;
        try
        {
            bool bootstrap = !service.HasRuntime;
            var start = new ProcessStartInfo(bootstrap ? "py.exe" : Path.Combine(project,".venv","Scripts","python.exe"))
            {
                WorkingDirectory = project, UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardOutput = true, RedirectStandardError = true, RedirectStandardInput = true,
                StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
            };
            if (bootstrap) start.ArgumentList.Add("-3.12");
            start.ArgumentList.Add("scripts/desktop_tools.py");
            start.ArgumentList.Add(task);
            start.Environment["PYTHONUTF8"] = "1";
            start.Environment["PYTHONDONTWRITEBYTECODE"] = "1";
            using var proc = Process.Start(start) ?? throw new IOException();
            proc.StandardInput.Close();
            var discard = proc.StandardError.BaseStream.CopyToAsync(Stream.Null);
            while (await proc.StandardOutput.ReadLineAsync(lifetime.Token) is { } code)
            {
                if (inspect) { available.Add(code); continue; }
                gettingWeights = code == "weights";
                var (message, rank) = ToolMessage(code);
                if (message == "") continue;
                ToolTipLine.Text = message;
                Log("环境",message,rank);
            }
            await proc.WaitForExitAsync(lifetime.Token);
            await discard;
            succeeded = proc.ExitCode == 0;
            if (!succeeded) throw new IOException();
            if (inspect)
            {
                ToolTipLine.Text = "已检测本机环境。依赖安装状态与实际 GPU 可用性请分别确认。";
                Log("环境", "检测完成 · " + (available.Contains("dependencies_ok") ? "基础依赖齐全" : "需要安装基础依赖") +
                    (available.Contains("ffmpeg_ok") ? " · FFmpeg 可用" : " · 未找到 FFmpeg"));
            }
        }
        catch
        {
            if (lifetime.IsCancellationRequested) return;
            var why = !service.HasRuntime ? "请安装 Python 3.12 x64 和 py 启动器后重试。" :
                task == "gpu" ? "显卡自检失败，请检查显卡驱动和 OpenGL 环境。" : "环境任务未完成，请核对依赖、网络及本机服务。";
            ToolTipLine.Text = why;
            Log("环境", why, 2);
        }
        finally
        {
            gettingWeights = false;
            lastWeightMb = 0;
            installationTime.Reset();
            toolBusy = installing = false;
            UpdateWorkspace();
            await RefreshAsync(true);
        }
        if (succeeded && task is "base" or "cuda")
        {
            if (task == "cuda") AiOption.IsChecked = true;
            await Tool("inspect");
        }
    }

    private void ImportFfmpeg(object sender, RoutedEventArgs e)
    {
        var picker = new OpenFileDialog { Title = "选择可信来源的静态完整版 ffmpeg.exe",
            FileName = "ffmpeg.exe", Filter = "FFmpeg|ffmpeg.exe" };
        if (picker.ShowDialog(this) != true ||
            !Path.GetFileName(picker.FileName).Equals("ffmpeg.exe",StringComparison.OrdinalIgnoreCase)) return;
        string path = Path.Combine(project,"builds","ffmpeg.exe");
        if (string.Equals(picker.FileName, path, StringComparison.OrdinalIgnoreCase))
        { _ = Tool("inspect"); return; }
        Confirm("使用所选 FFmpeg？", "将检查并复制所选程序到本目录的 builds 文件夹，替换该目录已有的 ffmpeg.exe。仅选择可信版本。", "确认使用", async () =>
        {
            if (status?.PcInput?.Active == true || toolBusy) return;
            string temp = path + "." + Guid.NewGuid().ToString("N") + ".exe";
            toolBusy = true;
            UpdateWorkspace();
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(path)!);
                await Task.Run(() => File.Copy(picker.FileName,temp));
                foreach (var (arg,feature) in new[] { ("-devices","dshow"),("-protocols","rtmp") })
                {
                    using var check = Process.Start(new ProcessStartInfo(temp,"-hide_banner " + arg) {
                        WorkingDirectory = project, UseShellExecute = false, CreateNoWindow = true,
                        RedirectStandardOutput = true, RedirectStandardError = true })!;
                    var output = check.StandardOutput.ReadToEndAsync();
                    var errors = check.StandardError.BaseStream.CopyToAsync(Stream.Null);
                    if (!await Task.Run(() => check.WaitForExit(8000))) { check.Kill(); throw new IOException(); }
                    await errors;
                    if (check.ExitCode != 0 || !(await output).Contains(feature,StringComparison.OrdinalIgnoreCase)) throw new IOException();
                }
                File.Move(temp,path,true);
                devices = null;
                deviceAttempt = null;
                Notify("FFmpeg 已验证，可在采集页刷新设备。");
            }
            catch { Notify("无法安装该文件。请选择支持 DirectShow 和 RTMP 的静态完整版。", true); }
            finally
            {
                try { File.Delete(temp); } catch (IOException) { }
                toolBusy = false;
                UpdateWorkspace();
            }
            await Tool("inspect");
        });
    }
}