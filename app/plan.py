# -*- coding: utf-8 -*-
"""Tinh so clip tu do dai mong muon (co tinh phan hao hut o cho noi khi ghep Muot)."""
import math

MAX_CLIPS = 30          # 30 x 10s = 5 phut
FPS = 30
TARGET_CHOICES = [15, 20, 30, 40, 60, 90, 120, 180, 300]


def seam_loss(merge):
    """So giay mat o MOI cho noi: crossfade + frame dau bi bo (chi che do Muot)."""
    merge = merge or {}
    if merge.get("mode", "smooth") != "smooth":
        return 0.0
    return float(merge.get("xfade_sec") or 0) + int(merge.get("trim_frames") or 0) / float(FPS)


def total_for(n, clip_sec, merge):
    n = max(1, int(n))
    return round(n * clip_sec - (n - 1) * seam_loss(merge), 2)


def clips_for(target_sec, clip_sec, merge):
    """So clip cho tong do dai GAN NHAT voi target (n*c - (n-1)*L ~ T)."""
    c = float(clip_sec)
    L = min(seam_loss(merge), c / 2.0)
    n = int(math.floor((float(target_sec) - L) / (c - L) + 0.5))
    return max(1, min(MAX_CLIPS, n))


def plan(target_sec, clip_sec, merge, price_per_sec=0.0):
    n = clips_for(target_sec, clip_sec, merge)
    return {
        "target_sec": int(target_sec),
        "clip_count": n,
        "clip_seconds": int(clip_sec),
        "total_sec": total_for(n, clip_sec, merge),
        "muse_seconds": n * int(clip_sec),
        "est_cost_usd": round(n * int(clip_sec) * float(price_per_sec or 0), 3),
        "capped": n == MAX_CLIPS and total_for(n, clip_sec, merge) < float(target_sec) - clip_sec / 2.0,
    }
