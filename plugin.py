from __future__ import annotations

import sys
from functools import partial

if __package__:
    from .controller import DesktopController
else:
    from controller import DesktopController


STRING = {"type": "string"}
BOOL = {"type": "boolean"}
INTEGER = {"type": "integer"}
WINDOW = {"type": "string", "description": "窗口编号 w1 或标题关键词，默认当前前台窗口"}
REF = {"type": "string", "description": "最近一次快照的元素编号，例如 e3 或 @e3"}
LABEL = {"type": "string", "description": "展示给用户的目标名称，请勿包含密码或输入内容"}


def choice(*values):
    return {"type": "string", "enum": list(values)}


TOOLS = [
    ("windows", "列出可见桌面窗口，* 标记前台窗口。", {}, []),
    ("snapshot", "读取目标窗口的文字摘要和可交互元素编号。", {"window": WINDOW}, []),
    ("app", "打开应用或管理窗口。target 可用窗口编号、应用名或可执行名。",
     {"action": choice("open", "focus", "minimize", "maximize", "close"), "target": STRING, "label": LABEL},
     ["action", "target"]),
    ("click", "点击元素编号或桌面绝对像素坐标，负坐标可用于副屏。",
     {"ref": REF, "x": INTEGER, "y": INTEGER, "button": choice("left", "right"),
      "double_click": BOOL, "label": LABEL}, []),
    ("type", "在当前输入焦点输入文字，传 ref 可先点击聚焦。",
     {"text": STRING, "ref": REF, "clear": BOOL, "press_enter": BOOL, "label": LABEL}, ["text"]),
    ("hotkey", "发送单键或快捷键，例如 Enter、Ctrl+C、Alt+Tab、Win+D。", {"key": STRING, "label": LABEL}, ["key"]),
    ("scroll", "在元素或目标窗口中心分步滚动，amount 为滚轮步数。",
     {"ref": REF, "window": WINDOW, "direction": choice("up", "down", "left", "right"),
      "amount": {"type": "integer", "minimum": 1}, "label": LABEL}, ["direction"]),
    ("media", "使用系统媒体键控制播放和音量。",
     {"action": choice("play_pause", "next", "previous", "volume_up", "volume_down", "mute"), "label": LABEL},
     ["action"]),
    ("screenshot", "截取目标窗口或活动显示器，annotate 可标注元素编号。",
     {"scope": choice("window", "screen"), "window": WINDOW, "annotate": BOOL}, []),
    ("handover", "遇到登录、密码、支付、验证码或 UAC 时用 pause 交还用户，用户明确允许继续后用 resume。",
     {"action": choice("pause", "resume"), "reason": STRING}, ["action"]),
]


def settings_descriptor():
    return {
        "sectionId": "sakura_desktop", "title": "Sakura 桌面", "order": 46,
        "fields": [
            {"key": "pace", "label": "演出节奏", "type": "select", "default": "natural",
             "options": [{"value": value, "label": label} for value, label in
                         [("natural", "观赏模式"), ("fast", "快速模式"), ("instant", "极速模式")]]},
            {"key": "show_overlay", "label": "显示角色光标、高亮与状态胶囊", "type": "boolean", "default": True},
            {"key": "takeover_on_mouse_move", "label": "移动鼠标时接管", "type": "boolean", "default": True},
        ],
    }


class SakuraDesktopPlugin:
    def setup(self, context):
        if sys.platform != "win32":
            raise RuntimeError("SAKURA_DESKTOP_REQUIRES_WINDOWS")
        character = context.get("sakura.host.character")

        def presentation():
            try:
                return character.presentation()
            except RuntimeError as error:
                if getattr(error, "code", None) != "CHARACTER_NOT_FOUND":
                    raise
                return {}

        desktop = DesktopController(context.config.get(), presentation())
        context.effect(desktop.close)
        context.on("sakura.host.character.changed", lambda event: desktop.update_character(presentation()))
        context.config.on_change(desktop.configure)
        artifacts = context.get("sakura.host.artifacts")

        def execute(tool, args):
            if tool != "screenshot":
                return desktop.run(tool, args)
            reason = desktop.reason
            if reason is not None:
                return {"pausedForUser": True, "reason": reason}
            allocation = artifacts.allocate({"mediaType": "image/png", "suffix": ".png"})
            artifact_id = allocation["artifactId"]
            try:
                content = desktop.run(tool, {**args, "path": allocation["path"]})
                if not content.get("pausedForUser"):
                    return {"content": content, "artifact": artifacts.commit(artifact_id)}
            except BaseException:
                artifacts.release(artifact_id)
                raise
            artifacts.release(artifact_id)
            return content

        tools = context.get("sakura.host.tools")
        for name, description, properties, required in TOOLS:
            tools.register({
                "name": "sakura_desktop_" + name, "description": description,
                "risk": "low" if name in {"windows", "snapshot", "screenshot"} else "medium",
                "parameters": {"type": "object", "properties": properties, "required": required},
            }, partial(execute, name))
        context.get("sakura.host.settings").register(
            settings_descriptor(), load=context.config.get, save=context.config.update,
        )
        context.get("sakura.host.logging").info("Sakura 桌面已就绪")
