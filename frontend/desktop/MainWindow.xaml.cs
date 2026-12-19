using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Media;
using System.Windows.Threading;

namespace LiveScan.Desktop;

public partial class MainWindow : Window
{
    private ServiceClient service;
    private readonly string project;
    private readonly CancellationTokenSource lifetime = new();
    private readonly DispatcherTimer timer = new() { Interval = TimeSpan.FromMilliseconds(1250) };
    private readonly Queue<double> history = new();
    private readonly SemaphoreSlim serial = new(1, 1);
    private HostInfo? host;
    private Snapshot? status;
    private DeviceInfo? phone;
    private PreviewStream? preview;
    private Process? watched;
    private bool changing, exporting, follow = true;
    private DateTime revealedUntil, noteUntil, nextProbe, startingUntil;
    private string previewMessage = "";
    private record Question(string Identity, bool Restart, bool Impact, bool Ai, bool Scanner, bool HasMap);
    private Question? question;
    private static readonly Brush Green = Paint("#087D6E"), Muted = Paint("#627485");
    private static readonly Brush Active = Paint("#DFF6EE"), Neutral = Paint("#EDF2F6");

    internal MainWindow(string root, int port)
    {
        project = root;
        service = new(root, port);
        InitializeComponent();
        InitWorkspace(port);
        AiOption.IsChecked = false;
        CloudArt.Source = Artwork.Draw();
        double w = SystemParameters.WorkArea.Width - 24, h = SystemParameters.WorkArea.Height - 20;
        double scale = Math.Min(1, Math.Min((w - 16) / (MinWidth - 16), (h - 40) / (MinHeight - 40)));
        if (scale < 1)
        {
            Shell.LayoutTransform = new ScaleTransform(scale, scale);
            MinHeight = h;
            MinWidth = Math.Min(w, (MinWidth - 16) * scale + 16);
        }
        Width = Math.Min(Width, w);
        Height = Math.Min(Height, h);
        timer.Tick += TimerTick;
        Deactivated += (_, _) => Mask();
    }

    private void SidebarSize(object sender, SizeChangedEventArgs e)
    {
        bool small = e.NewSize.Height < 550;
        if (!expandedLogs) LogHeight.Height = new GridLength(small ? 191 : 224);
        ServiceCard.Padding = PhoneCard.Padding = new Thickness(20, small ? 6 : 13, 20, small ? 6 : 13);
        DataCard.Padding = new Thickness(20, small ? 5 : 11, 20, small ? 5 : 11);
        ModeRow.Margin = small ? new Thickness(0, 6, 0, 5) : new Thickness(0, 16, 0, 14);
        PairButton.Margin = PairRow.Margin = new Thickness(0, small ? 4 : 12, 0, 0);
    }

    private static Brush Paint(string hex)
    {
        var brush = (SolidColorBrush)new BrushConverter().ConvertFromString(hex)!;
        brush.Freeze();
        return brush;
    }

    private static Visibility ShowIf(bool visible) => visible ? Visibility.Visible : Visibility.Collapsed;

    private async void WindowLoaded(object sender, RoutedEventArgs e)
    {
        timer.Start();
        await RefreshAsync(true);
    }

    private void WindowClosed(object? sender, EventArgs e)
    {
        timer.Stop();
        pictureTimer.Stop();
        recording?.Cancel();
        lifetime.Cancel();
        watched?.Dispose();
        preview?.Dispose();
        service.Dispose();
        Mask();
    }

    private async void TimerTick(object? sender, EventArgs e)
    {
        if (DateTime.UtcNow >= revealedUntil && Reveal.Content as string == "隐藏") Mask();
        if (installing)
        {
            ShowInstallProgress();
            return;
        }
        await RefreshAsync(false);
    }

    private async void RefreshClick(object sender, RoutedEventArgs e) => await RefreshAsync(true);

    private bool Watching()
    {
        try { return watched != null && !watched.HasExited; }
        catch (Exception) { return false; }
    }

