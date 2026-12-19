using System;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Net.WebSockets;
using System.Runtime.InteropServices;
using System.Text.Json;
using System.Threading;
using System.Threading.Channels;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media.Imaging;
using System.Windows.Threading;

namespace LiveScan.Desktop;

// This viewer never acquires /ws/scan. Only an explicit selection may change the region.
internal sealed class PreviewStream : IDisposable
{
    private sealed class Pose
    {
        public double Yaw, Pitch, Zoom = 1.4;
    }

    private readonly Image image;
    private readonly Action<string> notice;
    private readonly CancellationTokenSource lifetime = new();
    private readonly DispatcherTimer motion = new() { Interval = TimeSpan.FromMilliseconds(30) };
    private readonly Pose followPose = new(), orbitPose = new();

    // Accessed on the dispatcher. A new socket always gets a fresh command queue.
    private ChannelWriter<byte[]>? sender;
    private bool follow = true, extended, panning, disposed;
    private MouseButton? dragging;
    private Point? previous, cursor;
    private Vector pan;
    private Pose Current => follow ? followPose : orbitPose;

    public PreviewStream(int port, string key, Image image, Action<string> notice)
    {
        this.image = image;
        this.notice = notice;
        motion.Tick += Flush;
        image.MouseDown += Down;
        image.MouseMove += Move;
        image.MouseUp += Up;
        image.LostMouseCapture += LostCapture;
        image.MouseWheel += Wheel;
        notice("正在连接模型预览…");
        var uri = new Uri($"ws://127.0.0.1:{port}/ws/view");
        var token = lifetime.Token;
        _ = Task.Run(() => RunAsync(uri, key, token));
    }

    public void Select(bool follow)
    {
        EndDrag();
        if (motion.IsEnabled) Send();
        this.follow = follow;
        Send();
    }

