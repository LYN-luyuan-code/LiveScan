using System;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Net.Http.Json;
using System.Net.WebSockets;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;

namespace LiveScan.Desktop;

internal sealed record HostInfo(string Kind, string Identity, int Pid, string Message, bool Ai);
internal sealed record DeviceInfo(string? Address, bool Apk);
internal sealed record Pairing(string Key);
internal sealed record Snapshot(string State, string Source, bool Scanner, int Viewers, int Frames,
    int Points, int MapPoints, int Capacity, double Fps, double ProcessMs, string Mode, string Gpu,
    bool Ai, bool LiveMode, double LiveRadiusM, double? LiveReachM, double FarM, double RadiusM,
    int Integrated, int Rejected, string Alignment, string? Reason, double RssMb, int Version,
    string Type, bool GpuFilter, bool GpuOrder, int QualityControls, string? Quality,
    string? NextQuality, double VoxelMm, string? LevelSource)
{
    public bool Impact => Scanner || MapPoints > 0 || State == "scanning" || Source == "loading";
    public bool HasQuality => QualityControls == 1 && VoxelMm > 0 &&
        Preset.Find(Quality) != null && Preset.Find(NextQuality) != null;

    // A new map or another viewer changing the preset can change the meaning of a click.
    public bool SameChoice(Snapshot previous) => HasQuality && Source != "loading" &&
        Quality == previous.Quality && NextQuality == previous.NextQuality &&
        (MapPoints > 0) == (previous.MapPoints > 0);
}

