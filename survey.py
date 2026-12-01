#!/usr/bin/env python3
"""Curator-only survey for vllm-trimmed-video-frame-sampling (reviewer point 2).

Runs inside the task image (linux/amd64). Encodes a broad set of ordinary,
untrimmed files with the image's ffmpeg, then compares, per file:
  * full-decode frame counts (ffmpeg CLI, OpenCV sequential read, PyAV decode),
  * header counts (OpenCV CAP_PROP_FRAME_COUNT, PyAV stream.frames),
  * the Oracle's OpenCV end-of-stream probe and PyAV presentable-packet count,
  * what Base and the Oracle return through vLLM's public media connector.
Usage: survey.py TASK_DIR OUT_DIR   (TASK_DIR = tasks/vllm-trimmed-video-frame-sampling)
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import av
import cv2
import numpy as np

TASK, OUT = Path(sys.argv[1]), Path(sys.argv[2])
MEDIA = OUT / "media"
REPO = Path("/workspace/vllm")
SECONDS = 10


def src(rate):
    return ["-f", "lavfi", "-i", f"testsrc2=size=320x240:rate={rate}:duration={SECONDS}"]


X264 = ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", "-threads", "1"]
VFR_30_10 = ["-vf", "setpts='if(lt(N,150),N/30,5+(N-150)/10)/TB'", "-fps_mode", "passthrough"]
VFR_GAP = ["-vf", "setpts='if(lt(N,150),N/30,6+(N-150)/30)/TB'", "-fps_mode", "passthrough"]
SPECS = {
    # name: (rate, codec args, extra args, extension)
    "h264_bframes_mp4": (30, X264 + ["-bf", "3"], [], "mp4"),
    "h264_no_bframes_mp4": (30, X264 + ["-bf", "0"], [], "mp4"),
    "h264_bframes_mov": (30, X264 + ["-bf", "3"], [], "mov"),
    "h264_bframes_mkv": (30, X264 + ["-bf", "3"], [], "mkv"),
    "h264_bframes_avi": (30, X264 + ["-bf", "3"], [], "avi"),
    "h264_fragmented_mp4": (30, X264 + ["-bf", "3"], ["-movflags", "frag_keyframe+empty_moov+default_base_moof"], "mp4"),
    "h264_2997_mp4": ("30000/1001", X264 + ["-bf", "3"], [], "mp4"),
    "h264_2997_mkv": ("30000/1001", X264 + ["-bf", "3"], [], "mkv"),
    "h264_vfr_30_to_10_mp4": (30, X264 + ["-bf", "3"], VFR_30_10, "mp4"),
    "h264_vfr_30_to_10_mkv": (30, X264 + ["-bf", "3"], VFR_30_10, "mkv"),
    "h264_vfr_gap_mp4": (30, X264 + ["-bf", "3"], VFR_GAP, "mp4"),
    "h264_open_gop_mp4": (30, X264 + ["-bf", "3", "-x264-params", "open-gop=1:keyint=60:min-keyint=60:scenecut=0"], [], "mp4"),
    "h264_open_gop_mkv": (30, X264 + ["-bf", "3", "-x264-params", "open-gop=1:keyint=60:min-keyint=60:scenecut=0"], [], "mkv"),
    "hevc_mp4": (30, ["-c:v", "libx265", "-crf", "20", "-pix_fmt", "yuv420p", "-tag:v", "hvc1", "-x265-params", "pools=1:log-level=error"], [], "mp4"),
    "hevc_open_gop_mkv": (30, ["-c:v", "libx265", "-crf", "20", "-pix_fmt", "yuv420p", "-x265-params", "pools=1:log-level=error:open-gop=1:keyint=60"], [], "mkv"),
    "hevc_2997_mov": ("30000/1001", ["-c:v", "libx265", "-crf", "20", "-pix_fmt", "yuv420p", "-tag:v", "hvc1", "-x265-params", "pools=1:log-level=error"], [], "mov"),
    "vp9_mp4": (30, ["-c:v", "libvpx-vp9", "-crf", "32", "-b:v", "0", "-row-mt", "1", "-auto-alt-ref", "1", "-lag-in-frames", "25"], [], "mp4"),
    "vp9_mkv": (30, ["-c:v", "libvpx-vp9", "-crf", "32", "-b:v", "0", "-row-mt", "1", "-auto-alt-ref", "1", "-lag-in-frames", "25"], [], "mkv"),
    "av1_mp4": (30, ["-c:v", "libsvtav1", "-preset", "8", "-crf", "30", "-g", "60", "-pix_fmt", "yuv420p", "-svtav1-params", "lp=1"], [], "mp4"),
    "av1_mkv": (30, ["-c:v", "libsvtav1", "-preset", "8", "-crf", "30", "-g", "60", "-pix_fmt", "yuv420p", "-svtav1-params", "lp=1"], [], "mkv"),
    "mpeg4_bframes_mp4": (30, ["-c:v", "mpeg4", "-q:v", "3", "-bf", "2"], [], "mp4"),
    "mpeg4_bframes_avi": (30, ["-c:v", "mpeg4", "-q:v", "3", "-bf", "2"], [], "avi"),
    "mjpeg_avi": (30, ["-c:v", "mjpeg", "-q:v", "3", "-pix_fmt", "yuvj420p"], [], "avi"),
    "mjpeg_mov": (30, ["-c:v", "mjpeg", "-q:v", "3", "-pix_fmt", "yuvj420p"], [], "mov"),
    "mjpeg_mkv": (30, ["-c:v", "mjpeg", "-q:v", "3", "-pix_fmt", "yuvj420p"], [], "mkv"),
    "prores_mov": (30, ["-c:v", "prores_ks", "-profile:v", "2"], [], "mov"),
    "prores_2997_mov": ("30000/1001", ["-c:v", "prores_ks", "-profile:v", "2"], [], "mov"),
    "prores_mkv": (30, ["-c:v", "prores_ks", "-profile:v", "2"], [], "mkv"),
}
CONFIGS = [  # (loader, backend, num_frames)
    ("opencv", "opencv", 8), ("opencv", "opencv", -1),
    ("opencv", "pyav", 8), ("opencv", "pyav", -1),
    ("opencv_dynamic", "opencv", 8), ("qwen3_vl", "pyav", 8),
]


def run(cmd, **kw):
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **kw)


def encode():
    MEDIA.mkdir(parents=True, exist_ok=True)
    made, failed = {}, {}
    for name, (rate, codec, extra, ext) in SPECS.items():
        path = MEDIA / f"{name}.{ext}"
        cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *src(rate), *extra, *codec, "-an", str(path)]
        try:
            run(cmd)
            made[name] = path
        except subprocess.CalledProcessError as exc:
            failed[name] = exc.stderr[-400:]
    return made, failed


def probe(path):
    r = {}
    out = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries",
               "stream=codec_name,nb_frames,nb_read_frames,avg_frame_rate,r_frame_rate,has_b_frames",
               "-of", "json", str(path)]).stdout
    s = json.loads(out)["streams"][0]
    r["codec"] = s.get("codec_name")
    r["ffprobe_header_frames"] = int(s["nb_frames"]) if s.get("nb_frames", "N/A") not in ("N/A", None) else None
    r["ffprobe_decoded_frames"] = int(s["nb_read_frames"])
    r["avg_frame_rate"], r["has_b_frames"] = s.get("avg_frame_rate"), s.get("has_b_frames")
    # Presentation-order decode with timestamps passed through, as the task's verifier counts.
    out = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-i", str(path), "-map", "0:v:0", "-fps_mode", "passthrough",
                          "-f", "null", "-"], capture_output=True, text=True, check=True).stderr
    frames = [line for line in out.replace("\r", "\n").splitlines() if line.startswith("frame=")]
    r["ffmpeg_cli_frames"] = int(frames[-1].split("frame=")[1].split()[0]) if frames else None
    # OpenCV: header, sequential read, and the Oracle's end-of-stream probe verbatim.
    cap = cv2.VideoCapture(str(path))
    header = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    r["opencv_header_frames"], r["opencv_fps"] = header, cap.get(cv2.CAP_PROP_FPS)
    seek_ok = bool(header > 0 and cap.set(cv2.CAP_PROP_POS_AVI_RATIO, 1.0))
    visible = int(cap.get(cv2.CAP_PROP_POS_FRAMES)) if seek_ok else None
    at_end = (not cap.grab()) if seek_ok else None
    r["oracle_opencv_probe"] = {"seek_ok": seek_ok, "pos_frames_after_seek": visible, "grab_fails_after_seek": at_end,
                                "fires": bool(seek_ok and at_end and 0 < visible < header)}
    cap.release()
    cap = cv2.VideoCapture(str(path))
    n = 0
    while cap.grab():
        n += 1
    cap.release()
    r["opencv_sequential_frames"] = n
    # PyAV: header, Oracle's presentable-packet count, full decode.
    with av.open(str(path)) as c:
        st = c.streams.video[0]
        r["pyav_header_frames"] = st.frames
        r["pyav_presentable_packets"] = sum(1 for p in c.demux(st) if p.size and not p.is_discard)
    with av.open(str(path)) as c:
        r["pyav_decoded_frames"] = sum(1 for _ in c.decode(video=0))
    r["oracle_pyav_fires"] = bool(r["pyav_header_frames"] > 0 and 0 < r["pyav_presentable_packets"] < r["pyav_header_frames"])
    return r


def load_all(tag, made):
    out = OUT / f"worker-{tag}"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    reqs = [{"id": f"{n}__{l}__{b}__{k}", "file": str(p),
             "video_kwargs": {"video_backend": l, "backend": b, "num_frames": k}}
            for n, p in made.items() for l, b, k in CONFIGS]
    spec = OUT / f"requests-{tag}.json"
    spec.write_text(json.dumps({"media_root": str(MEDIA), "requests": reqs}))
    subprocess.run([sys.executable, "-P", str(TASK / "tests/worker.py"), str(spec), str(out)], check=True,
                   cwd="/", stdout=open(OUT / f"worker-{tag}.log", "w"), stderr=subprocess.STDOUT)
    return out


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    made, failed = encode()
    info = {n: probe(p) for n, p in made.items()}
    base_dir = load_all("base", made)
    run(["git", "-C", str(REPO), "apply", str(TASK / "solution/oracle.patch")])
    oracle_dir = load_all("oracle", made)
    run(["git", "-C", str(REPO), "checkout", "--", "."])
    rows, mismatches = [], []
    for n in made:
        r = info[n]
        decode = r["ffmpeg_cli_frames"]
        r["loads"] = {}
        for l, b, k in CONFIGS:
            rid = f"{n}__{l}__{b}__{k}"
            bm = json.loads((base_dir / f"{rid}.json").read_text())
            om = json.loads((oracle_dir / f"{rid}.json").read_text())
            same_frames = (bm["ok"] and om["ok"] and np.array_equal(np.load(base_dir / f"{rid}.npy"),
                                                                   np.load(oracle_dir / f"{rid}.npy")))
            entry = {"base": bm, "oracle": om, "oracle_equals_base": bool(same_frames and bm["metadata"] == om["metadata"])}
            if om["ok"]:
                entry["oracle_returned"] = int(np.load(oracle_dir / f"{rid}.npy").shape[0])
            r["loads"][f"{l}/{b}/{k}"] = entry
            if not entry["oracle_equals_base"]:
                mismatches.append(f"{n} {l}/{b}/{k}: Oracle differs from Base")
            if l == "opencv" and om["ok"]:
                total = om["metadata"]["total_num_frames"]
                if total != decode:
                    mismatches.append(f"{n} {l}/{b}/{k}: Oracle total_num_frames={total} vs full decode {decode}")
                if k == -1 and entry["oracle_returned"] != decode:
                    mismatches.append(f"{n} {l}/{b}/{k}: Oracle returned {entry['oracle_returned']} frames vs full decode {decode}")
        rows.append(n)
    (OUT / "survey.json").write_text(json.dumps({"files": info, "encode_failures": failed,
                                                  "mismatches": mismatches}, indent=1, default=str))
    lines = ["| File | codec | ffmpeg decode | OpenCV header / sequential | probe POS after seek, grab fails | OpenCV fix fires | PyAV header / presentable / decoded | PyAV fix fires | Oracle == Base (6 loads) |",
             "|---|---|---|---|---|---|---|---|---|"]
    for n in rows:
        r = info[n]
        p = r["oracle_opencv_probe"]
        eq = sum(e["oracle_equals_base"] for e in r["loads"].values())
        lines.append(f"| {n} | {r['codec']} | {r['ffmpeg_cli_frames']} | {r['opencv_header_frames']} / {r['opencv_sequential_frames']} | "
                     f"{p['pos_frames_after_seek']}, {p['grab_fails_after_seek']} | {p['fires']} | "
                     f"{r['pyav_header_frames']} / {r['pyav_presentable_packets']} / {r['pyav_decoded_frames']} | {r['oracle_pyav_fires']} | {eq}/6 |")
    lines += ["", f"Encode failures: {failed or 'none'}", "", "Mismatches:" if mismatches else "Mismatches: none"]
    lines += [f"- {m}" for m in mismatches]
    (OUT / "survey.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
