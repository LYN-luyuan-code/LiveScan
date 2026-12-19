using System;
using System.Linq;
using System.Threading.Tasks;
using System.Windows;

namespace LiveScan.Desktop;

public partial class MainWindow
{
    private Snapshot? lastMap;
    private void UpdateMap()
    {
        var s = status;
        bool ready = s is { Source: not "loading" } && !executing && !changing && !exporting && !settingQuality;
        PresetButton.IsEnabled = ready && s?.HasQuality == true;
        PresetButton.Content = s?.HasQuality == true ? QualityCaption.Text : "选择重建精度";
        LiveButton.IsEnabled = ready && s?.LiveControls == 1;
        LiveButton.Content = s?.LiveMode == true ? "关闭实时模式 · 保留现有地图" : "开启实时模式";
        LiveHelp.Text = s == null ? "启动服务后可调整建图参数。" :
            s.LiveMode ? $"当前保留 {s.LiveRadiusM:g} 米内的点" +
                (s.LiveReachM is double reach ? $"，全图最远点 {reach:0.00} 米。" : "。") :
            "正常累积。开启实时模式会清空当前地图和选区，之后按相机位置裁剪。";
        FarList.IsEnabled = FarApply.IsEnabled = RegionList.IsEnabled = RegionApply.IsEnabled =
            ready && s?.FilterControls == 1;
        RadiusGroup.Visibility = ShowIf(s is { LiveMode: true, LiveRadiusControls: 1 } &&
            s.LiveRadiusOptionsM?.Contains(s.LiveRadiusM) == true);
        RadiusApply.IsEnabled = LiveList.IsEnabled = ready;
        if (lastMap?.FarM != s?.FarM) FarList.SelectedItem = s?.FarM;
        if (lastMap?.RadiusM != s?.RadiusM) RegionList.SelectedItem = s?.RadiusM;
        if (s?.LiveRadiusOptionsM is { } radii && (lastMap?.LiveRadiusOptionsM == null ||
            !lastMap.LiveRadiusOptionsM.SequenceEqual(radii) || lastMap.LiveRadiusM != s.LiveRadiusM ||
            lastMap.LiveMode != s.LiveMode))
        {
            LiveList.ItemsSource = radii;
            LiveList.SelectedItem = s.LiveRadiusM;
        }
        lastMap = s;
        SurfaceSummary.Text = s?.SurfaceState switch
        {
            "ready" => $"{s.SurfaceTriangles:N0} 个面 · {s.SurfaceSeconds:0.0} 秒。可在导出菜单选择 GLB。",
            "refining" => $"正在精修 {s.SurfaceViews} 个视角…",
            "failed" => "精修失败，原高斯仍可导出。",
            "insufficient" => "合格视角不足，请从不同方向补扫。",
            "off" => "实时模式和流畅档不支持纹理精修。",
            _ => $"已记录 {s?.SurfaceViews ?? 0} 个视角。停止采集后自动精修，至少需要三个有效视角。"
        };
    }

    private async void MappingClick(object sender, RoutedEventArgs e)
    {
        if (host == null || status is not { } before || before.Source == "loading") return;
        var owner = host;
        bool live = sender == LiveButton, radius = sender == RadiusApply, region = sender == RegionApply;
        bool enable = !before.LiveMode;
        double value = (radius ? LiveList : region ? RegionList : FarList).SelectedItem is double number ? number : -1;
        if (!live && value < 0) return;
        bool selection = region && value > 0;
        var connection = preview;
        if (selection && (connection == null || follow || before.Points == 0))
        { Notify("先打开三维预览并切到自由视角，双击模型上的目标位置。", true); return; }
        bool Current(Snapshot s) => s.Source == before.Source && s.Source != "loading" &&
            s.PcInput?.Id == before.PcInput?.Id && s.Scanner == before.Scanner &&
            s.LiveMode == before.LiveMode && s.LiveRadiusM == before.LiveRadiusM &&
            s.FarM == before.FarM && s.RadiusM == before.RadiusM &&
            (!live || ((s.MapPoints > 0) == (before.MapPoints > 0) && s.LiveControls == 1)) &&
            (!radius || s.LiveRadiusControls == 1 && s.LiveRadiusOptionsM?.Contains(value) == true) &&
            (live || radius || s.FilterControls == 1);
        bool Applied(Snapshot s) => live ? s.LiveMode == enable :
            (radius ? s.LiveRadiusM : region ? s.RadiusM : s.FarM) == value;
        if (!selection && Applied(before)) { Notify("已是当前设置。"); return; }
        object command = live ? new { type = "live", enabled = enable } :
            radius ? new { type = "live_radius", radius_m = value } :
            region ? new { type = "filter", radius_m = value } : new { type = "filter", far_m = value };
        Task Apply() => ExecuteLocal(owner, async fresh => {
            if (!Current(fresh)) { Notify("地图或参数已改变，请重新确认。", true); return; }
            var token = lifetime.Token;
            bool ok;
            if (selection)
            {
                if (connection == null || connection != preview || follow)
                { Notify("自由视角已关闭，请重新选中心。", true); return; }
                ok = await connection.ApplyRegion(value, token);
            }
            else ok = await service.SendSetting(owner, command, Current, Applied, token);
            if (!ok || !Applied(await service.Read(owner, token)))
            { Notify("未确认设置，请检查视角、选区中心和当前地图。", true); return; }
            Notify(live ? (enable ? "实时模式已开启。" : "已切回正常累积，保留现有地图。") :
                radius ? $"实时保留半径已设为 {value:g} 米。" :
                region ? value == 0 ? "已恢复全图。" : $"选区半径已设为 {value:g} 米。" :
                $"采集距离已设为 {value:g} 米，原有点保持不变。");
        });
        if (live && enable)
            Confirm("开启实时模式？", $"将清空地图的 {before.MapPoints:N0} 个点、选区与纹理缓存。未导出的模型无法恢复。之后随相机移动裁剪超出保留半径的点。", "清图并开启", Apply);
        else if (radius && value < before.LiveRadiusM)
            Confirm("缩小实时保留半径？", $"半径从 {before.LiveRadiusM:g} 米缩小至 {value:g} 米。后续有效融合时超出范围的点将被永久移除。", "确认缩小", Apply);
        else await Apply();
    }
}