    internal async Task RefreshAsync(bool force)
    {
        if (lifetime.IsCancellationRequested || changing || installing || !serial.Wait(0)) return;
        try
        {
            var token = lifetime.Token;
            var now = DateTime.UtcNow;
            if (force || host == null || now >= nextProbe || (host.Kind == "owned" && !Watching()))
            {
                HostInfo info = await service.Control("probe", token);
                if (host?.Identity != info.Identity || host?.Kind != info.Kind)
                {
                    ForgetInstance();
                    host = info;
                    if (info.Kind == "owned")
                    {
                        watched = Process.GetProcessById(info.Pid);
                        _ = watched.Handle;
                    }
                }
                nextProbe = now.AddSeconds(info.Kind switch { "owned" => 30, "starting" => 1, _ => 4 });
            }
            if (host?.Kind == "owned" && Watching())
            {
                var snapshot = await service.Read(host, token);
                if (phone == null || section == InspectTab) phone = await service.Desktop(token);
                Observe(snapshot);
                status = snapshot;
                startingUntil = default;
                Online(snapshot);
            }
            else
            {
                status = null;
                var kind = host?.Kind ?? "error";
                if (kind == "offline" && startingUntil != default && now > startingUntil)
                {
                    startingUntil = default;
                    Notify("启动未完成，请检查依赖或关闭 CUDA 深度加速后重试。", true);
                }
                Offline(kind, host?.Message ?? "正在核实服务状态");
                ObserveOffline(kind);
            }
        }
        catch (Exception ex)
        {
            if (lifetime.IsCancellationRequested) return;
            ForgetInstance();
            host = null;
            Offline("error", ex is InvalidOperationException && ex.Message.StartsWith("首次使用", StringComparison.Ordinal)
                ? ex.Message : "暂时无法读取服务状态，将自动重试。");
        }
        finally
        {
            ReadServiceEvents();
            UpdateWorkspace();
            serial.Release();
        }
    }

    private void ForgetInstance()
    {
        watched?.Dispose();
        watched = null;
        status = null;
        phone = null;
        recording?.Cancel();
        devices = null;
        CaptureImage.Source = null;
        lastMap = null;
        lastObserved = null;
        lastHost = "";
        history.Clear();
        service.Forget();
        Mask();
        CloseView();
        HideDialog();
    }

    private void State(string caption, bool online, bool warning = false)
    {
        StatusText.Text = caption;
        StatusDot.Fill = StatusText.Foreground = warning ? Paint("#A35120") : online ? Green : Muted;
        Indicator.Background = warning ? Paint("#FFF0D8") : online ? Active : Neutral;
        WebButton.IsEnabled = online;
        InputButton.IsEnabled = !changing;
        StartButton.Visibility = ShowIf(!online);
        StopButton.Visibility = RestartButton.Visibility = ShowIf(online);
        StopButton.IsEnabled = RestartButton.IsEnabled = online && !changing && !exporting && !settingQuality;
        UpdateQuality(online ? status : null);
        ExportButton.IsEnabled = online && !exporting && !changing && status?.Points > 0;
        PairButton.IsEnabled = online && phone?.Apk == true && !string.IsNullOrEmpty(phone.Address);
        CopyAddress.IsEnabled = online && !string.IsNullOrEmpty(phone?.Address);
        Reveal.IsEnabled = online;
        ViewButton.Visibility = ShowIf(online);
        AiOption.IsEnabled = false;
        StartButton.IsEnabled = false;
        Pid.Text = online ? $"PID {host!.Pid}   ·   {service.Port}" : $"端口 {service.Port}";
    }