    // A selection is local to this connection's camera. Never replay it on reconnect.
    private sealed record Selection(double Radius, byte[] Data, TaskCompletionSource<bool> Ack);
    private volatile Selection? region;
    public async Task<bool> ApplyRegion(double radius, CancellationToken token)
    {
        if (region != null || follow || !extended || disposed || sender == null) return false;
        var pending = new Selection(radius, JsonSerializer.SerializeToUtf8Bytes(new { type = "filter", radius_m = radius }),
            new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously));
        region = pending;
        try
        {
            return sender.TryWrite(pending.Data) && await pending.Ack.Task.WaitAsync(TimeSpan.FromSeconds(5), token);
        }
        finally { region = null; }
    }

    public void Reset()
    {
        EndDrag();
        ClearMotion();
        Current.Yaw = Current.Pitch = 0;
        Current.Zoom = 1.4;
        Send(fit: !follow);
    }

    public void Dispose()
    {
        if (disposed) return;
        disposed = true;
        lifetime.Cancel();
        lifetime.Dispose();
        Disconnect();
        motion.Tick -= Flush;
        image.MouseDown -= Down;
        image.MouseMove -= Move;
        image.MouseUp -= Up;
        image.LostMouseCapture -= LostCapture;
        image.MouseWheel -= Wheel;
    }

    private void Disconnect()
    {
        region?.Ack.TrySetResult(false);
        sender = null;
        extended = false;
        EndDrag();
        ClearMotion();
        image.Source = null;
    }

    private async Task RunAsync(Uri uri, string key, CancellationToken stop)
    {
        using var http = new HttpMessageInvoker(new SocketsHttpHandler
        {
            AllowAutoRedirect = false, UseProxy = false, UseCookies = false
        });
        try
        {
            while (!stop.IsCancellationRequested)
            {
                using var socket = new ClientWebSocket();
                socket.Options.CollectHttpResponseDetails = true;
                socket.Options.SetRequestHeader("X-Scan-Key", key);
                try
                {
                    using var session = CancellationTokenSource.CreateLinkedTokenSource(stop);
                    session.CancelAfter(TimeSpan.FromSeconds(8));
                    await socket.ConnectAsync(uri, http, session.Token);
                    await StreamAsync(socket, session);
                }
                catch (Exception ex) when (ex is WebSocketException or HttpRequestException
                    or OperationCanceledException or IOException or JsonException or InvalidDataException
                    or NotSupportedException or FormatException or COMException)
                {
                    // Use fixed messages. Never surface request headers or server text.
                }
                stop.ThrowIfCancellationRequested();
                var message = socket.HttpStatusCode switch
                {
                    HttpStatusCode.Unauthorized or HttpStatusCode.Forbidden => "预览认证失败，请核对配对码后重新打开预览",
                    HttpStatusCode.ServiceUnavailable => "查看端已满，正在等待空位…",
                    HttpStatusCode.Conflict => "预览通道占用，正在重试…",
                    _ => "预览连接中断，正在重连…"
                };
                await image.Dispatcher.InvokeAsync(() =>
                {
                    Disconnect();
                    notice(message);
                }, DispatcherPriority.Normal, stop);
                if (socket.HttpStatusCode is HttpStatusCode.Unauthorized or HttpStatusCode.Forbidden)
                    return;
                await Task.Delay(2000, stop);
            }
        }
        catch (OperationCanceledException) { }
    }

    private static Channel<byte[]> Queue(int capacity) =>
        Channel.CreateBounded<byte[]>(new BoundedChannelOptions(capacity)
        {
            SingleWriter = true, SingleReader = true, FullMode = BoundedChannelFullMode.DropOldest
        });

    private async Task StreamAsync(ClientWebSocket socket, CancellationTokenSource session)
    {
        var frames = Queue(1);
        var commands = Queue(8);
        var token = session.Token;
        Selection? submitted = null;
        async Task WriteAsync()
        {
            await foreach (var data in commands.Reader.ReadAllAsync(token))
            {
                if (region is { } pending && pending.Data == data) Volatile.Write(ref submitted, pending);
                await socket.SendAsync(data.AsMemory(), WebSocketMessageType.Text, true, token);
            }
        }

        async Task ReceiveAsync()
        {
            var buffer = new byte[2 * 1024 * 1024];
            bool ready = false;
            while (!token.IsCancellationRequested)
            {
                // The service sends status even when a paused scene is static.
                session.CancelAfter(TimeSpan.FromSeconds(8));
                int used = 0;
                ValueWebSocketReceiveResult result;
                do
                {
                    if (used == buffer.Length) throw new InvalidDataException();
                    result = await socket.ReceiveAsync(buffer.AsMemory(used), token);
                    if (result.MessageType == WebSocketMessageType.Close) return;
                    used += result.Count;
                } while (!result.EndOfMessage);

                if (result.MessageType == WebSocketMessageType.Binary)
                    frames.Writer.TryWrite(buffer.AsSpan(0, used).ToArray());
                else if (ready && Volatile.Read(ref submitted) is { } pending && !pending.Ack.Task.IsCompleted)
                {
                    using var reply = JsonDocument.Parse(buffer.AsMemory(0, used));
                    var value = reply.RootElement;
                    if (value.GetProperty("type").ValueEquals("error")) pending.Ack.TrySetResult(false);
                    else if (value.TryGetProperty("radius_m", out var radius) &&
                        radius.GetDouble() == pending.Radius) pending.Ack.TrySetResult(true);
                }
                else if (!ready)
                {
                    using var doc = JsonDocument.Parse(buffer.AsMemory(0, used));
                    var root = doc.RootElement;
                    if (root.ValueKind != JsonValueKind.Object ||
                        !root.TryGetProperty("type", out var type) ||
                        type.ValueKind != JsonValueKind.String || !type.ValueEquals("status"))
                        throw new InvalidDataException();
                    bool controls = root.TryGetProperty("view_controls", out var field)
                        && field.ValueKind == JsonValueKind.Number && field.TryGetInt32(out int value) && value == 2;
                    await image.Dispatcher.InvokeAsync(() =>
                    {
                        sender = commands.Writer;
                        extended = controls;
                        Send(); // absolute angles only, never replay focus/fit/pan/cursor
                    }, DispatcherPriority.Normal, token);
                    ready = true;
                }
            }
        }

        var tasks = new[] { WriteAsync(), DecodeAsync(frames.Reader, token), ReceiveAsync() };
        await Task.WhenAny(tasks);
        session.Cancel();
        await Task.WhenAll(tasks);
    }

    private async Task DecodeAsync(ChannelReader<byte[]> frames, CancellationToken token)
    {
        bool first = true;
        await foreach (var data in frames.ReadAllAsync(token))
        {
            using var stream = new MemoryStream(data, writable: false);
            var frame = new BitmapImage();
            frame.BeginInit();
            frame.CacheOption = BitmapCacheOption.OnLoad;
            frame.StreamSource = stream;
            frame.DecodePixelWidth = 960;
            frame.EndInit();
            if (frame.PixelHeight != 640) throw new InvalidDataException();
            frame.Freeze();
            // At most one dispatcher operation and one undecoded frame can wait.
            await image.Dispatcher.InvokeAsync(() =>
            {
                image.Source = frame;
                if (first) notice("");
            }, DispatcherPriority.Render, token);
            first = false;
        }
    }

    private void Flush(object? sender, EventArgs args) => Send();

    private void ClearMotion()
    {
        motion.Stop();
        pan = default;
        cursor = null;
    }

    private void Send(Point? focus = null, bool fit = false)
    {
        if (sender != null)
        {
            var pose = Current;
            var cmd = new Dictionary<string, object>
            {
                ["type"] = "view", ["camera"] = follow ? "follow" : "orbit",
                ["yaw"] = pose.Yaw, ["pitch"] = pose.Pitch, ["zoom"] = pose.Zoom
            };
            if (extended && !follow)
            {
                if (fit) cmd["fit"] = true;
                if (focus is Point f) cmd["focus"] = new[] { f.X, f.Y };
                if (cursor is Point c) cmd["cursor"] = new[] { c.X, c.Y };
                if (pan != default) cmd["pan"] = new[] { Math.Clamp(pan.X, -2, 2), Math.Clamp(pan.Y, -2, 2) };
            }
            sender.TryWrite(JsonSerializer.SerializeToUtf8Bytes(cmd));
        }
        ClearMotion();
    }

    private Point? Normalized(MouseEventArgs args)
    {
        double w = Math.Min(image.ActualWidth, image.ActualHeight * 1.5), h = w / 1.5;
        if (sender == null || image.Source == null || w <= 0) return null;
        var p = args.GetPosition(image);
        var u = (p.X - (image.ActualWidth - w) / 2) / w;
        var v = (p.Y - (image.ActualHeight - h) / 2) / h;
        return u is >= 0 and <= 1 && v is >= 0 and <= 1 ? new Point(u, v) : null;
    }

    private void Down(object sender, MouseButtonEventArgs e)
    {
        if (dragging != null || Normalized(e) is not Point p ||
            e.ChangedButton is not (MouseButton.Left or MouseButton.Right or MouseButton.Middle)) return;
        panning = e.ChangedButton != MouseButton.Left || Keyboard.Modifiers.HasFlag(ModifierKeys.Shift);
        if (panning && (follow || !extended)) return;
        if (!follow && extended && !panning && e.ClickCount == 2)
        {
            if (motion.IsEnabled) Send();
            Send(focus: p);
        }
        else if (image.CaptureMouse())
        {
            dragging = e.ChangedButton;
            previous = p;
        }
        e.Handled = true;
    }

    private void Move(object sender, MouseEventArgs e)
    {
        if (dragging == null) return;
        var before = previous;
        previous = Normalized(e);
        if (previous is not Point point || before is not Point origin) return;
        var d = point - origin;
        if (panning) pan += d;
        else
        {
            var pose = Current;
            pose.Yaw = (pose.Yaw - d.X * 180) % 360;
            pose.Pitch = Math.Clamp(pose.Pitch + d.Y * 120, follow ? -14 : -89, follow ? 60 : 89);
        }
        motion.Start();
        e.Handled = true;
    }

    private void Wheel(object sender, MouseWheelEventArgs e)
    {
        if (Normalized(e) is not Point p) return;
        Current.Zoom = Math.Clamp(Current.Zoom * Math.Exp(e.Delta * 0.0015), 0.2, 6);
        cursor = p;
        motion.Start();
        e.Handled = true;
    }

    private void EndDrag()
    {
        dragging = null;
        previous = null;
        if (image.IsMouseCaptured) image.ReleaseMouseCapture();
    }

    private void LostCapture(object sender, MouseEventArgs e) => EndDrag();

    private void Up(object sender, MouseButtonEventArgs e)
    {
        if (dragging != e.ChangedButton) return;
        EndDrag();
        e.Handled = true;
    }
}
