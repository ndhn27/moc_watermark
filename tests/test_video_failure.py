"""When a video run fails half way: nothing is left behind, and the error says what went wrong.

What used to happen: ffmpeg dying (or exiting non-zero) raised out of the `finally` block before the two shared-memory
buffers were unlinked, so every failed run leaked both ("There appear to be 2 leaked shared_memory objects"), and a pipe broken
by ffmpeg's death could surface as a bare BrokenPipeError instead of ffmpeg's own message. The ffmpeg here is a stand-in
process (a few lines of Python) that dies on cue, so these need ffmpeg only for the planning steps that look at it.

The other thing a failed run used to leave behind was the output file: ffmpeg writes it as it goes, so one that died half way
left a truncated video under the real name (and overwrote whatever was there before). The run now writes to a hidden sibling
file and renames it over the output only once everything finished, so after a failure the output name holds what it held
before the run and no work file is left in the folder.
"""

import os
import shutil
import subprocess
import sys
import types

import cv2
import numpy as np
import pytest
from multiprocessing import shared_memory

import wmapp
import video as video_mod

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
needs_ffmpeg = pytest.mark.skipif(not (FFMPEG and FFPROBE), reason="needs ffmpeg and ffprobe on PATH")

EARLY_DEATH = ("import sys; sys.stdin.buffer.read(1000); sys.stderr.write('fake ffmpeg: out of cheese'); sys.exit(3)")
LATE_FAILURE = ("import sys; sys.stdin.buffer.read(); sys.stderr.write('fake ffmpeg: muxer exploded'); sys.exit(4)")


def _source(path, frames=24, size=(160, 120)):
    vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 12, size)
    rng = np.random.default_rng(0)
    for _ in range(frames):
        vw.write(rng.integers(0, 255, (size[1], size[0], 3), dtype=np.uint8))
    vw.release()
    return str(path)


class _Tracked(shared_memory.SharedMemory):
    """A SharedMemory that remembers the segments this process created."""
    created = []

    def __init__(self, name=None, create=False, size=0):
        super().__init__(name=name, create=create, size=size)
        if create:
            _Tracked.created.append(self.name)


@pytest.fixture
def tracked_shm(monkeypatch):
    _Tracked.created = []
    monkeypatch.setattr(video_mod, "shared_memory", types.SimpleNamespace(SharedMemory=_Tracked))
    yield _Tracked.created
    for name in _Tracked.created:                                # (do not leave a leak behind even if the test caught one)
        try:
            leaked = shared_memory.SharedMemory(name=name)
        except FileNotFoundError:
            continue
        leaked.close()
        leaked.unlink()


def _assert_all_gone(names):
    assert names, "the run was meant to create its shared-memory buffers"
    for name in names:
        with pytest.raises(FileNotFoundError):
            shared_memory.SharedMemory(name=name)                # attaching to it must fail: it has been unlinked


def _fake_ffmpeg(monkeypatch, code):
    procs = []

    def spawn(*args, **kwargs):
        # args[1] is the path the encoder is asked to write; the stand-in gets it as argv[1] (the older ones ignore it)
        procs.append(subprocess.Popen([sys.executable, "-c", code, args[1]], stdin=subprocess.PIPE, stderr=subprocess.PIPE))
        procs[-1].asked_to_write = args[1]
        return procs[-1]

    monkeypatch.setattr(video_mod, "_ffmpeg_encode_pipe", spawn)
    return procs


@needs_ffmpeg
@pytest.mark.parametrize("code,says", [(EARLY_DEATH, "out of cheese"), (LATE_FAILURE, "muxer exploded")])
def test_a_failing_ffmpeg_leaves_no_shared_memory_and_its_own_error_reaches_the_caller(tmp_path, monkeypatch, tracked_shm, code, says):
    procs = _fake_ffmpeg(monkeypatch, code)
    with pytest.raises(RuntimeError) as err:
        wmapp.watermark(_source(tmp_path / "in.mp4"), str(tmp_path / "out.mp4"), text="@t", workers=1)
    assert "ffmpeg exited with code" in str(err.value) and says in str(err.value)       # not a BrokenPipeError
    assert len(tracked_shm) == 2
    _assert_all_gone(tracked_shm)
    assert procs and procs[0].poll() is not None                                          # and ffmpeg was waited for


