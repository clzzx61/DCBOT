# iOS 虚拟定位 Roam Control 侧载教程

## 这是什么

Roam Control 是一款 iOS 虚拟定位工具。曾上架 App Store 一天后被苹果下架，开发者已在 GitHub 恢复官方免费 IPA 包，支持个人免费侧载。

实测特性：

- 全系统生效（微信、高德、各类 App 通用）
- 自带简体中文界面
- 支持定点定位、步行/骑行/驾车路线模拟
- 支持摇杆自由移动、GPX 轨迹导入

![Roam Control 效果展示](_assets/iOS虚拟定位RoamControl/01-01_effect_showcase.png)

> 图：开启 Roam Control 后，微信里的定位直接显示为英国曼彻斯特，用于验证全系统生效效果。

## 硬性前置条件（动手前先确认）

| 项 | 要求 |
|---|---|
| 系统 | iPhone 必须运行 **iOS 27 或更新版本**（实测机型：iPhone 14 Pro / iOS 27.2.1） |
| 电脑 | Windows 电脑，已安装 iTunes（**微软商店版即可**，用于提供苹果 USB 通信驱动） |
| 签名账号 | 任意免费 Apple ID（建议用小号） |

## 官方资源下载

**认准官方源，勿用第三方野包。**

- Roam Control 官方 IPA（v0.9.9 Build 105）：
  https://github.com/seanhowarthdev/Roam-Control/releases/tag/v0.9.9
- SHA-256 校验值：
  `211f1057c70292da468226b39808d8777549c02923c14afc504d9e1d2daba86e`
- Windows 开源侧载工具 iloader：
  https://github.com/nab138/iloader/releases/latest（下载 `iloader-windows-x64.exe`）
- 手机端免费本地隧道 LocalDevVPN：
  https://apps.apple.com/app/localdevvpn/id6755608044

## 第一步：电脑端用 iloader 签装 IPA

![iloader 关键操作位置](_assets/iOS虚拟定位RoamControl/02-02_iloader_annotated.png)

> 图：iloader v2.42 界面，三个关键位置已标注：
> **① 左侧登录免费 Apple ID**（LOGGED IN AS 一栏）
> **② 中间 Settings → Anisette Server 选 iloader 节点**（防 -22406 报错，见图中蓝色框）
> **③ 右侧 INSTALLERS 最右边点 Import IPA**（导入安装包，见图中红色框）

操作顺序：

1. 用数据线连接 iPhone 与电脑，解锁手机，弹窗点「信任此电脑」
   - 若电脑自动弹出爱思助手，先关闭窗口，避免抢占连接
2. 安装并打开 iloader，确认顶部蓝色框已识别到你的 iPhone
3. **先切节点再登录**：SETTINGS → Anisette Server，把默认的 `Jkcoxson` 切换为 `iloader`（否则二次验证后极易触发 `-22406` 假密码报错）
4. 左侧登录免费 Apple ID，完成双重验证码
   - 若仍报错，可点下方红色按钮 `Reset Anisette State`，或调整本机代理规则后重试
5. 点中间 `INSTALLERS` 最右侧的 `Import IPA`，选中刚下载的 `RoamControl-0.9.9-Build105.ipa`
6. 等待约 15 秒，自动完成签名并装进手机

## 第二步：手机端开权限与设备配对

看到 iloader 弹出绿色 `Sign & Install App` 成功提示后，数据线即可拔掉，接下来全部在 iPhone 上完成。

**1. 信任开发者证书**

设置 → 通用 → VPN 与设备管理 → 点你的 Apple ID → 点击「信任」

**2. 开启开发者模式**（开过可跳过）

设置 → 隐私与安全性 → 开发者模式 → 打开 → 按提示重启一次 → 重启后确认已开启

**3. 安装 LocalDevVPN**

去 App Store 免费下载安装。

**4. 完成设备内配对**（防超时的关键）

配对窗口有很短的倒计时，慢了会报「配对会话过期」。正确顺序：

1. 先打开手机 设置 → 隐私与安全性 → 开发者模式，**停在这个页面别退出来**
2. 切到桌面的 Roam Control，划过引导页，「本地网络」和「通知」权限全部点允许 → 点击「配对此 iPhone」
3. **立刻**切回刚才停着的「开发者模式」页面，点击新出现的「与 Roam Control 配对」，把顶部通知里的 **6 位数字**填进去
4. 回到 Roam Control，看到设备设置顶部显示「已添加」即配对成功

![安装成功与配对界面](_assets/iOS虚拟定位RoamControl/03-03_install_and_pair.png)

> 图：左侧为 iloader 安装成功的绿色对勾提示，右侧为手机端 Roam Control 配对成功的设备界面。

## 第三步：日常使用与 7 天续签

### 日常使用

1. 打开 LocalDevVPN，把中间隧道开关打开（首次会提示添加 VPN 配置，点允许）
2. 打开 Roam Control，在地图上点选目标地点（或搜地名/经纬度），点「开始定位」，全手机 GPS 瞬间切换
3. **4G/5G 流量启动提示**：Wi-Fi 下可直接启动；用蜂窝流量首次启动时，按 App 提示暂时关闭移动数据，连上会话后再重新打开流量
4. **恢复真实定位**：不用时在 Roam Control 点红色「停止并恢复」，等几秒切回真实位置再关闭 App

### 7 天到期如何续签

免费 Apple ID 个人签名有效期为 **7 天**。

到期后若 App 闪退打不开，**千万不要卸载**（卸载会丢失收藏与设置）。

正确做法：插上电脑 → 打开 iloader → 点右侧 `Import IPA`，选中同一个 `.ipa` 直接覆盖安装。**10 秒即可续满 7 天**，所有收藏和配对记录原封不动。

## 实测踩坑总结

### 为什么推荐电脑端 iloader，而不是手机端 SideStore

实测国内 Wi-Fi 下，手机直连 SideStore 公共 Anisette 节点极易连环报错：`ADI -45063` / `-45061` / `503` / `PTM 401` / `Socket is not connected`。

电脑端 iloader 节点稳、15 秒直装，7 天插线覆盖续签一次其实最省心。

### -22406 假密码报错

原因是 Anisette Server 用的默认节点。在 iloader 里切到 `iloader` 节点即可，还不行就点 `Reset Anisette State`。

### 配对会话过期

倒计时太短。按上面「第二步-4」的四步顺序操作，关键是**先停在开发者模式页面不要退出**。

## 使用提醒

本工具建议仅用于自有设备的开发测试与个人折腾，请遵守相关平台规范。
