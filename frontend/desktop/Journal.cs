using Microsoft.Win32;
using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.IO;
using System.Linq;
using System.Text;
using System.Windows;

namespace LiveScan.Desktop;

public partial class MainWindow
{
    private sealed record Entry(DateTime Time, int Rank, string Topic, string Message)
    {
        public string Clock => Time.ToString("HH:mm:ss");
        public string Level => Rank == 0 ? "信息" : Rank == 1 ? "警告" : "错误";
        public string Tint => Rank == 0 ? "#007366" : Rank == 1 ? "#A65D12" : "#B6342D";
        public string Line => $"{Time:yyyy-MM-dd HH:mm:ss}  [{Level}] [{Topic}]  {Message}";
    }
    private readonly Queue<Entry> journal = new();
    private readonly ObservableCollection<Entry> filtered = new();
    private bool pausedLogs, expandedLogs;
    private int unseen;
    private long logCursor = -1;
    private void FollowLog()
    {
        if (!pausedLogs && filtered.Count > 0) LogList.ScrollIntoView(filtered[0]);
    }
    private string lastHost = "";
    private DateTime lastSample;
    private Snapshot? lastObserved;

    private void Log(string topic, string message, int rank = 0, DateTime? when = null)
    {
        if (!prepared || lifetime.IsCancellationRequested || string.IsNullOrWhiteSpace(message)) return;
        // Only local UI text, fixed event codes and aggregate measurements may enter the journal.
        if (service.Key.Length > 0) message = message.Replace(service.Key, "***", StringComparison.Ordinal);
        if (message.Contains("://") || message.Contains(@":\") || message.Contains("X-Scan-Key", StringComparison.OrdinalIgnoreCase))
            message = "详细信息包含地址或认证数据，已隐藏。";
        var item = new Entry(when ?? DateTime.Now, rank, topic, message);
        journal.Enqueue(item);
        if (journal.Count > 500)
        {
            var expired = journal.Dequeue();
            if (!pausedLogs && filtered.Count > 0 && ReferenceEquals(filtered[^1], expired))
                filtered.RemoveAt(filtered.Count - 1);
        }
        if (rank >= LogLevel.SelectedIndex)
        {
            if (pausedLogs) unseen++;
            else
            {
                filtered.Insert(0, item);
                FollowLog();
            }
        }
        LogCount.Text = pausedLogs && unseen > 0 ? $"+{unseen}" : filtered.Count.ToString();
    }

    private void LogFilter(object sender, RoutedEventArgs e)
    {
        if (!prepared) return;
        filtered.Clear();
        foreach (var item in journal.Reverse().Where(i => i.Rank >= LogLevel.SelectedIndex)) filtered.Add(item);
        unseen = 0;
        LogCount.Text = filtered.Count.ToString();
        FollowLog();
    }

    internal string LogText() => string.Join(Environment.NewLine, filtered.Reverse().Select(i => i.Line));

    private async void LogAction(object sender, RoutedEventArgs e)
    {
        if (sender == LogExpand)
        {
            expandedLogs = !expandedLogs;
            Stage.Visibility = ShowIf(!expandedLogs);
            StageHeight.Height = expandedLogs ? new GridLength(0) : new GridLength(1, GridUnitType.Star);
            StageGap.Height = new GridLength(expandedLogs ? 0 : 12);
            LogHeight.Height = expandedLogs ? new GridLength(1, GridUnitType.Star) :
                new GridLength(OverviewPanel.ActualHeight < 550 && section == OverviewTab ? 191 : 224);
            LogExpand.Content = expandedLogs ? "收起" : "展开";
            return;
        }
        if (sender == LogPause)
        {
            pausedLogs = !pausedLogs;
            LogPause.Content = pausedLogs ? "恢复滚动" : "暂停滚动";
            if (!pausedLogs) LogFilter(sender, e);
            return;
        }
        if (sender == LogClear)
        {
            journal.Clear();
            LogFilter(sender,e);
            return;
        }
        if (filtered.Count == 0) return;
        try
        {
            if (sender == LogCopy)
            {
                Clipboard.SetText(LogText());
                Notify("已复制当前筛选的日志。");
                return;
            }
            var picker = new SaveFileDialog { Title = "导出当前筛选的运行日志", Filter = "文本日志 (*.txt)|*.txt",
                FileName = $"LiveScan-{DateTime.Now:yyyyMMdd-HHmmss}.txt" };
            if (picker.ShowDialog(this) != true) return;
            await File.WriteAllTextAsync(picker.FileName, LogText(), new UTF8Encoding(true));
            Notify("运行日志已导出。");
        }
        catch { Notify("日志操作失败，请检查剪贴板或文件权限。", true); }
    }

    private void ObserveOffline(string kind)
    {
        if (lastHost == kind) return;
        lastHost = kind;
        Log("服务", kind switch {
            "offline" => "服务尚未启动", "starting" => "正在初始化服务和渲染设备",
            "foreign" => "此端口已占用，未接管其他服务。可在顶部切换端口。",
            "setup" => "请先在环境页安装依赖和模型", _ => "无法核实服务状态，请检查本机环境"
        }, kind is "offline" or "starting" ? 0 : 1);
    }

    private void Observe(Snapshot s)
    {
        var old = lastObserved;
        if (old == null)
        {
            Log("服务", $"已连接端口 {service.Port} · PID {host?.Pid} · {(s.Ai ? "CUDA" : "CPU")} 深度推理");
            if (s.PcControls != 1) Log("服务", "旧服务没有电脑输入功能。保留原服务时，可在顶部切换到 8766。", 1);
        }
        if (old?.Scanner != s.Scanner && (s.Scanner || old != null))
            Log("手机", s.Scanner ? "扫描通道已连接" : "扫描通道已断开");
        if (old?.Source != s.Source || old?.State != s.State)
        {
            var source = s.Source switch { "demo" => "模拟场景", "loading" => "正在模拟", "phone" => "手机", "usb" => "USB", "rtmp" => "RTMP", _ => "无输入" };
            var state = s.State switch { "scanning" => "采集中", "stopped" => "停止", "paused" => "暂停", _ => "待机" };
            Log("建图", $"{source} · {state} · 地图 {s.MapPoints:N0} 点");
        }
        if (s.PcInput is { } pc && pc.Phase != "idle" && old?.PcInput?.Phase != pc.Phase)
        {
            string mode = pc.Kind switch { "listen" => "RTMP 接收", "pull" => "RTMP 拉取", _ => "USB 摄像头" };
            Log("采集", mode + " · " + (pc.Phase == "error" ? InputFailure(pc) : Phase(pc)), pc.Phase == "error" ? 2 : 0);
        }
        if (old?.Reason != s.Reason && !string.IsNullOrEmpty(s.Reason))
            Log("跟踪", s.Reason switch { "dark" => "亮度不足", "lost" => "暂时失去定位", "texture" => "纹理不足",
                "motion" => "移动过快", _ => "当前帧未通过定位检查" }, 1);
        else if (!string.IsNullOrEmpty(old?.Reason) && string.IsNullOrEmpty(s.Reason) && s.State == "scanning")
            Log("跟踪", "定位提示已解除");
        if (old?.SurfaceState != s.SurfaceState && s.SurfaceState is "refining" or "ready" or "failed" or "insufficient")
            Log("纹理", s.SurfaceState switch { "ready" => $"纹理已生成，{s.SurfaceTriangles:N0} 个面",
                "refining" => $"正在精修 {s.SurfaceViews} 个视角", "failed" => "精修失败，仍可导出 PLY", _ => "有效视角不足" },
                s.SurfaceState == "failed" ? 2 : s.SurfaceState == "insufficient" ? 1 : 0);
        if (s.FrontState is not (null or "off") && old?.FrontState != s.FrontState)
            Log("双摄", FrontLabel(s));
        if (s.ImuState is not (null or "off") && old?.ImuState != s.ImuState)
            Log("惯性", ImuLabel(s));
        if (s.State == "scanning" && s.Frames != old?.Frames && s.Frames > 0 &&
            (DateTime.UtcNow - lastSample).TotalSeconds >= 5)
        {
            lastSample = DateTime.UtcNow;
            Log("性能", $"{s.Fps:0.0} FPS · 耗时 {s.ProcessMs:0.0} ms · 融合 {s.Integrated}/{s.Frames} 帧 · 地图 {s.MapPoints:N0} 点");
        }
        lastObserved = s;
    }

    // Only decode known local event codes. Arbitrary process output and paths never reach the UI.
    private void ReadServiceEvents()
    {
        try
        {
            var path = Path.Combine(project, "builds", "logs", $"service-{service.Port}.events");
            if (!File.Exists(path)) { logCursor = 0; return; }
            using var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
            if (logCursor < 0 && host?.Kind != "owned") logCursor = stream.Length;
            if (stream.Length == logCursor) return;
            bool history = logCursor < 0;
            if (logCursor < 0 || stream.Length < logCursor) logCursor = 0;
            stream.Position = Math.Max(logCursor, stream.Length - 8192);
            byte[] chunk = new byte[8192];
            int count = stream.Read(chunk);
            int end = Array.LastIndexOf(chunk, (byte)'\n', count - 1, count);
            if (end < 0) return;
            logCursor = stream.Position - count + end + 1;
            foreach (string line in Encoding.ASCII.GetString(chunk, 0, end + 1).Split('\n', StringSplitOptions.RemoveEmptyEntries).TakeLast(30))
            {
                string[] parts = line.Trim().Split(' ');
                if (parts.Length != 3 || !long.TryParse(parts[0], out long ms) ||
                    !int.TryParse(parts[1], out int pid) || history && pid != host?.Pid) continue;
                var (label, severity) = parts[2] switch {
                    "boot" => ("正在加载服务端",0), "cpu" => ("CPU 推理已就绪",0), "cuda" => ("CUDA 推理已就绪",0),
                    "demo_only" => ("未加载深度模型，仅可模拟",1),
                    "dependency" => ("缺少依赖，请检查运行环境",2), "render_error" => ("OpenGL 初始化失败，请运行显卡自检",2),
                    "bind_error" => ("无法绑定端口或访问本机资源",2), "start_error" => ("服务启动失败，请检查依赖与推理模式",2),
                    "features_error" => ("XFeat 无法加载，改用 ORB 和光流",1),
                    "metric_error" => ("Metric3D 不可用，已回退",1), "runtime_error" => ("推理后端无法初始化，尝试备用方案",1),
                    "surface_error" => ("纹理计算失败",2), "depth_error" => ("辅助深度计算未完成",1),
                    "input_error" => ("视频采集中断",2), "warning" => ("运行时警告，请核对当前采集状态",1),
                    "error" => ("服务端运行异常，请检查连接和运行环境",2), _ => ("",0) };
                if (label != "") Log("后端", label, severity, DateTimeOffset.FromUnixTimeMilliseconds(ms).LocalDateTime);
            }
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException) { }
    }
}