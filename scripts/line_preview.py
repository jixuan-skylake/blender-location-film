# SPDX-License-Identifier: MIT
"""低成本黑白线稿预演：正式渲染前先看构图、镜头运动和前后遮挡。

职责
    对一个已载入的可信 .blend（或 --demo 现场生成的原创小样）逐帧输出可见边线，
    附带“输出帧 ↔ 源帧 ↔ 相机/镜头”对照表，并可选用外部 FFmpeg 合成 MP4、
    用 --review-srt 另存一份只含帧号的审片字幕。

运行位置
    在用户自己的项目根目录运行，--out 指向项目内的新目录，不要写进技能目录。
    下面的脚本路径以技能装在项目的 .agents/skills 为例，装在别处时换成实际路径。

用法一，没有工程，生成并预演原创小样
    blender -b --factory-startup --disable-autoexec --python-exit-code 1 \
        --python .agents/skills/blender-location-film/scripts/line_preview.py -- \
        --demo --out previews/demo --mp4

用法二，预演已有工程的一段。可信工程的路径必须写在 --disable-autoexec 之后、--python 之前，
-- 之后只放本工具的参数
    blender -b --factory-startup --disable-autoexec scenes/shot.blend --python-exit-code 1 \
        --python .agents/skills/blender-location-film/scripts/line_preview.py -- \
        --out previews/shot-v01 --start 120 --end 180 --mp4

主要流程
    1. 确认在后台运行，否则什么都不做就返回；
    2. 校验启动方式、参数、场景、视图层、帧段、相机、FFmpeg，全部通过才建目录；
    3. 仅在内存中把场景改成“1 采样、0 反弹”的 Cycles CPU 数据渲染，不保存回原文件；
    4. 每帧输出深度/法线/物体编号/材质编号，用 numpy 找出不连续处并画成黑线；
    5. 写 PNG、frames.csv，可选合成并核对 MP4，可选写审片字幕；
    6. 汇总先写临时名，落盘后改名为 preview.json，最后移除 INCOMPLETE 标记。

异常约定
    后台失败一律以非 0 退出。校验阶段失败不建目录，其后失败会保留已有内容和 INCOMPLETE 标记。
    有 preview.json 且没有 INCOMPLETE 才算完成；只要标记还在，无论目录里有什么都按未完成处理。
    图形界面中误运行时不改场景、不建文件，也不调用 sys.exit，以免关闭用户正在使用的 Blender。

限制
    线稿来自真实几何的首个可见表面，但不含贴图、透明、景深、运动模糊与光影；
    一次只画一个视图层，不代表多层合成后的画面；
    它能帮助判断遮挡，不能代替人工在成片画面里复核遮挡。详见 references/preview.md。
"""

import argparse
import csv
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import traceback
import zlib
from fractions import Fraction
from pathlib import Path

import bpy
import numpy as np

SUPERSAMPLE = 2          # 内部按 2 倍边长求线再缩小，换取抗锯齿；增大会成倍变慢
MAX_WIDTH = 1920         # 预演宽度上限，避免误用成重型渲染
MISS_DEPTH = 1e9         # Cycles 对未命中像素写入 1e10，超过此值按天空处理
OUTLINE_JUMP = 0.06      # 深度跳变占画面宽度的比例，超过则画粗的遮挡轮廓
DETAIL_JUMP = 0.003      # 同上，超过则画细线（门窗凹凸、台阶等）
DETAIL_INK = 0.7         # 细线墨色，低于 1 以便与遮挡轮廓区分
CROWDED_INK = 0.35       # 局部平均墨色超过此值时按比例减淡，避免栏杆、枝叶糊成黑块
BLANK_COVERAGE = 1e-4    # 着墨比例低于此值视为空白帧
DENSE_COVERAGE = 0.5     # 着墨比例高于此值视为线条糊成一片
FRAME_PATTERN = "line_%06d.png"
REVIEW_SRT = "review-frames.srt"
REVIEW_SRT_PARTIAL = "review-frames.partial.srt"
LOCALIZE_ADVICE = "请在工程副本中把相关链接数据本地化后重试，或改用手工视口预演"

# 数据通道名在不同 Blender 版本里有新旧两套写法，这里统一成内部名称。
PASS_NAMES = {
    "Depth": "depth", "Z": "depth",
    "Normal": "normal",
    "Object Index": "object", "IndexOB": "object",
    "Material Index": "material", "IndexMA": "material",
}


# 合成器里不改变画面的节点；除此之外有连线的节点都可能让成片与预演不同。
PASSIVE_NODES = {"CompositorNodeRLayers", "CompositorNodeComposite", "CompositorNodeViewer",
                 "NodeGroupInput", "NodeGroupOutput", "NodeReroute", "NodeFrame"}


class PreviewError(RuntimeError):
    """可预期的失败：只打印一句原因，不打印调用栈。"""


# ---------------------------------------------------------------- 参数与校验

def require_background():
    """确认当前是 blender -b 启动的后台进程，否则抛 PreviewError。

    本工具会清空或改写当前会话，在图形界面里运行会毁掉未保存的工作。
    这里只读取 bpy.app.background，必须先于参数解析、场景访问和文件创建调用。
    """
    if not bpy.app.background:
        raise PreviewError("只能用 blender -b 在后台运行；检测到图形界面，已停止，场景和文件都没有改动")


