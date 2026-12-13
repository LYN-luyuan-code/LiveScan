# v1 坐标

1.6 实时半径在校正后的地图坐标系中计算。令相机中心为 C，地图点为 P，单位米。保留 dot(P−C, P−C) ≤ r² 的点。C 取通过追踪校验的有效深度帧的实际相机位置，与跟随相机、屏幕拖动中心及双击选区无关。原有 far_m 仍按光轴深度计算。
取 ARCore Camera.getPose()，不用 displayOrientedPose。右手世界，Y 朝上，局部相机 +X 右、+Y 上、-Z 前。相机位置为世界坐标米，四元数 xyzw。深度像素 (u,v) 左上原点，右下递增，z=depth_mm/1000。x=(u-cxd)/fxd，y=(v-cyd)/fyd。世界点 R(q)·(xz,-yz,-z)+t。取色像素 (fxr·x+cxr, fyr·y+cyr)。
RGB 内参取 imageIntrinsics 并随 JPEG 缩放。深度与 CPU 图要按实际裁剪配准，可用 Frame.transformCoordinates2d 对 IMAGE_PIXELS 与 TEXTURE_NORMALIZED 映射估计深度主点和焦距，核对方向；仅全视场相同时直接按尺寸缩放。若两个坐标轴交换或反向，客户端先统一栅格方向。断追踪暂停上传，重新创建 Session 后不可直接合并旧世界。
参考 [ARCore Frame](https://developers.google.com/ar/reference/java/com/google/ar/core/Frame) 和 [深度坐标转换](https://developers.google.com/ar/develop/java/depth/developer-guide)。

## RGS2 坐标
A 为当前帧的固定 Anchor 局部到 ARCore 世界刚体变换，C 为物理相机到该世界。Windows 先用 A 的逆变换得到锚点系相机 A⁻¹C 和特征点 A⁻¹P，再由同 ID 特征估计小幅刚体校正。融合点、跟随相机与路径统一在该坐标系。相机位置、锚点和点云都要从同一次 Session.update 取值。参考 [PointCloud](https://developers.google.com/ar/reference/java/com/google/ar/core/PointCloud) 和 [Anchor](https://developers.google.com/ar/develop/anchors)。

## 1.4 距离与球形范围

far_m 比较相机空间 −Z 的米值。radius_m 比较锚点系三维点与锁定球心的欧氏距离，边界包含在内。球心取设定半径时该查看端自由视角的旋转中心，单位米。切换镜头、跟随移动或拖动平移不会移动已锁定球心。所有历史观测都用各自校正后的相机位姿与深度内参重投影，跟随箭头和屏幕中心标记不进入选区。

## 观测方向和预览

观测方向为从融合点指向采集相机光心的单位向量。每个体素另存首个方向和与它夹角最大的方向，分别以八面体编码放在一个 uint32 的低、高 16 位，零表示缺失。该信息独立于 11 个浮点数的点记录，不发送给客户端。

查看方向从当前点指向虚拟眼点 center + back × distance。预览同时检查有向法线和采集视线，80° 至 90° 平滑淡出。缺法线时参考已记录的观测方向，两者都缺失时隐藏。对两个观测方向相隔超过 120° 且明确分布在表面两侧的薄片，允许双面显示。自由选点使用相同的可见性与透明度。

## 1.8
跟随偏移只改变虚拟镜头。yaw 相对设备水平朝向，pitch 相对跟随俯角。设备位置、方向标、实时球心及已锁定的选区不随手势偏转。live_reach_m 是对当前存储全图取 max ‖P−C‖，其中 C 和 1.6 的裁剪光心相同，更新依据相同。它表示留存最远点，不代表半径内处处有数据。

## 2.0 重建精度
不同体素边长均为锚点坐标系内的米制网格。切换预设不转换、放大或清空原地图。初始边长在界面显示为毫米，换算为米再融合。重投影使用各自的深度内参和校正位姿，复扫证据只取设备测得的深度。

设 P 将世界齐次坐标映射到 (uZ, vZ, Z, 1)，Z 是米制光轴深度。列向量下从当前帧映射至旧帧为 T = P旧 × inverse(P当前)。令 r = T × (u,v,1,0)，q = rZ + T 的平移列。取旧帧像素 roundEven(q.xy / q.z)，按 (Z旧 − q.z) / r.z 求当前光轴上的残差。CPU 使用转置后的行向量实现。只采用最近 800 ms、光心相距不超过 0.4 m、光轴点积至少 0.9 的重叠观测。过滤画面范围外、遮挡、低可信和深度突变样本。不会用历史深度填补当前没有观测的像素。
