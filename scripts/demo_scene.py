# SPDX-License-Identifier: MIT
"""原创小样“钟塔小院”：供 line_preview.py --demo 使用的程序化街区与一镜到底的相机。

职责
    用纯几何代码搭出街道、拱门、门柱、喷泉、连廊和钟塔，不引用任何外部模型、贴图或字体，
    也不对应任何真实地点。build() 之后场景仍可在 Blender 中正常编辑、打光和试渲彩样。

镜头
    10 秒、24 fps、240 帧，无剪切，焦距全程固定：沿街走近拱门并看到钟塔 → 左门柱与围墙
    贴近镜头，整幅画面被石材挡住 → 柱边扫过，露出院内喷泉、连廊与钟塔 → 穿过门洞后
    缓慢收住，钟塔连同转动的风向标完整入画。

坐标约定
    单位米，Z 向上；临街围墙位于 Y=0，街道在 -Y 一侧，院落在 +Y 一侧。

限制
    build() 会清空当前 Blender 会话，因此只能在未载入用户文件的后台进程里调用；
    在图形界面中直接调用会报错，不会改动任何场景。
"""

import math

import bmesh
import bpy
from mathutils import Matrix, Vector

FRAMES = 240
FOUNTAIN = (-0.8, 11.0, 0.0)
# 相机途经点：第 4 点贴近左门柱形成整幅遮挡，其后绕过柱角穿过门洞。
CAMERA_PATH = ((-10.2, -8.4, 1.58), (-6.9, -5.4, 1.62), (-4.2, -2.6, 1.65), (-2.75, -1.36, 1.66),
               (-1.25, -0.95, 1.68), (-0.4, 0.15, 1.7), (0.0, 1.3, 1.72))
# 固定焦距。更长会切掉风向标或喷泉，更短则左门柱盖不满画面。
CAMERA_LENS = 25
# 视线目标：(帧, 位置)。目标始终在远处，画面转动才会平缓。
# 最后两个高度是按投影解出的，使第 181 帧起风向标顶端之上始终留 5%–6% 的天空。
TARGET_KEYS = ((1, (0.8, 6.5, 3.9)), (130, (-0.6, 11.0, 3.0)), (182, (2.6, 20.0, 4.43)), (FRAMES, (3.2, 22.0, 5.21)))

# 名称: (基础色, 粗糙度, 自发光强度)。不同材质相接处也会成为线稿里的边线。
MATERIALS = {
    "Stone": ((0.62, 0.53, 0.41), 0.85, 0), "Stone Light": ((0.76, 0.68, 0.55), 0.8, 0),
    "Plaster": ((0.80, 0.62, 0.42), 0.9, 0), "Plaster Rose": ((0.70, 0.42, 0.34), 0.9, 0),
    "Trim": ((0.88, 0.84, 0.76), 0.7, 0), "Roof": ((0.32, 0.13, 0.09), 0.8, 0),
    "Slate": ((0.12, 0.16, 0.20), 0.6, 0), "Wood": ((0.10, 0.20, 0.19), 0.6, 0),
    "Glass": ((0.06, 0.10, 0.14), 0.1, 0), "Iron": ((0.03, 0.035, 0.04), 0.45, 0),
    "Lamp Glow": ((1.0, 0.72, 0.36), 0.5, 4), "Brass": ((0.70, 0.45, 0.13), 0.3, 0),
    "Paving": ((0.42, 0.39, 0.35), 0.9, 0), "Paving Warm": ((0.46, 0.41, 0.35), 0.9, 0),
    "Paving Dark": ((0.28, 0.27, 0.26), 0.9, 0),
    "Road": ((0.15, 0.15, 0.16), 0.95, 0), "Leaf": ((0.10, 0.22, 0.07), 0.9, 0), "Bark": ((0.16, 0.10, 0.06), 0.95, 0),
    "Water": ((0.10, 0.28, 0.32), 0.08, 0), "Dial": ((0.93, 0.90, 0.80), 0.6, 0),
}


