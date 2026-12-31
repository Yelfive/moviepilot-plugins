# MoviePilot V3 Bark 通知插件

基于 [MoviePilot 旧版 BarkMsg](https://github.com/jxxghp/MoviePilot-Plugins/tree/main/plugins/barkmsg) 的设计思路，为 MoviePilot V3 实现独立的 Bark 通知插件，支持每个接收人选择不同的通知类型。原作者 jxxghp。

## 使用

1. 在 MoviePilot V3 插件市场设置中添加本仓库地址，刷新插件源，安装 **Bark 消息通知 (V3)**。
2. 在插件设置中展开接收人面板，先填写全局服务器地址，再为每个接收人填写独立的设备 Key 并勾选通知类型；保存时可新增、删除或停用接收人。已保存的 Key 不会显示，留空表示保持原 Key；更换服务器需重新输入。全局服务器与 HTTP 开关默认应用于全部接收人；不同服务器可开启高级独立配置。实际设备 Key 请通过管理员页面填写，**不要提交到 Git 仓库**。
3. 勾选启用插件。需要测试时填写某一个已配置的接收人名称，并打开单次测试开关后保存；不会向其余设备发送测试消息。

```json
[
  {
    "name": "Owner",
    "server": "https://api.day.app",
    "device_key": "REPLACE_WITH_YOUR_DEVICE_KEY",
    "events": ["Download", "Organize", "Subscribe", "SiteMessage", "MediaServer", "Manual", "Plugin", "Other"]
  },
  {
    "name": "Library updates",
    "server": "https://api.day.app",
    "device_key": "REPLACE_WITH_ANOTHER_KEY",
    "events": ["organizeSuccess"]
  }
]
```

上方 JSON 仅作为原版本/API 配置格式示例。每个接收人支持可选的 `enabled: false` 来暂时停用。HTTP 仅适用于可信的内网自托管 Bark 服务：需显式填写 `"allow_http": true`，HTTP 不加密，请优先使用 HTTPS。HTTPS 证书始终校验，禁止重定向，不自动重发结果不明的消息。

### 事件筛选

- 全局开关「关闭低分享率提醒」默认关闭；开启后仅屏蔽 MoviePilot 自带的低分享率预警，各接收人的其他站点通知及其他渠道不受影响。

- 通知类别：`Download`、`Organize`、`Subscribe`、`SiteMessage`、`MediaServer`、`Manual`、`Plugin`、`Agent`、`Other`。
- 精确事件：`downloadAdded`、`organizeSuccess`、`subscribeAdded`、`subscribeComplete`、`pluginMessage`。
- 同一接收人的事件采用 OR；空列表不发送。MoviePilot 的“所有用户”通知面向匹配消息类型的所有接收人；“管理员”通知仅发送给开启“接收管理员通知”（`receive_admin: true`，默认关闭）且匹配消息类型的接收人。个人范围、指定设备、私聊、特定渠道和机器人交互消息不会被转发。宿主为所有用户自动补充的 AppPush/WebPush 目标不会阻碍 Bark 通知。
- 服务器 HTTP 200 且 Bark JSON 中整数 code=200 才记为接受，无法证明客户端已显示消息。不会记录设备 Key、完整 URL 或消息正文。

MoviePilot V3 和 NAS-Tools 的通知类型不完全等价。旧版同时启用下载成功与失败时，可使用 `Download`；同时启用整理完成与失败时，可用 `Organize`；仅入库成功请使用 `organizeSuccess`。站点签到和刷流取决于 V3 对应功能及其消息事件。

## 开发测试

```sh
python3 -m unittest discover -s tests/v3/barkmsgv3 -v
python3 -m compileall -q plugins.v3/barkmsgv3
```

GPL-3.0。原始插件由 jxxghp 开发。

## 自动发布

更新插件代码中的 `plugin_version`，并在 `package.v3.json` 同步更新版本号及对应的 `history` 记录。推送到 `main` 后，GitHub Actions 先运行测试和版本校验，再为尚未发布的当前版本创建 GitHub Release（例如 `barkmsgv3-v1.2.0`），使用该版本的更新说明，Tag 指向测试通过的提交。重复运行不会覆盖已有 Release 或移动 Tag。

Release 用于版本记录与源码归档；MoviePilot 市场仍按源码安装（`release: false`），不依赖 Release 附件。不需要个人访问令牌。

本地检查：`python3 scripts/release_plugins.py --dry-run`。

插件市场使用 MoviePilot 官方图标文件 `Bark_A.png`，与官方 BarkMsg 插件一致。本仓库备用图标取自 [Bark 官方 iOS 应用图标](https://github.com/Finb/Bark/blob/7030231b189462457c8e2e45b11dd1e89d4fc9aa/Bark/Assets.xcassets/AppIcon.appiconset/bark.png)，MIT 许可见 [icons/BARK-LICENSE.txt](icons/BARK-LICENSE.txt)。此插件为第三方集成，与 Bark 官方无隶属关系。


## 6V 资源搜索（实验版）

MoviePilot V3 原生资源搜索扩展。默认关闭；使用前请阅读[插件说明](plugins.v3/sixvsearch/README.md)。

## 迅雷 NAS 下载器（实验版）

MoviePilot V3 独立下载器适配。请阅读[插件说明](plugins.v3/xunleidownloaderv3/README.md)。
