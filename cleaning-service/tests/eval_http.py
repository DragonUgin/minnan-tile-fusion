# -*- coding: utf-8 -*-
"""End-to-end evaluation through the HTTP service.

Runs a fixed set of cases against a running service and writes a markdown table.
Usage: python tests/eval_http.py [base_url]
"""
from __future__ import annotations

import json
import os
import sys
import uuid
import urllib.request

ROOT = r"D:\WorkBuddy\2026-09-09-16-21-01\华为ICT大赛_国宝箱项目\17_清洗层智能体"
MAT = r"C:\Users\Admin（无密码）\Desktop\花砖素材资源\爸爸拍摄的素材"
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765"

CASES = [
    {
        "name": "887 五店市喜园 方砖（人工框 + inset 30）",
        "endpoint": "rectify",
        "image": os.path.join(MAT, r"五店市喜园\质量二\未清洗\微信图片_20261104193814_887_1.jpg"),
        "params": {"quad": "734,799,2700,799,2700,2628,734,2628", "mode": "A", "size": "1024", "inset": "30"},
    },
    {
        "name": "1080 灵水 方砖（人工纠正框）",
        "endpoint": "rectify",
        "image": os.path.join(MAT, r"灵水灵霞南路52号吴垂鋀大厝\质量二\微信图片_20261109194004_1080_1.jpg"),
        "params": {"quad": "150,55,2455,60,2475,2440,135,2435", "mode": "A", "size": "1024", "inset": "0"},
    },
    {
        "name": "831 梧林 方砖（3×3 缝）",
        "endpoint": "grid",
        "image": os.path.join(MAT, r"梧林古村落华侨书屋\质量二\未处理\微信图片_20261103231738_831_1.jpg"),
        "params": {"lines": json.dumps({"lines": [
            {"p1": [242, 0], "p2": [242, 3072], "label": "V1"},
            {"p1": [1490, 0], "p2": [1490, 3072], "label": "V2"},
            {"p1": [2732, 0], "p2": [2732, 3072], "label": "V3"},
            {"p1": [0, 290], "p2": [3072, 290], "label": "H1"},
            {"p1": [0, 1570], "p2": [3072, 1570], "label": "H2"},
            {"p1": [0, 2802], "p2": [3072, 2802], "label": "H3"},
        ]}), "mode": "auto", "size": "1024"},
    },
    {
        "name": "831 含画幅边框（残缺砖只报位置）",
        "endpoint": "grid",
        "image": os.path.join(MAT, r"梧林古村落华侨书屋\质量二\未处理\微信图片_20261103231738_831_1.jpg"),
        "params": {"lines": json.dumps({"lines": [
            {"p1": [0, 0], "p2": [0, 3072], "label": "BORDER_L"},
            {"p1": [242, 0], "p2": [242, 3072], "label": "V2"},
            {"p1": [1490, 0], "p2": [1490, 3072], "label": "V5"},
            {"p1": [2732, 0], "p2": [2732, 3072], "label": "V9"},
            {"p1": [3072, 0], "p2": [3072, 3072], "label": "BORDER_R"},
            {"p1": [0, 0], "p2": [3072, 0], "label": "BORDER_T"},
            {"p1": [0, 290], "p2": [3072, 290], "label": "H2"},
            {"p1": [0, 1570], "p2": [3072, 1570], "label": "H5"},
            {"p1": [0, 2802], "p2": [3072, 2802], "label": "H9"},
            {"p1": [0, 3072], "p2": [3072, 3072], "label": "BORDER_B"},
        ]}), "mode": "auto", "size": "1024"},
    },
    {
        "name": "831 代表砖（4 完整=1 种）",
        "endpoint": "wall",
        "image": os.path.join(MAT, r"梧林古村落华侨书屋\质量二\未处理\微信图片_20261103231738_831_1.jpg"),
        "params": {"lines": json.dumps({"lines": [
            {"p1": [242, 0], "p2": [242, 3072], "label": "V1"},
            {"p1": [1490, 0], "p2": [1490, 3072], "label": "V2"},
            {"p1": [2732, 0], "p2": [2732, 3072], "label": "V3"},
            {"p1": [0, 290], "p2": [3072, 290], "label": "H1"},
            {"p1": [0, 1570], "p2": [3072, 1570], "label": "H2"},
            {"p1": [0, 2802], "p2": [3072, 2802], "label": "H3"},
        ]}), "size": "1024", "block": "1"},
    },
    {
        "name": "831 自动格网代表砖（不给 lines）",
        "endpoint": "wall",
        "image": os.path.join(MAT, r"梧林古村落华侨书屋\质量二\未处理\微信图片_20261103231738_831_1.jpg"),
        "params": {"size": "1024", "block": "1"},
    },
    {
        "name": "04 厦门 预裁图（整图即一块砖）",
        "endpoint": "precrop",
        "image": (r"C:\Users\Admin（无密码）\Desktop\花砖素材资源\厦门之行_整理后"
                  r"\01_10-18_鼓浪屿\04_中华路57\MVIMG_20261018_114113.jpg"),
        "params": {"size": "1024", "inset": "0"},
    },
    {
        "name": "831 区域代表砖（粗区域 + 相对线）",
        "endpoint": "region",
        "image": os.path.join(MAT, r"梧林古村落华侨书屋\质量二\未处理\微信图片_20261103231738_831_1.jpg"),
        "params": {"region": "150,200,2820,2880", "size": "1024", "lines": json.dumps({"lines": [
            {"p1": [92, 0], "p2": [92, 2680]},
            {"p1": [1340, 0], "p2": [1340, 2680]},
            {"p1": [2582, 0], "p2": [2582, 2680]},
            {"p1": [0, 90], "p2": [2670, 90]},
            {"p1": [0, 1370], "p2": [2670, 1370]},
            {"p1": [0, 2602], "p2": [2670, 2602]},
        ]})},
    },
]


