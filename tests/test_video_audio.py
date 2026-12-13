"""The audio track of a watermarked video: copied as it is when its codec fits the output container, re-encoded to AAC only
when it does not (it used to be re-encoded, lossily, every time).

The sources are made with ffmpeg (a test pattern and a sine tone), so these skip without ffmpeg/ffprobe.
"""

import hashlib
import shutil
import subprocess

import pytest

import wmapp
import video as video_mod

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
needs_ffmpeg = pytest.mark.skipif(not (FFMPEG and FFPROBE), reason="needs ffmpeg and ffprobe on PATH")


def _make_source(path, audio_codec=None, seconds=2):
    cmd = [FFMPEG, "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc=size=160x120:rate=12:duration={seconds}"]
    if audio_codec:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
    if audio_codec:
        cmd += ["-c:a", audio_codec]
    result = subprocess.run(cmd + [str(path)], capture_output=True, text=True)
    if result.returncode != 0:
        pytest.skip(f"this ffmpeg cannot make a {audio_codec} test source: {result.stderr.strip()[:120]}")
    return str(path)


def _audio_codec(path):
    out = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_name",
                          "-of", "default=noprint_wrappers=1:nokey=1", path], capture_output=True, text=True)
    return out.stdout.strip() or None


def _audio_packet_hashes(path):
    """One hash per stored audio packet (ffprobe -show_data_hash): equal lists mean the stream was copied, not re-encoded."""
    out = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "a:0", "-show_packets", "-show_data_hash", "md5",
                          "-show_entries", "packet=data_hash", "-of", "csv=p=0", path], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return [line.strip() for line in out.stdout.splitlines() if line.strip()]


# --- what the plan says ---------------------------------------------------------------------------------------------

@needs_ffmpeg
@pytest.mark.parametrize("codec,container,copied", [
    ("aac", "mp4", True), ("mp3", "mp4", True), ("mp3", "mkv", True), ("flac", "mkv", True), ("pcm_s16le", "mov", True),
    ("ac3", "avi", True),
    ("flac", "mp4", False), ("pcm_s16le", "mp4", False), ("aac", "avi", False),
])
def test_the_audio_plan_copies_only_what_the_container_can_hold(tmp_path, codec, container, copied):
    src = _make_source(tmp_path / f"in_{codec}.{container}", codec)
    args, note = video_mod._audio_plan(FFMPEG, str(tmp_path / f"out.{container}"), src)
    if copied and not video_mod._copy_is_unsafe_here(FFMPEG, codec):     # (an old ffmpeg re-encodes it: tests at the end)
        assert args == ["-c:a", "copy"] and note is None
    else:
        assert args == ["-c:a", "aac", "-b:a", "192k"] and codec in note and "re-encoded to AAC" in note


@needs_ffmpeg
def test_a_source_without_audio_gets_the_old_arguments_and_no_note(tmp_path):
    src = _make_source(tmp_path / "silent.mp4")
    assert video_mod._probe_audio_codec(FFMPEG, src) == (None, True)
    args, note = video_mod._audio_plan(FFMPEG, str(tmp_path / "out.mp4"), src)
    assert args == ["-c:a", "aac", "-b:a", "192k"] and note is None


@needs_ffmpeg
def test_an_unknown_container_is_re_encoded_as_before(tmp_path):
    src = _make_source(tmp_path / "in.mp4", "aac")
    args, _ = video_mod._audio_plan(FFMPEG, str(tmp_path / "out.xyz"), src)
    assert args == ["-c:a", "aac", "-b:a", "192k"]


@needs_ffmpeg
def test_the_codec_is_found_without_ffprobe_too(tmp_path, monkeypatch):
    src = _make_source(tmp_path / "in.mp4", "mp3")
    real_which = shutil.which
    monkeypatch.setattr(video_mod.shutil, "which", lambda name, *a, **k: None if name == "ffprobe" else real_which(name, *a, **k))
    assert video_mod._probe_audio_codec(FFMPEG, src) == ("mp3", True)
    assert video_mod._probe_audio_codec(FFMPEG, _make_source(tmp_path / "silent.mp4")) == (None, True)


@needs_ffmpeg
def test_a_file_that_cannot_be_probed_falls_back_to_re_encoding(tmp_path):
    junk = tmp_path / "junk.mp4"
    junk.write_bytes(b"not a video")
    assert video_mod._probe_audio_codec(FFMPEG, str(junk)) == (None, False)
    assert video_mod._audio_plan(FFMPEG, str(tmp_path / "out.mp4"), str(junk))[0] == ["-c:a", "aac", "-b:a", "192k"]


