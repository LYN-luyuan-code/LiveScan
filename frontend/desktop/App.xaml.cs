using System;
using System.IO;
using System.Windows;

namespace LiveScan.Desktop;

public partial class App : Application
{
    protected override void OnStartup(StartupEventArgs e)
    {
        base.OnStartup(e);
        for (var dir = new DirectoryInfo(AppContext.BaseDirectory); dir != null; dir = dir.Parent)
        {
            if (File.Exists(Path.Combine(dir.FullName, "scripts", "desktop_service.py")) &&
                File.Exists(Path.Combine(dir.FullName, "backend", "server.py")))
            {
                new MainWindow(dir.FullName, 8765).Show();
                return;
            }
        }
        MessageBox.Show("找不到服务端文件。请在项目文件夹内使用 Start-Desktop.cmd 启动。", "实时高斯");
        Shutdown(1);
    }
}
