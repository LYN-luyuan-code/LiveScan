## 3.7 Windows 桌面控制台

桌面只管理已核对进程、启动目录和端口的本机实例。8765 和 8766 可分别用于常规及并行扫描。USB 和 RTMP 继续使用 3.6 的本机接口。采集操作与会清图的选项只在用户点击后发送，断线不重发。球形选区的中心属于当前预览连接，设置半径时复用该连接。桌面不占用手机扫描通道。

桌面启动的后端以本机事件代码输出诊断，日志不经过手机协议或远端 HTTP 服务。退出界面保留采集服务。本次未变更 RGS3、控制 v1 或原有能力字段。

## 3.6 电脑端本机输入

仅本机工作台或 Windows 桌面控制台发起 `POST /api/pc-input`，须有配对请求头、回环 Host、同源 Origin 和 `X-Workbench: local`。请求为 JSON，不向手机开放管理。控制 v1、RGS3 布局和 `scanner` 的手机连接含义不变。`source` 新增 usb、rtmp，`pc_controls=1` 表示可选本机管理，`pc_input` 包含 id、kind、phase、size、dropped、message。kind 为 usb、listen 或 pull。phase 为 idle、waiting、running、paused、stopping、stopped 或 error。状态不回显流地址和图像。

- `action=devices` 枚举 DirectShow 视频设备、FFmpeg 可用性与本机可选接收地址，不打开摄像头。
- `action=start` 仅接受空图且手机断开的服务。kind 为 usb 时传枚举返回的 device 编号，listen 时传 host 和 port，pull 时传 url。可选 fov 为水平视场角（度，默认 65），fps 为每秒采样上限（默认 10）。输入进入 RGS3 视觉链路，时间取电脑收到完整帧的单调纳秒数。假设方形像素、中心主点，焦距为图像宽度除以两倍半视场角的正切。
- `action=preview` 仅取当前最新一张 JPEG，无图返回 204。pause 停止入图但保留流和本机预览。resume 继续当前输入。stop 关闭采集，保留地图并按原规则启动精修。clear 要求 `confirm=true`，只清除已停止的电脑输入。清除已完成的模拟场景还须传 `demo=true`，不接受手机地图。这些操作都要带当前 id，过期操作无效。手机和电脑输入不共用地图，重新选源前须人工保存并清图。

## 3.5 · 同步前摄和加速度

两个通道的 status 均须支持 RGS3。各自在两通道协商整数 `rig_controls=1`（前后摄）和 `imu_controls=1`（加速度）。缺少某项时省去对应内容。没有任何扩展时沿用单后摄及 3.1 gravity。控制版本仍为 1。

`/ws/scan` 扫描中可在一个后摄 RGS3 前紧邻发送一条 JSON 文本。示意中省略了前摄实际 Base64 数据。

~~~json
{"type":"capture","seq":24,"time_ns":2000000000,"pair":7,"front":"<Base64>","accel":[0,-9.81,0],"imu_time_ns":1998000000,"up":[0,-1,0]}
~~~

- `seq` 和 `time_ns` 必须等于同连接下一帧后摄的无符号序号和纳秒时间。中间任何消息、错误或断开均使上条附加信息失效。只对后摄发一个 ACK。可选 `up` 完全沿用 gravity 的协商和一次性语义。
- `pair` 为 1 至 2⁶³−1 的临时双摄流编号，重开或旋转后更新。无同步图像时仅带编号。可选 `front` 为标准 Base64 编码的完整 RGS3，解码后最多 1 MiB，宽高各不超过 1920 像素，内含前摄独立内参及 JPEG，序号相同。两路使用 REALTIME 时钟，时间差绝对值最多 20 ms，前摄时间严格递增。拒绝错误或重复的辅助图像，不影响后摄。停扫、暂停、重连、换组、重置后重新标定。
- `accel` 为 Android 加速度计的稳定窗口均值，含重力，单位 m/s²，模长 9.35 至 10.25。坐标同后摄 `up`。窗口中心 `imu_time_ns` 必须与后摄相差不超过 50 ms。只在有效视觉解上做有界倾角校正。可单独用于单后摄。
- 新 ACK / 状态字段 `front_state` 取 off、sync、calibrating、hold、fused，分别表示关闭、等同步、等待共同视野标定、本帧前摄未融合、前摄已融合。`front_samples` 为该帧入图的前摄样本数，`front_frames` 为本地图已融合的前摄帧数，`front_skew_ms` 为本对前减后时间差或 null，`imu_state` 为 off、hold、active，`imu_correction_deg` 为本帧连续倾角修正量（度）。`level_source` 增加 accel，表示用加速度计初始化。`map_matches` 包括两路稳定表面关联数，`frames` 和 `integrated` 仍按主帧计数。

