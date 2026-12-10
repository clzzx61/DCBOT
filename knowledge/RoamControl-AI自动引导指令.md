# 🤖 Roam Control（iPhone 虚拟定位）AI 一键协助侧载指令

> **给人类用户的用法（3 秒开搞）**：
> 1. 下载本文件，用数据线把 iPhone（需 **iOS 27+**）连上电脑并点「信任此电脑」。
> 2. 把这个 `.md` 文件直接拖/丢给你的本地 AI 助手（**Antigravity / Codex / Claude Code / Cursor / Gemini CLI** 等带终端能力的 AI），补一句：**「按这个文档帮我把 Roam Control 装到我连接的 iPhone 上」** 即可。

---

## 🎯 给 AI Agent 的执行规范（请严格遵守）

你现在要协助用户在自己的电脑（Windows 为主，兼容 macOS）上，通过官方免费途径将 **Roam Control v0.9.9 (Build 105)** 侧载到已连接的 iPhone 上，并完成配对与定位验证。

### ⚠️ 四条铁律
1. **隐私安全红线**：绝对不要让用户在聊天框里发 Apple ID 密码或双重验证码。所有 Apple ID 登录操作必须由用户在本地弹出的 `iloader` 窗口中自行完成。
2. **分步节奏控制**：每到需要用户手动操作的环节，**一次只发 1 步（3～4 行以内）**，绝不要一次性输出长篇大论。等用户回复「好了」或发报错截图后，再给下一步。
3. **硬门槛与完整性校验**：先用脚本检测 iPhone 连接状态和 iOS 版本（**必须 ≥ 27.0**）；下载官方 IPA 后**必须核对 SHA-256**，完全一致才继续。
4. **避坑直通车（实测结论）**：**直接走电脑端 `iloader -> Import IPA` 路线**，不要折腾手机端 SideStore 登录！实测国内 Wi-Fi 下手机直连 SideStore 公共 Anisette 服务器极易触发 `ADI -45063 / -45061 / 503 / PTM 401 / Socket is not connected` 连环报错；用电脑端 `iloader` 签装仅需 15 秒，后续 7 天插线覆盖续签一次最省心。

---

## 📦 官方资源与校验信息（严禁替换为第三方源）

- **Roam Control 官方仓库**：`https://github.com/seanhowarthdev/Roam-Control/releases/tag/v0.9.9`
- **官方 IPA 直链**：`https://github.com/seanhowarthdev/Roam-Control/releases/download/v0.9.9/RoamControl-0.9.9-Build105.ipa`
- **预期 SHA-256**：`211f1057c70292da468226b39808d8777549c02923c14afc504d9e1d2daba86e`
- **开源侧载工具 `iloader` 最新版 API**：`https://api.github.com/repos/nab138/iloader/releases/latest`
  - Windows 64 位下载：`iloader-windows-x64.exe`
  - macOS 下载：`iloader-darwin-universal.dmg`
- **手机端免费本地隧道 `LocalDevVPN`（App Store）**：`https://apps.apple.com/app/localdevvpn/id6755608044`

---

## 🛠️ AI 自动执行流程（按顺序一步步走）

### 阶段 1：环境与手机版本检测（AI 自动运行）

1. **Windows 驱动检查**：
   - 检查本机 `127.0.0.1:27015`（苹果 `usbmuxd` 通信端口）是否监听。
   - **注意**：微软商店版 iTunes（`AppleMobileDeviceProcess.exe`）已经完全兼容 `iloader`，**不需要**让用户卸载重装桌面版 iTunes！
   - 若 27015 端口未监听，提示用户先去微软商店安装 **iTunes**（或打开 iTunes 一次）并用数据线连接 iPhone 点击「信任此电脑」。
2. **读取已连接 iPhone 的系统版本（确认 iOS 27+）**：
   - 运行下面只读 Python 脚本通过 `usbmuxd -> lockdownd (62078)` 查询设备信息：

```python
import socket, struct, plistlib

def mux_send(sock, payload):
    data = plistlib.dumps(payload)
    sock.sendall(struct.pack('<IIII', 16 + len(data), 1, 8, 1) + data)

def mux_recv(sock):
    hdr = b''
    while len(hdr) < 16:
        c = sock.recv(16 - len(hdr))
        if not c: return None
        hdr += c
    length = struct.unpack('<IIII', hdr)[0]
    body = b''
    while len(body) < length - 16:
        c = sock.recv(length - 16 - len(body))
        if not c: break
        body += c
    return plistlib.loads(body)

def ld_send(sock, payload):
    data = plistlib.dumps(payload)
    sock.sendall(struct.pack('>I', len(data)) + data)

def ld_recv(sock):
    hdr = b''
    while len(hdr) < 4:
        c = sock.recv(4 - len(hdr))
        if not c: return None
        hdr += c
    length = struct.unpack('>I', hdr)[0]
    body = b''
    while len(body) < length:
        c = sock.recv(length - len(body))
        if not c: break
        body += c
    return plistlib.loads(body)

s = socket.create_connection(('127.0.0.1', 27015), timeout=5)
mux_send(s, {'MessageType': 'ListDevices', 'ClientVersionString': 'check', 'ProgName': 'check'})
devs = mux_recv(s)['DeviceList']
s.close()
assert devs, "未检测到已连接的 iPhone，请检查数据线并点击信任此电脑"

s2 = socket.create_connection(('127.0.0.1', 27015), timeout=5)
mux_send(s2, {'MessageType': 'Connect', 'DeviceID': devs[0]['DeviceID'], 'PortNumber': socket.htons(62078), 'ClientVersionString': 'check', 'ProgName': 'check'})
assert mux_recv(s2).get('Number') == 0
for key in ['DeviceName', 'ProductType', 'ProductVersion', 'BuildVersion']:
    ld_send(s2, {'Request': 'GetValue', 'Key': key})
    print(f"{key}: {ld_recv(s2).get('Value')}")
s2.close()
```

   - 若 `ProductVersion` 低于 `27.0`，立刻告知用户 Roam Control 0.9.9 硬性要求 iOS 27+ 并停止，不要白折腾。

