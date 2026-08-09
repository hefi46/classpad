import http.server
import itertools
import json
import math
import queue
import threading
import time
import types

import pytest

from launcher import button, config, process_manager
from launcher.config import build_button_grid, compute_page_grid, page_count, tiles_per_page


class DummyPlugin:
    def __init__(self, i):
        self.id = f"plugin-{i}"
        self.name = f"Plugin {i}"


AREA_WIDTH = 1366
AREA_HEIGHT = 713


def _as_bounds(rect):
    x, y, w, h = rect
    return x, y, x + w, y + h


def _all_pages(plugins, area_width, area_height):
    """Every (plugin, rect) across every page, in page order."""
    per_page = tiles_per_page(area_width, area_height)
    pages = math.ceil(len(plugins) / per_page) if plugins else 0
    combined = []
    for page in range(pages):
        combined.extend(build_button_grid(plugins, area_width, area_height, page=page))
    return combined


@pytest.mark.parametrize("count", range(1, 25))
def test_every_plugin_is_placed_across_all_pages(count):
    plugins = [DummyPlugin(i) for i in range(count)]

    layout = _all_pages(plugins, AREA_WIDTH, AREA_HEIGHT)

    assert len(layout) == count
    assert {p.id for p, _ in layout} == {p.id for p in plugins}


@pytest.mark.parametrize("count", range(1, 25))
def test_no_overlapping_tiles_within_a_page(count):
    plugins = [DummyPlugin(i) for i in range(count)]
    per_page = tiles_per_page(AREA_WIDTH, AREA_HEIGHT)

    for page in range(math.ceil(count / per_page)):
        layout = build_button_grid(plugins, AREA_WIDTH, AREA_HEIGHT, page=page)
        for (plugin_a, rect_a), (plugin_b, rect_b) in itertools.combinations(layout, 2):
            ax1, ay1, ax2, ay2 = _as_bounds(rect_a)
            bx1, by1, bx2, by2 = _as_bounds(rect_b)
            overlaps = ax1 < bx2 and bx1 < ax2 and ay1 < by2 and by1 < ay2
            assert not overlaps, f"{plugin_a.id} and {plugin_b.id} tiles overlap on page {page}"


@pytest.mark.parametrize("count", range(1, 25))
def test_all_tiles_within_area(count):
    plugins = [DummyPlugin(i) for i in range(count)]

    for _, (x, y, w, h) in _all_pages(plugins, AREA_WIDTH, AREA_HEIGHT):
        assert x >= 0
        assert y >= 0
        assert x + w <= AREA_WIDTH
        assert y + h <= AREA_HEIGHT


def test_rendered_icon_meets_minimum_size():
    assert button.ICON_SIZE >= 96


@pytest.mark.parametrize("count", range(1, 25))
def test_tiles_fit_the_rendered_icon(count):
    plugins = [DummyPlugin(i) for i in range(count)]

    for _, (_, _, w, h) in _all_pages(plugins, AREA_WIDTH, AREA_HEIGHT):
        assert w >= button.ICON_SIZE
        assert h >= button.ICON_SIZE


@pytest.mark.parametrize("count", range(1, 25))
def test_tile_size_is_identical_across_every_page(count):
    # The whole point of paginating instead of the old shrink-to-fit grid:
    # tiles stay the same size regardless of which page they're on.
    plugins = [DummyPlugin(i) for i in range(count)]

    sizes = {(w, h) for _, (_, _, w, h) in _all_pages(plugins, AREA_WIDTH, AREA_HEIGHT)}

    assert len(sizes) == 1


def test_build_button_grid_empty_plugin_list():
    assert build_button_grid([], AREA_WIDTH, AREA_HEIGHT) == []


def test_build_button_grid_page_past_the_end_is_empty():
    plugins = [DummyPlugin(i) for i in range(3)]
    assert build_button_grid(plugins, AREA_WIDTH, AREA_HEIGHT, page=5) == []


