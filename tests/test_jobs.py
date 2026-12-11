"""Processing jobs: progress reporting, stuck-job recovery, logging and retry."""
import logging
import sys
import time

import pytest

import workers
from conftest import find_ffmpeg, make_audio, seed_track

needs_ffmpeg = pytest.mark.skipif(not find_ffmpeg(), reason="ffmpeg not installed")


def _fake(path, body):
    """A stand-in for ffmpeg that ignores its arguments."""
    path.write_text(f"#!{sys.executable}\n{body}\n")
    path.chmod(0o755)
    return path


def _convert_on(app):
    import core
    core.set_setting(app.extensions["gs"].db, "process_audio", True)


def _upload(admin_client, path, name="song.mp3"):
    data = path.read_bytes()
    up = admin_client.post("/api/admin/uploads", json={"filename": name, "size": len(data)}).get_json()
    r = admin_client.put(f"/api/admin/uploads/{up['upload_id']}?offset=0", data=data, headers={"Content-Type": "application/octet-stream"})
    assert r.status_code == 200, r.get_json()
    r = admin_client.post(f"/api/admin/uploads/{up['upload_id']}/complete", json={})
    assert r.status_code in (200, 201, 202), r.get_json()
    return r.get_json()


def test_run_progress_reports_and_stops_a_silent_process(tmp_path):
    seen = []
    script = _fake(tmp_path / "fake_ffmpeg", "print('out_time_us=500000', flush=True)\nprint('out_time_us=1000000', flush=True)\nprint('progress=end', flush=True)")
    r = workers.run_progress([str(script)], duration_ms=1000, on_progress=seen.append)
    assert r.returncode == 0 and seen == [0.5, 1.0]

    quiet = _fake(tmp_path / "quiet", "import time\ntime.sleep(60)")
    t = time.time()
    with pytest.raises(RuntimeError, match="stopped responding"):
        workers.run_progress([str(quiet)], duration_ms=1000, stall=1)
    assert time.time() - t < 15


@needs_ffmpeg
def test_ingest_reports_stage_and_progress(admin_client, app, db, tmp_path, caplog):
    gs = app.extensions["gs"]
    stages = []
    real = workers.job_reporter

    def spy(gs_, job):
        rep = real(gs_, job)
        return lambda stage, progress=None, force=False: (stages.append((stage, progress)), rep(stage, progress, force))[1]

    _convert_on(app)
    workers.job_reporter, saved = spy, real
    try:
        out = _upload(admin_client, make_audio(tmp_path / "p.mp3", seconds=3, freq=611))
        with caplog.at_level(logging.INFO, logger="gaia.workers"):
            gs.jobs.run_all()
    finally:
        workers.job_reporter = saved
    names = [s for s, _ in stages]
    assert "Converting" in names and "Measuring loudness" in names and names[-1] == "Saving"
    assert all(b >= a for (_, a), (_, b) in zip(stages, stages[1:]) if a is not None and b is not None)
    j = admin_client.get(f"/api/jobs/{out['job_id']}").get_json()
    assert j["state"] == "done" and j["progress"] == 1 and j["stalled"] is False
    assert any(f"job {out['job_id']} done in" in m for m in caplog.messages)


def test_stuck_job_is_retried_then_failed_with_a_reason(app, db, tmp_path, caplog):
    gs = app.extensions["gs"]
    t = seed_track(app, "Stuck", status="processing")
    src = tmp_path / "s.mp3"
    src.write_bytes(b"x")
    jid = gs.jobs.enqueue("ingest", {"src": str(src), "filename": "s.mp3"}, user_id=1, track_id=t)
    old = time.time() - workers.JOB_STALE_S - 10

    def stall(attempts):
        db.x("UPDATE upload_jobs SET state='running', attempts=?, stage='Converting', heartbeat_at=?, updated_at=? WHERE id=?", (attempts, old, old, jid))

    # a fresh running job is left alone
    db.x("UPDATE upload_jobs SET state='running', heartbeat_at=?, updated_at=? WHERE id=?", (time.time(), time.time(), jid))
    assert gs.jobs.recover_stalled(force=True) == 0
    # a job owned by a live worker in this process is left alone too
    stall(1)
    gs.jobs.active.add(jid)
    assert gs.jobs.recover_stalled(force=True) == 0
    gs.jobs.active.discard(jid)
    # nobody owns it and it has been quiet: it goes back to the queue, and the log says so
    assert workers.job_out(db.one("SELECT * FROM upload_jobs WHERE id=?", (jid,)), gs.jobs)["stalled"] is True
    with caplog.at_level(logging.WARNING, logger="gaia.workers"):
        assert gs.jobs.recover_stalled(force=True) == 1
    assert db.one("SELECT state FROM upload_jobs WHERE id=?", (jid,))["state"] == "queued"
    assert any("stopped making progress during 'Converting'" in m for m in caplog.messages)
    # after the last attempt it fails with a message people can act on
    stall(workers.MAX_ATTEMPTS)
    gs.jobs.recover_stalled(force=True)
    j = db.one("SELECT state, error FROM upload_jobs WHERE id=?", (jid,))
    assert j["state"] == "failed" and "server log" in j["error"]
    assert db.one("SELECT status FROM tracks WHERE id=?", (t,))["status"] == "failed"


def test_stuck_job_can_be_retried_by_an_admin(admin_client, app, db, tmp_path):
    gs = app.extensions["gs"]
    t = seed_track(app, "Stuck2", status="processing")
    src = tmp_path / "s2.mp3"
    src.write_bytes(b"x")
    jid = gs.jobs.enqueue("ingest", {"src": str(src), "filename": "s2.mp3"}, user_id=1, track_id=t)
    db.x("UPDATE upload_jobs SET state='running', heartbeat_at=?, updated_at=? WHERE id=?", (time.time(), time.time(), jid))
    assert admin_client.post(f"/api/admin/jobs/{jid}/retry").status_code == 409      # still alive
    old = time.time() - workers.JOB_STALE_S - 10
    db.x("UPDATE upload_jobs SET heartbeat_at=?, updated_at=? WHERE id=?", (old, old, jid))
    r = admin_client.post(f"/api/admin/jobs/{jid}/retry")
    assert r.status_code == 200 and r.get_json()["state"] == "queued"


@needs_ffmpeg
def test_failed_processing_keeps_the_upload_for_a_retry(admin_client, app, db, tmp_path, monkeypatch):
    gs = app.extensions["gs"]
    _convert_on(app)
    out = _upload(admin_client, make_audio(tmp_path / "k.mp3", seconds=2, freq=733))
    src = workers.jload(db.one("SELECT payload FROM upload_jobs WHERE id=?", (out["job_id"],))["payload"], {})["src"]

    def boom(*a, **k):
        raise RuntimeError("ffmpeg convert failed: out of memory")
    monkeypatch.setattr(workers, "convert_audio", boom)
    gs.jobs.run_all()
    j = admin_client.get(f"/api/jobs/{out['job_id']}").get_json()
    assert j["state"] == "failed" and "out of memory" in j["error"]
    from pathlib import Path
    assert Path(src).exists()
    monkeypatch.undo()
    assert admin_client.post(f"/api/admin/jobs/{out['job_id']}/retry").status_code == 200
    gs.jobs.run_all()
    assert admin_client.get(f"/api/jobs/{out['job_id']}").get_json()["state"] == "done"
    assert not Path(src).exists()
    # kept uploads of old failed jobs are cleaned up
    assert gs.jobs.drop_old_sources() == 0
