using System;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media.Imaging;
using System.Windows.Threading;

namespace LiveScan.Desktop;

public partial class MainWindow
{
    private CaptureDevices? devices;
    private string? deviceAttempt;
    private bool loadingDevices, readingImage;
    private readonly DispatcherTimer pictureTimer = new() { Interval = TimeSpan.FromMilliseconds(330) };
    private string Kind => SourceList.SelectedIndex switch { 1 => "listen", 2 => "pull", _ => "usb" };

    private async void ReloadDevicesClick(object sender, RoutedEventArgs e) => await LoadDevices();

    private async Task LoadDevices()
    {
        if (loadingDevices || host is not { Kind: "owned" } owner || status?.PcControls != 1) return;
        loadingDevices = true;
        deviceAttempt = owner.Identity;
        var target = service;
        var oldCamera = CameraList.SelectedItem as string;
        var oldHost = HostList.SelectedItem as string;
        UpdateInput();
        try
        {
            var result = await target.Devices(owner, lifetime.Token);
            if (host?.Identity != owner.Identity || target != service) return;
            devices = result;
            CameraList.ItemsSource = result.Devices;
            CameraList.SelectedIndex = Math.Max(0, Array.IndexOf(result.Devices, oldCamera));
            HostList.ItemsSource = result.Hosts;
            HostList.SelectedIndex = Math.Max(0, Array.IndexOf(result.Hosts, oldHost));
            Log("采集", result.Ffmpeg ? $"检测到 {result.Devices.Length} 个视频设备" : "未找到 FFmpeg，请在环境页配置。", result.Ffmpeg ? 0 : 1);
        }
        catch { if (target == service) Notify("无法读取视频设备，请检查 FFmpeg 后刷新设备。", true); }
        finally { loadingDevices = false; UpdateWorkspace(); }
    }

    private void StreamAddressChanged(object sender, RoutedEventArgs e)
    {
        if (PublishUrl != null) PublishUrl.Text = $"rtmp://{HostList.SelectedItem ?? "127.0.0.1"}:{StreamPort.Text}/live";
    }

    private void SourceChanged(object sender, SelectionChangedEventArgs e)
    {
        if (!prepared) return;
        if (Kind != "pull") PullUrl.Clear();
        UpdateInput();
    }

    private static string Phase(CaptureState pc) => pc.Phase switch
    {
        "waiting" => "等待视频", "running" => "正在采集", "paused" => "暂停建模",
        "stopping" => "停止中", "stopped" => "已停止", "error" => "输入中断", _ => "待机"
    };