def test_compute_page_grid_covers_at_least_one_tile():
    cols, rows, tile_size = compute_page_grid(AREA_WIDTH, AREA_HEIGHT)
    assert cols >= 1
    assert rows >= 1
    assert tile_size >= button.ICON_SIZE


def test_page_count_matches_tiles_per_page():
    per_page = tiles_per_page(AREA_WIDTH, AREA_HEIGHT)
    assert page_count(0, AREA_WIDTH, AREA_HEIGHT) == 1
    assert page_count(per_page, AREA_WIDTH, AREA_HEIGHT) == 1
    assert page_count(per_page + 1, AREA_WIDTH, AREA_HEIGHT) == 2


def test_page_count_never_leaves_plugins_unreachable():
    per_page = tiles_per_page(AREA_WIDTH, AREA_HEIGHT)
    for count in range(0, 25):
        assert page_count(count, AREA_WIDTH, AREA_HEIGHT) * per_page >= count


# --- Phase 9: server polling ------------------------------------------------


def test_reconcile_plugins_orders_by_server_list():
    local = [DummyPlugin(2), DummyPlugin(0), DummyPlugin(1)]
    server_plugins = [{"id": "plugin-0"}, {"id": "plugin-1"}, {"id": "plugin-2"}]

    reconciled = config.reconcile_plugins(server_plugins, local)

    assert [p.id for p in reconciled] == ["plugin-0", "plugin-1", "plugin-2"]


def test_reconcile_plugins_skips_ids_not_installed_locally():
    local = [DummyPlugin(0)]
    server_plugins = [{"id": "plugin-0"}, {"id": "plugin-99"}]

    reconciled = config.reconcile_plugins(server_plugins, local)

    assert [p.id for p in reconciled] == ["plugin-0"]


def test_reconcile_plugins_empty_server_list_returns_empty():
    assert config.reconcile_plugins([], [DummyPlugin(0)]) == []


def test_maybe_enqueue_skips_empty_list_to_avoid_blanking_grid():
    q = queue.Queue(maxsize=1)

    result = config._maybe_enqueue(q, [], last_applied_ids=("plugin-0",))

    assert result == ("plugin-0",)
    assert q.empty()


def test_maybe_enqueue_skips_unchanged_list():
    q = queue.Queue(maxsize=1)
    plugins = [DummyPlugin(0), DummyPlugin(1)]
    last_ids = ("plugin-0", "plugin-1")

    result = config._maybe_enqueue(q, plugins, last_ids)

    assert result == last_ids
    assert q.empty()


def test_maybe_enqueue_pushes_changed_list_and_returns_new_ids():
    q = queue.Queue(maxsize=1)
    plugins = [DummyPlugin(0), DummyPlugin(1)]

    result = config._maybe_enqueue(q, plugins, last_applied_ids=("plugin-9",))

    assert result == ("plugin-0", "plugin-1")
    assert q.get_nowait() is plugins


def test_maybe_enqueue_replaces_a_stale_unconsumed_update():
    q = queue.Queue(maxsize=1)
    q.put_nowait("stale")
    plugins = [DummyPlugin(0)]

    config._maybe_enqueue(q, plugins, last_applied_ids=None)

    assert q.get_nowait() is plugins
    assert q.empty()


def test_get_server_url_env_var_takes_priority(monkeypatch, tmp_path):
    server_url_file = tmp_path / "server_url"
    server_url_file.write_text("http://file-configured:5000")
    monkeypatch.setattr(config, "SERVER_URL_FILE", server_url_file)
    monkeypatch.setenv(config.SERVER_URL_ENV_VAR, "http://env-configured:5000/")

    assert config.get_server_url() == "http://env-configured:5000"


def test_get_server_url_falls_back_to_file(monkeypatch, tmp_path):
    monkeypatch.delenv(config.SERVER_URL_ENV_VAR, raising=False)
    server_url_file = tmp_path / "server_url"
    server_url_file.write_text("http://file-configured:5000/\n")
    monkeypatch.setattr(config, "SERVER_URL_FILE", server_url_file)

    assert config.get_server_url() == "http://file-configured:5000"


