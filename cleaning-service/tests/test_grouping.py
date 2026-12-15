# -*- coding: utf-8 -*-
"""Sanity test for shallow pattern grouping: 2 designs, each with a copy rotated 180 deg."""
import os
import sys

from PIL import Image

sys.path.insert(0, r"D:\WorkBuddy\2026-09-09-16-21-01\华为ICT大赛_国宝箱项目\17_清洗层智能体\src")
import patterns as P

OUT = r"D:\WorkBuddy\2026-09-09-16-21-01\华为ICT大赛_国宝箱项目\17_清洗层智能体\out\group_test"
A = r"D:\WorkBuddy\2026-09-09-16-21-01\华为ICT大赛_国宝箱项目\17_清洗层智能体\out\887_warp_test.png"
B = r"D:\WorkBuddy\2026-09-09-16-21-01\华为ICT大赛_国宝箱项目\17_清洗层智能体\out\1080_tile2.png"


def main():
    os.makedirs(OUT, exist_ok=True)
    cells = []
    for k, (path, rot) in enumerate([(A, 0), (A, 180), (B, 0), (B, 180)]):
        im = Image.open(path).convert("RGB")
        if rot:
            im = im.rotate(rot, expand=True)
        f = os.path.join(OUT, f"cell{k}.png")
        im.save(f)
        cells.append({"i": k, "j": 0, "file": f, "quad": [[10 * k, 10], [100 + 10 * k, 10],
                                                          [100 + 10 * k, 100], [10 * k, 100]]})
    res = P.group_cells(cells, threshold=0.78)
    print("n_kinds", res["n_kinds"], "labels", res["labels"])
    for row in res["similarity"]:
        print(row)


if __name__ == "__main__":
    main()
