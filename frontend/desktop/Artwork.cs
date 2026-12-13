using System;
using System.Windows;
using System.Windows.Media;
using System.Windows.Media.Imaging;

namespace LiveScan.Desktop;

internal static class Artwork
{
    // A single rasterized contour drawing for the idle panel, independent of the renderer.
    internal static ImageSource Draw()
    {
        var page = new DrawingVisual();
        using (var ctx = page.RenderOpen())
        {
            var navy = Color.FromRgb(10, 24, 38);
            ctx.DrawRectangle(new LinearGradientBrush(navy, Color.FromRgb(14,42,58), 90), null, new Rect(0,0,940,550));
            var teal = Color.FromRgb(79,229,203);
            for (int j=0; j<40; j++)
            {
                double depth = j / 39.0;
                var color = Color.FromArgb((byte)(36 + 122*Math.Sin(Math.PI*depth)),teal.R,teal.G,teal.B);
                var ink = new SolidColorBrush(color);
                for (int i=-4; i<165; i++)
                {
                    double x = 6*i + j*.4, t = x/940;
                    double left = Math.Exp(-Math.Pow((t - .12 + .18 * depth)*5.2, 2));
                    double right = Math.Exp(-Math.Pow((t - .93 - .04 * depth)*5.1, 2));
                    double wave = 34*Math.Sin(6.8*t+depth*4.3) - left*96 - right*132;
                    double y = 404+depth*143+wave + 15*Math.Cos(depth*6 - t*10);
                    double radius = .65 + .86*depth;
                    ctx.DrawEllipse(ink, null, new Point(x,y),radius,radius);
                }
            }
        }
        var image = new RenderTargetBitmap(1410,825,144,144,PixelFormats.Pbgra32);
        image.Render(page);
        image.Freeze();
        return image;
    }
}