def test_get_server_url_falls_back_to_hardcoded_default_when_unconfigured(monkeypatch, tmp_path):
    # Rather than requiring explicit configuration on every machine — each
    # site's own local DNS is expected to resolve "classpad-admin".
    monkeypatch.delenv(config.SERVER_URL_ENV_VAR, raising=False)
    monkeypatch.setattr(config, "SERVER_URL_FILE", tmp_path / "does-not-exist")

    assert config.get_server_url() == config.DEFAULT_SERVER_URL


def test_save_and_load_cached_config_round_trip(tmp_path):
    cache_path = tmp_path / "config_cache.json"
    data = {"machine_id": "11e-TEST", "plugins": [{"id": "tuxpaint", "version": "1.0.0"}], "force_home": False}

    config.save_cached_config(data, cache_path)

    assert config.load_cached_config(cache_path) == data


def test_load_cached_config_missing_file_returns_none(tmp_path):
    assert config.load_cached_config(tmp_path / "missing.json") is None


def test_load_cached_config_corrupt_json_returns_none(tmp_path):
    cache_path = tmp_path / "config_cache.json"
    cache_path.write_text("not json{{{")

    assert config.load_cached_config(cache_path) is None


def test_save_cached_config_uses_module_default_path_when_monkeypatched(monkeypatch, tmp_path):
    # Guards against the def-time-default-binding gotcha: run_poller calls
    # save_cached_config()/load_cached_config() with no explicit path, relying
    # on them reading the module-level CONFIG_CACHE_FILE fresh at call time.
    fake_path = tmp_path / "config_cache.json"
    monkeypatch.setattr(config, "CONFIG_CACHE_FILE", fake_path)

    config.save_cached_config({"ok": True})

    assert fake_path.exists()
    assert config.load_cached_config() == {"ok": True}


class _StubHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass  # keep test output quiet

    def _send_json(self, body):
        encoded = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self):
        if self.path.startswith("/config/"):
            self.server.config_calls.append(self.path)
            self._send_json(self.server.config_response)
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length)) if length else {}
        self.server.telemetry_calls.append(body)
        self._send_json({"ok": True})


@pytest.fixture
def stub_server():
    server = http.server.HTTPServer(("127.0.0.1", 0), _StubHandler)
    server.config_response = {"machine_id": "x", "plugins": [], "force_home": False}
    server.config_calls = []
    server.telemetry_calls = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    thread.join()


@pytest.fixture
def stub_server_url(stub_server):
    return f"http://127.0.0.1:{stub_server.server_port}"


def test_fetch_config_returns_parsed_json(stub_server, stub_server_url):
    stub_server.config_response = {
        "machine_id": "11e-TEST",
        "plugins": [{"id": "tuxpaint", "version": "1.0.0"}],
        "force_home": False,
    }

    assert config.fetch_config(stub_server_url, "11e-TEST") == stub_server.config_response


def test_post_telemetry_sends_expected_body_and_returns_response(stub_server, stub_server_url):
    result = config.post_telemetry(
        stub_server_url, "11e-TEST", current_activity="TuxPaint", error=None, force_home_ack=False
    )

    assert result == {"ok": True}
    assert stub_server.telemetry_calls == [{"current_activity": "TuxPaint", "error": None, "force_home_ack": False}]


def test_fetch_config_raises_on_connection_failure():
    with pytest.raises(Exception):
        config.fetch_config("http://127.0.0.1:1", "11e-TEST", timeout=1)