class Shape:
    """把许多简单体块累积成一个网格物体，减少物体数量并保留多材质。

    at 是当前局部坐标到世界坐标的矩阵：立面统一按“正面朝 -Y、墙面在 y=0”编写，
    换朝向时只改 at。finish() 之前不产生任何 Blender 数据。
    """

    def __init__(self):
        self.vertices, self.faces, self.slots, self.names = [], [], [], []
        self.at = Matrix()

    def add(self, vertices, faces, material):
        """追加一块几何；面内顶点序号从 0 计。"""
        base = len(self.vertices)
        self.vertices += [self.at @ Vector(v) for v in vertices]
        self.faces += [[base + i for i in face] for face in faces]
        if material not in self.names:
            self.names.append(material)
        self.slots += [self.names.index(material)] * len(faces)

    def box(self, x0, x1, y0, y1, z0, z1, material):
        """轴对齐长方体。"""
        self.prism([(x0, z0), (x1, z0), (x1, z1), (x0, z1)], y0, y1, material)

    def prism(self, outline, start, stop, material, axis="y"):
        """把平面轮廓沿一轴拉伸；axis 为 y 时轮廓是 (x, z)，为 x 时轮廓是 (y, z)。"""
        position = (lambda u, v, a: (u, a, v)) if axis == "y" else (lambda u, v, a: (a, u, v))
        n = len(outline)
        sides = [[i, (i + 1) % n, n + (i + 1) % n, n + i] for i in range(n)]
        self.add([position(u, v, a) for a in (start, stop) for u, v in outline],
                 [list(range(n)), list(range(2 * n - 1, n - 1, -1)), *sides], material)

    def lathe(self, profile, material, x=0.0, y=0.0, segments=24, turn=0.0, ring=False):
        """把 (半径, 高度) 轮廓绕竖轴旋转；半径为 0 处收成一点。

        默认给首尾开口封面；ring=True 时改为首尾相接，得到中空的环。
        """
        vertices, loops, faces = [], [], []
        for radius, z in profile:
            count = 1 if radius < 1e-6 else segments
            loops.append(range(len(vertices), len(vertices) + count))
            vertices += [(x + radius * math.cos(turn + math.tau * i / segments),
                          y + radius * math.sin(turn + math.tau * i / segments), z) for i in range(count)]
        for low, high in zip(loops, loops[1:] + (loops[:1] if ring else [])):
            for i in range(segments):
                j = (i + 1) % segments
                quad = [low[i % len(low)], low[j % len(low)], high[j % len(high)], high[i % len(high)]]
                face = list(dict.fromkeys(quad))   # 收尖处去掉重复顶点，四边形变三角形
                if len(face) > 2:
                    faces.append(face)
        if not ring:
            faces += [list(loop) for loop in (loops[0], loops[-1]) if len(loop) > 1]
        self.add(vertices, faces, material)

    def finish(self, name, collection):
        """生成物体：统一法线朝外，按 30° 区分光滑面与硬边。返回新物体。"""
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(self.vertices, [], self.faces)
        for material in self.names:
            mesh.materials.append(bpy.data.materials[material])
        mesh.polygons.foreach_set("material_index", self.slots)
        work = bmesh.new()
        work.from_mesh(mesh)
        bmesh.ops.recalc_face_normals(work, faces=work.faces)
        work.to_mesh(mesh)
        work.free()
        if hasattr(mesh, "set_sharp_from_angle"):  # 旧版没有此接口时保持平直着色，不影响线稿
            mesh.shade_smooth()
            mesh.set_sharp_from_angle(angle=math.radians(30))
        return place(name, mesh, collection)


def place(name, data, collection, location=(0, 0, 0)):
    """新建物体并放入集合；重复传入同一网格即为共享数据的副本。"""
    obj = bpy.data.objects.new(name, data)
    obj.location = location
    collection.objects.link(obj)
    return obj


def turned(degrees, axis="Z"):
    """绕局部轴旋转的矩阵。"""
    return Matrix.Rotation(math.radians(degrees), 4, axis)


def facing(x, y, degrees):
    """立面局部坐标系：原点在 (x, y)，绕竖轴转 degrees；0 朝 -Y，90 朝 +X，-90 朝 -X。"""
    return Matrix.Translation((x, y, 0)) @ turned(degrees)


def arc(radius, height, steps=20, start=180.0, stop=0.0):
    """返回圆弧上的 (x, z) 点，圆心在 (0, height)；默认从左到右的上半圆。"""
    angles = (math.radians(start + (stop - start) * i / steps) for i in range(steps + 1))
    return [(radius * math.cos(a), height + radius * math.sin(a)) for a in angles]


# ---------------------------------------------------------------- 建筑构件

def window(s, x, z, width, height, shutters=False):
    """带窗套、窗台、窗楣、窗棂的窗；x 为中心，z 为窗洞下沿。"""
    a, b, top = x - width / 2, x + width / 2, z + height
    s.box(a, b, -0.03, 0.05, z, top, "Glass")
    s.box(a - 0.14, a, -0.12, 0.05, z, top, "Trim")
    s.box(b, b + 0.14, -0.12, 0.05, z, top, "Trim")
    s.box(a - 0.22, b + 0.22, -0.2, 0.05, top, top + 0.16, "Trim")
    s.box(a - 0.26, b + 0.26, -0.26, 0.05, z - 0.13, z, "Trim")
    s.box(x - 0.03, x + 0.03, -0.07, 0.04, z, top, "Wood")
    for part in (0.36, 0.7):
        s.box(a, b, -0.065, 0.04, z + height * part - 0.025, z + height * part + 0.025, "Wood")
    if shutters:
        for side in (a - 0.16 - width / 2, b + 0.16):
            s.box(side, side + width / 2, -0.075, 0.05, z, top, "Wood")
            for low, high in ((0.06, 0.46), (0.54, 0.94)):   # 每扇两块凸起的芯板
                s.box(side + 0.07, side + width / 2 - 0.07, -0.11, 0.05, z + height * low, z + height * high, "Wood")