def post(endpoint: str, image: str, params: dict) -> dict:
    boundary = "----hz" + uuid.uuid4().hex
    body = bytearray()

    def field(name, value):
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
        body.extend(str(value).encode("utf-8"))
        body.extend(b"\r\n")

    for k, v in params.items():
        field(k, v)
    body.extend(f"--{boundary}\r\n".encode())
    body.extend(f'Content-Disposition: form-data; name="image"; filename="{os.path.basename(image)}"\r\n'.encode())
    body.extend(b"Content-Type: application/octet-stream\r\n\r\n")
    with open(image, "rb") as fh:
        body.extend(fh.read())
    body.extend(b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode())

    req = urllib.request.Request(f"{BASE}/v1/{endpoint}", data=bytes(body),
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    rows = []
    out = {"base": BASE, "cases": []}
    for c in CASES:
        try:
            r = post(c["endpoint"], c["image"], c["params"])
            out["cases"].append({"name": c["name"], "result": r})
            if c["endpoint"] == "rectify":
                rows.append(f"| {c['name']} | {r['width']}×{r['height']} | {r['aspect']:.4f} | "
                            f"{r['upscaled']} | {r.get('border_residue', {}).get('mean', '-')} | "
                            f"{r['elapsed_s']}s | {r['job']} |")
            elif c["endpoint"] == "wall":
                rows.append(f"| {c['name']} | X={r.get('X')} 张代表（组 {r.get('n_groups')}，"
                            f"完整 {r.get('n_complete')}） | "
                            f"{', '.join(str(x.get('pattern_id')) for x in r.get('representatives', []))} | "
                            f"{r['elapsed_s']}s | {r['job']} |")
            elif c["endpoint"] == "precrop":
                rep = r.get("representatives", [{}])[0]
                rows.append(f"| {c['name']} | X={r.get('X')} 张，mode={rep.get('mode')} | "
                            f"- | {r['elapsed_s']}s | {r['job']} |")
            elif c["endpoint"] == "region":
                rows.append(f"| {c['name']} | X={r.get('X')} 张，区域 {r.get('region')} "
                            f"（完整 {r.get('n_complete')}） | "
                            f"{', '.join(str(x.get('pattern_id')) for x in r.get('representatives', []))} | "
                            f"{r['elapsed_s']}s | {r['job']} |")
            else:
                rows.append(f"| {c['name']} | {r['n_cells']} 格（完整 {r.get('n_complete')} / 画幅残缺 "
                            f"{r.get('n_partial')}，scene={r.get('scene_mode')}） | kinds={r.get('n_kinds')} | "
                            f"{r['elapsed_s']}s | {r['job']} |")
        except Exception as e:  # noqa: BLE001
            rows.append(f"| {c['name']} | ERROR: {e} | | | |")
            out["cases"].append({"name": c["name"], "error": str(e)})
    os.makedirs(os.path.join(ROOT, "out"), exist_ok=True)
    with open(os.path.join(ROOT, "out", "eval_report.json"), "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)
    print("\n".join(rows))


if __name__ == "__main__":
    main()