# --- end to end -----------------------------------------------------------------------------------------------------

@needs_ffmpeg
@pytest.mark.parametrize("codec,container", [("aac", "mp4"), ("mp3", "mp4"), ("mp3", "mkv"), ("flac", "mkv")])
def test_the_watermarked_video_carries_the_original_audio_stream_untouched(tmp_path, codec, container):
    if video_mod._copy_is_unsafe_here(FFMPEG, codec):
        pytest.skip(f"this ffmpeg loses video frames when it copies {codec}, so the run re-encodes it (see the tests at the end)")
    src = _make_source(tmp_path / f"in.{container}", codec)
    out = str(tmp_path / f"out.{container}")
    wmapp.watermark(src, out, text="@t", workers=1)
    assert _audio_codec(out) == codec
    # The very same packets: nothing was decoded and encoded again. (-shortest may drop the packets that stick out past the end
    # of the picture, so the output's list is the source's list up to there.)
    got, want = _audio_packet_hashes(out), _audio_packet_hashes(src)
    assert want and len(got) >= len(want) - 3 and got == want[:len(got)]


@needs_ffmpeg
def test_audio_the_container_cannot_hold_is_re_encoded_to_aac_and_the_run_says_so(tmp_path):
    src = _make_source(tmp_path / "in.mkv", "flac")
    out = str(tmp_path / "out.mp4")
    result = wmapp.watermark(src, out, text="@t", workers=1)
    assert _audio_codec(out) == "aac"
    assert any(n.code == "audio_reencoded" and "flac" in n.message for n in result.notes)


@needs_ffmpeg
def test_a_silent_video_stays_silent(tmp_path):
    src = _make_source(tmp_path / "silent.mp4")
    out = str(tmp_path / "out.mp4")
    result = wmapp.watermark(src, out, text="@t", workers=1)
    assert _audio_codec(out) is None
    assert not [n for n in result.notes if n.code == "audio_reencoded"]


# --- ffmpeg builds that lose video frames when they copy audio -------------------------------------------------------
# Measured with the ffmpeg 4.2.2 static build: with the source's audio copied next to the piped video, `-shortest` made it write
# files with no video at all (1 s clips) or a sixth of the frames missing (20 s clips), with exit code 0 and no message. 5.1.2, 6.1.x,
# 7.x and 8.0.1 keep every frame. Nothing here can run an old ffmpeg, so the version rule is tested with the version faked.

def _banner(first_line, lavc=None):
    """What `ffmpeg -version` prints: the version line, the build lines and, when given, the libraries' versions."""
    lines = [first_line + " Copyright (c) 2000-2024 the FFmpeg developers", "built with gcc 13.3.0", "configuration: --enable-gpl"]
    if lavc:
        lines += ["libavutil      58. 29.100 / 58. 29.100", f"libavcodec     {lavc} / {lavc}", "libavformat    60. 16.100 / 60. 16.100"]
    return "\n".join(lines) + "\n"


@pytest.mark.parametrize("banner,major", [
    (_banner("ffmpeg version 4.2.2-static https://johnvansickle.com/ffmpeg/", "58. 54.100"), 4),
    (_banner("ffmpeg version 5.1.2", "59. 37.100"), 5),
    (_banner("ffmpeg version 6.1.1-3ubuntu5", "60. 31.102"), 6),
    (_banner("ffmpeg version n7.1", "61. 19.101"), 7),
    (_banner("ffmpeg version 8.0.1", "62. 11.100"), 8),
    (_banner("ffmpeg version 7.0.2", "58. 1.100"), 7),                                  # the banner's number wins over the libraries'
    # no release number in the first line: placed by libavcodec
    (_banner("ffmpeg version N-117283-g1a2b3c4d5e", "61. 3.100"), 7),                   # a git snapshot on the way to 7.0
    (_banner("ffmpeg version N-98765-gabcdef012", "58. 91.100"), 4),                    # a git snapshot from the 4.3/4.4 days
    (_banner("ffmpeg version 2024-05-13-git-37db0454e4-full_build-www.gyan.dev", "61. 3.100"), 7),   # a dated build
    (_banner("ffmpeg version 2020-01-02-git-aaaaaaaaaa-full_build-www.gyan.dev", "58. 59.100"), 4),
    # nothing to go by
    (_banner("ffmpeg version N-117283-g1a2b3c4d5e"), None),                             # no library lines
    (_banner("ffmpeg version N-117283-g1a2b3c4d5e", "99. 0.100"), None),                # a number this does not understand
    (_banner("ffmpeg version N-117283-g1a2b3c4d5e", "40. 0.100"), None),
    ("not an ffmpeg at all\n", None),
])
def test_the_ffmpeg_release_is_read_from_its_banner_or_from_its_libraries(monkeypatch, banner, major):
    fake = f"fake-ffmpeg-{abs(hash(banner))}"                         # the answer is cached per binary name
    monkeypatch.setattr(video_mod.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a[0], 0, stdout=banner, stderr=""))
    assert video_mod._ffmpeg_major(fake) == major