    private void UpdateInput()
    {
        var s = status;
        var c = s?.PcInput;
        bool active = c?.Active == true;
        if (active) SourceList.SelectedIndex = c!.Kind switch { "listen" => 1, "pull" => 2, _ => 0 };
        bool demo = s?.Source == "demo";
        bool retained = !active && (s?.FromPc == true || demo);
        bool locked = changing || executing || settingQuality || exporting;
        bool ready = s?.PcControls == 1 && c != null;
        bool free = s is { Scanner: false, Source: "none", MapPoints: 0, Frames: 0 };
        SourceList.IsEnabled = SourceSettings.IsEnabled = !active && !locked && !retained;
        SourceSettings.Visibility = ShowIf(!active && !retained);
        UsbGroup.Visibility = ShowIf(Kind == "usb");
        ListenGroup.Visibility = ShowIf(Kind == "listen");
        PullGroup.Visibility = ShowIf(Kind == "pull");
        ReloadDevices.IsEnabled = ready && !active && !loadingDevices && !locked;
        BeginInput.Content = Kind switch { "listen" => "开始接收", "pull" => "开始拉流", _ => "开始采集" };
        BeginInput.Visibility = ShowIf(!active && !retained);
        ActiveButtons.Visibility = ShowIf(active);
        ClearInput.Visibility = ShowIf(retained);
        ClearInput.Content = demo ? "清空模拟场景" : "清空电脑地图";
        ClearInput.IsEnabled = ready && !locked && s?.Scanner == false;
        PauseInput.Content = c?.Phase == "paused" ? "继续建模" : "暂停建模";
        PauseInput.IsEnabled = EndInput.IsEnabled = ready && !locked && c?.Phase != "stopping";
        DemoButton.Visibility = ShowIf(!active && !retained);
        DemoButton.IsEnabled = free && !locked && ready;
        string block = s == null ? "先在总览启动服务。若 8765 已占用，可在顶部选择 8766。" :
            !ready ? "当前服务不支持电脑输入。请切换到 8766 并启动新版服务。" :
            s.Scanner ? "请先在手机端断开扫描连接。" :
            active ? "切换页面不会停止采集。暂停时仍会取景，停止会释放输入。" :
            retained ? (demo ? "清除模拟场景后即可开始采集。" : "模型已保留。换源前请先导出，再确认清图。") :
            !free ? "地图正在使用，请在原输入端保存并重置。" :
            s.FrameVersions?.Contains(3) != true ? "深度模型未就绪，请在环境页完成安装。" :
            loadingDevices ? "正在查询视频设备…" :
            devices?.Ffmpeg != true ? "未找到 FFmpeg，请在环境页配置后刷新。" :
            Kind == "usb" && devices.Devices.Length == 0 ? "请连接摄像头，允许桌面应用访问相机后刷新。" : "";
        BeginInput.IsEnabled = block == "" && !locked;
        InputNote.Text = block == "" ? "缓慢移动相机，保持场景静止。按实际镜头填写视场角。" : block;
        InputStage.Visibility = ShowIf(active);
        CaptureHint.Visibility = ShowIf(CaptureImage.Source == null);
        CaptureHint.Text = active ? "等待取景…" : retained ? "模型已保留" : "等待输入画面";
        CaptureStats.Text = demo ? "模拟场景" : c == null ? "未就绪" :
            Phase(c) + (c.Size is [var w, var h] ? $"   {w} × {h}   ·   {s!.Frames} 帧   ·   跳过 {c.Dropped}" : "");
        bool listening = active && c?.Kind == "listen" && c.Phase == "waiting" && startedListener == c.Id;
        WaitingUrl.Visibility = ShowIf(listening);
        WaitingUrl.Text = listening ? PublishUrl.Text : "";
        if (listening) InputNote.Text = "请复制上方服务器地址，在 OBS 选择自定义推流，串流密钥填 scan。";
        if (c?.Phase == "error") InputNote.Text = InputFailure(c) + " " + block;
    }

    private static string InputFailure(CaptureState c) => c.Message switch
    {
        "输入分辨率改变，已停止以保护地图" => "输入分辨率发生变化，已保护地图。",
        "视频流已中断，已保留地图" => "视频流中断，模型已保留。",
        "采集处理失败，已停止输入" => "采集处理失败，已停止输入。",
        _ => c.Kind == "usb" ? "摄像头无画面，请检查权限或占用。" : "RTMP 无画面，请检查地址、端口和推流状态。"
    };

    private long? startedListener;
    private async Task GetPicture()
    {
        if (readingImage || section != CaptureTab || status?.PcInput is not { Active: true } capture ||
            host is not { Kind: "owned" } owner || !Watching() || executing) return;
        readingImage = true;
        try
        {
            byte[]? data = await service.Preview(owner, capture.Id, lifetime.Token);
            if (data == null || section != CaptureTab || host?.Identity != owner.Identity ||
                status?.PcInput is not { Active: true } now || now.Id != capture.Id) return;
            using var stream = new MemoryStream(data);
            var frame = new BitmapImage();
            frame.BeginInit();
            frame.CacheOption = BitmapCacheOption.OnLoad;
            frame.StreamSource = stream;
            frame.DecodePixelWidth = 320;
            frame.EndInit();
            frame.Freeze();
            CaptureImage.Source = frame;
            CaptureHint.Visibility = Visibility.Collapsed;
        }
        catch { CaptureImage.Source = null; CaptureHint.Visibility = Visibility.Visible; }
        finally { readingImage = false; }
    }