class _PollerHarness:
    """Runs run_poller on a real thread against a real local stub server, with
    fast tick/poll/telemetry intervals so gate tests finish in well under a
    second rather than needing the real 30s/300s production intervals.
    """

    def __init__(self, monkeypatch, tmp_path, stub_server, stub_server_url):
        self.stub_server = stub_server
        monkeypatch.setattr(config, "SERVER_URL_FILE", tmp_path / "server_url")
        monkeypatch.setenv(config.SERVER_URL_ENV_VAR, stub_server_url)
        monkeypatch.setattr(config, "CONFIG_CACHE_FILE", tmp_path / "config_cache.json")
        self.status_file = tmp_path / "server_status"
        monkeypatch.setattr(config, "SERVER_STATUS_FILE", self.status_file)
        monkeypatch.setattr(config, "REFRESH_REQUEST_FILE", tmp_path / "refresh_requested")
        self.lock_status_file = tmp_path / "lock_to_app"
        monkeypatch.setattr(config, "LOCK_STATUS_FILE", self.lock_status_file)
        monkeypatch.setattr(process_manager, "ACTIVITY_FILE", str(tmp_path / "classpad_activity"))
        self.kill_all_calls = []
        monkeypatch.setattr(process_manager, "kill_all", lambda: self.kill_all_calls.append(True))
        self.update_queue = queue.Queue(maxsize=1)
        self.background_queue = queue.Queue(maxsize=1)
        self.lock_queue = queue.Queue(maxsize=1)
        self.stop_event = threading.Event()

    def run_briefly(self, local_plugins, monkeypatch, seconds=0.3):
        monkeypatch.setattr(config, "scan_plugins", lambda: local_plugins)
        thread = threading.Thread(
            target=config.run_poller,
            args=(self.update_queue, self.stop_event),
            kwargs=dict(
                background_queue=self.background_queue,
                lock_queue=self.lock_queue,
                poll_interval=0.05,
                telemetry_interval=0.05,
                tick=0.02,
            ),
            daemon=True,
        )
        thread.start()
        thread.join(timeout=seconds)
        self.stop_event.set()
        thread.join(timeout=1)


@pytest.fixture
def poller_harness(monkeypatch, tmp_path, stub_server, stub_server_url):
    return _PollerHarness(monkeypatch, tmp_path, stub_server, stub_server_url)


def test_run_poller_applies_reconciled_config_to_queue(monkeypatch, poller_harness, stub_server):
    stub_server.config_response = {
        "machine_id": "11e-TEST",
        "plugins": [{"id": "plugin-0", "version": "1.0.0"}],
        "force_home": False,
    }
    local_plugins = [DummyPlugin(0)]

    poller_harness.run_briefly(local_plugins, monkeypatch)

    applied = poller_harness.update_queue.get_nowait()
    assert [p.id for p in applied] == ["plugin-0"]


def test_run_poller_caches_the_raw_server_response(monkeypatch, poller_harness, stub_server):
    stub_server.config_response = {
        "machine_id": "11e-TEST",
        "plugins": [{"id": "plugin-0", "version": "9.9.9"}],
        "force_home": False,
    }

    poller_harness.run_briefly([DummyPlugin(0)], monkeypatch)

    cached = config.load_cached_config()
    assert cached == stub_server.config_response


def test_run_poller_force_home_kills_and_acks(monkeypatch, poller_harness, stub_server):
    stub_server.config_response = {"machine_id": "11e-TEST", "plugins": [], "force_home": True}

    poller_harness.run_briefly([], monkeypatch)

    assert poller_harness.kill_all_calls
    acks = [call for call in stub_server.telemetry_calls if call.get("force_home_ack")]
    assert acks


def test_run_poller_falls_back_to_cache_when_server_unreachable(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "SERVER_URL_FILE", tmp_path / "server_url")
    monkeypatch.setenv(config.SERVER_URL_ENV_VAR, "http://127.0.0.1:1")
    cache_path = tmp_path / "config_cache.json"
    monkeypatch.setattr(config, "CONFIG_CACHE_FILE", cache_path)
    monkeypatch.setattr(process_manager, "ACTIVITY_FILE", str(tmp_path / "classpad_activity"))
    config.save_cached_config({"machine_id": "11e-TEST", "plugins": [{"id": "plugin-0"}], "force_home": False})
    monkeypatch.setattr(config, "scan_plugins", lambda: [DummyPlugin(0)])

    update_queue = queue.Queue(maxsize=1)
    stop_event = threading.Event()
    thread = threading.Thread(
        target=config.run_poller,
        args=(update_queue, stop_event),
        kwargs=dict(poll_interval=0.05, telemetry_interval=0.05, tick=0.02),
        daemon=True,
    )
    thread.start()
    thread.join(timeout=0.3)
    stop_event.set()
    thread.join(timeout=1)

    applied = update_queue.get_nowait()
    assert [p.id for p in applied] == ["plugin-0"]


