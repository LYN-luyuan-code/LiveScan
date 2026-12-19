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
internal sealed record LinkStatus(int? ProbeS, int? AppS, string Event);
internal sealed record DeviceInfo(string? Address, bool Apk, LinkStatus? Link = null);
internal sealed record CaptureState(long Id, string Kind, string Phase, int[]? Size, int Dropped, string Message)
{
    public bool Active => Phase is "waiting" or "running" or "paused" or "stopping";
}
internal sealed record CaptureDevices(bool Ffmpeg, string[] Devices, string[] Hosts);
internal sealed record Pairing(string Key);
internal sealed record Snapshot(string State, string Source, bool Scanner, int Viewers, int Frames,
    int Points, int MapPoints, int Capacity, double Fps, double ProcessMs, string Mode, string Gpu,
    bool Ai, bool LiveMode, double LiveRadiusM, double? LiveReachM, double FarM, double RadiusM,
    int Integrated, int Rejected, string Alignment, string? Reason, double RssMb, int Version,
    string Type, bool GpuFilter, bool GpuOrder, int QualityControls, string? Quality,
    string? NextQuality, double VoxelMm, string? LevelSource, string? SurfaceState = null,
    int SurfaceViews = 0, int SurfaceTriangles = 0, double SurfaceSeconds = 0,
    string? FrontState = null, int FrontFrames = 0, string? ImuState = null, int PcControls = 0,
    CaptureState? PcInput = null, int[]? FrameVersions = null, int FilterControls = 0,
    int LiveControls = 0, int LiveRadiusControls = 0, double[]? LiveRadiusOptionsM = null,
    int Matches = 0, int Features = 0, double[]? FocalPx = null, int Samples = 0,
    int Merged = 0, int Filtered = 0, int Pending = 0, int PreviewPoints = 0,
    int AiMatches = 0, int CoviewMatches = 0, int MapMatches = 0, int LoopEvents = 0,
    int LoopMergedTotal = 0, int Removed = 0, int Expired = 0,
    bool DepthPartial = false, bool GpuClean = false, bool NativeFusion = false,
    bool ObservedSides = false, string? FeatureEngine = null, string? DepthModel = null,
    double? FrontSkewMs = null, double? ImuCorrectionDeg = null, int RigControls = 0, int ImuControls = 0,
    double SurfaceMm = 0, int SurfaceLoops = 0)
{
    public bool FromPc => Source is "usb" or "rtmp";
    public bool Impact => FromPc || Scanner || MapPoints > 0 || State == "scanning" || Source == "loading";
    public bool HasQuality => QualityControls == 1 && VoxelMm > 0 &&
        Preset.Find(Quality) != null && Preset.Find(NextQuality) != null;

    // A new map or another viewer changing the preset can change the meaning of a click.
    public bool SameChoice(Snapshot previous) => HasQuality && Source != "loading" &&
        Quality == previous.Quality && NextQuality == previous.NextQuality &&
        (MapPoints > 0) == (previous.MapPoints > 0);
}

internal sealed partial class ServiceClient : IDisposable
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
    public bool HasRuntime => File.Exists(python);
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
            return new("setup", "", 0, "首次使用，请打开「环境」安装依赖和模型。", false);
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
        string answer = await output;
        if (verb == "probe" && proc.ExitCode != 0 && string.IsNullOrWhiteSpace(answer))
            return new("setup", "", 0, "本机依赖未就绪，请在环境页检查或修复。", false);
        return JsonSerializer.Deserialize<HostInfo>(answer, Json) ?? throw new IOException();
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
        return await SendSetting(host, new { type = "quality", preset },
            s => s.SameChoice(expected), s => s.NextQuality == preset, cancel);
    }

    public async Task<bool> SendSetting(HostInfo host, object command, Func<Snapshot, bool> current,
        Func<Snapshot, bool> applied, CancellationToken cancel)
    {
        if (host.Kind != "owned" || host.Identity != connectedIdentity || Key.Length == 0) return false;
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
                if (reply is not { Type: "status", Version: 1 }) throw new InvalidDataException();
                return reply;
            }
        }

        if (!current(await ReadStatus())) return false;
        var message = JsonSerializer.SerializeToUtf8Bytes(command);
        await socket.SendAsync(message.AsMemory(), WebSocketMessageType.Text, true, token);
        // A periodic status may already be in flight when we send the command.
        Snapshot result;
        do { result = await ReadStatus(); }
        while (!applied(result) && current(result));
        await socket.CloseOutputAsync(WebSocketCloseStatus.NormalClosure, "", token);
        return applied(result);
    }

    public async Task<byte[]> Qr(CancellationToken cancel, bool health = false)
    {
        using var resp = await Get(health ? "api/install-qr?mode=health" : "api/install-qr", cancel);
        if (resp.Content.Headers.ContentType?.MediaType != "image/png") throw new IOException();
        return await resp.Content.ReadAsByteArrayAsync(cancel);
    }

    public async Task Export(string path, CancellationToken cancel)
    {
        // Do not replace a previous export if download or writing fails.
        string temp = path + "." + Guid.NewGuid().ToString("N") + ".part";
        try
        {
            bool textured = Path.GetExtension(path).Equals(".glb", StringComparison.OrdinalIgnoreCase);
            using var resp = await Get(textured ? "api/model.glb" : "api/model.ply", cancel, true);
            if (textured && resp.Content.Headers.ContentType?.MediaType != "model/gltf-binary")
                throw new IOException();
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
