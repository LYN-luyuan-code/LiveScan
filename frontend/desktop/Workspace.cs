using System;
using System.Linq;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace LiveScan.Desktop;

public partial class MainWindow
{
    private Button? section;
    private bool prepared, executing;
    private Func<Task>? approved;

    private void InitWorkspace(int port)
    {
        if (port is not (8765 or 8766)) PortChoice.Items.Add(new ComboBoxItem { Content = $"端口 {port}" });
        PortChoice.SelectedIndex = port == 8766 ? 1 : port == 8765 ? 0 : 2;
        PortChoice.IsEnabled = port is 8765 or 8766;
        FarList.ItemsSource = new double[] { 1.5,3,5,8 };
        RegionList.ItemsSource = new double[] { 0,.25,.5,1,2 };
        RegionList.ItemStringFormat = "{0:0.## 米;0.## 米;全图}";
        FarList.ItemStringFormat = "{0:g} 米";
        LiveList.ItemStringFormat = "{0:g} 米";
        LogList.ItemsSource = filtered;
        LogList.Loaded += (_, _) => FollowLog();
        pictureTimer.Tick += async (_, _) => await GetPicture();
        prepared = true;
        SwitchSection(OverviewTab);
        Log("控制台", $"LiveScan 3.7 已就绪 · 正在检查端口 {port}");
        Closing += (_, e) => {
            if (!installing) return;
            e.Cancel = true;
            Notify("正在安装环境，请等待任务结束后关闭窗口。");
        };
    }

    private void Confirm(string title, string detail, string label, Func<Task> action)
    {
        if (Modal.Visibility == Visibility.Visible) return;
        approved = action;
        DialogTitle.Text = title;
        DialogText.Text = detail;
        Approve.Content = label;
        Dismiss.Content = "取消";
        Approve.Visibility = Visibility.Visible;
        ShowDialogPanel();
    }

    private void SelectTab(object sender, RoutedEventArgs e) => SwitchSection((Button)sender);
    private void OpenInput(object sender, RoutedEventArgs e) => SwitchSection(CaptureTab);

    private void SwitchSection(Button tab)
    {
        if (section == CaptureTab && tab != section)
        {
            PullUrl.Clear();
            CaptureImage.Source = null;
        }
        section = tab;
        foreach (var (button, panel) in new (Button, FrameworkElement)[] {
            (OverviewTab, OverviewPanel), (CaptureTab, CapturePanel), (MapTab, MapPanel),
            (InspectTab, InspectPanel), (ToolsTab, ToolsPanel) })
        {
            panel.Visibility = ShowIf(button == tab);
            button.Background = button == tab ? Brushes.White : Brushes.Transparent;
            button.Foreground = button == tab ? Green : Muted;
            button.FontWeight = button == tab ? FontWeights.SemiBold : FontWeights.Normal;
        }
        UpdateWorkspace();
        if (tab == ToolsTab && !toolBusy) _ = Tool("inspect");
        if (tab == InspectTab) _ = RefreshAsync(false);
    }

    private async void PortChanged(object sender, SelectionChangedEventArgs e)
    {
        if (!prepared || PortChoice.SelectedIndex < 0 || service.Port is not (8765 or 8766)) return;
        int port = PortChoice.SelectedIndex == 1 ? 8766 : 8765;
        if (port == service.Port) return;
        if (changing || executing || exporting || settingQuality || toolBusy || recording != null ||
            Modal.Visibility == Visibility.Visible)
        {
            PortChoice.SelectedIndex = service.Port == 8766 ? 1 : 0;
            return;
        }
        changing = true;
        Shell.Children[0].IsEnabled = false;
        await serial.WaitAsync();
        try
        {
            int previous = service.Port;
            ForgetInstance();
            service.Dispose();
            host = null;
            service = new(project, port);
            startingUntil = nextProbe = default;
            deviceAttempt = null;
            logCursor = -1;
            lastHost = "";
            PullUrl.Clear();
            AiOption.IsChecked = false;
            Notify($"管理端口已切换至 {port}，原端口 {previous} 的服务未变更。");
        }
        finally
        {
            serial.Release();
            changing = false;
            Shell.Children[0].IsEnabled = true;
        }
        await RefreshAsync(true);
    }

    private void UpdateWorkspace()
    {
        if (!prepared || lifetime.IsCancellationRequested) return;
        bool busy = executing || changing || exporting || settingQuality;
        PortChoice.IsEnabled = service.Port is 8765 or 8766 && !busy && !toolBusy && recording == null;
        if (busy || installing)
        {
            StopButton.IsEnabled = RestartButton.IsEnabled = QualityButton.IsEnabled = false;
            if (executing || installing) ExportButton.IsEnabled = StartButton.IsEnabled = false;
        }
        if (toolBusy) StartButton.IsEnabled = false;
        if (section == CaptureTab)
        {
            UpdateInput();
            if (status?.PcControls == 1 && host != null && devices == null &&
                !loadingDevices && deviceAttempt != host.Identity) _ = LoadDevices();
        }
        bool picture = section == CaptureTab && status?.PcInput?.Active == true &&
            WindowState != WindowState.Minimized;
        if (picture && !pictureTimer.IsEnabled) { pictureTimer.Start(); _ = GetPicture(); }
        if (!picture) { pictureTimer.Stop(); CaptureImage.Source = null; }
        UpdateMap();
        if (section == InspectTab) UpdateDetails();
        UpdateTools();
    }

    private async Task ExecuteLocal(HostInfo owner, Func<Snapshot, Task> operation)
    {
        if (executing || changing || exporting || settingQuality || installing || lifetime.IsCancellationRequested) return;
        executing = true;
        UpdateWorkspace();
        await serial.WaitAsync();
        try
        {
            if (host?.Identity != owner.Identity || !Watching())
            {
                Notify("本机服务已经更换，请刷新后重试。", true);
                return;
            }
            var fresh = await service.Read(owner, lifetime.Token);
            await operation(fresh);
        }
        catch (InvalidOperationException ex) when (ex.Message.StartsWith("请核对") ||
            ex.Message.StartsWith("输入或地图") || ex.Message.StartsWith("服务未接受"))
        { Notify(ex.Message, true); }
        catch (Exception) when (!lifetime.IsCancellationRequested)
        { Notify("操作未确认，请检查服务状态与日志。不会自动重试。", true); }
        catch (Exception) when (lifetime.IsCancellationRequested) { }
        finally
        {
            executing = false;
            serial.Release();
            await RefreshAsync(false);
        }
    }
}