def test_run_poller_never_blanks_grid_on_empty_reconciled_result(monkeypatch, poller_harness, stub_server):
    stub_server.config_response = {
        "machine_id": "11e-TEST",
        "plugins": [{"id": "not-installed-locally"}],
        "force_home": False,
    }

    poller_harness.run_briefly([DummyPlugin(0)], monkeypatch)

    assert poller_harness.update_queue.empty()


# --- info panel plumbing: server status file + refresh-request ------------


def test_refresh_requested_false_when_no_file(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "REFRESH_REQUEST_FILE", tmp_path / "does-not-exist")

    assert config.refresh_requested() is False


def test_refresh_requested_true_and_consumes_the_file(monkeypatch, tmp_path):
    flag_file = tmp_path / "refresh_requested"
    flag_file.touch()
    monkeypatch.setattr(config, "REFRESH_REQUEST_FILE", flag_file)

    assert config.refresh_requested() is True
    assert not flag_file.exists()
    assert config.refresh_requested() is False  # consumed, not re-fired


def test_run_poller_writes_server_status_ok_on_success(monkeypatch, poller_harness, stub_server):
    stub_server.config_response = {"machine_id": "11e-TEST", "plugins": [], "force_home": False}

    poller_harness.run_briefly([], monkeypatch)

    status = json.loads((poller_harness.status_file).read_text())
    assert status["ok"] is True
    assert "checked_at" in status


def test_run_poller_writes_server_status_not_ok_on_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "SERVER_URL_FILE", tmp_path / "server_url")
    monkeypatch.setenv(config.SERVER_URL_ENV_VAR, "http://127.0.0.1:1")
    monkeypatch.setattr(config, "CONFIG_CACHE_FILE", tmp_path / "config_cache.json")
    status_file = tmp_path / "server_status"
    monkeypatch.setattr(config, "SERVER_STATUS_FILE", status_file)
    monkeypatch.setattr(config, "REFRESH_REQUEST_FILE", tmp_path / "refresh_requested")
    monkeypatch.setattr(process_manager, "ACTIVITY_FILE", str(tmp_path / "classpad_activity"))
    monkeypatch.setattr(config, "scan_plugins", lambda: [])

    update_queue = queue.Queue(maxsize=1)
    stop_event = threading.Event()
    thread = threading.Thread(
        target=config.run_poller,
        args=(update_queue, stop_event),
        kwargs=dict(poll_interval=0.05, telemetry_interval=0.05, tick=0.02),
        daemon=True,
    )
    thread.start()
    thread.join(timeout=0.3)
    stop_event.set()
    thread.join(timeout=1)

    status = json.loads(status_file.read_text())
    assert status["ok"] is False


def _fake_early_boot_time(uptime=0.5):
    """A stand-in for config's `time` module reporting a just-booted machine.

    time.monotonic()'s origin is boot, so "half a second into uptime" is the
    state a real classpad is in when the launcher starts — the launcher is
    started from the openbox autostart at login, which happens seconds after
    power-on. The returned clock still advances at the real rate, so callers
    (including _wait_until's own deadline) behave normally; only the origin
    moves.
    """
    offset = time.monotonic() - uptime
    return types.SimpleNamespace(monotonic=lambda: time.monotonic() - offset, time=time.time)


