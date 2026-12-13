"""Every container the tool writes, with real ffmpeg: what video and audio comes out, and the claims of the audio table.

Two things used to be taken on trust. (1) `.webm` output: it is on the list of video extensions, but ffmpeg refuses H.264 in
WebM, so every .webm run failed. (2) `video._COPYABLE_AUDIO`, the table of which audio codec may be stream-copied into which
container, was only checked for four pairs. Here every (source codec, output container) pair is muxed through the very
ffmpeg command the tool uses and the result is played back (decoded to the end) and inspected.

The sources are made with ffmpeg (test pattern + sine tone), so everything here skips without ffmpeg/ffprobe, and a source
codec this ffmpeg cannot encode skips its own cases.
"""

import re
import shutil
import subprocess

import numpy as np
import pytest

import wmapp
import video as video_mod

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
needs_ffmpeg = pytest.mark.skipif(not (FFMPEG and FFPROBE), reason="needs ffmpeg and ffprobe on PATH")

CONTAINERS = [".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi"]
SOURCE_CODECS = ["aac", "mp3", "ac3", "eac3", "opus", "vorbis", "flac", "alac", "pcm_s16le", "pcm_s24le", "dts", "truehd"]
W, H = 64, 48


def _run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def _make_source(path, audio_codec=None, seconds=1):
    cmd = [FFMPEG, "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc=size={W}x{H}:rate=12:duration={seconds}"]
    if audio_codec:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
    if audio_codec:
        cmd += ["-ac", "2", "-c:a", audio_codec, "-strict", "-2"]       # (stereo: ffmpeg's own Vorbis encoder takes nothing else)
    result = _run(cmd + [str(path)])
    if result.returncode != 0:
        pytest.skip(f"this ffmpeg cannot make a {audio_codec} test source: {result.stderr.strip()[:120]}")
    return str(path)


def _stream_codec(path, kind):
    out = _run([FFPROBE, "-v", "error", "-select_streams", f"{kind}:0", "-show_entries", "stream=codec_name",
                "-of", "default=noprint_wrappers=1:nokey=1", path])
    return out.stdout.strip() or None


def _audio_packet_hashes(path):
    out = _run([FFPROBE, "-v", "error", "-select_streams", "a:0", "-show_packets", "-show_data_hash", "md5",
                "-show_entries", "packet=data_hash", "-of", "csv=p=0", path])
    assert out.returncode == 0, out.stderr
    return [line.strip() for line in out.stdout.splitlines() if line.strip()]


# ffmpeg 8.0's Opus DECODER prints this one line for a perfectly good Opus stream - including one written by ffmpeg 7.1.1, which 7.1.1
# itself decodes without a word - and still decodes all of it (time=00:00:02.00 for a 2 s clip; measured with the conda-forge 8.0.1
# build, the version Ubuntu 26.04's apt installs). It comes from reading the file, not from what the tool wrote, so a playback check
# lets one such line through on ffmpeg 8 and newer and nothing else.
_FFMPEG8_OPUS_LINE = re.compile(r"^\[opus @ 0x[0-9a-f]+\] Error parsing Opus packet header\.$", re.M)


def _plays_to_the_end(path):
    """Decode every stream to nothing: a file ffmpeg wrote but cannot read back (or reads with errors) fails here."""
    out = _run([FFMPEG, "-v", "error", "-i", path, "-f", "null", "-"])
    errors = out.stderr.strip()
    if (video_mod._ffmpeg_major(FFMPEG) or 0) >= 8:
        errors = _FFMPEG8_OPUS_LINE.sub("", errors, count=1).strip()
    return out.returncode == 0 and not errors, errors[:300]


def _mux(src, out, frames=12):        # (12 frames at 12 fps: as long as the 1 s sources, so -shortest cuts almost nothing)
    """The tool's own ffmpeg step (plan, command, frames piped in), without the watermarking."""
    audio_args, note = video_mod._audio_plan(FFMPEG, out, src)
    video_args = video_mod._video_args(FFMPEG, out)
    proc = video_mod._ffmpeg_encode_pipe(FFMPEG, out, W, H, 12, src, audio_args, video_args)
    for _ in range(frames):
        proc.stdin.write(np.zeros((H, W, 3), np.uint8).tobytes())
    video_mod._finish_ffmpeg(proc, out)
    return audio_args, note


@pytest.fixture(scope="module")
def source(tmp_path_factory):
    """source(codec) -> path of a small .mkv with that audio codec (made once per codec)."""
    made, base = {}, tmp_path_factory.mktemp("sources")

    def get(codec):
        if codec not in made:
            made[codec] = _make_source(base / f"src_{codec}.mkv", codec)
            if _stream_codec(made[codec], "a") != codec:
                pytest.skip(f"this ffmpeg made {_stream_codec(made[codec], 'a')} when asked for {codec}")
        return made[codec]

    return get


# --- the whole table, with real muxing ------------------------------------------------------------------------------

