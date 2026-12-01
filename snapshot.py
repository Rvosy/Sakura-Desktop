"""窗口的可见 UIA 元素、桌面绝对坐标与截图标注。"""
import io
import json
import site
import sys
from importlib.machinery import PathFinder
from importlib.util import find_spec, module_from_spec

# v4 runner 隔离了 site-packages，只加载发行版随附的 Pillow 包。
if find_spec("PIL") is None:
    spec = PathFinder.find_spec("PIL", site.getsitepackages())
    if spec is None:
        raise ModuleNotFoundError("Sakura 运行时缺少 Pillow")
    sys.modules["PIL"] = module_from_spec(spec)
    spec.loader.exec_module(sys.modules["PIL"])
from PIL import Image, ImageDraw


ROLES = {"button", "hyperlink", "link", "edit", "textbox", "searchbox", "checkbox", "radiobutton",
         "combobox", "listitem", "menuitem", "tabitem", "treeitem", "slider", "spinner", "splitbutton",
         "togglebutton", "dataitem"}


def is_password(attrs):
    return any(key.lower().replace("_", "") in {"ispassword", "uiaispassword", "uiaispasswordpropertyid"}
               and str(value).lower() in {"1", "true"} for key, value in attrs.properties.items())


def pixels(b):
    return round(b.x), round(b.y), round(b.width), round(b.height)


def intersect(box, region):
    x, y, w, h = box
    left, top, width, height = region
    left, top, right, bottom = max(x, left), max(y, top), min(x+w, left+width), min(y+h, top+height)
    if right > left and bottom > top:
        return left, top, right-left, bottom-top


def center(box):
    x, y, w, h = box
    return x + w//2, y + h//2


def scan(root, region, check):
    refs, words, lines = {}, {}, []
    stack = list(reversed(root.children()))
    while stack:
        check()
        element = stack.pop()
        if not element.is_visible():
            continue
        attrs = element.attributes()
        role = attrs.role.casefold().replace(" ", "")
        box = intersect(pixels(attrs.bounds), region) if attrs.bounds else None
        if box:
            label = " ".join(((attrs.name or "").strip() or attrs.label or "").split())
            if (role in ROLES or attrs.is_keyboard_focusable) and element.is_enabled():
                ref = f"e{len(refs)+1}"
                refs[ref] = (element, box)
                lines.append(f"[{ref}] {role} {json.dumps(label[:100], ensure_ascii=False)}")
            elif role in {"text", "static", "document", "heading"} and label:
                words[label] = None
        stack.extend(reversed(element.children()))
    return refs, "\n".join(filter(None, (" ".join(words)[:600], *lines)))


def save_png(capture, path, origin, refs):
    data = bytes(capture.image_data)
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        with Image.open(io.BytesIO(data)) as source:
            image = source.convert("RGBA")
    else:
        image = Image.frombytes("RGBA", (capture.width, capture.height), data)
    draw = ImageDraw.Draw(image)
    for ref, (_, box) in refs.items():
        clipped = intersect(box, (*origin, *image.size))
        if clipped:
            x, y = clipped[0]-origin[0], clipped[1]-origin[1]
            label = "@" + ref
            draw.rounded_rectangle((x, y, x+draw.textlength(label)+6, y+16), radius=4, fill="#52233d")
            draw.text((x+3, y+1), label, fill="white")
    image.save(path, "PNG")