def parse_args(argv):
    """解析 Blender 命令行中 “--” 之后的参数；格式错误由 argparse 以退出码 2 结束。"""
    parser = argparse.ArgumentParser(prog="line_preview.py", description="低成本黑白线稿预演")
    parser.add_argument("--out", required=True, help="新建的输出目录；已存在则报错，绝不覆盖")
    parser.add_argument("--demo", action="store_true", help="生成原创小样并保存为 demo.blend")
    parser.add_argument("--start", type=int, help="起始源帧（含），默认取场景起始帧")
    parser.add_argument("--end", type=int, help="结束源帧（含），默认取场景结束帧")
    parser.add_argument("--width", type=int, default=640, help="输出宽度，偶数，默认 640")
    parser.add_argument("--mp4", action="store_true", help="用外部 FFmpeg 合成 H.264 yuv420p MP4")
    parser.add_argument("--scene", help="场景名，默认取文件保存时的当前场景")
    parser.add_argument("--view-layer", help="只预演这一个视图层，不做多层合成；默认取第一个启用的视图层")
    parser.add_argument("--crease-angle", type=float, default=25.0,
                        help="相邻表面夹角超过多少度画折线，默认 25；有机曲面太乱可调大")
    parser.add_argument("--keep-materials", action="store_true",
                        help="保留原材质以识别镂空透明，会加载贴图，可能明显变慢")
    parser.add_argument("--review-srt", action="store_true",
                        help=f"另存只含输出帧号与源帧号的审片字幕 {REVIEW_SRT}，不改动 MP4 画面")
    return parser.parse_args(argv)


def check_launch(args, blender_argv):
    """检查启动方式与不依赖场景内容的参数。

    输入：已解析参数、“--” 之前的 Blender 参数。返回：FFmpeg 路径或 None。
    失败抛 PreviewError。注意：脚本运行时 .blend 已载入，因此发现自动执行被打开时
    只能拒绝继续，无法撤回已经执行过的内嵌脚本。
    """
    disabled = {"-Y", "--disable-autoexec"} & set(blender_argv)
    enabled = {"-y", "--enable-autoexec"} & set(blender_argv)
    if enabled or (bpy.context.preferences.filepaths.use_scripts_auto_execute and not disabled):
        raise PreviewError("检测到允许自动执行内嵌脚本，请改用 --factory-startup --disable-autoexec 启动")
    if args.demo and bpy.data.filepath:
        raise PreviewError("--demo 只生成原创小样，不能同时载入 .blend；请二选一")
    if not args.demo and not bpy.data.filepath:
        raise PreviewError("没有载入 .blend，可能是路径错误，或把它写在了 --python 之后；想看示例请显式加 --demo")
    if not 64 <= args.width <= MAX_WIDTH or args.width % 2:
        raise PreviewError(f"--width 必须是 64 到 {MAX_WIDTH} 之间的偶数，当前为 {args.width}")
    if not 1.0 <= args.crease_angle <= 179.0:
        raise PreviewError("--crease-angle 必须在 1 到 179 度之间")
    if os.path.lexists(args.out):
        raise PreviewError(f"输出位置已存在，为避免覆盖已停止：{args.out}")
    if not args.mp4:
        return None
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise PreviewError("指定了 --mp4 但 PATH 中找不到 ffmpeg；可先去掉 --mp4 只出 PNG 序列")
    return ffmpeg


def pick_scene(args, warnings):
    """确定场景、视图层和含首尾的帧段，并确认起始帧有可用相机。

    返回 (scene, layer, start, end)；可继续但会影响判断的情况追加到 warnings。
    """
    scene = bpy.context.scene
    if args.scene is not None:
        scene = bpy.data.scenes.get(args.scene)
        if scene is None:
            raise PreviewError(f"没有名为“{args.scene}”的场景；现有：{[s.name for s in bpy.data.scenes]}")

    enabled = [layer for layer in scene.view_layers if layer.use]
    if args.view_layer is not None:
        layer = scene.view_layers.get(args.view_layer)
        if layer is None:
            raise PreviewError(f"没有名为“{args.view_layer}”的视图层；现有：{[v.name for v in scene.view_layers]}")
    elif enabled:
        layer = enabled[0]
    else:
        raise PreviewError("场景没有启用用于渲染的视图层；可用 --view-layer 指定")
    warnings += describe_layers(scene, layer)

    start = scene.frame_start if args.start is None else args.start
    end = scene.frame_end if args.end is None else args.end
    if start > end:
        raise PreviewError(f"无效帧段：起始 {start} 大于结束 {end}")
    if start < scene.frame_start or end > scene.frame_end:
        raise PreviewError(f"帧段 {start}–{end} 超出场景范围 {scene.frame_start}–{scene.frame_end}")

    if scene.frame_step != 1:
        warnings.append(f"场景帧步长为 {scene.frame_step}，预演仍逐帧输出以保持原速")
    if bpy.app.autoexec_fail:
        warnings.append("有内嵌脚本或脚本驱动被禁止执行，依赖它们的动画可能与成片不同")
    for library in bpy.data.libraries:
        if not os.path.exists(bpy.path.abspath(library.filepath)):
            warnings.append(f"链接库缺失，相关物体不会出现：{library.name}")
    warnings += describe_overrides(scene)

    scene.frame_set(start)
    active_camera(scene, start)
    return scene, layer, start, end


