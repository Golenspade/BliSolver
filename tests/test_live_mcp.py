"""Exercise live discovery, a detached worker, reconnect, paging, and stop offline."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from textwrap import dedent

import pytest
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters, stdio_client

from blisolver import live_jobs
from blisolver.cli import main
from blisolver.config import PROJECT_ROOT, Settings
from blisolver.mcp.server import build_server
from blisolver.state import atomic_json


def test_live_dependency_failure_is_discoverable_without_a_worker(monkeypatch, tmp_path):
    from blisolver import doctor, live_runtime

    def missing(_module):
        raise ModuleNotFoundError("No module named 'blivedm'")

    monkeypatch.setattr(live_runtime, "import_module", missing)
    settings = Settings(cache_dir=tmp_path / "cache", out_dir=tmp_path / "out")
    check = doctor._live_check()
    assert (check.stage, check.status) == ("live", "warn")
    assert ".[live]" in check.detail

    async def inspect():
        async with Client(build_server(settings)) as client:
            result = await client.call_tool("start_live_capture", {"room": 7})
            assert result.is_error
            assert ".[live]" in result.structured_content["error"]

    asyncio.run(inspect())
    assert not settings.cache_dir.exists()


def test_live_cli_validation_does_not_guess_or_run(monkeypatch, capsys):
    def unexpected():
        pytest.fail("invalid input reached runtime preflight")

    monkeypatch.setattr("blisolver.live_runtime.require_live_runtime", unexpected)
    assert main(["live", "https://www.bilibili.com/video/111", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "failed"
    assert main(["live", "7", "--wait-timeout", "1", "--json"]) == 1
    assert "requires waiting" in json.loads(capsys.readouterr().out)["error"]


def test_worker_death_preserves_complete_journal_lines(tmp_path):
    settings = Settings(cache_dir=tmp_path / "cache")
    job_id = "a" * 32
    job = settings.cache_dir / "live-jobs" / job_id
    journal = tmp_path / "events.jsonl"
    event = {"event_type": "danmaku", "msg": "第一条"}
    journal.write_bytes((json.dumps(event, ensure_ascii=False) + "\n" + '{"event').encode())
    atomic_json(job / "request.json", {"room_id": 7})
    atomic_json(job / "progress.json", {"status": "capturing", "events_jsonl": str(journal)})

    assert live_jobs.get(settings, job_id)["status"] == "partial"
    page = live_jobs.events(settings, job_id, 0, 10)
    assert page["events"] == [event]
    assert page["journal_truncated"] and page["eof"]
    assert live_jobs.stop(settings, job_id)["status"] == "partial"
    assert not (job / "stop").exists()


def test_recent_window_starts_at_complete_utf8_events_and_resumes_forward(tmp_path):
    settings = Settings(cache_dir=tmp_path / "cache")
    job_id = "a" * 32
    job = settings.cache_dir / "live-jobs" / job_id
    journal = tmp_path / "events.jsonl"
    rows = [{"msg": f"{i} 条弹幕 " + "长" * 250} for i in range(4000)]
    contents = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode()
    journal.write_bytes(contents + b'{"msg":')
    atomic_json(job / "request.json", {"room_id": 7})
    atomic_json(job / "result.json", {"status": "partial", "events_jsonl": str(journal)})

    page = live_jobs.events(settings, job_id, None, 12)
    assert page["events"] == rows[-12:]
    assert page["next_cursor"] == len(contents)
    assert live_jobs.events(settings, job_id, 0, 1)["events"] == rows[:1]

    with journal.open("ab") as handle:
        handle.write(b'"recovered"}\n')
    following = live_jobs.events(settings, job_id, page["next_cursor"], 12)
    assert following["events"] == [{"msg": "recovered"}]
    assert following["eof"]


@pytest.fixture
def fake_live_source(tmp_path):
    pytest.importorskip("blivedm")
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    # Replace only the network boundaries in the server and worker processes.
    (fixtures / "sitecustomize.py").write_text(dedent("""
        import asyncio
        from blisolver.live.models import LiveDanmakuRecord
        from blisolver.live.monitor import LiveMonitor
        from blisolver.live import session

        async def check_status(self):
            return {
                "is_live": self.room_id != 9, "live_status": int(self.room_id != 9),
                "real_room_id": self.room_id, "title": "离线测试", "raw": {"private": True},
            }

        async def wait_until_live(self):
            if self.room_id == 9:
                await asyncio.Future()
            return await self.check_status()

        class Collector:
            overflow_count = 0
            failure = None

            def __init__(self, room_id, sessdata, event_queue):
                self.room_id = room_id
                self.queue = event_queue

            async def start(self):
                self.queue.put_nowait(LiveDanmakuRecord(
                    timestamp=1, room_id=self.room_id, msg="开场"))

            async def stop(self):
                self.queue.put_nowait(LiveDanmakuRecord(
                    timestamp=2, room_id=self.room_id, msg="收尾"))

        LiveMonitor.check_status = check_status
        LiveMonitor.wait_until_live = wait_until_live
        session.LiveCollector = Collector
    """), encoding="utf-8")
    return StdioServerParameters(
        command=str(PROJECT_ROOT / "bin" / "blisolver-mcp"),
        cwd=PROJECT_ROOT,
        env={
            "PLUGIN_ROOT": str(PROJECT_ROOT),
            "PLUGIN_DATA": str(tmp_path / "data"),
            "BLISOLVER_DATA_DIR": str(tmp_path / "data"),
            "BLISOLVER_CACHE_DIR": str(tmp_path / "data" / "cache"),
            "BLISOLVER_OUT_DIR": str(tmp_path / "data" / "out"),
            "PYTHONPATH": str(fixtures),
            "BLISOLVER_SESSDATA": "synthetic-live-secret",
        },
    )


async def _call(client: Client, tool: str, **arguments) -> dict:
    result = await client.call_tool(tool, arguments)
    assert not result.is_error, result
    return result.structured_content


async def _poll(client: Client, job_id: str, status: str) -> dict:
    while True:
        payload = await _call(client, "get_live_capture", job_id=job_id)
        if payload["status"] == status:
            return payload
        assert payload["status"] in live_jobs.ACTIVE, payload
        await asyncio.sleep(0.1)


def test_live_agent_journey_across_stdio_restart(fake_live_source, tmp_path):
    async def journey():
        async with asyncio.timeout(20):
            async with Client(stdio_client(fake_live_source)) as client:
                guide = await client.read_resource("blisolver://guidance/references/live.md")
                assert "stop_live_capture" in guide.contents[0].text
                room = await _call(client, "probe_live_room", room="https://live.bilibili.com/7")
                assert room["is_live"] and room["real_room_id"] == 7 and "raw" not in room
                job = await _call(client, "start_live_capture", room=7, duration_s=15)
                job_id = job["job_id"]
                await _poll(client, job_id, "capturing")
                while True:
                    opening = await _call(client, "get_live_events", job_id=job_id, limit=1)
                    if opening["events"]:
                        break
                    await asyncio.sleep(0.1)
                assert opening["events"][0]["msg"] == "开场" and not opening["eof"]

            async with Client(stdio_client(fake_live_source), mode="legacy") as client:
                active = await _call(client, "get_live_capture", job_id=job_id)
                assert active["status"] == "capturing"
                await _call(client, "stop_live_capture", job_id=job_id)
                result = await _poll(client, job_id, "partial")
                assert result["stop_requested"] and not result["summary"]["capture_complete"]
                assert result["summary"]["total_danmaku_count"] == 2
                assert (await _call(client, "stop_live_capture", job_id=job_id)) == result

                tail = await _call(
                    client, "get_live_events", job_id=job_id, cursor=opening["next_cursor"]
                )
                assert tail["events"][0]["msg"] == "收尾" and tail["eof"]
                replay = await _call(client, "get_live_events", job_id=job_id, cursor=0)
                assert [event["msg"] for event in replay["events"]] == ["开场", "收尾"]
                assert replay["eof"]
                assert all(Path(result[name]).is_file()
                           for name in ("events_jsonl", "bundle_json", "bundle_md"))
                invalid = await client.call_tool("get_live_events", {
                    "job_id": job_id, "cursor": opening["next_cursor"] - 2,
                })
                assert invalid.is_error and "event boundary" in invalid.structured_content["error"]

                wait = await _call(client, "start_live_capture", room=9, wait=True)
                await _poll(client, wait["job_id"], "waiting")
                await _call(client, "stop_live_capture", job_id=wait["job_id"])
                stopped = await _poll(client, wait["job_id"], "stopped")
                assert stopped["stop_requested"]

                timed = await _call(client, "start_live_capture", room=7, duration_s=0.05)
                complete = await _poll(client, timed["job_id"], "complete")
                assert complete["summary"]["capture_complete"]

        store = tmp_path / "data" / "cache" / "live-jobs"
        for file in store.glob("*/*.json"):
            assert "synthetic-live-secret" not in file.read_text(encoding="utf-8")

    asyncio.run(journey())