def door(s, x, width=1.2, height=2.35):
    """带两级台阶、门套、三角门头和门芯板的木门；x 为中心。门扇略凸出，避免被勒脚埋住。"""
    s.box(x - width, x + width, -0.75, 0, 0, 0.14, "Stone Light")
    s.box(x - width * 0.8, x + width * 0.8, -0.42, 0, 0.14, 0.28, "Stone Light")
    a, b, top = x - width / 2, x + width / 2, 0.28 + height
    s.box(a, b, -0.1, 0.05, 0.28, top, "Wood")
    for left in (a + 0.1, x + 0.06):
        for low, high in ((0.45, 1.1), (1.25, top - 0.15)):
            s.box(left, left + width / 2 - 0.16, -0.14, 0.05, low, high, "Wood")
    s.box(a - 0.2, a, -0.2, 0.05, 0.28, top, "Trim")
    s.box(b, b + 0.2, -0.2, 0.05, 0.28, top, "Trim")
    s.prism([(a - 0.4, top), (b + 0.4, top), (b + 0.4, top + 0.18), (x, top + 0.62), (a - 0.4, top + 0.18)],
            -0.34, 0.05, "Trim")
    s.box(x + 0.02, x + 0.05, -0.19, 0, 1.25, 1.45, "Brass")


def house(name, collection, at, width, depth, floors, bays, wall, door_bay=None, roof="Roof", shutters=True):
    """临街住宅：勒脚、腰线、檐口、成排门窗、双坡屋顶、老虎窗和烟囱。"""
    s, story = Shape(), 3.2
    s.at = at
    half, top = width / 2, floors * story + 0.5
    s.box(-half, half, 0, depth, 0, top, wall)
    s.box(-half - 0.08, half + 0.08, -0.08, depth + 0.08, 0, 0.5, "Stone")
    for level in range(1, floors):
        z = level * story + 0.18
        s.box(-half - 0.06, half + 0.06, -0.1, depth + 0.06, z, z + 0.18, "Trim")
    s.box(-half - 0.14, half + 0.14, -0.2, depth + 0.14, top - 0.3, top - 0.12, "Trim")
    s.box(-half - 0.28, half + 0.28, -0.36, depth + 0.28, top - 0.12, top + 0.08, "Trim")

    step, rise = width / bays, depth * 0.36
    for bay in range(bays):
        x = -half + step * (bay + 0.5)
        for level in range(floors):
            if level == 0 and bay == door_bay:
                door(s, x)
            else:
                window(s, x, level * story + 1.15, 1.05, 1.55, shutters)
    s.prism([(-0.42, top + 0.08), (depth + 0.35, top + 0.08), (depth / 2, top + 0.08 + rise)],
            -half - 0.3, half + 0.3, roof, axis="x")
    for x in (-half * 0.5, half * 0.5):           # 老虎窗
        base = top + 0.35
        s.box(x - 0.65, x + 0.65, 0.45, depth / 2, base, base + 1.15, wall)
        s.prism([(x - 0.85, base + 1.15), (x + 0.85, base + 1.15), (x, base + 1.75)], 0.3, depth / 2, roof)
        s.box(x - 0.38, x + 0.38, 0.38, 0.5, base + 0.2, base + 1.0, "Glass")
        s.box(x - 0.03, x + 0.03, 0.34, 0.5, base + 0.2, base + 1.0, "Trim")
    for x in (-half + 0.8, half - 0.8):           # 烟囱
        y, cap = depth * 0.55, top + rise + 0.7
        s.box(x - 0.32, x + 0.32, y, y + 0.7, top, cap, "Stone")
        s.box(x - 0.42, x + 0.42, y - 0.1, y + 0.8, cap, cap + 0.18, "Trim")
    return s.finish(name, collection)