def describe_layers(scene, layer):
    """说明只画一个视图层与正式渲染的差别，返回警告文字列表。

    只读，必须在 prepare_scene 关闭其他视图层之前调用。“渲染单个图层”只对界面渲染有效，
    命令行渲染会忽略它并输出全部启用的图层，所以两种正式渲染的结果可能不同，需要写明。
    """
    enabled = [item for item in scene.view_layers if item.use]
    others = [item.name for item in enabled if item != layer]
    notes = []
    if not layer.use:
        notes.append(f"视图层“{layer.name}”在原工程中没有启用，命令行渲染不会输出它，这里仅按指定单独预演")
    if others:
        notes.append(f"只预演视图层“{layer.name}”，另有 {len(others)} 个启用的视图层没有画出 {others}，"
                     "结果不代表多层合成后的画面")

    # 其他场景的当前视图层无从得知，记为 None，此时只要有多个图层就提示。
    active = bpy.context.view_layer if scene == bpy.context.scene else None
    if scene.render.use_single_layer and len(scene.view_layers) > 1 and enabled != [active]:
        shown = f"当前视图层“{active.name}”" if active else "该场景的当前视图层"
        notes.append(f"原工程开启了“渲染单个图层”，在界面中渲染只输出{shown}，命令行渲染则忽略此项并输出全部启用的图层；"
                     f"预演不采用此开关，固定只画“{layer.name}”")
    return notes


def describe_overrides(scene):
    """列出预演会忽略、但确实改变成片画面来源的设置，返回警告文字列表。

    只读，必须在 prepare_scene 关闭这些功能之前调用。只有设置真正生效才提示，
    例如开着剪辑器开关却没有可见片段时，Blender 仍直接渲染场景，就不提示。
    """
    render, notes = scene.render, []
    region = [render.border_min_x, render.border_min_y, render.border_max_x, render.border_max_y]
    if render.use_border and region != [0.0, 0.0, 1.0, 1.0]:
        notes.append("原工程只渲染裁切区域，预演改为显示完整画幅")

    editor = scene.sequence_editor
    strips = getattr(editor, "strips" if hasattr(editor, "strips") else "sequences", ())   # 新旧版本名称不同
    visible = [strip for strip in strips if strip.type != "SOUND" and not strip.mute]
    if render.use_sequencer and visible:
        notes.append(f"原工程由剪辑器输出画面（{len(visible)} 个可见片段），预演改为直接显示当前场景，剪辑与变速不会体现")

    # 合成器接口随版本变过三次，从新到旧依次是可叠加的效果列表、单个节点组、场景自带节点树。
    if hasattr(scene, "compositor_effects"):
        trees = [effect.node_group for effect in scene.compositor_effects if effect.enable_for_render]
    elif hasattr(scene, "compositing_node_group"):
        trees = [scene.compositing_node_group]
    else:
        trees = [scene.node_tree] if scene.use_nodes else []
    effects = [node for tree in trees if tree for node in tree.nodes
               if not node.mute and node.bl_idname not in PASSIVE_NODES
               and any(socket.is_linked for socket in node.outputs)]
    if render.use_compositing and effects:
        notes.append(f"原工程经过合成器处理（{len(effects)} 个生效节点），预演不含这些效果")

    views = [view for view in render.views if view.use] if render.use_multiview else []
    if len(views) > 1:
        notes.append(f"原工程输出 {len(views)} 个立体或多视图画面，预演只显示当前相机的单一画面")
    return notes


def active_camera(scene, frame):
    """返回 frame_set 之后的生效相机（Blender 已按时间线标记切换），不可用则报错。"""
    camera = scene.camera
    if camera is None or camera.type != "CAMERA":
        raise PreviewError(f"第 {frame} 帧没有可用相机")
    if camera.data.type not in {"PERSP", "ORTHO"}:
        raise PreviewError(f"第 {frame} 帧的相机“{camera.name}”是 {camera.data.type}，只支持透视与正交")
    return camera


def output_size(render, width):
    """按原分辨率与像素宽高比计算方形像素的输出尺寸；高度取最近偶数以满足 yuv420p。"""
    aspect = (render.resolution_y * render.pixel_aspect_y) / (render.resolution_x * render.pixel_aspect_x)
    height = max(2, round(width * aspect / 2) * 2)
    if height > 2 * MAX_WIDTH:
        raise PreviewError(f"按原画幅换算的高度 {height} 过大，请减小 --width")
    return width, height


def frame_rate(render):
    """把 fps / fps_base 还原成精确分数，例如 24 / 1.001 → 24000/1001。

    fps_base 以单精度存储，1.001 实为 1.00100004…，必须先还原它再相除。
    """
    return Fraction(render.fps) / Fraction(render.fps_base).limit_denominator(1000)


# ---------------------------------------------------------------- 场景的内存内改写

def assign(block, owner, name, value):
    """改写数据块的一个属性并读回确认。block 用于报错时指明是哪个数据块，owner 是属性所在的结构。

    链接数据在内存中通常可以改写，但这不是接口承诺。写不进去时编号会缺失、线条会悄悄变少，
    因此必须立即报错，不能带着错误的数据继续。
    """
    try:
        setattr(owner, name, value)
        written = getattr(owner, name) == value
    except (AttributeError, TypeError, RuntimeError):
        written = False
    if not written:
        raise PreviewError(f"无法改写“{block.name}”的 {name}，{LOCALIZE_ADVICE}")


