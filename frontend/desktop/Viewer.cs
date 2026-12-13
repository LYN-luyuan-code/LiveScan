using Microsoft.Win32;
using System;
using System.Diagnostics;
using System.IO;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Media.Imaging;

namespace LiveScan.Desktop;

public partial class MainWindow
{
    private void Mask()
    {
        revealedUntil = default;
        PairCode.Text = status == null ? "—" : "••••••••••";
        Reveal.Content = "显示";
    }

    private void RevealClick(object sender, RoutedEventArgs e)
    {
        if (status == null || service.Key.Length == 0) return;
        if (revealedUntil > DateTime.UtcNow) { Mask(); return; }
        PairCode.Text = service.Key;
        Reveal.Content = "隐藏";
        revealedUntil = DateTime.UtcNow.AddSeconds(20);
    }

    private void CopyClick(object sender, RoutedEventArgs e)
    {
        if (string.IsNullOrEmpty(phone?.Address)) return;
        try { Clipboard.SetText(phone.Address); Notify("已复制电脑地址和端口。"); }
        catch { Notify("未能访问剪贴板，请稍后再试。"); }
    }

    private void OpenWeb(object sender, RoutedEventArgs e)
    {
        if (status == null) return;
        try { Process.Start(new ProcessStartInfo(service.Url) { UseShellExecute = true }); }
        catch { Notify("请在浏览器打开 " + service.Url); }
    }

    private async void ShowPair(object sender, RoutedEventArgs e)
    {
        if (status == null || host == null) return;
        string id = host.Identity;
        try
        {
            byte[] bytes = await service.Qr(lifetime.Token);
            if (id != host?.Identity || changing || Modal.Visibility == Visibility.Visible) return;
            using var source = new MemoryStream(bytes);
            var qr = new BitmapImage();
            qr.BeginInit();
            qr.StreamSource = source;
            qr.CacheOption = BitmapCacheOption.OnLoad;
            qr.EndInit();
            qr.Freeze();
            InstallQr.Source = qr;
            InstallQr.Visibility = Visibility.Visible;
            DialogTitle.Text = "扫码安装手机端";
            DialogText.Text = $"手机连接同一局域网后扫码下载 APK。\n电脑地址  {phone?.Address}\n安装后回到控制台，点击「显示」查看配对码。";
            Dismiss.Content = "关闭";
            Approve.Visibility = Visibility.Collapsed;
            ShowDialogPanel();
        }
        catch { Notify("未能获取安装码，请确认局域网地址和 APK 文件可用。", true); }
    }

    private async void ExportModel(object sender, RoutedEventArgs e)
    {
        if (exporting || changing || status?.Points is not > 0) return;
        var dialog = new SaveFileDialog { Filter = "高斯模型 (*.ply)|*.ply", DefaultExt = ".ply",
            FileName = $"扫描-{DateTime.Now:yyyyMMdd-HHmmss}.ply", Title = "导出当前范围内的模型" };
        if (dialog.ShowDialog(this) == true) await ExportAsync(dialog.FileName);
    }

    internal async Task ExportAsync(string path)
    {
        if (exporting || changing || status?.Points is not > 0) return;
        exporting = true;
        ExportButton.IsEnabled = StopButton.IsEnabled = RestartButton.IsEnabled = false;
        ExportCaption.Text = "导出中…";
        try
        {
            await service.Export(path, lifetime.Token);
            Notify("已保存 " + Path.GetFileName(path));
        }
        catch { Notify("模型未保存，请检查可用点数、文件权限和剩余空间。", true); }
        finally
        {
            exporting = false;
            ExportCaption.Text = "导出 PLY";
            if (status != null) State("运行中", true);
        }
    }

    private void OpenPreview(object sender, RoutedEventArgs e)
    {
        if (status == null || preview != null || !Watching()) return;
        Cover.Visibility = Visibility.Collapsed;
        Frame.Visibility = HideButton.Visibility = ViewControls.Visibility = Visibility.Visible;
        ViewHint.Margin = new Thickness(0, 0, 192, 0);
        follow = true;
        preview = new(service.Port, service.Key, Frame, message => { previewMessage = message; UpdateNote(); });
        SetPoseButtons();
    }

    private void UpdateNote()
    {
        string note = previewMessage;
        if (note == "" && status?.Points == 0)
            note = status.MapPoints > 0 ? "选区内暂无模型" : status.Scanner ? "等待手机上传有效深度…" : "等待手机开始扫描";
        PreviewText.Text = note;
        PreviewNote.Visibility = ShowIf(Frame.Visibility == Visibility.Visible && note.Length != 0);
    }

    private void HidePreview(object sender, RoutedEventArgs e) => CloseView();
    private void CloseView()
    {
        preview?.Dispose();
        preview = null;
        Frame.Visibility = PreviewNote.Visibility = HideButton.Visibility = ViewControls.Visibility = Visibility.Collapsed;
        Cover.Visibility = Visibility.Visible;
        ViewHint.Text = "开启预览前仅同步运行指标";
        ViewHint.Margin = new Thickness(0);
    }

    private void SelectCamera(object sender, RoutedEventArgs e)
    {
        follow = sender == Follow;
        preview?.Select(follow);
        SetPoseButtons();
    }

    private void SetPoseButtons()
    {
        Follow.Background = Orbit.Background = Home.Background;
        Follow.Foreground = Orbit.Foreground = Home.Foreground;
        var active = follow ? Follow : Orbit;
        active.Background = Paint("#66E8CA");
        active.Foreground = Paint("#093B37");
        ViewHint.Text = follow ? "左键拖动调视角 · 滚轮缩放 · 继续跟随" : "左键旋转 · 右键平移 · 双击选中心 · 滚轮缩放";
    }

    private void ResetCamera(object sender, RoutedEventArgs e) => preview?.Reset();
}