@needs_ffmpeg
def test_a_failure_that_is_not_ffmpegs_is_not_hidden_by_ffmpegs_complaint(tmp_path, monkeypatch, tracked_shm):
    """The pool cannot be built: ffmpeg is then closed early and exits non-zero about the empty stream. The caller must see
    the pool's error, not that one - and still no leak, and no ffmpeg left running."""
    procs = _fake_ffmpeg(monkeypatch, LATE_FAILURE)

    class PoolBroken(Exception):
        pass

    def no_pool(*args, **kwargs):
        raise PoolBroken("no pool for you")

    monkeypatch.setattr(video_mod, "ProcessPoolExecutor", no_pool)
    with pytest.raises(PoolBroken, match="no pool for you"):
        wmapp.watermark(_source(tmp_path / "in.mp4"), str(tmp_path / "out.mp4"), text="@t", workers=1)
    assert len(tracked_shm) == 2
    _assert_all_gone(tracked_shm)
    assert procs[0].poll() is not None


@needs_ffmpeg
def test_a_good_run_still_cleans_up_after_itself(tmp_path, tracked_shm):
    wmapp.watermark(_source(tmp_path / "in.mp4", frames=6), str(tmp_path / "out.mp4"), text="@t", workers=1)
    assert len(tracked_shm) == 2
    _assert_all_gone(tracked_shm)
    assert (tmp_path / "out.mp4").stat().st_size > 0


# --- the helpers on their own ---------------------------------------------------------------------------------------

def test_release_shm_removes_every_segment_even_if_one_is_already_gone():
    a = shared_memory.SharedMemory(create=True, size=64)
    b = shared_memory.SharedMemory(create=True, size=64)
    a_name, b_name = a.name, b.name
    a.unlink()                                                   # (someone else got to `a` first)
    video_mod._release_shm(None, a, b)                           # None is skipped; `a` being gone must not stop `b`
    for name in (a_name, b_name):
        with pytest.raises(FileNotFoundError):
            shared_memory.SharedMemory(name=name)