def prepare_scene(scene, layer, size, keep_materials, warnings):
    """把场景切换为只输出数据通道的廉价渲染。仅改内存，调用方绝不能再保存文件。

    可见性、实例、修改器、相机标记仍由 Blender 的渲染依赖图处理，
    因此 hide_render、集合排除和相机可见性与正式渲染一致。
    """
    render = scene.render
    try:
        render.engine = "CYCLES"
    except TypeError as error:
        raise PreviewError("此 Blender 没有可用的 Cycles，无法输出数据通道") from error

    # 关闭一切会改变画面来源、重复输出或引入随机模糊的功能。
    for name in ("use_motion_blur", "use_border", "use_compositing", "use_sequencer",
                 "use_freestyle", "use_multiview", "use_placeholder"):
        setattr(render, name, False)
    render.use_persistent_data = True      # 静态几何跨帧复用，是速度的主要来源
    render.use_file_extension = True
    render.resolution_x = size[0] * SUPERSAMPLE
    render.resolution_y = size[1] * SUPERSAMPLE
    render.resolution_percentage = 100
    render.pixel_aspect_x = render.pixel_aspect_y = 1.0

    settings = render.image_settings
    if hasattr(settings, "media_type"):           # Blender 5 起要先选媒体类型
        settings.media_type = "MULTI_LAYER_IMAGE"
    settings.file_format = "OPEN_EXR_MULTILAYER"
    settings.color_depth = "32"
    settings.exr_codec = "NONE"
    if hasattr(settings, "use_exr_interleave"):   # 保持单 part，read_passes 才能直接解析
        settings.use_exr_interleave = True

    cycles = scene.cycles
    cycles.device = "CPU"                         # 不依赖显示器与显卡
    cycles.samples = 1
    cycles.max_bounces = 0
    cycles.transparent_max_bounces = 64
    cycles.use_adaptive_sampling = False
    cycles.use_denoising = False
    cycles.use_auto_tile = False
    cycles.shading_system = False                 # 禁用 OSL，避免执行场景自带的着色脚本
    cycles.pixel_filter_type = "BLACKMAN_HARRIS"
    cycles.filter_width = 0.01                    # 射线几乎打在像素中心，边线不抖
    scene.world = None                            # 不加载环境贴图与世界体积

    for other in scene.view_layers:
        other.use = other == layer
    layer.samples = 0
    for prop in layer.bl_rna.properties:
        if prop.identifier.startswith("use_pass_") and not prop.is_readonly:
            setattr(layer, prop.identifier, False)
    layer.use_pass_z = layer.use_pass_normal = True
    layer.use_pass_object_index = layer.use_pass_material_index = True

    for camera in bpy.data.cameras:
        assign(camera, camera.dof, "use_dof", False)
    strokes = 0
    for index, obj in enumerate(bpy.data.objects):
        assign(obj, obj, "pass_index", index % 32767 + 1)   # 0 留给天空
        if obj.type in {"GPENCIL", "GREASEPENCIL"}:
            assign(obj, obj, "hide_render", True)  # 油彩笔需要显卡上下文，且不产生深度
            strokes += 1
    if strokes:
        warnings.append(f"已忽略 {strokes} 个油彩笔物体，它们不会出现在线稿中")
    for index, material in enumerate(bpy.data.materials):
        assign(material, material, "pass_index", index % 32767 + 1)
        if not keep_materials and material.node_tree and not material.is_grease_pencil:
            try:
                flatten_material(material.node_tree)
            except (AttributeError, TypeError, RuntimeError) as error:
                raise PreviewError(f"无法简化材质“{material.name}”，{LOCALIZE_ADVICE}") from error


def flatten_material(tree):
    """把材质换成最简单的自发光，省去贴图与着色编译；材质编号仍可区分门窗墙面。

    只有体积、没有表面的材质（例如包住全场的雾盒）换成全透明，
    否则它会变成不透明的盒子挡住整个画面。
    """
    output = tree.get_output_node("CYCLES")
    volume_only = (output is not None and output.inputs["Volume"].is_linked
                   and not output.inputs["Surface"].is_linked)
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    shader = tree.nodes.new("ShaderNodeBsdfTransparent" if volume_only else "ShaderNodeEmission")
    tree.links.new(shader.outputs[0], output.inputs["Surface"])


# ---------------------------------------------------------------- 渲染与读取数据通道

def render_passes(scene, path, size):
    """渲染当前帧并返回数据通道字典。path 为不含扩展名的临时文件路径。"""
    scene.render.filepath = str(path)
    target = path.with_suffix(".exr")
    target.unlink(missing_ok=True)                # 只清理本工具的临时文件，防止误读上一帧
    try:
        result = bpy.ops.render.render(write_still=True, scene=scene.name)
    except RuntimeError as error:
        raise PreviewError(f"第 {scene.frame_current} 帧渲染或写入失败：{error}") from error
    if result != {"FINISHED"}:
        raise PreviewError(f"第 {scene.frame_current} 帧的渲染被中断")
    if not target.is_file():
        raise PreviewError(f"第 {scene.frame_current} 帧没有产生数据文件，请检查磁盘空间与权限")
    passes = read_passes(target, (size[0] * SUPERSAMPLE, size[1] * SUPERSAMPLE))

    # 画面里有表面，编号或法线却整幅为 0，说明通道没有真正输出；继续画只会得到缺线的图。
    hit = passes["depth"] < MISS_DEPTH
    for key, label in (("object", "物体编号"), ("normal", "法线")):
        if hit.any() and not passes[key][hit].any():
            raise PreviewError(f"第 {scene.frame_current} 帧的{label}通道没有数据，{LOCALIZE_ADVICE}")
    return passes


