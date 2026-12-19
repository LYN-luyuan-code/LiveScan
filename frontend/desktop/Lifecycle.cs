using System;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Input;

namespace LiveScan.Desktop;

public partial class MainWindow
{
    private void WindowKeyDown(object sender, KeyEventArgs e)
    {
        if (e.Key == Key.Escape) { HideDialog(); Mask(); }
    }

    private void ShowDialogPanel()
    {
        Mask();
        Shell.Children[0].IsEnabled = false;
        Modal.Visibility = Visibility.Visible;
        Dismiss.Focus();
    }

    private void HideDialog()
    {
        Modal.Visibility = Visibility.Collapsed;
        Shell.Children[0].IsEnabled = true;
        InstallQr.Source = null;
        InstallQr.Visibility = Visibility.Collapsed;
        QualityPanel.Visibility = Visibility.Collapsed;
        qualityDialog = null;
        question = null;
        approved = null;
    }

    private void DismissClick(object sender, RoutedEventArgs e) => HideDialog();

    private void AskStop(object sender, RoutedEventArgs e)
    {
        if (host == null || status == null || changing || exporting) return;
        bool restart = sender == RestartButton;
        question = new(host.Identity, restart, status.Impact, status.Ai, status.Scanner, status.MapPoints > 0);
        string action = restart ? "重启" : "停止";
        DialogTitle.Text = action + "本机服务？";
        string mobile = status.FromPc ? "当前使用电脑视频输入，操作会关闭采集。" : status.Scanner ? "手机已连接，操作会中断上传。" : "手机当前未连接。";
        string map = status.MapPoints > 0 ? $"内存中有 {status.MapPoints:N0} 个点，未导出的模型会丢失。" : "内存中暂无地图。";
        string after = restart ? "服务将以当前启动模式重新启动，扫描范围恢复默认。" : "停止后可随时重新启动服务。";
        DialogText.Text = $"{mobile}\n{map}\n{after}";
        Dismiss.Content = "取消";
        Approve.Visibility = Visibility.Visible;
        Approve.Content = "确认" + action;
        ShowDialogPanel();
    }

    private async void ApproveClick(object sender, RoutedEventArgs e)
    {
        var decision = question;
        var action = approved;
        HideDialog();
        if (action != null) { await action(); return; }
        if (decision != null) await ChangeAsync(decision, decision.Ai);
    }

    private async void StartClick(object sender, RoutedEventArgs e)
    {
        if (host?.Kind == "setup") { SwitchSection(ToolsTab); return; }
        if (!toolBusy && host?.Kind == "offline") await ChangeAsync(null, AiOption.IsChecked == true);
    }

    private async Task ChangeAsync(Question? decision, bool ai)
    {
        if (changing || exporting || installing || lifetime.IsCancellationRequested) return;
        changing = true;
        Shell.Children[0].IsEnabled = false;
        await serial.WaitAsync();
        try
        {
            var token = lifetime.Token;
            token.ThrowIfCancellationRequested();
            if (decision != null)
            {
                if (decision.Identity != host?.Identity || status == null || !Watching())
                {
                    Notify("服务实例已改变，请重新确认。", true);
                    return;
                }
                var fresh = await service.Read(host, token);
                if (fresh.Impact && !decision.Impact ||
                    (fresh.Scanner && !decision.Scanner) || (fresh.MapPoints > 0 && !decision.HasMap))
                {
                    Notify("连接或地图状态已变化，请重新确认。", true);
                    return;
                }
                Notify("正在停止服务…");
                HostInfo stopped = await service.Control("stop", token, identity: decision.Identity, impact: decision.Impact);
                if (stopped.Kind != "stopped") { Notify(stopped.Message, true); return; }
                ForgetInstance();
                host = null;
                if (!decision.Restart) { Notify("服务已停止。"); return; }
            }
            Notify("正在启动服务…");
            HostInfo result = await service.Control("start", token, ai);
            if (result.Kind == "starting")
            {
                startingUntil = DateTime.UtcNow.AddSeconds(2);
                noteUntil = default;
            }
            else Notify(result.Message, result.Kind == "error");
        }
        catch (Exception) { Notify("未能完成操作，请刷新后核对服务状态。", true); }
        finally
        {
            serial.Release();
            changing = false;
            Shell.Children[0].IsEnabled = true;
            await RefreshAsync(true);
        }
    }
}
