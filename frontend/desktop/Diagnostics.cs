using Microsoft.Win32;
using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;

namespace LiveScan.Desktop;

public partial class MainWindow
{
    private CancellationTokenSource? recording;
    private static string FrontLabel(Snapshot s) => s.FrontState switch
    {
        "sync" => "等待前后摄同步", "calibrating" => "正在标定双摄",
        "hold" => "前摄待定位", "fused" => $"前摄已融合 {s.FrontFrames:N0} 帧",
        _ => s.RigControls == 1 ? "前摄未启用" : "服务未启用双摄"
    };

    private static string ImuLabel(Snapshot s) => s.ImuState switch
    {
        "active" => $"倾角校正 {s.ImuCorrectionDeg:0.000}°", "hold" => "等待稳定读数",
        _ => s.ImuControls == 1 ? "等待传感器" : "服务未启用"
    };

    private void UpdateDetails()
    {
        var s = status;
        HealthButton.IsEnabled = s != null && phone?.Address != null;
        RecordButton.IsEnabled = s != null || recording != null;
        var link = phone?.Link;
        string app = link?.Event switch { "online" => "手机在线", "closed" => "手机已断开",
            "unauthorized" => "配对失败", "forbidden" => "网络受限", "busy" => "扫描通道占用",
            "full" => "查看端已满", "failed" => "连接失败", _ => "未收到手机连接" };
        LinkSummary.Text = phone?.Address == null ? "需启用局域网服务。" :
            (link?.ProbeS is int sec ? $"最近 {sec} 秒内收到网络测试" : "近两分钟无网络测试") + " · " + app;
        if (s == null) { InspectSummary.Text = "等待连接服务。"; return; }
        string focus = s.FocalPx is [var fx, var fy] ? $"{fx:0.#} / {fy:0.#} px" : "—";
        string skew = s.FrontSkewMs.HasValue ? $" · 相差 {s.FrontSkewMs:0.0} ms" : "";
        string engine = s.FeatureEngine == "xfeat" ? "XFeat" : "ORB";
        string depth = s.DepthModel == "metric3d-v2" ? "Metric3D" : s.Mode == "vision" ? "Depth Anything" : Depth.Text;
        InspectSummary.Text = string.Join("\n", new[] {
            $"双摄    {FrontLabel(s)}{skew}", $"IMU    {ImuLabel(s)}",
            $"深度    {depth}  ·  {(s.Ai ? "CUDA" : "CPU")}", $"焦距 fx / fy    {focus}",
            $"{engine} 匹配 / 特征点    {s.Matches:N0} / {s.Features:N0}",
            $"AI 匹配 / 多视角    {s.AiMatches:N0} / {s.CoviewMatches:N0}",
            $"融合 / 收到 / 拒融帧    {s.Integrated:N0} / {s.Frames:N0} / {s.Rejected:N0}",
            $"可见 / 全图点数    {s.Points:N0} / {s.MapPoints:N0}",
            $"体素边长    {s.VoxelMm:0.##} mm  ·  {(s.NativeFusion ? "原生" : "NumPy")}",
            $"本帧样本 / 待确认    {s.Samples:N0} / {s.Pending:N0}",
            $"关联 / 滤除    {s.Merged:N0} / {s.Filtered:N0}",
            $"表面合并    {s.MapMatches:N0}  ·  {(s.DepthPartial ? "局部校验" : "全幅校验")}",
            $"回环次数 / 合并点    {s.LoopEvents:N0} / {s.LoopMergedTotal:N0}",
            $"复扫清除 / 实时淘汰    {s.Removed:N0} / {s.Expired:N0}",
            $"预览采样    {s.PreviewPoints:N0} 点  ·  查看端 {s.Viewers}",
            $"纹理视角 / 面片    {s.SurfaceViews:N0} / {s.SurfaceTriangles:N0}",
            $"降噪 {(s.GpuFilter ? "GPU" : "CPU")}  ·  排序 {(s.GpuOrder ? "GPU" : "CPU")}  ·  {(s.ObservedSides ? "只显已扫面" : "双面")}",
            $"渲染    {Device.Text}"
        });
    }

