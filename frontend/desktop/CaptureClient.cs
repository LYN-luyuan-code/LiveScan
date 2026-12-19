using System;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Net.Http.Json;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;

namespace LiveScan.Desktop;

internal sealed partial class ServiceClient
{
    private async Task<HttpResponseMessage> LocalPost(HostInfo host, string route, object? body,
        CancellationToken cancel)
    {
        if (host.Kind != "owned" || host.Identity != connectedIdentity || Key.Length == 0)
            throw new InvalidOperationException("服务已变化，请重新确认。");
        using var request = new HttpRequestMessage(HttpMethod.Post, route);
        request.Headers.Add("Origin", Url.TrimEnd('/'));
        request.Headers.Add("X-Workbench", "local");
        request.Headers.Add("X-Scan-Key", Key);
        if (body != null) request.Content = JsonContent.Create(body);
        var result = await http.SendAsync(request, cancel);
        if (result.IsSuccessStatusCode) return result;
        result.Dispose();
        throw new InvalidOperationException(result.StatusCode switch
        {
            HttpStatusCode.BadRequest => "请核对设备、私网地址、端口或输入参数。",
            HttpStatusCode.Conflict => "输入或地图已变化，请核对手机连接、模型与采集状态。",
            _ => "服务未接受操作，请刷新本机连接。"
        });
    }

    public async Task<CaptureDevices> Devices(HostInfo host, CancellationToken cancel)
    {
        using var result = await LocalPost(host, "api/pc-input", new { action = "devices" }, cancel);
        return await result.Content.ReadFromJsonAsync<CaptureDevices>(Json, cancel) ?? throw new IOException();
    }

    public async Task<byte[]?> Preview(HostInfo host, long id, CancellationToken cancel)
    {
        using var result = await LocalPost(host, "api/pc-input", new { action = "preview", id }, cancel);
        if (result.StatusCode == HttpStatusCode.NoContent) return null;
        if (result.Content.Headers.ContentType?.MediaType != "image/jpeg" ||
            result.Content.Headers.ContentLength is not (> 0 and <= 2097152)) throw new IOException();
        return await result.Content.ReadAsByteArrayAsync(cancel);
    }

    public async Task<CaptureState?> Capture(HostInfo host, object? command, CancellationToken cancel)
    {
        using var result = await LocalPost(host, command == null ? "api/demo" : "api/pc-input",
                                           command, cancel);
        return command == null ? null : await result.Content.ReadFromJsonAsync<CaptureState>(Json, cancel);
    }
}
