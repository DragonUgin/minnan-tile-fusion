# -*- coding: utf-8 -*-
"""Convergence test: different coarse perturbations should snap to the same seam quad."""
import sys
import time

import numpy as np

sys.path.insert(0, r"D:\WorkBuddy\2026-09-09-16-21-01\华为ICT大赛_国宝箱项目\17_清洗层智能体\src")
import seams as S

IMG = r"C:\Users\Admin（无密码）\Desktop\花砖素材资源\爸爸拍摄的素材\五店市喜园\质量二\未清洗\微信图片_20261104193814_887_1.jpg"
GT = np.array([[734, 799], [2700, 799], [2700, 2628], [734, 2628]], dtype=float)


def run(sigma, n=10, seed=1):
    gray = S.load_gray(IMG)
    rng = np.random.default_rng(seed)
    quads = []
    t0 = time.time()
    for _ in range(n):
        q = GT + rng.normal(0, sigma, GT.shape)
        out = S.snap_quad(gray, q, radius=max(40, sigma * 1.6), stations=100)
        quads.append(np.array(out["quad"]))
    quads = np.array(quads)
    std = quads.std(axis=0).mean()
    print(f"sigma={sigma:>3}: mean corner std across runs = {std:.2f}px, "
          f"range={np.ptp(quads,axis=0).mean():.2f}, sec/case={(time.time()-t0)/n:.2f}")
    return quads


if __name__ == "__main__":
    base = run(5, 8).mean(axis=0)
    for s in (20, 40, 60, 90):
        q = run(s, 8)
        d = np.linalg.norm(q - base[None], axis=2)
        print(f"   sigma={s}: mean dist to base {d.mean():.2f}px, max {d.max():.2f}px")