    private static async Task<(int? Memory, int? Percent)> GpuSample(CancellationToken token)
    {
        try
        {
            using var proc = Process.Start(new ProcessStartInfo("nvidia-smi.exe",
                "--query-gpu=memory.used,utilization.gpu --format=csv,noheader,nounits")
                { UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true,
                  RedirectStandardError = true })!;
            using var cancel = CancellationTokenSource.CreateLinkedTokenSource(token);
            cancel.CancelAfter(2200);
            var line = await proc.StandardOutput.ReadLineAsync(cancel.Token);
            await proc.WaitForExitAsync(cancel.Token);
            if (line?.Split(',') is [var m, var p] && int.TryParse(m, out int mem) && int.TryParse(p, out int pct))
                return (mem, pct);
        }
        catch { }
        return (null,null);
    }

    internal async Task<int> CollectMetrics(string path, int count, CancellationToken token)
    {
        int written = 0;
        string temporary = path + "." + Guid.NewGuid().ToString("N") + ".part";
        var target = service;
        string? id = host?.Identity;
        try
        {
            using (var output = new StreamWriter(temporary, false, new UTF8Encoding(false)))
            {
                while (written < count && !token.IsCancellationRequested)
                {
                    if (host?.Identity != id || target != service || !Watching() || status is not { } s) break;
                    var start = Stopwatch.StartNew();
                    var now = DateTimeOffset.Now;
                    var gpu = await GpuSample(token);
                    await output.WriteLineAsync(JsonSerializer.Serialize(new {
                        time = now, s.Frames, s.Fps, s.ProcessMs, s.Points, s.MapPoints, s.Capacity,
                        s.RssMb, s.Integrated, s.Rejected, s.Merged, s.Removed, s.Expired, s.VoxelMm,
                        s.Matches, s.Features, s.FrontFrames, s.FrontSkewMs, s.ImuCorrectionDeg, s.LiveMode,
                        s.LiveRadiusM, s.FarM, s.RadiusM, s.GpuFilter, s.GpuOrder, s.GpuClean, s.Ai,
                        gpu_mib = gpu.Memory, gpu_pct = gpu.Percent, dropped = s.PcInput?.Dropped
                    }));
                    RecordProgress.Text = $"已记录 {++written} / {count} 条  ·  GPU {gpu.Percent?.ToString() ?? "—"}%  ·  {gpu.Memory?.ToString() ?? "—"} MiB";
                    if (written < count)
                        try { await Task.Delay(Math.Max(0,1000 - (int)start.ElapsedMilliseconds), token); }
                        catch (OperationCanceledException) { break; }
                }
            }
            if (written > 0) File.Move(temporary,path,true);
            return written;
        }
        finally { if (File.Exists(temporary)) File.Delete(temporary); }
    }

    private async void RecordMetrics(object sender, RoutedEventArgs e)
    {
        if (recording != null) { recording.Cancel(); return; }
        if (status == null) return;
        var picker = new SaveFileDialog { Title = "保存统计指标", Filter = "JSON Lines (*.jsonl)|*.jsonl",
            FileName = $"LiveScan-metrics-{DateTime.Now:yyyyMMdd-HHmmss}.jsonl" };
        if (picker.ShowDialog(this) != true || status == null) return;
        using var source = CancellationTokenSource.CreateLinkedTokenSource(lifetime.Token);
        recording = source;
        RecordButton.Content = "结束采样并保存";
        UpdateWorkspace();
        Log("诊断","已开始采集服务统计指标");
        try
        {
            int count = await CollectMetrics(picker.FileName, 60, source.Token);
            Notify(count > 0 ? $"已保存 {count} 条诊断记录。" : "未采集到统计数据。");
        }
        catch { Notify("未能保存诊断数据，请检查文件权限。", true); }
        finally
        {
            recording = null;
            RecordButton.Content = "采集 60 秒诊断数据";
            UpdateWorkspace();
        }
    }
}