@needs_ffmpeg
@pytest.mark.parametrize("container", CONTAINERS)
@pytest.mark.parametrize("codec", SOURCE_CODECS)
def test_every_audio_codec_into_every_container_muxes_plays_and_is_copied_exactly_when_the_table_says(source, tmp_path, codec, container):
    src = source(codec)
    out = str(tmp_path / f"out{container}")
    audio_args, note = _mux(src, out)
    ok, why = _plays_to_the_end(out)
    assert ok, f"{codec} -> {container}: the file does not play cleanly: {why}"
    assert _stream_codec(out, "v") == ("vp9" if container == ".webm" else "h264")
    if codec in video_mod._COPYABLE_AUDIO[container] and not video_mod._copy_is_unsafe_here(FFMPEG, codec):
        assert audio_args == ["-c:a", "copy"] and note is None
        assert _stream_codec(out, "a") == codec
        got, want = _audio_packet_hashes(out), _audio_packet_hashes(src)
        assert want and len(got) >= len(want) - 3 and got == want[:len(got)]                # the very same packets
    else:
        assert note and codec in note and "re-encoded to" in note
        assert _stream_codec(out, "a") == ("opus" if container == ".webm" else "aac")


@needs_ffmpeg
@pytest.mark.parametrize("container", CONTAINERS)
def test_a_source_without_audio_gives_a_video_only_file_in_every_container(tmp_path, container):
    src = _make_source(tmp_path / "silent.mp4")
    out = str(tmp_path / f"out{container}")
    _, note = _mux(src, out)
    assert note is None and _stream_codec(out, "a") is None and _plays_to_the_end(out)[0]


@needs_ffmpeg
@pytest.mark.parametrize("codec", ["mp3", "eac3"])
def test_a_table_entry_this_ffmpeg_cannot_honour_falls_back_to_re_encoding_instead_of_failing(source, tmp_path, monkeypatch, codec):
    """The table was wrong once (it listed MP3 and E-AC-3 for .m4v, which ffmpeg's ipod muxer refuses, so those runs died at
    the first frame). Whatever the table says, the plan asks the ffmpeg that will do the work before it promises a copy."""
    monkeypatch.setitem(video_mod._COPYABLE_AUDIO, ".m4v", frozenset({"aac", "mp3", "eac3"}))   # the old, wrong table
    out = str(tmp_path / "out.m4v")
    audio_args, note = _mux(source(codec), out)
    assert audio_args == ["-c:a", "aac", "-b:a", "192k"] and codec in note and "AAC" in note
    assert _stream_codec(out, "a") == "aac" and _plays_to_the_end(out)[0]


# --- WebM through the whole tool ------------------------------------------------------------------------------------

@needs_ffmpeg
def test_a_webm_output_is_vp9_with_opus_and_the_run_says_the_audio_was_re_encoded(tmp_path):
    src = _make_source(tmp_path / "in.mp4", "aac", seconds=2)
    out = str(tmp_path / "out.webm")
    result = wmapp.watermark(src, out, text="@t", workers=1)
    assert _stream_codec(out, "v") == "vp9" and _stream_codec(out, "a") == "opus"
    assert _plays_to_the_end(out)[0]
    assert any(n.code == "audio_reencoded" and "Opus" in n.message for n in result.notes)


@needs_ffmpeg
def test_webm_in_webm_out_copies_the_opus_track_untouched(tmp_path):
    src = str(tmp_path / "in.webm")
    made = _run([FFMPEG, "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc=size={W * 2}x{H * 2}:rate=12:duration=2",
                 "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-c:v", "libvpx-vp9", "-c:a", "libopus", src])
    if made.returncode != 0:
        pytest.skip(f"this ffmpeg cannot make a webm source: {made.stderr.strip()[:120]}")
    out = str(tmp_path / "out.webm")
    result = wmapp.watermark(src, out, text="@t", workers=1)
    assert _stream_codec(out, "a") == "opus" and not [n for n in result.notes if n.code == "audio_reencoded"]
    got, want = _audio_packet_hashes(out), _audio_packet_hashes(src)
    assert want and len(got) >= len(want) - 3 and got == want[:len(got)]


def _pan_video(path, w=320, h=240, fps=12, n_frames=24, pad=64):
    """A static noisy picture panned across (the stand-in picture of test_video_invisible.py), written with OpenCV."""
    import cv2
    vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
    if not vw.isOpened():
        pytest.skip("this OpenCV build cannot write mp4")
    big = np.random.default_rng(0).integers(0, 256, (h + pad, w + pad, 3), dtype=np.uint8)
    for i in range(n_frames):
        vw.write(big[i % pad:i % pad + h, i % pad:i % pad + w])
    vw.release()
    return str(path)


@needs_ffmpeg
def test_the_invisible_mark_is_read_back_from_a_webm_output(tmp_path):
    """Measured when .webm was fixed: the spread-spectrum ID reads back from 36 of 36 frames of the VP9 file, as from H.264
    (three different pictures each). Asserted loosely: found, and most frames hit."""
    src = _pan_video(tmp_path / "in.mp4")
    out = str(tmp_path / "out.webm")
    r = wmapp.watermark(src, out, text="@niny", stamp_id=True, invisible=True, invisible_mode="spread",
                        jitter_refresh_seconds=1.0, workers=2)
    res = wmapp.extract(out, ss_seed=r.ss_seed, jitter_refresh_seconds=1.0)
    assert res.found and res.wm_id == r.wm_id
    assert res.video_scan.hits >= res.video_scan.frames_checked * 0.8