def read_passes(path, size):
    """读取无压缩、单 part、32 位浮点的扫描线 EXR。

    返回 depth/object/material 三个 (高, 宽) 数组和 normal 一个 (高, 宽, 3) 数组。
    只支持 prepare_scene 写出的这一种布局，遇到其他布局直接报错而不猜测。
    """
    data = path.read_bytes()
    magic, version = struct.unpack_from("<iI", data)
    if magic != 20000630 or version & 0x1A00:     # 分块、深度或多 part 文件
        raise PreviewError("数据文件不是预期的单 part 扫描线 EXR，可能是未适配的 Blender 版本")
    header, position = {}, 8
    while data[position]:
        fields = []
        for _ in range(2):                        # 依次是属性名、类型名
            stop = data.index(b"\0", position)
            fields.append(data[position:stop].decode("utf-8", "replace"))
            position = stop + 1
        length, = struct.unpack_from("<i", data, position)
        header[fields[0]] = data[position + 4:position + 4 + length]
        position += 4 + length
    position += 1

    channels, cursor = [], 0
    while header["channels"][cursor]:
        stop = header["channels"].index(b"\0", cursor)
        channels.append(header["channels"][cursor:stop].decode("utf-8", "replace"))
        if struct.unpack_from("<i", header["channels"], stop + 1)[0] != 2:
            raise PreviewError("数据通道不是 32 位浮点")
        cursor = stop + 17                        # 名称结束符 1 字节 + 固定字段 16 字节
    x0, y0, x1, y1 = struct.unpack("<4i", header["dataWindow"])
    width, height = x1 - x0 + 1, y1 - y0 + 1
    if header["compression"] != b"\0" or (width, height) != size:
        raise PreviewError(f"数据文件的压缩方式或尺寸不符：{width}x{height}，应为 {size[0]}x{size[1]}")

    # 每行 = 行号 + 字节数 + 依次排列的各通道；跳过行偏移表后即为连续数据。
    stride = 2 + width * len(channels)
    position += 8 * height
    if len(data) < position + 4 * stride * height:
        raise PreviewError("数据文件不完整，可能是磁盘空间不足")
    rows = np.frombuffer(data, "<f4", stride * height, position).reshape(height, stride)[:, 2:]
    planes = rows.reshape(height, len(channels), width)

    found = {}
    for index, name in enumerate(channels):
        parts = name.rsplit(".", 2)               # “视图层.通道.分量”，视图层名本身可含点
        key = PASS_NAMES.get(parts[-2]) if len(parts) > 1 else None
        if key:
            found[key + ("." + parts[-1] if key == "normal" else "")] = planes[:, index]
    try:
        normal = np.stack([found["normal." + axis] for axis in "XYZ"], axis=-1)
        return {"depth": found["depth"], "object": found["object"],
                "material": found["material"], "normal": normal}
    except KeyError as error:
        raise PreviewError(f"缺少数据通道 {error}，现有 {channels}。可能是未适配的 Blender 版本，请改用手工视口预演") from error


# ---------------------------------------------------------------- 由数据通道求线