def _wait_until(predicate, timeout=2.0):
    """Poll `predicate` until true or the deadline passes; returns its result.

    Real wall-clock waits (rather than a fixed sleep sized to a guess) — the
    poller runs on its own thread against a real local HTTP server, and this
    hardware is slow enough that a fixed sleep would be either flaky or
    needlessly slow.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


class _RefreshHarness:
    """Runs run_poller with an effectively infinite poll_interval, so the only
    polls that can happen are the startup one and refresh-triggered ones.

    Fakes a freshly booted machine (see _fake_early_boot_time below), which is
    what the poll-scheduling bug these tests cover was actually sensitive to —
    without it they'd quietly pass against the buggy code on any host whose
    uptime already exceeds poll_interval.
    """

    def __init__(self, monkeypatch, tmp_path, stub_server_url):
        monkeypatch.setattr(config, "time", _fake_early_boot_time())
        monkeypatch.setattr(config, "SERVER_URL_FILE", tmp_path / "server_url")
        monkeypatch.setenv(config.SERVER_URL_ENV_VAR, stub_server_url)
        monkeypatch.setattr(config, "CONFIG_CACHE_FILE", tmp_path / "config_cache.json")
        monkeypatch.setattr(config, "SERVER_STATUS_FILE", tmp_path / "server_status")
        self.refresh_file = tmp_path / "refresh_requested"
        monkeypatch.setattr(config, "REFRESH_REQUEST_FILE", self.refresh_file)
        monkeypatch.setattr(process_manager, "ACTIVITY_FILE", str(tmp_path / "classpad_activity"))
        monkeypatch.setattr(config, "scan_plugins", lambda: [DummyPlugin(0)])
        self.update_queue = queue.Queue(maxsize=1)
        self.stop_event = threading.Event()
        self.thread = threading.Thread(
            target=config.run_poller,
            args=(self.update_queue, self.stop_event),
            kwargs=dict(poll_interval=9999, telemetry_interval=9999, tick=0.02),
            daemon=True,
        )

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop_event.set()
        self.thread.join(timeout=2)


def test_run_poller_polls_immediately_at_startup(monkeypatch, tmp_path, stub_server, stub_server_url):
    # Regression: last_poll used to be seeded with 0.0 and compared against
    # time.monotonic(), whose origin is boot — so on a freshly booted machine
    # (i.e. every real one, since the launcher starts at boot) the first poll
    # waited for *uptime* to exceed poll_interval instead of firing right
    # away. A huge poll_interval here means only the startup poll can happen.
    stub_server.config_response = {"machine_id": "11e-TEST", "plugins": [{"id": "plugin-0"}], "force_home": False}

    with _RefreshHarness(monkeypatch, tmp_path, stub_server_url) as harness:
        assert _wait_until(lambda: len(stub_server.config_calls) >= 1), "no startup poll"
        applied = harness.update_queue.get(timeout=1)

    assert [p.id for p in applied] == ["plugin-0"]
    assert len(stub_server.config_calls) == 1


def test_run_poller_refresh_request_forces_an_immediate_poll(monkeypatch, tmp_path, stub_server, stub_server_url):
    stub_server.config_response = {"machine_id": "11e-TEST", "plugins": [{"id": "plugin-0"}], "force_home": False}

    with _RefreshHarness(monkeypatch, tmp_path, stub_server_url) as harness:
        # Let the startup poll land and settle, so the second poll below can
        # only be attributable to the refresh request.
        assert _wait_until(lambda: len(stub_server.config_calls) >= 1), "no startup poll"
        harness.update_queue.get(timeout=1)
        assert not _wait_until(lambda: len(stub_server.config_calls) >= 2, timeout=0.2), (
            "polled again without a refresh request despite poll_interval=9999"
        )

        harness.refresh_file.touch()
        assert _wait_until(lambda: len(stub_server.config_calls) >= 2), "refresh request did not force a poll"
        assert _wait_until(lambda: not harness.refresh_file.exists()), "refresh request was not consumed"


# --- lock-to-app ------------------------------------------------------------


def test_apply_lock_pushes_to_queue_on_change():
    lock_queue = queue.Queue(maxsize=1)
    new_state = config._apply_lock({"lock_to_app": "tuxpaint"}, object(), lock_queue)
    assert new_state == "tuxpaint"
    assert lock_queue.get_nowait() == "tuxpaint"


def test_apply_lock_skips_queue_push_when_unchanged():
    lock_queue = queue.Queue(maxsize=1)
    new_state = config._apply_lock({"lock_to_app": "tuxpaint"}, "tuxpaint", lock_queue)
    assert new_state == "tuxpaint"
    assert lock_queue.empty()


def test_apply_lock_replaces_a_stale_unconsumed_update():
    lock_queue = queue.Queue(maxsize=1)
    config._apply_lock({"lock_to_app": "tuxpaint"}, object(), lock_queue)
    config._apply_lock({"lock_to_app": "tuxmath"}, "tuxpaint", lock_queue)
    assert lock_queue.get_nowait() == "tuxmath"
    assert lock_queue.empty()


def test_apply_lock_writes_status_file(tmp_path, monkeypatch):
    status_file = tmp_path / "lock_to_app"
    monkeypatch.setattr(config, "LOCK_STATUS_FILE", status_file)

    config._apply_lock({"lock_to_app": "tuxpaint"}, object(), None)
    assert status_file.read_text() == "tuxpaint"

    config._apply_lock({"lock_to_app": None}, "tuxpaint", None)
    assert not status_file.exists()


def test_run_poller_pushes_lock_to_app_onto_queue(monkeypatch, poller_harness, stub_server):
    stub_server.config_response = {
        "machine_id": "11e-TEST", "plugins": [], "force_home": False, "lock_to_app": "tuxpaint",
    }

    poller_harness.run_briefly([], monkeypatch)

    assert poller_harness.lock_queue.get_nowait() == "tuxpaint"
    assert poller_harness.lock_status_file.read_text() == "tuxpaint"


def test_run_poller_notifies_unlock_even_though_it_matches_the_sentinel_default(
    monkeypatch, poller_harness, stub_server
):
    # Regression: last_lock_state used to start as None, which is also the
    # real "not locked" value — a first poll landing on an already-unlocked
    # server would look like "no change" and never reach the queue. Confirms
    # the sentinel fix (object(), not None) in run_poller.
    stub_server.config_response = {
        "machine_id": "11e-TEST", "plugins": [], "force_home": False, "lock_to_app": None,
    }

    poller_harness.run_briefly([], monkeypatch)

    assert poller_harness.lock_queue.get_nowait() is None


def test_run_poller_falls_back_to_cached_lock_when_server_unreachable(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "SERVER_URL_FILE", tmp_path / "server_url")
    monkeypatch.setenv(config.SERVER_URL_ENV_VAR, "http://127.0.0.1:1")
    monkeypatch.setattr(config, "CONFIG_CACHE_FILE", tmp_path / "config_cache.json")
    monkeypatch.setattr(config, "SERVER_STATUS_FILE", tmp_path / "server_status")
    monkeypatch.setattr(config, "REFRESH_REQUEST_FILE", tmp_path / "refresh_requested")
    monkeypatch.setattr(config, "LOCK_STATUS_FILE", tmp_path / "lock_to_app")
    monkeypatch.setattr(process_manager, "ACTIVITY_FILE", str(tmp_path / "classpad_activity"))
    config.save_cached_config({"machine_id": "11e-TEST", "plugins": [], "force_home": False, "lock_to_app": "tuxpaint"})
    monkeypatch.setattr(config, "scan_plugins", lambda: [])

    update_queue = queue.Queue(maxsize=1)
    lock_queue = queue.Queue(maxsize=1)
    stop_event = threading.Event()
    thread = threading.Thread(
        target=config.run_poller,
        args=(update_queue, stop_event),
        kwargs=dict(lock_queue=lock_queue, poll_interval=0.05, telemetry_interval=0.05, tick=0.02),
        daemon=True,
    )
    thread.start()
    thread.join(timeout=0.3)
    stop_event.set()
    thread.join(timeout=1)

    assert lock_queue.get_nowait() == "tuxpaint"