# 服务接口 v1
电脑本机网页可用 POST /api/local-pairing 初始化工作台。只接受来自回环地址的同源请求，Host 和 Origin 须匹配本机 127.0.0.1 或 localhost 与实际监听端口，且要求 X-Workbench: local。响应禁止缓存。局域网客户端仍使用原配对流程。RGS1 未变更。
PC 监听 TCP 8765。GET /health 公开。其他数据接口及两条 WebSocket 握手都用 X-Scan-Key 请求头（网页 WS 可用 ?key=），值为根目录 .scan-key 去空白，默认 10 位小写十六进制。401 检查配对码，409 采集端占用。明文仅限可信局域网。请勿记录密钥。
- ws://IP:8765/ws/scan 单一上传连接。连接即返回 status 文本，客户端先发 {"type":"start"} 再发二进制帧。控制命令均为 JSON 文本 type=start（开始/继续）、pause、stop（保留模型）、reset（清空并回到 idle，需再 start）。掉线保留地图并暂停，同一 AR 世界重连发 start，新 AR 会话要先 reset，避免混入不同坐标。控制响应 status。每帧回复 {"type":"ack","seq":1,"points":100,"process_ms":12.5,"mode":"raw"}，客户端用 seq 和本地发送时钟算 RTT。建议最多 1–2 帧在途，拥塞丢旧帧。错误 {"type":"error","message":"..."} 也要释放在途计数。
- ws://IP:8765/ws/view 独立查看连接。服务端在数据或视角变化时推送单条二进制 JPEG（960×640，无额外头），约每 500ms 另发 status 文本。发 {"type":"view","yaw":0,"pitch":0,"zoom":1.4} 指定绝对视角，角度为度，pitch -89..89，zoom 0.2..6。每个连接独立，手机接收 JPEG、显示和发送手势即可。没有客户端渲染负担。
- GET /api/status 和 status 消息示例 {"type":"status","version":1,"state":"scanning","source":"phone","mode":"depth","scanner":true,"viewers":2,"frames":42,"points":34000,"fps":12.3,"process_ms":16.2,"rss_mb":154.1,"gpu":"...","revision":43}。state 为 idle/scanning/paused/stopped，source 为 none/loading/demo/phone，mode 为 none/rgb/depth/raw。兼容忽略额外字段。
- POST /api/demo 仅无采集端且无手机地图时载入模拟帧。网页入口 /，可用 /#key=配对码。
网页另用 GET /api/model.ply 下载当前高斯 PLY、/api/desktop 获取本机服务地址、/api/install-qr 获取 APK 下载二维码。GET /api/apk 通过单独下载令牌或原配对头访问，仅分发构建出的 APK，不含采集数据。

## v2 数据扩展，控制仍为 v1
status 另含 frame_versions:[1,2]、capacity、features（当前帧特征数）、matches（同 ID 匹配数）、alignment（none/anchor/features/legacy/hold）、integrated（已融合深度帧数）、rejected（累计拒融帧数）、reason（短说明）、mode 新增 hybrid。ack 新增 alignment、reason、matches。hold 表示存在配准问题，本帧不入图。错误沿用 error。不同锚点需先 reset。
points 为当前范围高斯总数，preview_points 为预览实际抽样数，samples 为最近一帧过滤后送入融合的样本数，均为整数。voxel_mm 是当前体素边长毫米，native_fusion 为布尔型。frame_version 表示实际数据帧版本。focal_px 与 depth_focal_px 各为两个浮点数 [fx,fy]，depth_age_ms 为绝对深度时间差毫秒，residual_mm 是本次特征配准内点的残差中位数毫米，缺少测量时为 null。depth_checks 为可核验光轴距离的特征数，depth_scale 为无量纲深度修正比例，filtered 为当帧采样中排除的无效、超范围及未通过空间检验的样本数。可选字段在无帧或未执行对应步骤时可缺省。
view 命令可加 "camera":"follow"（默认第三人称跟随）或 "camera":"orbit"（自由视角），均为每连接独立。跟随时 yaw、pitch 为相对角度偏移度数，默认 0，zoom 默认 1.4。JPEG 仍 960×640。1.3 版请使用下方的选点和复位方式。