def test_finish_ffmpeg_reports_exit_code_and_stderr_and_accepts_a_dead_pipe():
    proc = subprocess.Popen([sys.executable, "-c", "import sys; sys.stderr.write('bad things'); sys.exit(7)"],
                            stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    proc.wait()
    proc.stdin.write(b"x" * 10)                                  # buffered; closing it will find the pipe broken
    with pytest.raises(RuntimeError, match=r"(?s)code 7.*bad things"):
        video_mod._finish_ffmpeg(proc, "out.mp4")
    ok = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.buffer.read()"], stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    video_mod._finish_ffmpeg(ok, "out.mp4")                      # exit 0: nothing raised


# --- no half-written output -----------------------------------------------------------------------------------------

# A stand-in that does what a dying ffmpeg does: starts the file it was asked for, then fails.
PARTIAL_THEN_DIE = ("import sys; open(sys.argv[1], 'wb').write(b'half a video'); sys.stdin.buffer.read(1000);"
                    " sys.stderr.write('fake ffmpeg: died writing ' + sys.argv[1]); sys.exit(3)")


def _folder(tmp_path):
    return sorted(p.name for p in tmp_path.iterdir())


@needs_ffmpeg
def test_a_failed_run_leaves_no_output_and_no_work_file(tmp_path, monkeypatch, tracked_shm):
    procs = _fake_ffmpeg(monkeypatch, PARTIAL_THEN_DIE)
    with pytest.raises(RuntimeError) as err:
        wmapp.watermark(_source(tmp_path / "in.mp4"), str(tmp_path / "out.mp4"), text="@t", workers=1)
    assert procs[0].asked_to_write != str(tmp_path / "out.mp4")           # it was never asked to write the real name...
    assert _folder(tmp_path) == ["in.mp4"]                                # ...and what it did write is gone
    assert str(tmp_path / "out.mp4") in str(err.value)                    # the error names the output, not the work file
    assert ".partial" not in str(err.value)


@needs_ffmpeg
def test_a_failed_run_keeps_the_output_that_was_already_there(tmp_path, monkeypatch, tracked_shm):
    out = tmp_path / "out.mp4"
    out.write_bytes(b"the previous result")
    _fake_ffmpeg(monkeypatch, PARTIAL_THEN_DIE)
    with pytest.raises(RuntimeError):
        wmapp.watermark(_source(tmp_path / "in.mp4"), str(out), text="@t", workers=1)
    assert out.read_bytes() == b"the previous result"                     # it used to be overwritten by the broken file
    assert _folder(tmp_path) == ["in.mp4", "out.mp4"]


@needs_ffmpeg
def test_ctrl_c_leaves_no_work_file_either(tmp_path, monkeypatch, tracked_shm):
    _fake_ffmpeg(monkeypatch, PARTIAL_THEN_DIE)

    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(video_mod, "ProcessPoolExecutor", interrupted)
    with pytest.raises(KeyboardInterrupt):
        wmapp.watermark(_source(tmp_path / "in.mp4"), str(tmp_path / "out.mp4"), text="@t", workers=1)
    assert _folder(tmp_path) == ["in.mp4"]


@needs_ffmpeg
def test_a_good_run_leaves_exactly_the_output_and_replaces_an_older_one(tmp_path, tracked_shm):
    out = tmp_path / "out.mp4"
    out.write_bytes(b"the previous result")
    wmapp.watermark(_source(tmp_path / "in.mp4", frames=6), str(out), text="@t", workers=1)
    assert _folder(tmp_path) == ["in.mp4", "out.mp4"]                     # no .partial left over
    assert out.read_bytes() != b"the previous result" and out.stat().st_size > 1000
    cap = cv2.VideoCapture(str(out))
    assert cap.isOpened() and cap.get(cv2.CAP_PROP_FRAME_COUNT) == 6      # a whole, readable video
    cap.release()


@needs_ffmpeg
def test_the_opencv_fallback_also_writes_aside_and_renames(tmp_path, monkeypatch, tracked_shm):
    real_which = shutil.which
    monkeypatch.setattr(video_mod.shutil, "which", lambda name, *a, **k: None if name == "ffmpeg" else real_which(name, *a, **k))
    seen = []
    real_writer = cv2.VideoWriter

    def spy(path, *args, **kwargs):
        seen.append(path)
        return real_writer(path, *args, **kwargs)

    monkeypatch.setattr(video_mod.cv2, "VideoWriter", spy)
    wmapp.watermark(_source(tmp_path / "in.mp4", frames=6), str(tmp_path / "out.mp4"), text="@t", workers=1)
    assert seen and seen[0] != str(tmp_path / "out.mp4") and seen[0].endswith(".mp4")
    assert _folder(tmp_path) == ["in.mp4", "out.mp4"]


def test_the_work_path_is_a_hidden_sibling_with_the_same_extension_and_is_new_every_time(tmp_path):
    out = str(tmp_path / "clip.final.WEBM")
    a, b = video_mod._work_path(out), video_mod._work_path(out)
    assert a != b and a != out
    assert os.path.dirname(a) == str(tmp_path)                            # same folder: the rename stays on one filesystem
    assert os.path.basename(a).startswith(".") and a.endswith(".partial.WEBM")


def test_discard_does_not_raise_for_a_file_that_is_not_there(tmp_path):
    video_mod._discard(str(tmp_path / "never-created.mp4"))