# --- planning: what this ffmpeg can encode is asked, and a gap is reported before any work is done ---------------------

def _only_encoders(monkeypatch, *names):
    monkeypatch.setattr(video_mod, "_ffmpeg_encoders", lambda ffmpeg_bin: frozenset(names))


@needs_ffmpeg
def test_a_webm_output_without_a_vp9_encoder_fails_at_once_and_says_what_is_missing(tmp_path, monkeypatch):
    src = _make_source(tmp_path / "in.mp4", "aac")
    _only_encoders(monkeypatch, "libx264", "aac")
    out = tmp_path / "out.webm"
    with pytest.raises(RuntimeError, match="libvpx-vp9.*\\.webm"):
        wmapp.watermark(src, str(out), text="@t", workers=1)
    assert not out.exists()                                                     # nothing was started
    video_mod._video_args(FFMPEG, str(tmp_path / "out.mp4"))                    # (the same ffmpeg is fine for .mp4)


@needs_ffmpeg
def test_webm_audio_falls_back_to_vorbis_without_libopus_and_to_an_error_without_either(tmp_path, monkeypatch):
    src = _make_source(tmp_path / "in.mp4", "aac")
    _only_encoders(monkeypatch, "libvpx-vp9", "libvorbis", "aac")
    args, note = video_mod._audio_plan(FFMPEG, str(tmp_path / "o.webm"), src)
    assert args[:2] == ["-c:a", "libvorbis"] and "Vorbis" in note
    _only_encoders(monkeypatch, "libvpx-vp9", "aac")
    with pytest.raises(RuntimeError, match="libopus or libvorbis"):
        video_mod._audio_plan(FFMPEG, str(tmp_path / "o.webm"), src)
    silent = _make_source(tmp_path / "silent.mp4")                              # no audio to carry: no encoder needed
    assert video_mod._audio_plan(FFMPEG, str(tmp_path / "o.webm"), silent)[1] is None


def test_the_encoder_list_is_read_from_ffmpegs_own_output(monkeypatch):
    fake = ("Encoders:\n V..... = Video\n A..... = Audio\n ------\n V....D libx264              libx264 H.264\n"
            " A....D aac                  AAC (Advanced Audio Coding)\n S..... srt                  SubRip subtitle\n")
    video_mod._ffmpeg_encoders.cache_clear()
    monkeypatch.setattr(video_mod.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, fake, ""))
    try:
        assert video_mod._ffmpeg_encoders("/fake/ffmpeg") == frozenset({"libx264", "aac", "srt"})
        assert video_mod._has_encoder("/fake/ffmpeg", "aac") and not video_mod._has_encoder("/fake/ffmpeg", "libvpx-vp9")
    finally:
        video_mod._ffmpeg_encoders.cache_clear()


def test_an_ffmpeg_that_cannot_be_asked_is_assumed_to_have_the_encoder(monkeypatch):
    video_mod._ffmpeg_encoders.cache_clear()
    monkeypatch.setattr(video_mod.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "no"))
    try:
        assert video_mod._ffmpeg_encoders("/fake/ffmpeg") is None
        assert video_mod._has_encoder("/fake/ffmpeg", "libvpx-vp9")             # ffmpeg's own error will say if not
    finally:
        video_mod._ffmpeg_encoders.cache_clear()


# --- OpenCV's writer, when there is no ffmpeg -----------------------------------------------------------------------

def _no_ffmpeg(monkeypatch):
    real_which = shutil.which
    monkeypatch.setattr(video_mod.shutil, "which", lambda name, *a, **k: None if name == "ffmpeg" else real_which(name, *a, **k))


def _cv_source(path):
    import cv2
    vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 12, (160, 120))
    for _ in range(6):
        vw.write(np.full((120, 160, 3), 90, np.uint8))
    vw.release()
    return str(path)


def test_without_ffmpeg_a_container_the_writer_cannot_open_is_an_error_not_silence(tmp_path, monkeypatch):
    _no_ffmpeg(monkeypatch)
    src = _cv_source(tmp_path / "in.mp4")
    missing_dir = tmp_path / "no_such_dir" / "out.mp4"
    with pytest.raises(RuntimeError, match="could not open"):
        wmapp.watermark(src, str(missing_dir), text="@t", workers=1)


def test_without_ffmpeg_webm_is_written_with_a_codec_webm_accepts(tmp_path, monkeypatch):
    import cv2
    probe = cv2.VideoWriter(str(tmp_path / "probe.webm"), cv2.VideoWriter_fourcc(*"VP90"), 12, (160, 120))
    can = probe.isOpened()
    probe.release()
    if not can:
        pytest.skip("this OpenCV build cannot write VP9 into WebM")
    _no_ffmpeg(monkeypatch)
    out = tmp_path / "out.webm"
    wmapp.watermark(_cv_source(tmp_path / "in.mp4"), str(out), text="@t", workers=1)
    assert out.stat().st_size > 0