## 1.3 视角控制（A 已确认，2026-12-12）

status 增加 view_controls:2，仅在该能力存在时发送下面的可选参数。RGS2 和控制握手不变。各端各自持有相机状态，不共享选点或手势。跟随模式 camera="follow" 将设备位置与水平朝向作为基准，默认 yaw=0、pitch=0、zoom=1.4。自由模式仍传 camera="orbit"，首次进入自动取全景中心，之后即使增加地图点数也不自动移动中心或改变尺度。切换到跟随后再返回自由视角保留该连接上次的自由中心，客户端应记住相应角度与缩放。断开连接后自由中心恢复自动取景。

每条消息仍为 {"type":"view","camera":"orbit","yaw":0,"pitch":0,"zoom":1.4}，角度和 zoom 为绝对值。以下可选字段只对自由模式生效，仅发送一次，禁止重放。坐标基于 FIT_CENTER 后 960×640 实际模型画面，不含黑边。左上 (0,0)，右下 (1,1)。
- "pan":[dx,dy] 拖动增量，分别除以实际图宽、高。正值让内容向右、下跟手移动，范围各 ±2。可累积多次增量，成功发送即清除。
- "focus":[u,v] 将选择的可见表面设置为旋转中心并移至画面中心，点空处保持。仅在当前处于自由模式时双击模型触发。
- "cursor":[u,v] 缩放时保持该位置所在的中心深度平面上的点不动，可与 pan 同发，使用上一次双指中心或当前滚轮位置。先缩放后平移。
- "fit":true 复位，重新按全图选中心和尺度。客户端同时发 yaw=0、pitch=0、zoom=1.4。跟随复位只需恢复三个绝对值。

单指或鼠标左键旋转，手指屏幕增量为新减旧，yaw 减 dx × 180 / 画面宽，pitch 加 dy × 180 / 画面宽，俯仰限 ±89°。双指平移同时捏合缩放，鼠标右键或中键拖动平移，滚轮缩放。跟随模式不改变世界坐标。旧服务仍接受原始 view。

## 1.4 建图过滤（A 已确认，2026-12-12）

RGS1 / RGS2 与 view 指令保持原样。status 新增 filter_controls 整数，等于 1 表示可从已配对的 /ws/view 通道设置。电脑和手机共享当前地图的建图过滤设置，视角及自由中心仍相互独立。操作只发送一次，重连按服务端状态显示，禁止自动重放。只对已连接的受信任客户端开放。
- {"type":"filter","far_m":1.5} 设定后续入图的最大光轴深度（米），可选数值 1.5 / 3 / 5 / 8，初始 5。改变距离不删除旧点。重置地图保留距离，重启服务恢复默认。适合在扫描前选择。
- {"type":"filter","radius_m":0.5} 自由视角中，锁定当前旋转中心附近的球形区域，半径米可选数值 0.25 / 0.5 / 1 / 2。建议先双击目标表面选中心。缩小/放大重新以当前自由视角中心设定。点数为零、非自由模式或缺少中心时不允许新锁定。旧图选区外的点隐藏，后续只采集区内点，预览和默认 PLY 导出都只包含区内点。{"type":"filter","radius_m":0} 在任意视角恢复全图，已入图的旧点可恢复，锁定期间未采集的部分需补扫。重置地图或替换模拟图时清除锁定。每条只发送一个设置。
- 成功后 /ws/view 回复 status，另有周期状态通知其他端。失败仅在 /ws/view 返回 {"type":"error","message":"简短原因"}。status 的 far_m 和 radius_m 为上述当前数值，radius_m=0 表示全图。points 为当前范围内的点数，map_points 为存储总点数。preview_points 为当前预览抽样点数。新增 merged（本帧关联到已有表面的样本数）、filtered（本帧滤除数）、removed（累计清除的冲突点数）和 pending（尚待确认样本数），均为非负整数。不需要发送新的采集字段。
- status 中 gpu_filter、gpu_order、native_fusion 和 ai 均为布尔值，分别表示 GPU 观测过滤、GPU 可见性与排序、原生体素融合及 CUDA 辅助是否启用。filled 表示本帧 AI 候选补洞像素数，仍需经过深度过滤。merged 是 samples 中匹配到已有表面的部分。removed 在重置时归零。时间戳相同或倒退的深度不重复参与融合或清理。