def draw_lines(passes, view_width, orthographic, crease_angle):
    """把一帧数据通道变成白底黑线灰度图。

    输入：read_passes 的结果；view_width 为单位深度处（正交则为整个）画面宽度；折线角度。
    返回：(高, 宽) uint8 图像，以及着墨比例 0–1。

    遮挡与凹凸用深度的二阶差分判断：透视下平面的 1/z 在屏幕上严格线性，
    二阶差分恒为 0，所以再倾斜的地面也不会出假线；正交下 z 本身线性，同理。
    """
    depth = passes["depth"]
    hit = depth < MISS_DEPTH
    if orthographic:
        far = depth[hit].max() + view_width if hit.any() else 0.0
        field, scale = np.where(hit, depth, far), np.float32(view_width)
    else:
        field = np.where(hit, 1.0 / np.maximum(depth, 1e-6), 0.0).astype(np.float32)
        scale = None

    outline = np.zeros(depth.shape, bool)
    detail = np.zeros(depth.shape, bool)
    cosine = math.cos(math.radians(crease_angle))
    for axis in (0, 1):
        def part(array, start, stop):
            """沿当前方向切片，其余维度保持不变。"""
            return array[(slice(None),) * axis + (slice(start, stop),)]

        before, middle, after = part(field, None, -2), part(field, 1, -1), part(field, 2, None)
        bend = np.abs(before - 2 * middle + after)
        reference = scale
        if reference is None:                     # 透视：换算成相对于该深度画面宽度的比例
            reference = np.maximum(np.maximum(before, middle), after) * view_width + 1e-12
        jump = bend / reference
        part(outline, 1, -1)[...] |= jump > OUTLINE_JUMP
        part(detail, 1, -1)[...] |= jump > DETAIL_JUMP

        # 相邻两像素：编号不同，或都命中且法线夹角超限，则两侧各画一像素。
        normal_dot = np.einsum("...i,...i", part(passes["normal"], None, -1), part(passes["normal"], 1, None))
        edge = (normal_dot < cosine) & part(hit, None, -1) & part(hit, 1, None)
        for key in ("object", "material"):
            edge |= part(passes[key], None, -1) != part(passes[key], 1, None)
        part(detail, None, -1)[...] |= edge
        part(detail, 1, None)[...] |= edge

    # 遮挡轮廓向右下各加粗一像素，缩小后仍是实黑线。
    thick = outline.copy()
    thick[1:] |= outline[:-1]
    thick[:, 1:] |= outline[:, :-1]
    ink = np.where(thick, 1.0, np.where(detail, DETAIL_INK, 0.0))
    height, width = (edge_length // SUPERSAMPLE for edge_length in ink.shape)
    ink = ink.reshape(height, SUPERSAMPLE, width, SUPERSAMPLE).mean(axis=(1, 3))
    coverage = float(ink.mean())                  # 在减淡之前统计，才能如实反映线条密度

    radius = 4                                    # 用积分图求 9x9 邻域平均墨色
    total = np.pad(ink, radius, mode="edge").cumsum(axis=0).cumsum(axis=1)
    total = np.pad(total, ((1, 0), (1, 0)))
    span = 2 * radius + 1
    local = (total[span:, span:] - total[:-span, span:] - total[span:, :-span] + total[:-span, :-span]) / span ** 2
    ink *= np.minimum(1.0, CROWDED_INK / np.maximum(local, 1e-6))
    return np.round(255 * (1 - ink)).astype(np.uint8), coverage


def write_png(path, image):
    """写 8 位灰度 PNG；以独占方式创建，遇到同名文件报错而不覆盖。"""
    height, width = image.shape
    raw = np.zeros((height, width + 1), np.uint8)  # 每行首字节 0 表示不使用滤波
    raw[:, 1:] = image

    def chunk(kind, body):
        """按 PNG 规范封装：长度、类型、内容、校验。"""
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    with open(path, "xb") as stream:
        stream.write(b"\x89PNG\r\n\x1a\n"
                     + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw.tobytes(), 6))
                     + chunk(b"IEND", b""))


# ---------------------------------------------------------------- 逐帧输出

def render_frames(scene, layer, start, end, size, crease_angle, out, rate):
    """逐帧出图并同步写 frames.csv。

    返回 {"blank": [...], "dense": [...], "cuts": [...]}，内容均为源帧号。
    全部帧都空白时报错，避免把白屏当作成功的预演。
    """
    report = {"blank": [], "dense": [], "cuts": []}
    folder = out / "frames"
    folder.mkdir()
    previous = None
    total = end - start + 1
    with (open(out / "frames.csv", "x", newline="", encoding="utf-8") as stream,
          tempfile.TemporaryDirectory(prefix=".passes-", dir=out) as scratch):
        writer = csv.writer(stream)
        writer.writerow(["output_frame", "file", "source_frame", "time_seconds", "camera", "camera_changed",
                         "camera_type", "lens_mm", "ortho_scale", "sensor_fit", "sensor_width_mm",
                         "sensor_height_mm", "shift_x", "shift_y", "clip_start", "clip_end",
                         "location_x", "location_y", "location_z",
                         "rotation_w", "rotation_x", "rotation_y", "rotation_z", "line_coverage"])
        for number, frame in enumerate(range(start, end + 1), 1):
            scene.frame_set(frame)
            camera = active_camera(scene, frame)
            graph = layer.depsgraph
            evaluated = camera.evaluated_get(graph)   # 含约束、驱动和动画后的最终值
            lens = evaluated.data
            # 投影矩阵首项的倒数即半个画面宽度，已包含传感器适配方式的影响。
            projection = evaluated.calc_matrix_camera(graph, x=size[0], y=size[1])
            orthographic = lens.type == "ORTHO"

            passes = render_passes(scene, Path(scratch) / "pass", size)
            image, coverage = draw_lines(passes, 2 / projection[0][0], orthographic, crease_angle)
            name = FRAME_PATTERN % number
            write_png(folder / name, image)

            changed = previous is not None and previous != camera.name
            previous = camera.name
            for key, flag in (("blank", coverage < BLANK_COVERAGE), ("dense", coverage > DENSE_COVERAGE),
                              ("cuts", changed)):
                if flag:
                    report[key].append(frame)
            location, rotation, _ = evaluated.matrix_world.decompose()
            numbers = [lens.lens, lens.ortho_scale, lens.sensor_fit, lens.sensor_width, lens.sensor_height,
                       lens.shift_x, lens.shift_y, lens.clip_start, lens.clip_end, *location, *rotation, coverage]
            writer.writerow([number, f"frames/{name}", frame, f"{float((number - 1) / rate):.6f}",
                             camera.name, int(changed), lens.type,
                             *(f"{v:.6f}" if isinstance(v, float) else v for v in numbers)])
            stream.flush()
            print(f"[线稿] {number}/{total} 源帧 {frame} 相机 {camera.name}", flush=True)
    if len(report["blank"]) == total:
        raise PreviewError("所有帧都没有可见边线；请检查相机朝向、裁剪距离和物体的渲染可见性")
    return report