def gate(collection):
    """临街拱门：两根分层砌筑的门柱、带拱心石的拱圈、山花、吊灯、围墙和敞开的铁门。

    左门柱是转场时贴近镜头的实体前景，石缝保证画面被挡满时仍能读出材质尺度。
    """
    s = Shape()
    for x0, x1 in ((-3.1, -1.8), (1.8, 3.1)):
        s.box(x0 - 0.1, x1 + 0.1, -0.65, 0.65, 0, 0.45, "Stone")
        for row in range(10):                     # 每层石块之间有 3 厘米深色凹缝
            z = 0.45 + row * 0.5
            s.box(x0 + 0.03, x1 - 0.03, -0.52, 0.52, z, z + 0.03, "Paving Dark")
            s.box(x0, x1, -0.55, 0.55, z + 0.03, z + 0.5, "Stone" if row % 2 else "Stone Light")
            seam = x0 + (0.45 if row % 2 else 0.85)  # 竖缝左右错开
            s.box(seam, seam + 0.025, -0.552, 0.552, z + 0.025, z + 0.505, "Paving Dark")
        s.box(x0 - 0.14, x1 + 0.14, -0.7, 0.7, 5.45, 5.75, "Trim")
        s.lathe([(0.4, 5.75), (0.4, 5.9), (0.16, 6.0), (0.16, 6.1), (0.3, 6.2), (0.38, 6.4), (0.3, 6.62), (0, 6.75)],
                "Stone Light", (x0 + x1) / 2)

    s.prism([(-1.8, 0), (-1.6, 0), *arc(1.6, 3.0), (1.6, 0), (1.8, 0), (1.8, 5.45), (-1.8, 5.45)], -0.4, 0.4, "Stone")
    wedge = 180 / 13
    for i in range(13):                           # 拱圈石，深浅相间；正中一块为拱心石
        begin, key = 180 - i * wedge, i == 6
        outline = arc(1.58, 3.0, 3, begin, begin - wedge) + arc(2.2 if key else 2.02, 3.0, 3, begin - wedge, begin)
        s.prism(outline, -0.54 if key else -0.47, 0.47, "Trim" if key or i % 2 else "Stone Light")
    s.box(-1.9, 1.9, -0.6, 0.6, 5.45, 5.7, "Trim")
    s.prism([(-1.9, 5.7), (1.9, 5.7), (0, 6.75)], -0.5, 0.5, "Stone Light")
    s.box(-0.02, 0.02, -0.02, 0.02, 4.15, 4.6, "Iron")
    lantern(s, 0, 0, 3.6)

    for x0, x1 in ((-7.5, -3.1), (3.1, 9.0)):     # 两侧围墙、壁柱与压顶
        s.box(x0, x1, -0.2, 0.2, 0, 3.0, "Plaster")
        s.box(x0 - 0.04, x1 + 0.04, -0.28, 0.28, 0, 0.5, "Stone")   # 两端略长，避免与墙端共面
        s.box(x0, x1, -0.34, 0.34, 3.0, 3.16, "Trim")
        s.prism([(-0.28, 3.16), (0.28, 3.16), (0, 3.42)], x0, x1, "Roof", axis="x")
        for i in (1, 2):
            x = x0 + (x1 - x0) * i / 3
            s.box(x - 0.2, x + 0.2, -0.3, 0.3, 0.5, 3.0, "Stone Light")
        for i in (1, 3, 5):                       # 每段墙面一个拱形壁龛
            s.at = facing(x0 + (x1 - x0) * i / 6, 0, 0)
            s.prism([(-0.42, 0.95), *arc(0.42, 2.1, 16), (0.42, 0.95)], -0.215, 0, "Plaster Rose")
            s.prism([(-0.42, 0.95), *arc(0.42, 2.1, 16), (0.42, 0.95), (0.5, 0.95), *arc(0.5, 2.1, 16, 0, 180),
                     (-0.5, 0.95)], -0.26, 0, "Trim")
            s.box(-0.52, 0.52, -0.32, 0, 0.85, 0.95, "Trim")
        s.at = Matrix()
    s.finish("Gate and Wall", collection)

    leaf = Shape()
    for side in (-1, 1):                          # 门扇向院内敞开，贴着两侧门洞
        leaf.at = facing(side * 1.62, 0.42, 90 - side * 8)
        for z in (0.15, 1.1, 2.3):
            leaf.box(0, 1.5, -0.025, 0.025, z, z + 0.06, "Iron")
        for i in range(11):
            x = i * 0.147
            leaf.box(x, x + 0.03, -0.015, 0.015, 0.08, 2.55 + 0.3 * math.sin(math.pi * i / 10), "Iron")
    leaf.finish("Iron Gate", collection)


