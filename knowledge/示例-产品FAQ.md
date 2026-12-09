# 示例知识库：产品使用常见问题

> 说明：这个文件只是占位示例，**替换成你自己的文档即可**。
> 支持 `.md` / `.txt`，可以放任意多层子目录。
> Bot 启动时全量索引，改完在 Discord 里执行 `!kb-reload` 即时生效。

## 如何安装

1. 下载安装包：`https://example.com/download`
2. Windows 双击 `setup.exe`，macOS 拖入 Applications
3. 首次启动会让你填 `LICENSE_KEY`，在用户中心复制

## 常见报错：ERR_LICENSE_401

原因：许可证与当前设备指纹不匹配（换了主板/网卡，或同时在两台机器登录）。

处理步骤：

1. 退出所有已登录设备
2. 在用户中心点「解绑设备」
3. 重新登录一次，许可证会绑定到当前设备
4. 仍然失败就把 `debug.log` 发给支持邮箱

## 如何修改默认端口

配置文件位置：

- Windows：`%APPDATA%\ExampleApp\config.yaml`
- macOS：`~/Library/Application Support/ExampleApp/config.yaml`

改这一行后重启服务：

```yaml
server:
  port: 18080
```

## 退款政策

- 购买 7 天内，未使用核心功能，可全额退款
- 超过 7 天按剩余天数折算
- 通过工单提交订单号，1 个工作日内处理

## 支持渠道

- Bug 反馈：在本 Discord 的 `#bug-report` 频道
- 商务合作：`business@example.com`
- 紧急故障：找管理员 `@ops`