internal sealed class ServiceClient : IDisposable
{
    private static readonly JsonSerializerOptions Json = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        PropertyNameCaseInsensitive = true
    };
    private readonly HttpClient http;
    private readonly string python;
    private readonly string root;
    private string? connectedIdentity;
    public string Key { get; private set; } = "";
    public int Port { get; }
    public string Url => $"http://127.0.0.1:{Port}/";
    public bool HasModel => File.Exists(Path.Combine(root,"models","indoor-model.onnx")) ||
        File.Exists(Path.Combine(root,"models","indoor-model_fp16.onnx"));

    public ServiceClient(string root, int port)
    {
        this.root = root;
        Port = port;
        python = Path.Combine(root, ".venv", "Scripts", "python.exe");
        http = new HttpClient(new SocketsHttpHandler
        {
            UseProxy = false,
            AllowAutoRedirect = false,
            UseCookies = false,
            ConnectTimeout = TimeSpan.FromSeconds(3)
        }) { BaseAddress = new Uri(Url), Timeout = TimeSpan.FromSeconds(6) };
    }

    // Arguments are never sent through a shell. Credentials stay out of the process list.
    public async Task<HostInfo> Control(string verb, CancellationToken cancel,
        bool ai = false, string? identity = null, bool impact = false)
    {
        if (!File.Exists(python))
            throw new InvalidOperationException("首次使用请在项目目录运行 Start.cmd，完成服务环境安装。");
        var start = new ProcessStartInfo(python)
        {
            WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
        };
        start.Environment["PYTHONUTF8"] = "1";
        start.Environment["PYTHONDONTWRITEBYTECODE"] = "1";
        foreach (string arg in new[] { "scripts/desktop_service.py", verb, "--port", Port.ToString() })
            start.ArgumentList.Add(arg);
        if (ai) start.ArgumentList.Add("--ai");
        if (identity != null)
        {
            start.ArgumentList.Add("--identity");
            start.ArgumentList.Add(identity);
        }
        if (impact) start.ArgumentList.Add("--confirm-impact");

        using var proc = Process.Start(start) ?? throw new IOException();
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancel);
        timeout.CancelAfter(TimeSpan.FromSeconds(15));
        var output = proc.StandardOutput.ReadToEndAsync(timeout.Token);
        var errors = proc.StandardError.ReadToEndAsync(timeout.Token);
        await proc.WaitForExitAsync(timeout.Token);
        await errors;
        return JsonSerializer.Deserialize<HostInfo>(await output, Json) ?? throw new IOException();
    }

    public void Forget()
    {
        Key = "";
        connectedIdentity = null;
    }

    public async Task<Snapshot> Read(HostInfo host, CancellationToken cancel)
    {
        if (host.Kind != "owned" || string.IsNullOrEmpty(host.Identity))
            throw new InvalidOperationException("无法核实服务进程。");
        if (host.Identity != connectedIdentity)
        {
            Forget();
            using var pairing = new HttpRequestMessage(HttpMethod.Post, "api/local-pairing");
            pairing.Headers.Add("Origin", Url.TrimEnd('/'));
            pairing.Headers.Add("X-Workbench", "local");
            using var resp = await http.SendAsync(pairing, cancel);
            resp.EnsureSuccessStatusCode();
            var pair = await resp.Content.ReadFromJsonAsync<Pairing>(Json, cancel);
            if (pair?.Key == null || pair.Key.Length < 8 || !System.Text.RegularExpressions.Regex.IsMatch(pair.Key, "^[A-Za-z0-9]+$"))
                throw new IOException();
            Key = pair.Key;
            connectedIdentity = host.Identity;
        }
        var status = await ReadJson<Snapshot>("api/status", cancel);
        if (status.Type != "status" || status.Version != 1 || status.Capacity <= 0)
            throw new IOException();
        return status;
    }

    private async Task<HttpResponseMessage> Get(string route, CancellationToken cancel, bool stream = false)
    {
        if (Key.Length == 0) throw new IOException();
        using var message = new HttpRequestMessage(HttpMethod.Get, route);
        message.Headers.Add("X-Scan-Key", Key);
        var response = await http.SendAsync(message, stream ? HttpCompletionOption.ResponseHeadersRead :
                                             HttpCompletionOption.ResponseContentRead, cancel);
        if (!response.IsSuccessStatusCode)
        {
            if (response.StatusCode == HttpStatusCode.Unauthorized) Forget();
            response.Dispose();
            throw new HttpRequestException();
        }
        return response;
    }

    private async Task<T> ReadJson<T>(string route, CancellationToken cancel) where T : class
    {
        using var resp = await Get(route, cancel);
        return await resp.Content.ReadFromJsonAsync<T>(Json, cancel) ?? throw new IOException();
    }

    public Task<DeviceInfo> Desktop(CancellationToken cancel) => ReadJson<DeviceInfo>("api/desktop", cancel);

    // Use a short-lived, independent viewer. Never enqueue a setting in the reconnecting preview.
    public async Task<bool> SetQuality(HostInfo host, Snapshot expected, string preset, CancellationToken cancel)
    {
        if (host.Kind != "owned" || host.Identity != connectedIdentity || Key.Length == 0 ||
            !expected.HasQuality || expected.Source == "loading" || Preset.Find(preset) == null ||
            preset == expected.NextQuality) return false;
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancel);
        timeout.CancelAfter(TimeSpan.FromSeconds(6));
        var token = timeout.Token;
        using var socket = new ClientWebSocket();
        socket.Options.SetRequestHeader("X-Scan-Key", Key);
        await socket.ConnectAsync(new Uri($"ws://127.0.0.1:{Port}/ws/view"), http, token);
        byte[] buffer = new byte[65536];
        async Task<Snapshot> ReadStatus()
        {
            while (true)
            {
                int used = 0;
                ValueWebSocketReceiveResult chunk;
                do
                {
                    if (used == buffer.Length) throw new InvalidDataException();
                    chunk = await socket.ReceiveAsync(buffer.AsMemory(used), token);
                    if (chunk.MessageType == WebSocketMessageType.Close) throw new IOException();
                    // Discard JPEG chunks, including frames interleaved with the command response.
                    if (chunk.MessageType == WebSocketMessageType.Text) used += chunk.Count;
                } while (!chunk.EndOfMessage);
                if (chunk.MessageType == WebSocketMessageType.Binary) continue;
                var reply = JsonSerializer.Deserialize<Snapshot>(buffer.AsSpan(0, used), Json);
                if (reply is not { Type: "status", Version: 1, HasQuality: true }) throw new InvalidDataException();
                return reply;
            }
        }

        if (!(await ReadStatus()).SameChoice(expected)) return false;
        var message = JsonSerializer.SerializeToUtf8Bytes(new { type = "quality", preset });
        await socket.SendAsync(message.AsMemory(), WebSocketMessageType.Text, true, token);
        // A periodic status may already be in flight when we send the command.
        Snapshot result;
        do { result = await ReadStatus(); }
        while (result.NextQuality != preset && result.SameChoice(expected));
        await socket.CloseOutputAsync(WebSocketCloseStatus.NormalClosure, "", token);
        return result.NextQuality == preset;
    }

    public async Task<byte[]> Qr(CancellationToken cancel)
    {
        using var resp = await Get("api/install-qr", cancel);
        if (resp.Content.Headers.ContentType?.MediaType != "image/png") throw new IOException();
        return await resp.Content.ReadAsByteArrayAsync(cancel);
    }

    public async Task Export(string path, CancellationToken cancel)
    {
        // Do not replace a previous export if download or writing fails.
        string temp = path + "." + Guid.NewGuid().ToString("N") + ".part";
        try
        {
            using var resp = await Get("api/model.ply", cancel, true);
            await using (var output = new FileStream(temp, FileMode.CreateNew, FileAccess.Write,
                             FileShare.None, 131072, true))
            {
                await resp.Content.CopyToAsync(output, cancel);
                if (output.Length == 0 || (resp.Content.Headers.ContentLength is long expected &&
                    expected != output.Length)) throw new IOException();
            }
            File.Move(temp, path, true);
        }
        finally { if (File.Exists(temp)) File.Delete(temp); }
    }

    public void Dispose() { Forget(); http.Dispose(); }
}