def clock_tower(collection, x, y):
    """钟塔：基座门洞、腰线、四面钟盘、透空钟室、铜钟和四坡尖顶；另有缓慢转动的风向标。"""
    s = Shape()
    base = s.at = facing(x, y, 0)
    s.box(-2.03, 2.03, -2.03, 2.03, 0, 0.7, "Stone")
    s.box(-1.95, 1.95, -1.95, 1.95, 0.7, 8.2, "Plaster")
    for z, out in ((3.3, 2.08), (5.4, 2.08), (8.2, 2.2), (8.38, 2.35)):
        s.box(-out, out, -out, out, z, z + 0.2, "Trim")
    s.box(-1.7, 1.7, -1.7, 1.7, 8.58, 8.9, "Stone")
    s.box(-2.0, 2.0, -2.0, 2.0, 10.9, 11.1, "Trim")
    s.lathe([(2.95, 11.1), (2.2, 11.55), (0.12, 13.6), (0.12, 13.75)], "Slate", segments=4, turn=math.pi / 4)
    s.lathe([(0.04, 13.6), (0.04, 14.7)], "Brass", segments=12)
    s.lathe([(0, 13.74), (0.14, 13.82), (0.2, 13.94), (0.14, 14.06), (0, 14.14)], "Brass")
    s.lathe([(0.62, 9.35), (0.5, 9.5), (0.36, 10.0), (0.2, 10.25), (0, 10.3)], "Brass")
    s.box(-1.6, 1.6, -0.06, 0.06, 10.3, 10.45, "Wood")
    s.box(1.9, 5.1, 0.8, 1.2, 0, 3.4, "Plaster")  # 与东翼之间的院墙
    s.box(1.9, 5.1, 0.68, 1.32, 3.4, 3.58, "Trim")

    for quarter in range(4):
        side_at = base @ turned(90 * quarter)
        wall_at = side_at @ Matrix.Translation((0, -1.95, 0))
        s.at = side_at
        for row in range(14):                     # 角部隅石：每面只砌左角，长短边逐层互换，避开两道腰线
            z, (along, back) = 0.75 + row * 0.52, (0.55, 0.35) if row % 2 else (0.35, 0.55)
            if all(abs(z + 0.22 - band) > 0.35 for band in (3.4, 5.5)):
                s.box(-2.0, -2.0 + along, -2.0, -2.0 + back, z, z + 0.45, "Stone Light")
        # 钟室：四片拱形墙首尾相抵围成透空的方盒；右端各让出一个墙厚，避免转角处表面重合而渲出黑斑
        s.prism([(-1.7, 8.9), (-1.0, 8.9), *arc(1.0, 9.6, 16), (1.0, 8.9), (1.42, 8.9), (1.42, 10.9), (-1.7, 10.9)],
                -1.7, -1.42, "Plaster")
        s.box(-1.0, 1.0, -1.66, -1.58, 9.22, 9.3, "Iron")

        s.at = wall_at
        window(s, 0, 3.8, 0.7, 1.2)
        if quarter == 0:
            door(s, 0, 1.3, 2.3)
        # 钟盘：把旋转体放倒，局部 Z 朝墙外，局部 Y 朝上
        dial_at = s.at = wall_at @ Matrix.Translation((0, 0, 6.9)) @ turned(90, "X")
        s.lathe([(1.03, 0), (1.03, 0.085)], "Dial", segments=48)
        s.lathe([(1.02, 0), (1.22, 0), (1.22, 0.14), (1.02, 0.14)], "Trim", segments=48, ring=True)
        for hour in range(12):
            s.at = dial_at @ turned(-30 * hour)
            half = 0.05 if hour % 3 == 0 else 0.025
            s.box(-half, half, 0.74, 0.94, 0.05, 0.11, "Iron")
        for angle, length, half in ((10.15 * 30, 0.5, 0.05), (9 * 6, 0.78, 0.03)):   # 十点零九分
            s.at = dial_at @ turned(-angle)
            s.box(-half, half, -0.12, length, 0.1, 0.15, "Iron")
    s.finish("Clock Tower", collection)

    vane = Shape()
    vane.box(-0.75, 0.55, -0.015, 0.015, -0.02, 0.02, "Brass")
    vane.prism([(0.55, -0.14), (0.9, 0), (0.55, 0.14)], -0.015, 0.015, "Brass")
    vane.prism([(-0.95, -0.2), (-0.6, 0), (-0.95, 0.2), (-0.75, 0)], -0.015, 0.015, "Brass")
    turning = vane.finish("Weather Vane", collection)
    turning.location = (x, y, 14.6)
    for frame, degrees in ((1, 10), (FRAMES, 75)):
        turning.rotation_euler.z = math.radians(degrees)
        turning.keyframe_insert("rotation_euler", index=2, frame=frame)


def arcade(collection, at, bays):
    """一侧连廊：圆柱、连续拱券、后墙门窗和单坡屋顶；每跨 3 米，向 -Y 敞开。"""
    s, bay = Shape(), 3.0
    s.at = at
    half = bays * bay / 2
    s.box(-half, half, 2.8, 3.2, 0, 5.2, "Plaster Rose")
    s.box(-half - 0.2, half + 0.2, -0.35, 3.2, 0, 0.16, "Stone Light")
    for i in range(bays + 1):
        x = -half + i * bay
        s.box(x - 0.3, x + 0.3, -0.28, 0.28, 0.16, 0.42, "Stone")
        s.lathe([(0.24, 0.42), (0.24, 0.5), (0.18, 0.58), (0.16, 2.45), (0.2, 2.5), (0.27, 2.62)], "Stone Light", x)
        s.box(x - 0.3, x + 0.3, -0.28, 0.28, 2.62, 2.8, "Trim")
    for i in range(bays):
        middle = at @ Matrix.Translation((-half + (i + 0.5) * bay, 0, 0))
        s.at = middle
        s.prism([(-1.5, 2.8), *arc(1.22, 2.8, 16), (1.5, 2.8), (1.5, 4.5), (-1.5, 4.5)], -0.2, 0.2, "Plaster Rose")
        s.prism(arc(1.22, 2.8, 16) + arc(1.4, 2.8, 16, 0, 180), -0.26, -0.19, "Trim")
        s.at = middle @ Matrix.Translation((0, 2.8, 0))
        if i % 2:
            door(s, 0, 1.1, 2.1)
        else:
            window(s, 0, 1.2, 1.1, 1.5)
    s.at = at
    s.box(-half - 0.1, half + 0.1, -0.34, 0.2, 4.5, 4.7, "Trim")
    s.prism([(-0.5, 4.7), (3.2, 4.7), (3.2, 6.1)], -half - 0.2, half + 0.2, "Roof", axis="x")
    return s.finish("Arcade", collection)


