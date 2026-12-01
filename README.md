# Sakura 桌面

让 Sakura 的当前角色在 Windows 桌面上操作应用。你可以看到角色的操作过程，也可以随时接管。

## 功能

- 列出可见窗口，读取窗口文字摘要和可操作元素。支持打开应用、切换窗口、最小化、最大化和关闭窗口。
- 点击、输入、滚动、发送快捷键，使用系统媒体键控制播放和音量。
- 截取窗口或活动显示器的画面，可标出可操作元素的位置。

## 使用

1. 下载 [源码 ZIP](https://github.com/Rvosy/Sakura-Desktop/archive/refs/heads/main.zip)。在 Windows 版 Sakura 中打开“设置 → 插件 → 更多 → 从 ZIP 安装…”，导入后在“已安装”中启用插件并应用设置。
2. 在聊天中请角色打开应用或操作指定窗口。
3. 操作过程中可按 `Esc` 接管。默认也可以移动鼠标接管。完成后在聊天中明确告诉角色可以继续。

## 配置

| 设置 | 配置键 | 默认值 | 说明 |
| --- | --- | --- | --- |
| 演出节奏 | `pace` | `natural` | 观赏模式 `natural`、快速模式 `fast`、极速模式 `instant` |
| 显示角色光标、高亮与状态胶囊 | `show_overlay` | `true` | 控制桌面操作提示的显示 |
| 移动鼠标时接管 | `takeover_on_mouse_move` | `true` | 操作过程中手动移动鼠标可暂停角色操作 |

## 运行要求

- 仅支持 Windows，需要使用支持 Plugin API v4 和 `plugin.yaml` 中所列宿主服务的 [Sakura](https://github.com/Rvosy/Sakura)。
- 首次安装需要联网获取 Python 依赖 `terminator-py==0.15.19`，该依赖只在 Windows 上安装。
- UAC 等 Windows 安全桌面的操作由用户完成。

## 许可证

使用 [MIT 许可证](LICENSE)。
