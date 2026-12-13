using System;
using System.Windows;
using System.Windows.Controls;

namespace LiveScan.Desktop;

internal sealed record Preset(string Id, string Name, string Size, string Hint, string Badge = "", bool Selected = false)
{
    public static readonly Preset Fast = new("fast", "流畅", "12 mm", "快速移动或大范围");
    public static readonly Preset Balanced = new("balanced", "均衡", "8 mm", "日常扫描");
    public static readonly Preset High = new("high", "高清", "5 mm", "室内物体和轮廓");
    public static readonly Preset Ultra = new("ultra", "精细", "3 mm", "近距离慢速细扫");

    public static Preset? Find(string? id) => id switch
    {
        "fast" => Fast, "balanced" => Balanced, "high" => High, "ultra" => Ultra, _ => null
    };
}

public partial class MainWindow
{
    private Snapshot? qualityDialog;
    private bool settingQuality;

    private void UpdateQuality(Snapshot? s)
    {
        QualityButton.Visibility = ShowIf(s?.HasQuality == true);
        QualityButton.IsEnabled = s is { HasQuality: true, Source: not "loading" } && !settingQuality && !changing;
        if (qualityDialog != null && s?.SameChoice(qualityDialog) != true)
        {
            HideDialog();
            Notify("地图或档位已变化，请重新选择重建精度。");
        }
        if (s?.HasQuality != true) return;
        var current = Preset.Find(s.Quality)!;
        string pending = s.NextQuality == s.Quality ? "" : $"  ·  下次 {Preset.Find(s.NextQuality)!.Name}";
        QualityCaption.Text = settingQuality ? "正在设置精度…" :
            $"重建精度  {current.Name} {s.VoxelMm:0.#} mm{pending}";
        QualityButton.ToolTip = $"当前体素边长 {s.VoxelMm:0.#} mm，初始边长 {current.Size}。点击切换重建精度。";
        if (qualityDialog != null) DialogTitle.Text = $"重建精度    当前「{current.Name}」· {s.VoxelMm:0.#} mm";
    }

    private void ShowQuality(object sender, RoutedEventArgs e)
    {
        if (!QualityButton.IsEnabled || status is not { HasQuality: true } s || !Watching()) return;
        qualityDialog = s;
        UpdateQuality(s);
        DialogText.Text = s.MapPoints == 0
            ? "当前地图为空，选档后立即生效。\n手机和网页会同步使用这个档位。"
            : "当前地图保持不变，下次重置或清图新建时生效。\n" +
              (s.Quality == s.NextQuality ? "手机和网页会同步设置。" : "选回当前档可取消预设。");
        Preset Option(Preset option) => option with
        {
            Selected = s.NextQuality == option.Id,
            Badge = option.Id == s.Quality ? "当前" : option.Id == s.NextQuality ? "下次生效" : ""
        };
        FastQuality.Content = Option(Preset.Fast);
        BalancedQuality.Content = Option(Preset.Balanced);
        HighQuality.Content = Option(Preset.High);
        UltraQuality.Content = Option(Preset.Ultra);
        QualityPanel.Visibility = Visibility.Visible;
        Dismiss.Content = "关闭";
        Approve.Visibility = Visibility.Collapsed;
        ShowDialogPanel();
    }

    private async void SelectQuality(object sender, RoutedEventArgs e)
    {
        if (sender is not Button { Content: Preset { Selected: false } choice } ||
            qualityDialog is not { } before || host is not { } instance || settingQuality || changing) return;
        HideDialog();
        settingQuality = true;
        State("运行中", true);
        await serial.WaitAsync();
        try
        {
            var token = lifetime.Token;
            if (instance.Identity != host?.Identity || !Watching() || status?.SameChoice(before) != true ||
                !await service.SetQuality(instance, before, choice.Id, token))
            {
                Notify("地图或档位已变化，请核对后重新选择。", true);
                return;
            }
            // Re-read the authoritative HTTP state in case another viewer changed it during the exchange.
            var actual = await service.Read(instance, token);
            if (!Watching() || !actual.HasQuality || actual.NextQuality != choice.Id)
                Notify("重建精度有变化，请核对当前档位。", true);
            else if (actual.Quality != choice.Id)
                Notify($"已预设「{choice.Name}」，当前地图保留，下次重置或清图新建时生效。");
            else
                Notify(before.Quality == choice.Id ? $"已取消预设，继续使用「{choice.Name}」。" :
                    $"重建精度已切换为「{choice.Name}」。");
        }
        catch (Exception)
        {
            Notify("未能确认精度设置，请检查服务连接和查看端数量后核对当前档位。", true);
        }
        finally
        {
            serial.Release();
            settingQuality = false;
            await RefreshAsync(false);
        }
    }
}