# ---------------------------------------------------------------- 街具、绿植与地面

def lantern(s, x, y, z):
    """四角铁框玻璃灯笼，z 为底部高度。"""
    square = {"segments": 4, "turn": math.pi / 4}
    s.lathe([(0.1, z - 0.06), (0.17, z)], "Iron", x, y, **square)
    s.lathe([(0.15, z), (0.23, z + 0.42)], "Lamp Glow", x, y, **square)
    for dx in (-1, 1):
        for dy in (-1, 1):                        # 四根随灯罩外倾的角条
            s.add([(x + dx * (r + a), y + dy * (r + b), h) for r, h in ((0.1, z), (0.16, z + 0.42))
                   for a, b in ((0, 0), (0.025, 0), (0.025, 0.025), (0, 0.025))],
                  [[0, 1, 2, 3], [4, 5, 6, 7], [0, 1, 5, 4], [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7]], "Iron")
    s.lathe([(0.32, z + 0.42), (0.3, z + 0.47), (0.08, z + 0.64), (0.05, z + 0.72), (0, z + 0.78)],
            "Iron", x, y, **square)


def repeat(s, name, collection, positions):
    """把 s 生成为物体并摆到 positions 的每一处，各处共享同一网格。"""
    first = s.finish(name, collection)
    first.location = positions[0]
    for location in positions[1:]:
        place(name, first.data, collection, location)


def lamp_posts(collection, positions):
    """铸铁路灯。"""
    s = Shape()
    s.lathe([(0.24, 0), (0.24, 0.12), (0.17, 0.2), (0.15, 0.6), (0.09, 0.75), (0.06, 0.85), (0.045, 2.75),
             (0.09, 2.82), (0.05, 2.9), (0.05, 3.0)], "Iron")
    s.box(-0.38, 0.38, -0.02, 0.02, 2.6, 2.64, "Iron")
    lantern(s, 0, 0, 3.05)
    repeat(s, "Street Lamp", collection, positions)


def ball(s, x, y, z, radius):
    """球形树冠；段数足够密，线稿里只剩外轮廓。"""
    steps = [math.pi * i / 14 for i in range(15)]
    s.lathe([(radius * math.sin(a), z - radius * math.cos(a)) for a in steps], "Leaf", x, y, 48)


def planters(collection, positions):
    """方形花箱里的锥形修剪树。"""
    s = Shape()
    s.box(-0.36, 0.36, -0.36, 0.36, 0.06, 0.62, "Wood")
    s.box(-0.42, 0.42, -0.42, 0.42, 0.62, 0.7, "Trim")
    s.box(-0.42, 0.42, -0.42, 0.42, 0, 0.06, "Trim")
    s.lathe([(0.045, 0.7), (0.045, 0.9)], "Bark", segments=16)
    s.lathe([(0, 0.82), (0.3, 0.86), (0.4, 0.98), (0.39, 1.15), (0.3, 1.6), (0.17, 2.15), (0.06, 2.5), (0, 2.58)],
            "Leaf", segments=48)
    repeat(s, "Topiary", collection, positions)


def fountain(collection):
    """八角水池、双层水盘与中心水柱。"""
    s = Shape()
    s.at = Matrix.Translation(FOUNTAIN)
    octagon = {"segments": 8, "turn": math.pi / 8}
    s.lathe([(2.3, 0), (2.3, 0.16)], "Stone", **octagon)
    s.lathe([(2.0, 0.16), (2.0, 0.56), (2.12, 0.6), (2.12, 0.72), (1.74, 0.72), (1.74, 0.3)], "Stone Light", **octagon)
    s.lathe([(1.75, 0.3), (1.75, 0.55)], "Water", **octagon)
    s.lathe([(0.42, 0.5), (0.42, 0.8), (0.2, 0.95), (0.16, 1.3), (0.24, 1.42), (0.95, 1.62), (1.02, 1.72), (0.92, 1.72),
             (0.5, 1.6)], "Stone Light", segments=32)
    s.lathe([(0.91, 1.6), (0.91, 1.69)], "Water", segments=32)
    s.lathe([(0.14, 1.5), (0.1, 2.05), (0.16, 2.12), (0.46, 2.24), (0.5, 2.3), (0.42, 2.3), (0.1, 2.24)], "Stone Light")
    s.lathe([(0.05, 2.2), (0.035, 2.6), (0.07, 2.72), (0, 2.8)], "Water", segments=16)
    s.finish("Fountain", collection)


