"""MP4 -> validated DF4V container, sized to the storage budget."""
import time
from pathlib import Path

from . import analyzer, container, encoder, validator
from . import config as cfgmod


class PipelineError(Exception):
    pass


def discover_video(arg, root):
    """Explicit path, a name inside input/, or the only/newest MP4 in input/."""
    root = Path(root)
    if arg:
        for cand in (Path(arg), root / "input" / arg):
            if cand.is_file():
                return cand
        raise PipelineError(f"video not found: '{arg}' (looked in current dir and {root / 'input'})")
    vids = sorted((root / "input").glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
    vids += sorted((root / "input").glob("*.MP4"))
    if not vids:
        raise PipelineError(f"no MP4 given and none found in {root / 'input'}")
    return vids[0]


def convert(video_path, cfg, plan, out_file, forced_quality=None, log=print):
    """Returns result dict. Raises AnalyzerError/EncoderError/StorageError/PipelineError."""
    t0 = time.time()
    info = analyzer.analyze(video_path)
    log(f"  input : {info.width}x{info.height} {info.codec} {info.fps} fps {info.duration:.2f}s "
        f"aspect {info.aspect:.3f} ({info.size_bytes / 1e6:.1f} MB)")
    layout = encoder.compute_layout(info, cfg)
    log(f"  layout: {layout.mode} -> {layout.frame_w}x{layout.frame_h} frames")
    target = cfgmod.frame_target(cfg)
    log(f"  extracting {target} frames with FFmpeg ...")
    raws, notes = encoder.extract_frames(info, layout, cfg)
    notes = layout.notes + notes
    log(f"  encoding JPEG, storage budget {plan.budget_bytes} bytes ({plan.mode}) ...")
    fit = encoder.fit_quality(raws, layout.frame_w, layout.frame_h, cfg["jpeg"], plan.budget_bytes,
                              plan.size_fn(cfg), forced_quality)
    d = cfg["hardware"]["display"]
    blob = container.build(fit.frames, (d["width"], d["height"]), (layout.frame_w, layout.frame_h),
                           cfg["video"]["fps"])
    out_file = Path(out_file)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_bytes(blob)
    rep = validator.validate_file(out_file, expect_frames=target, expect_fps=cfg["video"]["fps"],
                                  expect_canvas=(d["width"], d["height"]))
    if not rep.ok:
        raise PipelineError("generated container failed validation: " + "; ".join(rep.errors[:5]))
    cost = plan.size_fn(cfg)([len(f) for f in fit.frames])
    return {
        "input": info.to_dict(), "layout": {"mode": layout.mode, "frame_w": layout.frame_w,
                                            "frame_h": layout.frame_h, "vf": ",".join(layout.vf)},
        "notes": notes, "jpeg_quality": fit.quality, "quality_trials_storage_cost": fit.trials,
        "container_file": str(out_file), "container_bytes": len(blob), "storage_cost_bytes": cost,
        "storage_budget_bytes": plan.budget_bytes,
        "storage_used_pct": round(100.0 * cost / plan.budget_bytes, 1) if plan.budget_bytes else None,
        "validation": {"ok": rep.ok, "warnings": rep.warnings, "header": rep.header, "stats": rep.stats},
        "convert_seconds": round(time.time() - t0, 1),
    }