## 1.4.1 电脑配对诊断

仅扩展已配对网页的 HTTP 接口。GET /api/install-qr?mode=health 返回指向局域网 /health 的二维码，不含配对码或下载令牌。默认仍返回 APK 下载码。GET /api/desktop 新增 link 字段，含 probe_s、app_s（最近两分钟内局域网设备访问健康检查、APP 握手事件距今的整数秒，未收到为 null），event 可为 none、online、closed、unauthorized、busy、full、forbidden 或 failed。仅在内存保留时间与结果，不记录设备地址、请求内容或配对码。实时连接以 status.scanner 为准。RGS1、RGS2 与两条 WebSocket 消息格式均不变。

## 单面实时预览

status 增加可选布尔字段 observed_sides。值为 true 时，服务端仅绘制与采集方向相符的面，手机与浏览器继续接收 960×640 JPEG，无需客户端指令。两个查看端独立按当前视角计算可见性。preview_points 是方向剔除前的快照样本数，points 和 map_points 不随转动视角变化。默认 PLY 保留选定范围的所有点，方向记录只保留在内存中。旧客户端可以忽略新增字段。

## 1.5 建图模式与复扫（以下时间窗口仅适用于 1.5 旧服务，现行规则见 1.6）

status 可选字段 live_controls=1（整数）和 live_mode（布尔值）。默认 false 正常建图。配对的 /ws/view 发送 {"type":"live","enabled":true} 进入实时模式，发送 {"type":"live","enabled":false} 恢复正常建图。成功立即回复 status，其他查看端按周期同步，失败返回 error。重复同一值不清图，禁止自动重发和重连重放。旧服务无 live_controls 时不显示开关。

两端共享同一个模式。手动开启会清空当前地图和选区，未导出的点不能恢复，客户端在开启前明确提示并由用户确认。实时模式只保留最近约一秒的有效深度，自动淘汰旧点，停止或暂停时保留最后画面。关闭后以当前有效点为起点继续累积，已淘汰的点不恢复。开关不改变扫描启停状态、锚点或采集距离。重置保留模式，重启服务默认正常。RGS1、RGS2 不变。

status.gpu_clean 布尔值表示是否启用全图复扫检查。removed 是复扫确认清除的累计点数，expired 是实时模式累计淘汰的旧点数。两者分别统计，切换后重计。capacity 为当前模式容量。

实时模式按包头偏移 24 的深度时间戳（uint64 纳秒）逐体素记录最后融合时间。新有效深度到达时淘汰年龄 ≥ 1,000,000,000 ns 的点，容量 180,000，溢出优先淘汰最早一批，体素 8 mm。淘汰范围覆盖全图，包含选区外的旧点。重复深度、全零深度、仅 RGB 和拒融帧不驱动过期。间隔满一秒后可以从同一锚点重新建立局部参考，仍校验时间、锚点 ID、内参和深度。正常模式 capacity=2000000。PLY 始终导出当前模式下保留的选区点。

## 1.6 跟随手机的实时半径（取代按时过期，最新档位、默认值与容量策略见 1.8）

保留 live_controls=1、live_mode 和已有开关消息。新服务在 status 中增加 live_radius_controls=1（整数）、live_radius_m（数值，米）。配对后 /ws/view 可单独发送 {"type":"live_radius","radius_m":3}。仅接受数字 1、1.5、2、3、5、8。默认 3 米，重置地图、切换模式时保留，重启服务恢复默认。成功立即返回 status，其他端周期同步，失败返回 error。不可自动重发。无此能力的旧服务保留 1.5 行为和文案。

实时模式以最近通过校验的手机相机三维位置为球心，不随预览镜头转动而改变。扫描时只保留半径内的点，超出距离会删除，静止不会因时间过期。缩小半径在下一帧有效深度时清除超出部分，扩大不会恢复已经删除的点。暂停和停止保留画面。容量仍为 180000，满时优先淘汰较远点。expired 统计距离及容量淘汰。可在正常模式预设实时半径，正常扫描不受影响。采集距离 far_m 和自由视角选区 radius_m 仍独立生效，不要混为同一字段。RGS1、RGS2 不变。