def tree_and_bench(collection, x, y):
    """一棵云朵状大树和树下长椅。"""
    s = Shape()
    s.at = facing(x, y, 0)
    s.lathe([(1.1, 0), (1.1, 0.32), (0.95, 0.32), (0.95, 0.2)], "Stone Light", segments=32)
    s.lathe([(0.26, 0.1), (0.18, 0.8), (0.16, 2.6)], "Bark", segments=20)
    for dx, dy, z, radius in ((0, 0, 4.1, 1.3), (-1.1, 0.2, 3.5, 0.95), (1.1, -0.1, 3.6, 1.0),
                              (0.1, -0.9, 3.2, 0.8), (0.5, 0.6, 5.0, 0.85), (-0.6, -0.2, 4.9, 0.8)):
        ball(s, dx, dy, z, radius)
    s.at = facing(x - 1.9, y - 1.2, -35)
    for end in (-0.75, 0.75):
        s.box(end - 0.04, end + 0.04, -0.25, 0.25, 0, 0.42, "Iron")
        s.box(end - 0.04, end + 0.04, 0.2, 0.27, 0.42, 0.92, "Iron")
    for i in range(4):
        s.box(-0.95, 0.95, -0.25 + i * 0.12, -0.16 + i * 0.12, 0.42, 0.47, "Wood")
    for z in (0.58, 0.76):
        s.box(-0.95, 0.95, 0.16, 0.2, z, z + 0.11, "Wood")
    s.finish("Tree and Bench", collection)


def ground(collection):
    """车行道、路缘、人行道石板，以及以喷泉为圆心的院落铺装。"""
    s = Shape()
    s.box(-40, 45, -40, 45, -0.5, -0.14, "Road")
    s.box(-30, 22, -3.5, -3.25, -0.2, 0.02, "Stone Light")
    for i, x in enumerate(range(-30, 22, 2)):     # 人行道石板用两种材质相间：远处的细缝会断成虚线，材质分界不会
        s.box(x, x + 2, -3.25, 0.6, -0.2, 0, "Paving Warm" if i % 2 else "Paving")
    s.box(-9, 16, 0.6, 30, -0.2, -0.02, "Paving")
    center = Matrix.Translation(FOUNTAIN)
    s.at = center
    for inner, outer in ((2.35, 2.75), (4.6, 4.95)):
        s.lathe([(inner, -0.1), (outer, -0.1), (outer, 0), (inner, 0)], "Paving Dark", segments=64, ring=True)
    for i in range(8):                            # 连接内外两圈的放射石带
        s.at = center @ turned(45 * i)
        s.box(2.8, 4.55, -0.14, 0.14, -0.1, 0, "Paving Dark")
    s.finish("Ground", collection)


# ---------------------------------------------------------------- 相机、灯光与总装

def curves_of(owner):
    """取得物体的动画曲线；兼容 Blender 5 的分层动作与旧版动作。"""
    action = owner.animation_data.action
    if hasattr(action, "fcurves"):
        return list(action.fcurves)
    return [curve for layer in action.layers for strip in layer.strips
            for bag in strip.channelbags for curve in bag.fcurves]


def camera_rig(scene, collection):
    """建立可编辑的相机：曲线决定走位，一条进度曲线决定快慢，空物体决定看向哪里。"""
    path = bpy.data.curves.new("Camera Path", "CURVE")
    path.dimensions, path.use_path, path.resolution_u = "3D", True, 48
    spline = path.splines.new("BEZIER")
    spline.bezier_points.add(len(CAMERA_PATH) - 1)
    for point, position in zip(spline.bezier_points, CAMERA_PATH):
        point.co = position
        point.handle_left_type = point.handle_right_type = "AUTO"
    track = place("Camera Path", path, collection)

    target = place("Camera Target", None, collection)
    target.empty_display_size = 0.5
    for frame, position in TARGET_KEYS:
        target.location = position
        target.keyframe_insert("location", frame=frame)

    camera = place("Demo Camera", bpy.data.cameras.new("Demo Camera"), collection)
    camera.data.lens = CAMERA_LENS
    camera.data.clip_start, camera.data.clip_end = 0.05, 200
    follow = camera.constraints.new("FOLLOW_PATH")
    follow.target, follow.use_fixed_location = track, True
    for frame, progress in ((1, 0.0), (FRAMES, 1.0)):
        follow.offset_factor = progress
        follow.keyframe_insert("offset_factor", frame=frame)
    first, last = curves_of(camera)[0].keyframe_points
    for key in (first, last):
        key.interpolation = "BEZIER"
        key.handle_left_type = key.handle_right_type = "FREE"
    first.handle_right = (1 + FRAMES / 3, 0.37)   # 起步已有速度
    last.handle_left = (FRAMES - FRAMES / 3, 0.88)  # 结尾放慢但不骤停

    aim = camera.constraints.new("TRACK_TO")
    aim.target, aim.track_axis, aim.up_axis = target, "TRACK_NEGATIVE_Z", "UP_Y"
    scene.camera = camera