def check_sequence(folder, total):
    """合成前确认第 1 到 total 帧的图片齐全且非空，缺任何一帧都报错。

    FFmpeg 读图片序列时，缺首帧会顺延到后面的编号，缺中间帧会提前结束，
    两种情况都可能返回成功，所以必须在调用之前自行核对。
    """
    missing = [number for number in range(1, total + 1)
               if not (folder / (FRAME_PATTERN % number)).is_file()
               or not (folder / (FRAME_PATTERN % number)).stat().st_size]
    if missing:
        raise PreviewError(f"帧序列不完整，共缺 {len(missing)} 帧，最前面的是输出帧 {missing[:5]}")


def encode_mp4(ffmpeg, out, rate, total, size):
    """把 PNG 序列按原帧率合成 preview.partial.mp4，并在有 ffprobe 时核对结果。

    在 frames 目录内用相对路径调用，避免输出目录名中的 % 被当作序号格式；
    参数以列表传递，不经过 shell。起始编号只允许为 1，解码出错立即失败。
    返回写入汇总的信息；改成正式文件名由 finish 在最后完成。
    """
    folder, partial = out / "frames", out / "preview.partial.mp4"
    check_sequence(folder, total)
    fps = f"{rate.numerator}/{rate.denominator}"
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-n", "-xerror",
               "-framerate", fps, "-start_number", "1", "-start_number_range", "1", "-i", FRAME_PATTERN,
               "-frames:v", str(total), "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
               "-pix_fmt", "yuv420p", "-movflags", "+faststart", os.path.join("..", partial.name)]
    done = subprocess.run(command, cwd=folder, capture_output=True, text=True, errors="replace")
    if done.returncode or not partial.is_file():
        raise PreviewError(f"FFmpeg 合成失败，退出码 {done.returncode}，PNG 序列已保留：{done.stderr.strip()[-800:]}")

    info = {"file": "preview.mp4", "codec": "h264", "pixel_format": "yuv420p", "verified": False}
    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        probe = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries",
             "stream=codec_name,pix_fmt,width,height,r_frame_rate,nb_read_packets", "-of", "json", partial.name],
            cwd=out, capture_output=True, text=True, errors="replace")
        if probe.returncode:
            raise PreviewError(f"ffprobe 核对失败，退出码 {probe.returncode}：{probe.stderr.strip()[-400:]}")
        try:
            stream = json.loads(probe.stdout)["streams"][0]
            actual = (stream["codec_name"], stream["pix_fmt"], stream["width"], stream["height"],
                      Fraction(stream["r_frame_rate"]), int(stream["nb_read_packets"]))
        except (ValueError, KeyError, IndexError) as error:
            raise PreviewError(f"ffprobe 的结果无法识别：{probe.stdout.strip()[-400:]}") from error
        expected = ("h264", "yuv420p", *size, rate, total)
        if actual != expected:
            raise PreviewError(f"MP4 与预期不符：实际 {actual}，应为 {expected}")
        info["verified"] = True
    return info


def write_new(path, text):
    """新建文本文件并落盘，同名文件已存在则报错且不碰它。

    写到一半失败时删掉自己留下的残片再抛出，避免看起来像完整文件。
    """
    stream = open(path, "x", encoding="utf-8", newline="\n")   # 在 try 之外打开，已有文件不会被下面误删
    try:
        with stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
    except OSError:
        path.unlink(missing_ok=True)
        raise


