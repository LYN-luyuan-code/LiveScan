using LiveScan.Desktop;
using System.IO;
using System.Net.Http;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;

internal static class Program
{
    [STAThread]
    public static int Main(string[] args)
    {
        var app = new Application { ShutdownMode = ShutdownMode.OnExplicitShutdown };
        app.Startup += async (_, _) => {
            try { await Exercise(args); app.Shutdown(0); }
            catch (Exception ex) { Console.Error.WriteLine(ex); app.Shutdown(1); }
        };
        return app.Run();
    }

    private static void Require(bool condition, string message)
    {
        if (!condition) throw new InvalidOperationException(message);
    }

    private static async Task Exercise(string[] args)
    {
        string root = Path.GetFullPath(args[0]), output = args[2];
        int port = int.Parse(args[1]);
        Require(port > 1024 && port != 8765 && Directory.GetParent(root)?.FullName ==
                Path.GetFullPath(Path.GetTempPath()).TrimEnd(Path.DirectorySeparatorChar) &&
                Path.GetFileName(root).StartsWith("rgs-desktop-") &&
                !File.Exists(Path.Combine(root, ".scan-key")), "Expected a new disposable root and port");
        using var http = new HttpClient(new HttpClientHandler { UseProxy = false, AllowAutoRedirect = false })
            { BaseAddress = new Uri($"http://127.0.0.1:{port}/") };
        using var inspector = new ServiceClient(root,port);
        var window = new MainWindow(root,port);
        // No HWND is shown. Lay out and render the same control tree to a bitmap in memory.
        void Save(string name, int w=1154, int h=759)
        {
            var shell = window.Shell;
            shell.Background = window.Background;
            shell.Measure(new Size(w,h));
            shell.Arrange(new Rect(0,0,w,h));
            shell.UpdateLayout();
            var target = new RenderTargetBitmap(w,h,96,96,PixelFormats.Pbgra32);
            target.Render(shell);
            var png = new PngBitmapEncoder();
            png.Frames.Add(BitmapFrame.Create(target));
            using var f = File.Create(Path.Combine(output,name+".png"));
            png.Save(f);
        }
        void Click(Button button)
        {
            Require(button.IsEnabled && button.Visibility == Visibility.Visible, button.Name+" disabled");
            button.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        }
        async Task Wait(string description, Func<bool> predicate)
        {
            for (int i=0;i<120;i++)
            {
                await Task.Delay(125);
                if (i%3==0) await window.RefreshAsync(true);
                if (predicate()) { Console.WriteLine("OK " + description); return; }
            }
            throw new TimeoutException(description+" "+window.StatusText.Text+" "+window.Footer.Text);
        }
        await window.RefreshAsync(true);
        Require(window.StartButton.IsEnabled, "offline: "+window.Footer.Text);
        Require(window.QualityButton.Visibility == Visibility.Collapsed, "offline quality control");
        Save("offline");
        Click(window.StartButton);
        await Wait("start", () => window.Reveal.IsEnabled);
        var first = await inspector.Control("probe",default);
        var initial = await inspector.Read(first,default);
        Require(initial.Viewers == 0 && !initial.Scanner && initial.MapPoints == 0, "view should be opt-in");
        Require(initial is { Quality: "balanced", NextQuality: "balanced", VoxelMm: 8 } &&
                window.QualityCaption.Text.Contains("均衡") && window.QualityButton.Visibility == Visibility.Visible,
                "default reconstruction quality");
        Require(!(initial with { QualityControls = 0 }).HasQuality &&
                !(initial with { QualityControls = 2 }).HasQuality &&
                !(initial with { NextQuality = "future" }).HasQuality, "legacy or unknown quality");
        Save("online");
        Click(window.QualityButton);
        Require(window.QualityPanel.Visibility == Visibility.Visible && !window.BalancedQuality.IsEnabled &&
                window.DialogText.Text.Contains("立即"), "empty map description");
        Save("quality-empty",922,623);
        Click(window.HighQuality);
        await Wait("apply quality to empty map", () => window.QualityButton.IsEnabled &&
            window.QualityCaption.Text.Contains("高清"));
        var active = await inspector.Read(first,default);
        Require(active is { Quality: "high", NextQuality: "high", VoxelMm: 5,
                MapPoints: 0, Viewers: 0 }, "empty map immediate change, no persistent viewer");
        // A stale dashboard must not overwrite another viewer's more recent selection.
        Require(!await inspector.SetQuality(first, initial, "fast", default) &&
                (await inspector.Read(first,default)).Quality == "high", "stale quality command");
        Click(window.QualityButton);
        Require(await inspector.SetQuality(first, active, "fast", default), "other viewer changes quality");
        await window.RefreshAsync(false);
        Require(window.Modal.Visibility == Visibility.Collapsed && window.QualityCaption.Text.Contains("流畅") &&
                window.QualityCaption.Text.Contains("12 mm"), "stale chooser closed on remote update");
        Click(window.QualityButton);
        Click(window.HighQuality);
        await Wait("restore high after remote update", () => window.QualityButton.IsEnabled &&
            window.QualityCaption.Text.Contains("高清"));
        Click(window.Reveal);
        Require(window.PairCode.Text == inspector.Key, "pairing");
        Click(window.Reveal);
        Require(!window.PairCode.Text.Contains(inspector.Key), "mask");
        Require(window.Address.Text == $"127.0.0.1:{port}", "loopback address");
        Click(window.ToolsTab);
        await Wait("native environment check", () => window.ToolStatus.Text.Contains("基础依赖") ||
            window.ToolStatus.Text.Contains("运行依赖    已就绪"));
        Save("tools");
        Click(window.InspectTab);
        Click(window.HealthButton);
        await Wait("network QR",()=>window.InstallQr.Source is BitmapSource);
        Click(window.Dismiss);
        string metrics=Path.Combine(root,"metrics.jsonl");
        Require(await window.CollectMetrics(metrics,1,default)==1 && !File.ReadAllText(metrics).Contains(inspector.Key),
            "diagnostic aggregates only");
        Save("diagnostics");
        Click(window.OverviewTab);
        Click(window.PairButton);
        await Wait("install QR",()=>window.InstallQr.Source is BitmapSource);
        Click(window.Dismiss);
        Require(window.InstallQr.Source==null && window.Modal.Visibility==Visibility.Collapsed,"close QR");
        http.DefaultRequestHeaders.Add("X-Scan-Key",inspector.Key);
        Require(window.LogText().Contains("[后端]") && !window.LogText().Contains(inspector.Key), "server log redaction");
        Click(window.InputButton);
        await Wait("native inputs",()=>window.CameraList.SelectedItem as string == "Virtual USB" && window.BeginInput.IsEnabled);
        window.SourceList.SelectedIndex = 1;
        Require(window.PublishUrl.Text=="rtmp://127.0.0.1:1935/live","OBS endpoint");
        Save("rtmp");
        Click(window.BeginInput);
        await Wait("waiting for RTMP",()=>window.ActiveButtons.Visibility==Visibility.Visible && window.EndInput.IsEnabled);
        Require(window.WaitingUrl.Visibility==Visibility.Visible && window.WaitingUrl.Text==window.PublishUrl.Text, "OBS copy after start");
        Click(window.EndInput);
        await Wait("release listener",()=>window.BeginInput.IsEnabled);
        window.SourceList.SelectedIndex = 2;
        window.PullUrl.Text = "rtmp://192.0.2.20/live/PRIVATE_TEST_STRING";
        Click(window.BeginInput);
        await Wait("public pull rejected",()=>window.Footer.Text.Contains("请核对设备") && window.BeginInput.IsEnabled);
        window.SourceList.SelectedIndex = 0;
        Require(window.PullUrl.Text.Length==0 && !window.LogText().Contains("PRIVATE_TEST_STRING"), "no RTMP credentials");
        window.FovBox.Text = "1";
        Click(window.BeginInput);
        Require(window.Footer.Text.Contains("视场角") && (await inspector.Read(first,default)).Source=="none","reject invalid FOV");
        window.FovBox.Text = "65";
        Click(window.BeginInput);
        await Wait("virtual USB preview",()=>window.CaptureImage.Source is BitmapImage && window.PauseInput.IsEnabled);
        await Wait("RGB arrived",()=>window.Merged.Text.Contains("/") && !window.Merged.Text.EndsWith("/ 0"));
        Save("native-usb");
        Click(window.PauseInput);
        await Wait("pause native USB",()=>window.PauseInput.Content as string=="继续建模" && window.PauseInput.IsEnabled);
        var frozen = (await inspector.Read(first,default)).Frames;
        Click(window.MapTab);
        Require(window.CaptureImage.Source==null,"release hidden preview");
        await Task.Delay(420);
        Require((await inspector.Read(first,default)).Frames==frozen,"pause holds");
        Click(window.CaptureTab);
        Click(window.PauseInput);
        await Wait("resume native USB",()=>window.PauseInput.Content as string=="暂停建模" && window.EndInput.IsEnabled);
        Click(window.EndInput);
        await Wait("retain stopped map",()=>window.ClearInput.Visibility==Visibility.Visible && window.ClearInput.IsEnabled);
        Click(window.ClearInput);
        Click(window.Dismiss);
        Require((await inspector.Read(first,default)).Source=="usb","cancel PC clear");
        Click(window.ClearInput);
        Click(window.Approve);
        await Wait("confirm PC clear",()=>window.BeginInput.IsEnabled && window.DemoButton.IsEnabled);
        Click(window.MapTab);
        window.FarList.SelectedItem = 3d;
        Click(window.FarApply);
        await Wait("distance",()=>window.Distance.Text.StartsWith("3 ") && window.LiveButton.IsEnabled);
        Click(window.LiveButton);
        Require(window.DialogText.Text.Contains("清空"),"live needs confirmation");
        Click(window.Approve);
        await Wait("live",()=>window.RadiusGroup.Visibility==Visibility.Visible && window.RadiusApply.IsEnabled);
        window.LiveList.SelectedItem=2d;
        Click(window.RadiusApply);
        Require(window.DialogText.Text.Contains("缩小"),"shrink needs confirmation");
        Click(window.Dismiss);
        Require((await inspector.Read(first,default)).LiveRadiusM==5,"cancel shrink");
        Click(window.RadiusApply);
        Click(window.Approve);
        await Wait("radius",()=>window.Mapping.Text.Contains("2 米") && window.LiveButton.IsEnabled);
        Save("map-compact",922,623);
        Click(window.LiveButton);
        await Wait("accumulation",()=>window.RadiusGroup.Visibility==Visibility.Collapsed && window.LiveButton.IsEnabled);
        Click(window.InputButton);
        Click(window.DemoButton);
        await Wait("demo",()=>window.ExportButton.IsEnabled);
        Require(window.CoverTitle.Text == "模型已就绪","ready text");
        Click(window.OverviewTab);
        Save("ready");
        Click(window.ViewButton);
        await Wait("first JPEG",()=>window.Frame.Source is BitmapSource { PixelWidth:960, PixelHeight:640 });
        var firstImage = window.Frame.Source;
        Click(window.Orbit);
        await Wait("orbit",()=>window.Frame.Source!=null && window.Frame.Source!=firstImage);
        Click(window.MapTab);
        var all = (await inspector.Read(first,default)).MapPoints;
        window.RegionList.SelectedItem = 1d;
        Click(window.RegionApply);
        await Wait("active viewer region",()=>window.Distance.Text.Contains("选区") && window.RegionApply.IsEnabled);
        window.RegionList.SelectedItem = 0d;
        Click(window.RegionApply);
        await Wait("restore full map",()=>!window.Distance.Text.Contains("选区") && window.RegionApply.IsEnabled);
        Require((await inspector.Read(first,default)).MapPoints == all,"selection preserves original points");
        Save("map");
        Click(window.LogExpand);
        Save("journal");
        Require(window.LogList.Items[0].ToString()!.Contains("已恢复全图"), "newest log visible first");
        Click(window.LogPause);
        string frozenLog = window.LogText();
        Click(window.RegionApply);
        Require(window.LogText() == frozenLog && window.LogCount.Text.StartsWith("+"), "freeze log while collecting");
        Click(window.LogPause);
        Require(window.LogText().Contains("已是当前设置"), "unfreeze log backlog");
        window.LogLevel.SelectedIndex = 1;
        Require(!window.LogText().Contains("[信息]"),"severity filter");
        window.LogLevel.SelectedIndex = 0;
        Click(window.LogExpand);
        Require(!window.LogText().Contains(inspector.Key) && !window.LogText().Contains("PRIVATE_TEST_STRING"), "redacted logs");
        Click(window.LogClear);
        Require(window.LogList.Items.Count==0,"clear journal");
        Click(window.OverviewTab);
        Save("preview");
        Save("compact",922,623);
        Require(window.Device.ActualHeight >= 17 && window.Mapping.ActualHeight >= 17,"compact layout");
        Click(window.Home);
        Click(window.Follow);
        var scanned = await inspector.Read(first,default);
        Require(scanned.Viewers == 1 && scanned.Points > 0 && !scanned.Scanner, "no scan connection");
        Click(window.QualityButton);
        Require(window.DialogText.Text.Contains("重置"), "pending quality description");
        Click(window.UltraQuality);
        await Wait("schedule quality for next map", () => window.QualityButton.IsEnabled &&
            window.QualityCaption.Text.Contains("高清") && window.QualityCaption.Text.Contains("精细"));
        var scheduled = await inspector.Read(first,default);
        Require(scheduled is { Quality: "high", NextQuality: "ultra", Viewers: 1 } &&
            scheduled.MapPoints == scanned.MapPoints && scheduled.VoxelMm == scanned.VoxelMm &&
            window.Frame.Source != null, "schedule preserves current map and viewer");
        Save("quality-pending",922,623);
        Click(window.QualityButton);
        Require(!window.UltraQuality.IsEnabled && window.HighQuality.IsEnabled, "cancel pending via current");
        Save("quality-options");
        Click(window.HighQuality);
        await Wait("cancel pending quality", () => window.QualityButton.IsEnabled &&
            window.QualityCaption.Text.Contains("高清") && !window.QualityCaption.Text.Contains("精细"));
        var cancelled = await inspector.Read(first,default);
        Require(cancelled is { Quality: "high", NextQuality: "high", Viewers: 1 } &&
            cancelled.MapPoints == scanned.MapPoints && window.Frame.Source != null,
            "cancel preserves model and preview");
        string outputPath=Path.Combine(root,"demo.ply");
        await window.ExportAsync(outputPath);
        using (var reader = new StreamReader(outputPath)) Require(reader.ReadLine()=="ply","export");
        Click(window.StopButton);
        Require(window.DialogText.Text.Contains("未导出"), "impact warning");
        Save("confirm");
        Click(window.Dismiss);
        Require((await inspector.Read(first,default)).Points == scanned.Points, "cancel stop must preserve model");
        Click(window.HideButton);
        await Task.Delay(300);
        Require((await inspector.Read(first,default)).Viewers == 0, "close preview");
        window.Close();
        window = new MainWindow(root,port);
        await window.RefreshAsync(true);
        Require(window.StopButton.IsEnabled && window.ExportButton.IsEnabled &&
            (await inspector.Control("probe",default)).Identity == first.Identity, "attach without restart");
        Click(window.RestartButton);
        Click(window.Approve);
        await Wait("restart",()=>window.StopButton.IsEnabled && window.Pid.Text != $"PID {first.Pid}   ·   {port}" && window.Reveal.IsEnabled);
        var next = await inspector.Control("probe",default);
        Require(next.Identity != first.Identity && await inspector.Read(next,default) is
            { MapPoints: 0, Quality: "balanced", NextQuality: "balanced" }, "restart should reset preset");
        Click(window.StopButton);
        Click(window.Approve);
        await Wait("stop",()=>window.StartButton.IsEnabled && window.StatusText.Text=="已停止");
        Require((await inspector.Control("probe",default)).Kind=="offline","stop");
        window.Close();
        Console.WriteLine("WPF controller and isolated backend passed.");
    }
}