def make_materials():
    """按 MATERIALS 建立简单的原理化材质，便于直接试渲彩样。"""
    for name, (color, roughness, glow) in MATERIALS.items():
        material = bpy.data.materials.new(name)
        if material.node_tree is None:            # 较新版本的材质自带节点树
            material.use_nodes = True
        material.diffuse_color = (*color, 1)
        shader = material.node_tree.nodes["Principled BSDF"]
        shader.inputs["Base Color"].default_value = (*color, 1)
        shader.inputs["Roughness"].default_value = roughness
        shader.inputs["Metallic"].default_value = {"Brass": 1.0, "Iron": 0.6}.get(name, 0.0)
        if glow:
            shader.inputs["Emission Color"].default_value = (*color, 1)
            shader.inputs["Emission Strength"].default_value = glow


def lighting(scene, collection):
    """低角度暖阳加淡蓝天光，只为试彩样提供起点。"""
    sun = place("Sun", bpy.data.lights.new("Sun", "SUN"), collection)
    sun.data.energy, sun.data.angle, sun.data.color = 4.0, math.radians(2), (1.0, 0.86, 0.68)
    sun.rotation_euler = (math.radians(52), 0, math.radians(-38))
    world = bpy.data.worlds.new("Evening Sky")
    if world.node_tree is None:
        world.use_nodes = True
    background = world.node_tree.nodes["Background"]
    background.inputs["Color"].default_value = (0.42, 0.58, 0.82, 1)
    background.inputs["Strength"].default_value = 0.55
    scene.world = world


def build():
    """清空当前会话并搭建完整小样，返回场景。不写任何文件，也不触发渲染。

    两道检查必须在任何改写之前：图形界面里可能有未保存的新场景，后台进程里可能载入了用户工程。
    不满足时抛 RuntimeError，会话保持原样。
    """
    if not bpy.app.background:
        raise RuntimeError("只能在 blender -b 后台进程里生成小样；检测到图形界面，拒绝清空会话")
    if bpy.data.filepath:
        raise RuntimeError("已载入用户文件，拒绝清空会话")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.name = "Clock Courtyard"
    groups = []
    for name in ("Architecture", "Street Props", "Camera and Light"):
        groups.append(bpy.data.collections.new(name))
        scene.collection.children.link(groups[-1])
    buildings, props, rig = groups
    make_materials()

    ground(buildings)
    gate(buildings)
    house("Corner House", buildings, facing(-13.0, 0, 0), 11, 7, 2, 4, "Plaster", door_bay=2)
    house("East House", buildings, facing(13.5, 0, 0), 9, 6, 2, 3, "Plaster Rose", door_bay=0, roof="Slate")
    house("Street End", buildings, facing(22, -8, -90), 18, 7, 3, 6, "Stone Light", door_bay=2, shutters=False)
    house("Court East Wing", buildings, facing(10.5, 16.2, -90), 20, 6, 2, 7, "Plaster", door_bay=3, roof="Slate")
    house("Court North Wing", buildings, facing(-2.9, 26, 0), 12, 6, 2, 4, "Stone Light", door_bay=2)
    arcade(buildings, facing(-5, 16.5, 90), 6)
    clock_tower(buildings, 5.5, 25)

    lamp_posts(props, [(-6.6, -2.8, 0), (4.6, -2.8, 0), (13, -2.8, 0), (3.4, 9.2, 0), (-3.6, 17.5, 0)])
    planters(props, [(-3.9, -0.75, 0), (3.9, -0.75, 0), (-3.7, 8.2, 0), (2.2, 21.6, 0), (8.8, 21.6, 0)])
    fountain(props)
    tree_and_bench(props, 7.4, 14.5)

    scene.frame_start, scene.frame_end = 1, FRAMES
    render = scene.render
    render.fps, render.fps_base = 24, 1.0
    render.resolution_x, render.resolution_y, render.resolution_percentage = 1280, 720, 100
    render.engine = "CYCLES"                      # 仅作为试彩样的起点；本工具不会自动正式渲染
    scene.cycles.samples, scene.cycles.use_denoising = 64, True
    camera_rig(scene, rig)
    lighting(scene, rig)
    scene.frame_set(1)
    return scene
