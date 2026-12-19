## 3.5 并发相机与加速度扩展

v1 控制与 RGS1、RGS2、RGS3 二进制布局均冻结。可选能力仅附着在 RGS3 上。两通道同时确认 `frame_versions` 含 3 和对应的整数标志后，采集通道可先发一个 `capture` 文本，再发一个后摄 RGS3。详见 [API](API.md) 和 [坐标约定](COORDINATES.md)。前摄只能嵌入文本，绝不作为独立二进制帧发送，保证丢失附加信息也不会串镜头。

# RGS1 · v1（冻结）
可信 LAN，TCP 8765，WebSocket，无压缩扩展。所有数值小端，无 padding，图像方向为相机传感器原始 CPU 图，不旋转不镜像。每个二进制消息恰好一帧，最大 12 MiB。Python struct 为 <4sI3Q4I15f4I，固定 124 字节头。uint 为无符号，f32 为 IEEE754。
|字节偏移|类型|字段|
|---|---|---|
|0|4 ASCII|RGS1|
|4|uint32|seq，ACK 原样返回|
|8,16,24|3 uint64|pose、RGB、depth 时间戳，设备同一单调时间基准，ns。pose 递增，RGB 与 pose 差 ≤33ms，深度差 ≤50ms。无深度 dt=0|
|32,36,40,44|4 uint32|JPEG 宽高 w,h 和深度宽高 a,b，最多 4194304 / 1048576 像素，各边 ≤4096 / 2048|
|48,64|各 4 f32|RGB 内参和深度内参各 fx fy cx cy，像素|
|80|3 f32|相机世界位置 tx ty tz，米|
|92|4 f32|camera-to-world 单位四元数 qx qy qz qw|
|108,112,116|3 uint32|JPEG、depth、confidence 字节数|
|120|uint32|mode 0 仅 RGB，1 平滑深度，2 Raw + 置信度|
依次拼接 JPEG（3 通道彩色）、depth（连续行优先 uint16 光轴深度 mm，0 无效，2ab 字节）、confidence（连续 uint8，0..255，仅 mode 2，ab 字节）。卸掉行填充并处理 pixelStride。mode 0 时深度尺寸、内参、长度、置信度长度置零。只发送 TRACKING 帧。禁止把历史深度当作当前时间。若深度未就绪，可发 mode 0（不直接提供公制几何）。

## RGS2 · 扩展帧 v2（2026-12-12，已确认）

控制和回传仍用原 WebSocket JSON v1。status.version=1，新增 status.frame_versions=[1,2]。新 APP 在收到支持 2 的握手后发 RGS2，老客户端可继续用 RGS1。同一地图不能混用帧版本或锚点 ID。旧服务仅支持 RGS1，提示升级或按原协议兼容。
RGS2 的前 124 字节结构和 RGS1 相同，仅 magic 改成 ASCII RGS2。相机 pose 仍为**当前 ARCore 世界中的 Camera.getPose()**，保持真实的逐帧像素焦距和主点。要求 RGB 与 pose 差 ≤ 10ms，深度与 pose 差 ≤ 12ms，优先同时间戳，过期深度不配当前帧。depth 和 confidence 对应同一栅格。新增 mode=3 表示同一帧的稠密平滑深度和可靠 Raw 组合，长度同 mode 2。Raw confidence ≥160 且深度有效优先，以平滑深度补其他位置，补点置信度设为 110，无效为 0。仅平滑用 mode 1，仅 Raw 用 mode 2，无深度用 0。
固定头至字节 171（含），新增 48 字节小端 <QQ7fI。原 JPEG、depth、confidence 从 172 偏移开始。最后追加 N 个 20 字节特征记录。
|偏移|类型|字段|
|---|---|---|
|124|uint64|anchorId 非零，每次创建新锚点随机生成，重连不变|
|132|uint64|cloudTime，ARCore PointCloud 时间 ns，与 pose 差 ≤150ms，无特征时置 0|
|140|3 f32|本帧 anchor.pose.translation，世界米|
|152|4 f32|本帧 anchor.pose.rotationQuaternion，xyzw|
|168|uint32|N，0..1024|
|172+jl+dl+cl|N × <I4f|ARCore 点 ID 原 32 位、当前 ARCore 世界 xyz 米、confidence 0..1。ID 不能重复，仅高质量点，建议 ≥0.5|
仅相机和固定锚点均 TRACKING 时发 RGS2。锚点首次在相机位置用世界单位旋转创建，保持重力方向。第一次创建时保存 ID，扫描过程中绝不能逐帧重建，重置地图时释放并重建。追踪暂停时等待恢复，永久失效时提示重置。

1.8（2026-12-12）仅增加可选 JSON 状态信息 live_radius_options_m 与 live_reach_m，详见 API.md。二进制布局、时间戳、单位和握手版本不变。

2.0（2026-12-12）按 API.md 的 quality_controls=1 增加可协商的查看端 JSON 精度设置和状态，二进制、时间单位、标定、坐标系与控制握手版本保持不变。

## RGS3 · Camera2 纯视觉 v3（2026-12-19）
新手机仅发 RGS3，控制仍为 v1，RGS1、RGS2 冻结。TCP WebSocket 二进制一帧一消息，最大 12 MiB。小端无填充，Python struct <4sIQII4fI 共 44 字节。偏移 0 为 ASCII RGS3，4 为 uint32 序号，8 为 uint64 Camera2 图像单调时间戳 ns（非零，递增），16、20 为 uint32 宽高，24、28、32、36 为 float32 fx、fy、cx、cy（最终 JPEG 像素），40 为 uint32 JPEG 长度。44 起是等长的竖屏正向、不镜像 JPEG，推荐 480×640。每边 64 到 4096，最多 4194304 像素。fx、fy 在短边的 0.1 倍到 100000 之间，主点在图内。无位姿、四元数、锚点、深度或置信度载荷。

3.1 可选重力参考通过 API.md 的 gravity_controls=1 协商，单独 JSON 消息紧邻对应 RGS3，RGS1/2/3 字节完全不变。