@pytest.mark.skipif(FFMPEG is None, reason="needs ffmpeg")
def test_the_ffmpeg_on_this_machine_is_placed_the_same_way_by_its_banner_and_by_its_libraries(monkeypatch):
    """The libavcodec rule is only worth anything if it agrees with the banner on real builds: strip the version off the first
    line of the real `-version` output and the answer must not change."""
    real = subprocess.run([FFMPEG, "-version"], capture_output=True, text=True).stdout
    from_banner = video_mod._ffmpeg_major(FFMPEG)
    assert from_banner is not None
    stripped = "ffmpeg version N-1-gabcdef0" + real[real.index(" Copyright"):]
    monkeypatch.setattr(video_mod.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a[0], 0, stdout=stripped, stderr=""))
    assert video_mod._ffmpeg_major("another-name-for-the-same-build") == from_banner


def test_a_binary_that_cannot_be_run_has_no_version_and_is_not_blamed():
    assert video_mod._ffmpeg_major("/no/such/ffmpeg-binary") is None
    assert video_mod._copy_is_unsafe_here("/no/such/ffmpeg-binary", "ac3") is False


@pytest.mark.parametrize("major,codec,unsafe", [
    (4, "ac3", True), (4, "eac3", True), (4, "flac", True), (4, "alac", True), (4, "pcm_s16le", True), (4, "vorbis", True),
    (4, "aac", False), (4, "mp3", False), (4, "opus", False),                  # measured safe on 4.2.2
    (5, "ac3", False), (5, "flac", False),                                     # 5.1.2 measured: keeps every frame
    (6, "ac3", False), (6, "flac", False), (7, "pcm_s24le", False), (8, "ac3", False),
    (None, "ac3", False),                                                      # unreadable version: assumed to be new
])
def test_only_old_builds_distrust_copied_audio_and_only_for_the_codecs_that_lost_frames(monkeypatch, major, codec, unsafe):
    monkeypatch.setattr(video_mod, "_ffmpeg_major", lambda ffmpeg_bin: major)
    assert video_mod._copy_is_unsafe_here("ffmpeg", codec) is unsafe


@needs_ffmpeg
def test_an_old_ffmpeg_gets_re_encoded_audio_where_a_new_one_gets_a_copy_and_the_note_says_why(tmp_path, monkeypatch):
    src = _make_source(tmp_path / "in.mkv", "flac")
    out = str(tmp_path / "out.mkv")
    monkeypatch.setattr(video_mod, "_ffmpeg_major", lambda ffmpeg_bin: 7)
    assert video_mod._audio_plan(FFMPEG, out, src) == (["-c:a", "copy"], None)
    monkeypatch.setattr(video_mod, "_ffmpeg_major", lambda ffmpeg_bin: 4)
    args, note = video_mod._audio_plan(FFMPEG, out, src)
    assert args == ["-c:a", "aac", "-b:a", "192k"]
    assert "4.x" in note and "flac" in note and "lose video frames" in note and "re-encoded to AAC" in note


@needs_ffmpeg
def test_an_old_ffmpeg_still_copies_aac(tmp_path, monkeypatch):
    src = _make_source(tmp_path / "in.mp4", "aac")
    monkeypatch.setattr(video_mod, "_ffmpeg_major", lambda ffmpeg_bin: 4)
    assert video_mod._audio_plan(FFMPEG, str(tmp_path / "out.mp4"), src) == (["-c:a", "copy"], None)


@needs_ffmpeg
def test_end_to_end_an_old_ffmpeg_re_encodes_flac_and_the_run_reports_it(tmp_path, monkeypatch):
    monkeypatch.setattr(video_mod, "_ffmpeg_major", lambda ffmpeg_bin: 4)
    src = _make_source(tmp_path / "in.mkv", "flac")
    out = str(tmp_path / "out.mkv")
    result = wmapp.watermark(src, out, text="@t", workers=1)
    assert _audio_codec(out) == "aac"
    assert any(n.code == "audio_reencoded" and "flac" in n.message for n in result.notes)