## Android 1.7 本地历史设备

沿用 /ws/scan 和 /ws/view，未新增服务端字段或端点。手机仅在同一次显式连接的两个通道均收到有效 status 后记录一次成功。自动重连、重复 status、单通道在线和失败的连接不重复写历史。电脑只接收原有的鉴权请求，历史列表、别名和删除操作留在手机上。删除本机历史不撤销电脑的配对码。

## 1.8 跟随拖动与实时范围（A 确认，2026-12-12）

RGS1、RGS2、控制 version=1 及原有指令不变。新客户端在 view_controls=2 下跟随时也允许单指或鼠标左键旋转，发送 camera="follow" 的绝对偏移，yaw 减 dx × 180 / 实际图宽，pitch 加 dy × 180 / 实际图宽，单位度。客户端跟随 pitch 限 −14 至 60，水平可连续绕转。双指或滚轮缩放，无 pan、focus、fit、cursor。松手保留相对角度，随设备移动和转向。两种视角各记自己的角度与缩放，「复位」只恢复当前视角。自由模式沿用 1.3。

实时模式继续使用 live_radius_controls=1，扩展 /ws/view 和 /api/status 共享的 status。以下新字段仅用于 1.8，旧客户端可忽略。

- live_radius_options_m 为可选 JSON 数值数组，单位米，新服务给出 [1,1.5,2,3,5,8,12,16]，live_radius_m 默认 5。缺少数组时按 1.6 旧六档，实际值始终以服务端为准。仅通过原 live_radius 指令提交已支持的数值。调小仍须确认，下一帧有效深度才裁剪。重连不重放。
- live_reach_m 为可选数值，单位米，表示最近一次有效深度处理后，校正的手机光心到当前全部已保留点的最大三维距离。正常模式、空图或没有有效值时为 null。缩小但未采到新深度时保留上次实测值，可能暂大于新设置。只读，与预览角度、抽样、选区无关。
- far_m 仍是独立的单帧光轴采集上限，最大 8 米，默认 5 米。12 和 16 米用于走动时保留先前扫到的表面。扩半径不能产生未采到的点。1.8 实时容量为 320000 点，满后按体素键做稳定抽样，以 40% 的容量维持全域覆盖，剩余容量优先留给近景。实际容量以 status.capacity 为准。

## Windows 桌面控制台 1.9
桌面程序先核对本机监听进程，之后使用回环地址的 POST /api/local-pairing 及已鉴权的 GET /api/status、/api/desktop、/api/install-qr 和 /api/model.ply。用户点开实时预览后才创建 /ws/view，手势沿用 1.8。桌面不占用 /ws/scan。启动和停止仅为本地进程操作，未增加网络管理端点。

## 2.0 重建精度（A 确认，2026-12-12）

控制 version=1，RGS1、RGS2 和已有设置保持兼容。配对后的 /ws/view 增加一条手动命令 {"type":"quality","preset":"high"}，仅接受这两个字段。status 含 quality_controls=1（整数）才允许设置，旧服务隐藏入口。quality（字符串）是当前地图档位，next_quality（字符串）是用户设定档位，二者相同表示无待应用项。voxel_mm 仍是当前体素实际边长，单位毫米，满图压实后可变大。档位是初始分辨率和融合策略，不能代表实物测距误差。

|preset 字符串|显示名称|初始体素边长|正常 / 实时 capacity（点）|每帧入图采样上限|
|---|---|---|---|---|
|fast|流畅|12 mm|2000000 / 240000|38400|
|balanced|均衡（服务启动默认）|8 mm|2000000 / 320000|76800|
|high|高清|5 mm|3000000 / 360000|115200|
|ultra|精细|3 mm|4000000 / 400000|153600|

实际点数受有效深度、视角、空间占用及保留范围限制。精细档启动时最多 5 个有效深度帧用于预热，时间跨度达到 450 ms 即可入图。重获追踪或深度分辨率变化时重建历史。预热帧正常返回 ACK，不计入 integrated。桌面控制台 2.0 手动提交档位时会短暂开启独立回环 /ws/view，即使模型预览关闭也可操作。