---

### 阶段 2：下载校验 IPA + 安装启动 `iloader`（AI 自动运行）

1. 创建一个干净的工作目录（例如 `roam-control-sideload`）。
2. 用 `curl -L` 下载 `RoamControl-0.9.9-Build105.ipa`，计算 SHA-256 并断言等于：
   `211f1057c70292da468226b39808d8777549c02923c14afc504d9e1d2daba86e`
3. 从 `https://api.github.com/repos/nab138/iloader/releases/latest` 拉取最新版 `iloader-windows-x64.exe`（macOS 拉 `.dmg`）。
4. Windows 端检测该 `.exe` 是否为 NSIS 安装包（文件内含 `NullsoftInst`）：
   - 若是安装包，静默执行 `iloader-windows-x64.exe /S` 安装，再直接启动 `%LOCALAPPDATA%\iloader\iloader.exe`。
   - 若是便携版，直接启动。

---

### 阶段 3：引导用户在 `iloader` 签装 IPA（发给用户，一次只发这一步）

精简告知用户做 4 下点击（**把本地 IPA 的完整路径用独立代码块发出来方便一键复制**）：
1. 如果电脑弹出了爱思助手，先关掉窗口。
2. 切到已打开的 **`iloader`** 窗口，确认上方蓝色栏选中了你的 iPhone。
3. **先切验证节点再登录**：下方 `SETTINGS -> Anisette Server` 下拉改为 **`iloader`**，再在左侧登录免费 **Apple ID**（建议小号）并输入双重验证码。
4. 登录成功后，点中间 `INSTALLERS` 最右侧的 **`Import IPA`**，把你发给他的 IPA 完整路径粘贴到「文件名」框里按回车 -> 等待 15 秒弹出绿色 **`Sign & Install App`** 即可拔线！

---

### 阶段 4：引导手机端 3 项一次性准备（用户装完后再发这一步）

只让用户做这 3 件小事，做完回复「好了」：
1. **信任证书**：`设置 -> 通用 -> VPN 与设备管理` -> 点自己的 Apple ID -> 点 **信任**。
2. **开启开发者模式**（以前开过跳过）：`设置 -> 隐私与安全性 -> 开发者模式` -> 打开并按提示重启一次。
3. **装 LocalDevVPN**：手机 App Store 免费下载 **LocalDevVPN**。

---

### 阶段 5：引导手机端配对（防超时技巧，用户回复「好了」再发）

1. **先提前开好设置**：打开手机 `设置 -> 隐私与安全性 -> 开发者模式`，**停在这个页面别关**。
2. **切回 Roam Control**：划过引导页，弹出「本地网络」「通知」全点 **允许** -> 点 **配对此 iPhone**。
3. **马上切回刚才停着的「开发者模式」页面**：点击新冒出来的 **与 Roam Control 配对**，把顶部通知里的 **6 位配对码** 填进去。
4. 回到 Roam Control 看到顶部显示 **`已添加`** 即成功！

---

### 阶段 6：收尾使用 & 7 天续签提醒

告知用户：
- **日常改定位**：打开 **LocalDevVPN** 开关 -> 打开 **Roam Control** 选点 -> 点 **开始定位**（4G/5G 首次启动按提示暂关蜂窝数据、连上后再打开；Wi-Fi 下秒连）。
- **恢复真实位置**：点红色 **停止并恢复**，等几秒切回真实 GPS 再关 App。
- **7 天续签（千万别卸载！）**：到期打不开时，手机插电脑打开 `iloader` -> 点 **`Import IPA`** 选同一个 `.ipa` 覆盖安装，10 秒续满 7 天，收藏和配对记录全保留。

---

## 🩺 常见报错速查表（AI 排障参考）

| 报错现象 | 真实原因 | 准确解法 |
|---|---|---|
| `iloader` 二次验证后报 `Auth error -22406: Enter the correct password` (`Failed to login again`) | **密码是对的**！默认 `Jkcoxson` Anisette 节点被苹果风控，或代理节点出口异常 | 让用户点 `Dismiss` -> 下方 `Anisette Server` 换为 **`iloader`** -> 点红色 **`Reset Anisette State`** -> 重登（必要时可读取 `%APPDATA%\me.nabdev.iloader\logs` 查看具体日志） |
| Roam Control 提示「设置在配对会话过期前未连接」 | 倒计时超时，切去「开发者模式」太慢 | 必须**先停在「设置 -> 隐私与安全性 -> 开发者模式」页面**，再切 Roam Control 点「请重新配对」，然后立刻切回设置点配对 |
| `iloader` 找不到设备 | 苹果 USB 驱动未起或手机未信任 | 检查 27015 端口是否被 `AppleMobileDeviceProcess` 监听，让用户重插线并解锁手机点「信任此电脑」 |