def srt_edges(total, rate):
    """计算审片字幕的时间边界，返回 total + 1 个整数毫秒，第 n 帧占用第 n-1 到第 n 个边界。

    输入为总帧数和精确帧率分数。每个边界都从首帧 0 直接换算，误差不会逐帧累积，
    相邻两条共用同一边界，中间没有空隙。统一向下取整，使编号不晚于画面。
    24 fps 的第 2 帧在 41.667 毫秒出现，若四舍五入成 42，这一帧仍会显示上一帧的编号。
    SRT 只能精确到毫秒，每帧短于 1 毫秒会出现零长度字幕，满 100 小时则写不进时间码，
    这两种情况抛 PreviewError，不输出近似结果。
    """
    if rate > 1000:
        raise PreviewError(f"帧率 {rate} 高于每秒 1000 帧，SRT 的毫秒时间码无法逐帧表达，请去掉 --review-srt")
    edges = [number * 1000 * rate.denominator // rate.numerator for number in range(total + 1)]
    if edges[-1] >= 100 * 3600 * 1000:
        raise PreviewError("片长达到 100 小时，超出 SRT 时间码范围，请去掉 --review-srt 或缩短帧段")
    return edges


def write_review_srt(path, start, total, rate):
    """写出审片字幕，每帧一条，内容固定为“F 输出帧号 / SRC 源帧号”。

    输入为新文件路径、起始源帧、总帧数、精确帧率。编号与 frames.csv 的 output_frame、source_frame 一致。
    只写数字，不写相机名、场景名等来自工程的文字，避免私人信息或特殊字符进入字幕。
    """
    def stamp(value):
        """毫秒整数转为 SRT 时间码 时:分:秒,毫秒。"""
        minutes, rest = divmod(value, 60000)
        return f"{minutes // 60:02d}:{minutes % 60:02d}:{rest // 1000:02d},{rest % 1000:03d}"

    edges = srt_edges(total, rate)
    write_new(path, "\n".join(
        f"{number}\n{stamp(edges[number - 1])} --> {stamp(edges[number])}\nF {number} / SRC {start + number - 1}\n"
        for number in range(1, total + 1)))


def finish(out, marker, summary):
    """收尾的唯一出口，顺序不可调换：汇总写临时名并落盘 → 各文件改成正式名 → 移除标记。

    改名在同一目录内进行，正式文件要么完整存在，要么不存在。
    任何一步失败都会抛出 OSError，此时标记仍在，即使正式文件已经就位也按未完成处理。
    """
    partial = out / "preview.partial.json"
    write_new(partial, json.dumps(summary, ensure_ascii=False, indent=2))
    if summary["mp4"]:
        os.rename(out / "preview.partial.mp4", out / summary["mp4"]["file"])
    if summary["review_srt"]:
        os.rename(out / REVIEW_SRT_PARTIAL, out / summary["review_srt"])
    os.rename(partial, out / "preview.json")
    marker.unlink()


# ---------------------------------------------------------------- 入口

def run(argv):
    """解析参数、完成全部校验并准备场景，然后建目录交给 produce。仅限后台进程。"""
    require_background()
    split = argv.index("--") if "--" in argv else len(argv)
    args = parse_args(argv[split + 1:])
    ffmpeg = check_launch(args, argv[:split])
    out = Path(args.out).absolute()
    warnings = []

    if args.demo:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        sys.dont_write_bytecode = True            # 不在技能目录里留下 __pycache__
        import demo_scene
        demo_scene.build()
    scene, layer, start, end = pick_scene(args, warnings)
    size = output_size(scene.render, args.width)
    rate = frame_rate(scene.render)
    if args.review_srt:
        srt_edges(end - start + 1, rate)          # 建目录之前先确认时间码能表达，不行就在这里报错
    source = {"file": "demo.blend" if args.demo else os.path.basename(bpy.data.filepath),
              "scene": scene.name, "view_layer": layer.name, "demo": args.demo}

    out.mkdir(parents=True)                       # 目录若在校验后被他人创建，这里仍会报错
    try:
        produce(args, ffmpeg, out, scene, layer, start, end, size, rate, source, warnings)
    except Exception:
        print(f"[提示] 本次未完成，已生成的部分保留在 {out}，请勿当作成片使用", file=sys.stderr, flush=True)
        raise


def produce(args, ffmpeg, out, scene, layer, start, end, size, rate, source, warnings):
    """在已建好的空目录 out 里产出全部文件。先放 INCOMPLETE 标记，全部成功后由 finish 移除。"""
    marker = out / "INCOMPLETE"
    marker.write_text("只要本文件还在，这次预演就没有完成，目录里的任何内容都不能当作成片使用。\n", encoding="utf-8")
    if args.demo:                                 # 必须在 prepare_scene 之前保存，保留正常材质与设置
        try:
            bpy.ops.wm.save_as_mainfile(filepath=str(out / "demo.blend"), copy=True)
        except RuntimeError as error:
            raise PreviewError(f"demo.blend 保存失败，请检查磁盘空间与权限：{error}") from error

    prepare_scene(scene, layer, size, args.keep_materials, warnings)
    report = render_frames(scene, layer, start, end, size, args.crease_angle, out, rate)
    total = end - start + 1
    video = encode_mp4(ffmpeg, out, rate, total, size) if ffmpeg else None
    if args.review_srt:
        write_review_srt(out / REVIEW_SRT_PARTIAL, start, total, rate)

    if report["blank"]:
        warnings.append(f"有 {len(report['blank'])} 帧几乎没有边线，可能穿模或贴近纯平面，需人工查看")
    if report["dense"]:
        warnings.append(f"有 {len(report['dense'])} 帧线条过密，建议加大 --width 或 --crease-angle")
    if video and not video["verified"]:
        warnings.append("没有 ffprobe，MP4 的帧数与帧率未经核对")
    summary = {"status": "complete", "source": source, "blender": bpy.app.version_string,
               "start": start, "end": end, "frames": total, "fps": f"{rate.numerator}/{rate.denominator}",
               "width": size[0], "height": size[1], "crease_angle": args.crease_angle,
               "keep_materials": args.keep_materials, "mp4": video,
               "review_srt": REVIEW_SRT if args.review_srt else None,
               "blank_frames": report["blank"], "dense_frames": report["dense"],
               "camera_cuts": report["cuts"], "warnings": warnings}
    for text in warnings:
        print(f"[警告] {text}")
    finish(out, marker, summary)
    print(f"[完成] {total} 帧，{size[0]}x{size[1]}，{rate} fps → {out}", flush=True)


def main():
    """命令行入口。后台失败时无论是否写了 --python-exit-code 都返回非 0。

    图形界面中误运行时只提示。通常抛出异常，让文本编辑器显示错误；但若启动时带了
    --python-exit-code，未处理的异常会使 Blender 退出，此时改为打印后直接返回。
    """
    try:
        require_background()
    except PreviewError as error:
        if "--python-exit-code" not in sys.argv:
            raise
        print(f"[失败] {error}", file=sys.stderr, flush=True)
        return
    for stream in (sys.stdout, sys.stderr):       # C 语言环境下也能输出中文而不中断
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        run(sys.argv)
    except PreviewError as error:
        print(f"[失败] {error}", file=sys.stderr, flush=True)
        sys.exit(2)
    except OSError as error:
        print(f"[失败] 文件读写出错：{error}", file=sys.stderr, flush=True)
        sys.exit(2)
    except Exception:
        traceback.print_exc()
        print("[失败] 未预期的错误，本次没有产生可用预演", file=sys.stderr, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