地图和档位在各端共享。命令成功立即回复 status，其他端按周期同步。错误返回 error。选档只发送一次，失败、超时或重连不重放。全图为空时立即应用，判断用 map_points，包含选区外的点。已有点时只设为预设，不触发清图、重采样或中断扫描。下次用户手动重置、确认清图开启实时模式或另建空图时应用，关闭实时模式保留当前图与预设。选回当前档可取消预设。模拟图加载期间拒绝变更。重启服务恢复默认值。

## 3.0 · 纯视觉
status.version=1，frame_versions=[1,2,3] 表示支持 RGS3。模型不可用时不公布 3，新手机必须协商到 3，禁止回退。上传控制与查看端不变。ACK 和状态含 mode=vision、frame_version=3、alignment=vision 或 hold、reason 为空或 dark/texture/motion/lost（光线不足、纹理不足、运动过快、定位丢失）。hold 保持上次地图，仍确认帧。单目深度与位置为估计值，半径、采集上限、体素边长和导出尺度也为估计值。不得用估计深度执行实测复扫删除。实时保留范围按估计光心执行，重定位失败时不清图。旧格式仅兼容原客户端和测试，切换输入需要手动重置。

## 3.1 · 可选重力参考
当上传通道 status.gravity_controls 为整数 1 时，客户端可在 RGS3 二进制消息前紧邻发送 JSON {"type":"gravity","seq":1,"time_ns":4500000000,"up":[0,-1,0]}。seq 为 uint32，time_ns 为非零 uint64 图像时间戳，up 是最终 JPEG 的 OpenCV 相机坐标（右、下、前）中指向世界上方的单位向量。三元有限值且范数在 0.95 到 1.05 之间。只匹配下一条 RGS3 的序号与时间戳，无独立 ACK。其他消息、错误、断线、重置均清除暂存。无效、未协商或不匹配使用普通 RGS3。服务器仅在首个成功的视觉帧将向上方向对准地图 Y，已建图永远不因新参考旋转。控制 v1、RGS3 二进制保持冻结。

ACK/status 的可选 level_source 为 gravity（初始重力校平）或 camera（以首帧相机坐标为准），客户端缺字段时显示普通视觉定位。

## 3.2 · 视觉定位诊断
RGS3、gravity_controls 和控制 v1 不变。ACK/status 可选 feature_engine= xfeat 或 orb，ai_matches 为本帧参与联合位姿估计或重定位的 XFeat 匹配数量，coview_matches 为其中独立关键帧匹配数量，revisit_matches 为重定位匹配数，map_matches 为将新样本关联至已有稳定地图表面的数目。仅统计，不代表独立点数或真实测距误差。

## 3.3 · 重访与深度诊断
RGS3 和现有控制字段保持原定义。status/ACK 可选 depth_model 为 metric3d-v2 或 depth-anything-v2。depth_partial=true 表示该帧仅接受局部重投影支持的区域。motion_matches 统计采用短时运动预测送入几何检验后获得的匹配数。loop_moved 与 loop_merged 是本帧修正和重合后合并的旧点数，loop_events 和 loop_merged_total 为本图累计计数。体素合并与 removed、expired 分开统计。

## 3.4 · 停止后生成纹理网格
RGS3 字节、控制 v1 和手势冻结。普通累积均衡、高清和精细档，已接收至少三个不同视角且支持 OpenGL 4.3 时，手机手动 stop 触发后台优化，不要求安卓增加指令。只对本图已经通过几何校验的历史视角创建独立展示结果。重置、恢复扫描或更换地图使任务失效。锁定区域后停止只生成球内纹理网格，锁定期间未采集的区域不会补出。精修完成后更改选区会回到原高斯预览。实时模式、流畅档继续显示高斯。估计深度不得用于射线清除。GET /api/model.glb 沿用配对认证，纹理结果就绪才返回 model/gltf-binary，其他情况 409。旧的 model.ply 仍导出原始融合高斯。
status 可选 surface_state 为 off、collecting、refining、ready、insufficient 或 failed，surface_views、surface_triangles、surface_loops 分别为缓存视角数、结果三角面数及非相邻约束数，surface_mm 为实际表面网格步长（毫米），surface_seconds 为处理耗时（秒）。这些数值都不表示测量精度。两路查看继续用 JPEG，兼容 3.1 APK。