    private void Offline(string kind, string message)
    {
        bool starting = kind == "starting";
        bool offline = kind == "offline";
        State(offline ? "已停止" : starting ? "启动中" : "需要检查", false, !offline && !starting);
        AiOption.IsEnabled = offline && !changing && service.HasModel;
        StartButton.IsEnabled = offline && !changing && !toolBusy;
        if (kind == "setup") StartButton.IsEnabled = !toolBusy;
        StartButton.Content = kind == "setup" ? "安装运行环境" : starting ? "启动中…" : "启动服务";
        CoverTitle.Text = kind == "setup" ? "准备运行环境" : offline ? "服务尚未启动" : starting ? "正在启动服务" : "服务暂不可用";
        CoverText.Text = kind == "setup" ? "点击「环境」安装依赖和视觉模型" : offline ? "点击右侧「启动服务」后，即可连接手机" :
            starting ? "正在初始化渲染设备，请稍候" : "请检查窗口下方的运行提示";
        ScanBadge.Text = "等待服务";
        PhoneState.Text = "未连接";
        PhoneState.Foreground = Muted;
        Address.Text = PairCode.Text = PointCount.Text = Fps.Text = Duration.Text = Mapping.Text =
            Distance.Text = Depth.Text = Merged.Text = Capacity.Text = Device.Text = "—";
        Address.ToolTip = Device.ToolTip = Mapping.ToolTip = PointCount.ToolTip = null;
        Participants.Text = "查看端  —";
        Memory.Text = "内存  —";
        Trend.Points = new PointCollection();
        ((ScaleTransform)Usage.RenderTransform).ScaleX = 0;
        if (DateTime.UtcNow > noteUntil)
            Footer.Text = offline && !service.HasModel ? "请在「环境」页安装深度模型后启动服务。" : message;
    }