    private object? StartArgs()
    {
        if (!double.TryParse(FovBox.Text.Trim().Replace(',', '.'), NumberStyles.AllowDecimalPoint,
            CultureInfo.InvariantCulture, out double fov) || !double.IsFinite(fov) || fov < 20 || fov > 140 ||
            !int.TryParse(RateBox.Text, out int fps) || fps < 1 || fps > 30)
        { Notify("视场角须为 20 至 140 度，采样上限须为 1 至 30 的整数。", true); return null; }
        string action = "start", kind = Kind;
        if (kind == "usb" && CameraList.SelectedIndex >= 0)
            return new { action, kind, device = CameraList.SelectedIndex, deviceName = CameraList.SelectedItem, fps, fov };
        if (kind == "pull" && PullUrl.Text.Trim().StartsWith("rtmp://", StringComparison.OrdinalIgnoreCase))
            return new { action, kind, url = PullUrl.Text.Trim(), fps, fov };
        if (kind == "listen" && HostList.SelectedItem is string host &&
            int.TryParse(StreamPort.Text, out int port) && port is >= 1024 and <= 65535)
            return new { action, kind, host, port, fps, fov };
        Notify("请选择设备，或填写有效的 RTMP 地址和端口（1024 至 65535）。", true);
        return null;
    }

    private async void CaptureClick(object sender, RoutedEventArgs e)
    {
        if (status?.PcInput is not { } before || host == null) return;
        var owner = host;
        bool demo = status.Source == "demo";
        var id = before.Id;
        string action = sender == BeginInput ? "start" : sender == EndInput ? "stop" :
            sender == ClearInput ? "clear" : before.Phase == "paused" ? "resume" : "pause";
        object? args = action == "start" ? StartArgs() : new { action, id, confirm = action == "clear", demo };
        if (args == null) return;
        bool listen = action == "start" && Kind == "listen";
        Task Apply() => ExecuteLocal(owner, async fresh => {
            if (fresh.PcInput?.Id != id || fresh.Scanner || demo != (fresh.Source == "demo") ||
                action == "start" && fresh.Source != "none" ||
                action == "clear" && (fresh.PcInput.Active || !(fresh.FromPc || demo)))
            { Notify("输入状态已经变化，操作已取消。", true); return; }
            var result = await service.Capture(owner, args, lifetime.Token);
            if (action == "start") { PullUrl.Clear(); startedListener = listen ? result?.Id : null; }
            if (action is "clear" or "stop") CaptureImage.Source = null;
            Notify(action switch { "clear" => "已清空当前地图。", "stop" => "已释放输入，保留模型。",
                "pause" => "已暂停建模，取景继续。", "resume" => "已恢复建模。", _ => "已请求视频输入，等待首帧。" });
        });
        if (action == "clear")
            Confirm(demo ? "清空模拟场景？" : "清空电脑地图？",
                demo ? "清除本次模拟后可使用其他视频源。" : $"将清空 {status.MapPoints:N0} 个点和纹理缓存。未导出的模型无法恢复。",
                "确认清空", Apply);
        else await Apply();
    }

    private async void DemoClick(object sender, RoutedEventArgs e)
    {
        if (host == null) return;
        var owner = host;
        await ExecuteLocal(owner, async s => {
            if (s.Source != "none" || s.Scanner || s.MapPoints != 0) { Notify("只有空图可运行模拟。", true); return; }
            Notify("正在生成模拟场景…");
            await service.Capture(owner, null, lifetime.Token);
            Notify("模拟场景已生成，请打开三维预览。");
        });
    }
}