    private void Online(Snapshot s)
    {
        State("运行中", true);
        AiOption.IsChecked = s.Ai;
        ScanBadge.Text = s.Source == "demo" ? "模拟场景" : s.State switch
        {
            "scanning" when s.Fps == 0 => "等待新帧",
            "scanning" => "扫描中", "stopped" => "已停止扫描", "paused" => "已暂停", _ => "待机"
        };
        if (s.SurfaceState == "ready") ScanBadge.Text = "纹理已就绪";
        if (s.SurfaceState == "refining") ScanBadge.Text = "精修中";
        if (!exporting) ExportCaption.Text = s.SurfaceState == "ready" ? "导出模型" : "导出 PLY";
        PhoneState.Foreground = s.Scanner ? Green : Muted;
        PhoneState.Text = s.FromPc ? (s.Source == "usb" ? "USB 输入" : "RTMP 输入") :
            s.Scanner ? "上传在线" : "未连接";
        Address.ToolTip = Address.Text = phone?.Address ?? "仅本机";
        if (revealedUntil <= DateTime.UtcNow) Mask();
        PointCount.Text = s.MapPoints.ToString("N0");
        PointCount.ToolTip = $"当前可见 {s.Points:N0} 点 · 全图 {s.MapPoints:N0} 点";
        Capacity.Text = $"{s.Capacity:N0} 点";
        ((ScaleTransform)Usage.RenderTransform).ScaleX = Math.Clamp((double)s.MapPoints / s.Capacity, 0, 1);
        Fps.Text = s.Fps.ToString("0.0");
        Duration.Text = s.ProcessMs.ToString("0.0");
        Memory.Text = $"内存  {s.RssMb:N0} MiB";
        Participants.Text = $"查看端  {s.Viewers}";
        Device.ToolTip = s.Gpu;
        Device.Text = s.Gpu.Split('/')[0].Replace("NVIDIA GeForce ", "");
        Mapping.Text = s.LiveMode ? $"实时 · 保留 {s.LiveRadiusM:g} 米" : "正常累积";
        Mapping.ToolTip = s.LiveReachM is double reach ? $"全图最远点 {reach:0.00} 米" : null;
        Distance.Text = s.RadiusM > 0 ? $"{s.FarM:g} 米 · 选区 {s.RadiusM:g} 米" : $"{s.FarM:g} 米";
        Depth.Text = s.Mode switch { "vision" => "单目估计", "raw" => "Raw Depth", "depth" => "Depth API",
            "hybrid" => "Raw + 平滑", "rgb" => "仅 RGB", _ => "等待深度" };
        Merged.Text = $"{s.Integrated:N0} / {s.Frames:N0}";
        CoverTitle.Text = s.MapPoints > 0 ? "模型已就绪" : s.FromPc ? "等待输入画面" :
            s.Scanner ? "手机已连接" : "等待采集";
        CoverText.Text = s.Points > 0 ? "独立查看模型，手机端保持原有视角" :
            s.MapPoints > 0 ? "当前选区没有点，请在「建图」切换到全图" :
            s.FromPc ? "打开 USB / RTMP 输入，检查取景和采集状态" :
            s.Scanner ? "在手机上开始扫描，缓慢移动以获取深度" :
            phone?.Address == null ? "服务仅在本机运行" : "手机和电脑连接同一局域网后，输入右侧地址与配对码";
        history.Enqueue(s.Fps);
        if (history.Count > 30) history.Dequeue();
        double ceiling = Math.Max(30, history.Max());
        int column = 0;
        double spacing = Math.Max(1, (Trend.ActualWidth - 3) / Math.Max(1, history.Count - 1));
        Trend.Stretch = Stretch.None;
        Trend.Points = new PointCollection(history.Select(fps => new Point(1 + spacing * column++, 16 - 15 * fps / ceiling)));
        UpdateNote();
        if (DateTime.UtcNow > noteUntil)
            Footer.Text = s.SurfaceState == "ready" ? $"纹理模型已生成，共 {s.SurfaceTriangles:N0} 个面，耗时 {s.SurfaceSeconds:0.0} 秒。请在继续扫描前导出 GLB。" :
                s.SurfaceState == "refining" ? $"正在校正 {s.SurfaceViews} 个视角并生成纹理模型，请稍候。" :
                s.SurfaceState == "failed" ? "纹理重建失败，原高斯模型仍可导出。" :
                s.SurfaceState == "insufficient" ? "视角不足。请继续沿物体侧面缓慢移动采集。" :
                !string.IsNullOrWhiteSpace(s.Reason) ? s.Reason switch {
                    "dark" => "光线过暗，请打开手机补光灯。",
                    "texture" => "纹理不足，请对准有细节的物体。",
                    "motion" => "移动过快，请放慢速度。",
                    "lost" => "暂未定位，请缓慢移回已扫描的区域。",
                    _ => s.Reason } :
                s.Mode == "vision" ? (s.FrontState switch {
                    "calibrating" => "双摄标定中，请缓慢转身，让前摄看到后摄扫过的区域。",
                    "sync" => "等待前后摄同步，当前只使用后摄。",
                    "hold" => "前摄待定位，请让前摄重新对准已扫区域。",
                    "fused" => $"前后双摄已融合，前摄累计 {s.FrontFrames:N0} 帧。尺寸为估计值。",
                    _ => s.LevelSource is "gravity" or "accel" ? "已校平，距离与尺寸均为估计值。" : "使用普通相机定位，距离与尺寸均为估计值。"
                }) + (s.ImuState == "active" ? " IMU 倾角校正中。" : "") :
                s.FromPc && s.State == "scanning" && s.Fps == 0 ? "等待视频画面，请在 USB / RTMP 输入面板查看状态。" :
                s.State == "scanning" && s.Fps == 0 ? "暂未收到新帧。请检查手机是否在前台、追踪是否正常。" :
                s.State == "scanning" && s.Mode == "rgb" ? "仅收到彩色画面，正在等待手机提供同步深度。" :
                "关闭控制台后，服务和手机扫描会继续运行。";
    }

    private void Notify(string text, bool persist = false)
    {
        Log("控制台", text, persist ? 1 : 0);
        Footer.Text = text;
        noteUntil = DateTime.UtcNow.AddSeconds(persist ? 15 : 5);
    }
}
