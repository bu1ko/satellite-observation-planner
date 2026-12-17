"""Offline user journeys through the actual Streamlit app."""

import json
import re
from dataclasses import replace
from datetime import datetime, timedelta
from html import unescape
from types import SimpleNamespace

from streamlit.testing.v1 import AppTest

import app as planner
from export import schedule_html, schedule_rows
from data_source import ROOT
from models import UTC, Observer, ObservationSchedule, SatelliteRecord, SkySample
from scheduling import earliest_finish_schedule, weighted_interval_schedule


def chinese_app():
    app = AppTest.from_file(ROOT / "app.py").run(timeout=30)
    return app.selectbox(key="language").set_value("简体中文").run()


def stations_replay():
    app = chinese_app()
    return app.checkbox(key="group_visual").uncheck().run()


def cards(app):
    return [b for b in app.button if b.key.startswith("pick_")]


def click(app, *keys):
    for key in keys:
        button = app.button(key=key)
        assert not button.disabled
        button.click().run(timeout=30)
        assert not app.exception


def guide(app):
    return next((block.proto.body for block in app.get("html")
                 if '<details class="obs-day"' in block.proto.body), "")


def plan_notes(app):
    return next(block.proto.body for block in app.get("html") if '<div class="plan-notes">' in block.proto.body)


def test_language_changes_keep_wizard_inputs_and_saved_schedule():
    app = AppTest.from_file(ROOT / "app.py").run(timeout=30)
    def switch(language):
        app.selectbox(key="language").set_value(language).run(timeout=30)
        assert not app.exception
        assert app.selectbox(key="language").value == language

    assert app.selectbox(key="language").value == "English"
    assert app.main.header[0].value == "Choose observation targets"
    switch("简体中文")
    assert app.main.header[0].value == "选择观测目标"
    app.checkbox(key="group_visual").uncheck().run()
    click(app, "select_all")
    app.text_input(key="query").set_value("poisk").run()
    switch("English")
    assert app.main.header[0].value == "Choose observation targets"
    assert app.radio(key="mode").options == ["Offline replay", "Current forecast"]
    assert len(app.session_state.picked) == 17
    assert app.text_input(key="query").value == "poisk" and "Space stations" in cards(app)[0].label
    click(app, "next_targets")
    assert app.main.header[0].value == "Set priorities"
    app.number_input(key="priority_36086").set_value(9).run()
    switch("简体中文")
    assert app.number_input(key="priority_36086").value == 9
    click(app, "next_priorities")
    pick_city(app)
    app.slider(key="minimum_elevation").set_value(21).run()
    dates = [w.value for w in [*app.date_input, *app.time_input]]
    switch("English")
    assert app.selectbox(key="place").value == planner.DEFAULT_PLACE
    assert app.selectbox(key="place").options[0] == "Ann Arbor"
    assert app.selectbox(key="timezone").value == "America/Detroit"
    assert app.slider(key="minimum_elevation").value == 21
    assert dates == [w.value for w in [*app.date_input, *app.time_input]]
    assert json.loads(app.get("bidi_component")[0].proto.json)["english"]
    assert app.button(key="generate").label == "Generate schedule"
    click(app, "generate")
    app.radio(key="algorithm").set_value("最早结束贪心").run()
    result = app.session_state.last_plan["result"]
    timeline = guide(app)
    assert all(s in timeline for s in ("Monday", "Peak", "Observation timeline", "Satellite details", "Inclination"))
    assert "Algorithm comparison" in plan_notes(app)
    assert not re.search(r"[\u4e00-\u9fff]", timeline + plan_notes(app))
    assert any("3D trajectory" in h.proto.body for h in app.get("html"))
    switch("简体中文")
    assert "观测时间轴" in guide(app) and "卫星资料" in guide(app)
    assert app.radio(key="algorithm").value == "最早结束贪心"
    switch("English")
    assert guide(app) == timeline
    assert app.session_state.last_plan["result"].prediction.elapsed_seconds == result.prediction.elapsed_seconds


def test_english_forecast_and_time_validation():
    app = stations_replay()
    app.radio(key="mode").set_value("当前预报").run()
    app.selectbox(key="language").set_value("English").run()
    assert app.radio(key="mode").value == "当前预报"
    assert app.sidebar.caption[0].value.startswith("Snapshot date (UTC)")
    click(app, "pick_25544", "next_targets", "next_priorities")
    pick_city(app, "New York 纽约")
    app.date_input[1].set_value(app.date_input[0].value - timedelta(days=1)).run()
    click(app, "generate")
    assert app.error[0].value == "The end time must be after the start time."


def test_sidebar_ephemeris_is_direct_and_keeps_selection():
    app = chinese_app()
    assert [button.key for button in app.sidebar.button] == ["ephemeris"]
    assert not app.sidebar.selectbox and not app.sidebar.slider and not app.sidebar.expander
    assert not app.sidebar.caption
    click(app, "pick_25544", "ephemeris")
    assert app.sidebar.success[0].value == "星历已就绪。"
    assert app.session_state.picked == {25544}
    app.radio(key="mode").set_value("当前预报").run()
    assert app.sidebar.button(key="ephemeris").label == "下载 / 验证星历"
    assert app.sidebar.button(key="refresh")


def pick_city(app, city=planner.DEFAULT_PLACE):
    app.selectbox(key="place").set_value(city).run()
    assert not app.exception and app.selectbox(key="place").value == city


def test_globe_accepts_only_known_cities(monkeypatch):
    state = SimpleNamespace(city_globe=SimpleNamespace(), place=planner.DEFAULT_PLACE, timezone="America/Detroit")
    monkeypatch.setattr(planner, "st", SimpleNamespace(session_state=state))
    for invalid in (None, "自定义坐标", {"lat": 12, "lon": 34}):
        state.city_globe.city = invalid
        planner.select_globe_city()
        assert (state.place, state.timezone) == (planner.DEFAULT_PLACE, "America/Detroit")
    for city, (lat, lon, zone) in planner.PLACES.items():
        state.city_globe.city = city
        planner.select_globe_city()
        assert state.place == city and state.timezone == zone
        Observer(lat, lon, timezone=zone)


def test_first_visit_to_location_replaces_prior_steps():
    app = chinese_app()
    click(app, "pick_25544")
    pages = []
    for action, title in [(None, "选择观测目标"), ("next_targets", "设置优先级"),
                          ("next_priorities", "选择您的观测位置")]:
        if action:
            click(app, action)
        # Distinct top-level blocks keep React from reusing translated text nodes.
        page, = [block for block in app.main.children.values()
                 if block.type == "flex_container" and "wizard_step_" in block.proto.id]
        assert page.proto.id and page.proto.id not in pages
        pages.append(page.proto.id)
        assert [header.value for header in page.header] == [title]
    assert app.selectbox(key="place").value is None
    assert not app.date_input and not app.time_input and not app.slider
    assert [b.key for b in app.button] == ["back_priorities"]
    assert [s.key for s in app.selectbox] == ["language", "place"]
    globe = json.loads(app.get("bidi_component")[0].proto.json)
    assert (ROOT / "static" / "blue-marble-july.jpg").read_bytes().startswith(b"\xff\xd8\xff")
    assert globe["selected"] == app.selectbox(key="place").value
    assert [city["name"] for city in globe["cities"]] == app.selectbox(key="place").options
    assert all("自定义" not in city["name"] for city in globe["cities"])
    assert not app.number_input
    assert not app.error and not app.warning


def test_city_panel_opens_and_closes_over_the_same_globe():
    app = stations_replay()
    click(app, "pick_25544", "next_targets", "next_priorities")
    def globe_block():
        block, = [b for b in app.get("flex_container")
                  if any(child.type == "bidi_component" for child in b.children.values())]
        return block

    globe_id = app.get("bidi_component")[0].proto.id
    block_id = globe_block().proto.id
    pick_city(app)
    selected, = app.get("bidi_component")
    assert selected.proto.id == globe_id and globe_block().proto.id == block_id
    assert globe_block().button(key="close_city")
    assert globe_block().button(key="generate")
    assert len(app.date_input) == len(app.time_input) == 2
    assert app.selectbox(key="timezone").value == "America/Detroit"
    app.slider(key="minimum_elevation").set_value(35).run()
    click(app, "close_city")
    assert globe_block().proto.id == block_id
    assert json.loads(app.get("bidi_component")[0].proto.json)["selected"] is None
    assert not app.time_input and not app.date_input and not app.slider
    assert [b.key for b in app.button] == ["back_priorities"]
    pick_city(app, "Tokyo 东京")
    assert app.selectbox(key="timezone").value == "Asia/Tokyo"
    assert app.slider(key="minimum_elevation").value == 35
    click(app, "generate", "back_location")
    assert app.selectbox(key="place").value == "Tokyo 东京"
    assert len(app.date_input) == 2


def test_generate_compare_export_and_edit_priorities():
    app = stations_replay()
    assert not app.tabs and len(cards(app)) == 17
    assert not app.main.caption and app.button(key="next_targets").disabled
    click(app, "select_all", "next_targets")
    visibility = app.text_input(key="priority_query").proto.label_visibility
    assert visibility.value == visibility.COLLAPSED
    assert app.session_state["step"] == 2
    assert not app.date_input and "last_plan" not in app.session_state
    click(app, "next_priorities")
    assert app.session_state["step"] == 3 and "last_plan" not in app.session_state
    pick_city(app)
    click(app, "generate")
    assert app.session_state["step"] == 4
    assert not app.tabs
    saved = app.session_state["last_plan"]
    assert saved["result"].dp.observation_count == 3
    assert guide(app).count('<details class="obs-entry chosen">') == 3
    assert 'class="obs-card' not in guide(app)
    assert guide(app).count("观测时间轴") == 1
    assert "2026年12月14日 · 星期一" in guide(app)
    assert all(text in guide(app) for text in ["06:50:11 – 06:54:26", "4 分 15 秒", "06:52:21", "65.6°",
                                               "西方", "西北方", "东北方"])
    assert not app.expander and not app.dataframe
    assert [s.key for s in app.selectbox] == ["language"]
    notes = plan_notes(app)
    assert notes.count("<section>") == 2
    assert "观测条件与读图说明" in notes and "算法对比与计算耗时" in notes
    assert not any(tag in notes for tag in ("<summary", "<details", "<button", "<a ", "<input"))
    assert "安娜堡" in notes and "最低仰角 20°" in notes
    for name, plan, elapsed in [("动态规划 DP", saved["result"].dp, saved["result"].dp_seconds),
                                ("最早结束贪心", saved["result"].greedy, saved["result"].greedy_seconds)]:
        assert f"{name}</th><td>{plan.total_priority}</td><td>{plan.observation_count}</td><td>{elapsed*1000:.3f}" in notes
    assert len(app.get("download_button")) == 1
    poisk = next(row for row in guide(app).split('<details class="obs-entry ')[1:]
                  if "<strong>POISK</strong>" in row and "06:50:11 – 06:54:26" in row)
    payload, peak = re.search(r'data-track="([^"]+)" data-peak="(\d+)"', poisk).groups()
    samples = json.loads(unescape(payload))
    assert [samples[i][0] for i in (0, int(peak), -1)] == ["06:50:11", "06:52:21", "06:54:26"]
    assert round(samples[int(peak)][2], 1) == 65.6
    assert [s[4] for s in samples] == list(range(0, 256, 5))
    assert all(s[3] > 0 for s in samples)
    assert all(text in poisk for text in ["NORAD 36086", "全部几何过境", "空间站", "原始轨道字段",
                                            "06:52:21", "65.6°", saved["metadata"]["by_norad"][36086]["sha256"]])
    app.radio(key="algorithm").set_value("最早结束贪心").run()
    assert not app.exception
    expected = schedule_html(saved["result"].greedy, saved["result"].prediction.intervals,
                             saved["timezone"], planner.satellite_info(saved))
    assert guide(app).split() == expected.split()
    click(app, "back_location", "back_priorities")
    app.text_input(key="priority_query").set_value("36086").run()
    app.number_input(key="priority_36086").set_value(9).run()
    app.text_input(key="priority_query").set_value("ISS").run()
    assert app.session_state["last_plan"]["result"].prediction.elapsed_seconds == saved["result"].prediction.elapsed_seconds
    click(app, "next_priorities", "generate")
    assert app.session_state["last_plan"]["result"].dp.total_priority > saved["result"].dp.total_priority
    assert "优先级 9/10" in guide(app)


def test_search_empty_and_no_candidate_state():
    app = stations_replay()
    app.text_input(key="query").set_value("not-a-real-satellite").run()
    assert not cards(app) and app.button(key="next_targets").disabled
    assert app.button(key="select_all").disabled
    app.text_input(key="query").set_value("25544").run()
    assert len(cards(app)) == 1
    click(app, "pick_25544", "next_targets", "next_priorities")
    pick_city(app)
    app.slider(key="minimum_elevation").set_value(90).run()
    click(app, "generate")
    assert not app.error and app.session_state["step"] == 4
    assert app.session_state["last_plan"]["result"].dp.observation_count == 0
    assert not guide(app)
    assert [s.key for s in app.selectbox] == ["language"] and not app.expander
    assert "最低仰角 90°" in plan_notes(app)
    assert any("没有符合条件" in info.value for info in app.info)


def test_search_across_queries_and_back_preserves_inputs():
    app = stations_replay()
    assert app.session_state["step"] == 1 and not app.tabs
    app.text_input(key="query").set_value("duplex").run()
    click(app, "pick_66906")
    app.text_input(key="query").set_value("KNACKSAT").run()
    assert len(cards(app)) == 1
    click(app, "select_all")
    assert app.session_state.picked == {66906, 67683}
    click(app, "pick_67683", "pick_67683", "next_targets")
    assert len(app.number_input) == 2
    app.number_input(key="priority_66906").set_value(9).run()
    click(app, "next_priorities")
    pick_city(app, "Shanghai 上海")
    assert app.selectbox(key="timezone").value == "Asia/Shanghai"
    assert json.loads(app.get("bidi_component")[0].proto.json)["selected"] == "Shanghai 上海"
    assert any("北纬 31.2333°" in caption.value for caption in app.caption)
    app.slider(key="minimum_elevation").set_value(30).run()
    click(app, "back_priorities", "back_targets")
    assert app.text_input(key="query").value == "KNACKSAT"
    assert app.session_state.picked == {66906, 67683}
    click(app, "next_targets", "next_priorities")
    assert app.slider(key="minimum_elevation").value == 30
    assert app.selectbox(key="place").value == "Shanghai 上海"
    click(app, "generate")
    assert app.session_state.last_plan["conditions"]["city"] == "Shanghai 上海"
    assert app.session_state.last_plan["conditions"]["observer"] == [31.2333, 121.4667, 0.0, "Asia/Shanghai"]
    assert app.session_state.last_plan["conditions"]["priorities"] == {66906: 9, 67683: 5}
    assert [s.key for s in app.selectbox] == ["language"] and not app.expander
    assert "上海" in plan_notes(app) and "共 2 个目标" in plan_notes(app)
    click(app, "edit_search", "clear")
    assert not app.session_state.picked and app.button(key="next_targets").disabled


def test_code_reload_preserves_frozen_orbit_on_location_and_result_pages():
    app = stations_replay()
    click(app, "pick_25544", "next_targets", "next_priorities")
    pick_city(app)
    selection = app.session_state.selection
    original = selection["records"][0].omm
    # A class imported before a code reload still exposes OMM, but fails isinstance.
    selection["records"] = [SimpleNamespace(omm=original)]
    click(app, "generate")
    saved = app.session_state.last_plan
    assert saved["records"][0].omm == original
    saved["records"] = [SimpleNamespace(omm=original)]
    app.run()
    assert not app.exception and app.session_state.step == 4
    assert app.session_state.last_plan["records"][0].omm == original
    assert "共 1 个目标" in plan_notes(app)


def test_invalid_window_stays_on_location_step():
    app = stations_replay()
    click(app, "select_all", "next_targets", "next_priorities")
    pick_city(app)
    start = app.date_input[0].value
    app.date_input[1].set_value(start - timedelta(days=1)).run()
    click(app, "generate")
    assert app.session_state["step"] == 3 and "last_plan" not in app.session_state
    assert any("结束时间必须晚于" in error.value for error in app.error)


def test_current_forecast_mode_and_timezone_are_usable():
    app = AppTest.from_file(ROOT / "app.py").run(timeout=30)
    app.radio(key="mode").set_value("当前预报").run()
    latest = {g: planner.read_snapshot(planner.list_snapshots(group=g)[0]) for g in planner.DEFAULT_GROUPS}
    assert not app.sidebar.selectbox
    assert [c.value for c in app.sidebar.caption] == [planner.snapshot_dates(latest)]
    click(app, "select_all", "next_targets", "next_priorities")
    assert app.session_state.selection["snapshots"] == {g: s.metadata["sha256"] for g, s in latest.items()}
    pick_city(app)
    app.selectbox(key="timezone").set_value("UTC").run()
    click(app, "generate")
    saved = app.session_state["last_plan"]
    assert saved["timezone"] == "UTC"
    assert saved["end"] > saved["start"]


def test_snapshot_dates_combine_same_day_and_identify_mixed_dates():
    snapshots = {
        "stations": SimpleNamespace(fetched_at=datetime(2026, 12, 15, 18, 51, 49, tzinfo=UTC)),
        "visual": SimpleNamespace(fetched_at=datetime(2026, 12, 15, 18, 51, 50, tzinfo=UTC)),
    }
    assert planner.snapshot_dates(snapshots) == "Snapshot date (UTC) 2026-12-15"
    snapshots["science"] = SimpleNamespace(fetched_at=datetime(2026, 12, 14, tzinfo=UTC))
    assert planner.snapshot_dates(snapshots) == (
        "Snapshots (UTC) Space stations, Bright objects 2026-12-15 · Science satellites 2026-12-14"
    )


def test_timeline_expands_both_scheduled_and_conflicting_intervals(interval):
    items = [interval("A", 0, 2, 2), interval("B", 2, 4, 2), interval("C", 0, 4, 9)]
    dp = schedule_html(weighted_interval_schedule(items), items, "UTC")
    greedy = schedule_html(earliest_finish_schedule(items), items, "UTC")
    assert dp.count("未选中") == 2 and greedy.count("未选中") == 1
    assert dp.count('class="obs-entry chosen"') == 1 and greedy.count('class="obs-entry chosen"') == 2
    for html in (dp, greedy):
        assert "data-track" not in html and html.count('class="obs-route"') == 3
        assert html.count('<summary class="obs-track">') == html.count('class="obs-detail"') == 3
        assert "优先级 9/10" in html
        assert "obs-cards" not in html
    assert "left:50.00000%;width:50.00000%" in greedy


def test_repeated_satellite_has_separate_peak_and_duration_per_row(interval):
    first = replace(interval("rise", 10, 12, 4), max_elevation=23.5)
    second = replace(interval("later", 110, 114, 4), max_elevation=68.2)
    items = [second, first]
    html = schedule_html(weighted_interval_schedule(items), items, "UTC")
    _, morning, later = html.split('<details class="obs-entry chosen">')
    for row in (morning, later):
        assert f"NORAD {first.satellite.norad_id}" in row
        assert row.index("</summary>") < row.index("最高点") < row.index("卫星资料")
    assert "00:11:00" in morning and "23.5°" in morning and "4 分" not in morning
    assert "01:52:00" in later and "68.2°" in later and "2 分" not in later


def test_satellite_profile_escapes_external_fields(omm, interval):
    text = "</pre><b>untrusted</b>"
    record = SatelliteRecord({**omm, "OBJECT_NAME": text})
    source = {"source_url": text, "fetched_at": text, "sha256": text}
    item = replace(interval("A", 1, 5, 3), satellite=record)
    info = {record.norad_id: dict(groups=[text], source=source, issue=text)}
    html = schedule_html(ObservationSchedule((item,), "dp"), [item], "UTC", info)
    assert text not in html
    assert html.count("&lt;/pre&gt;&lt;b&gt;untrusted&lt;/b&gt;") == 7


def test_daily_timelines_keep_each_detail_under_its_local_time(interval):
    # 06:00 and 21:00 in Detroit start on different UTC dates.
    morning = interval("morning", 660, 665, 5)
    evening = interval("evening", 1560, 1565, 5)
    conflict = interval("conflict", 1561, 1564, 1)
    tomorrow = interval("tomorrow", 1800, 1805, 5)
    items = [tomorrow, evening, conflict, morning]
    html = schedule_html(weighted_interval_schedule(items), items, "America/Detroit")
    _, first, second = html.split('<details class="obs-day" open>')
    assert first.count("2026年1月1日") == 1 and "已安排 2 次" in first
    assert first.count("观测时间轴") == 1 and first.count("未选中") == 1
    assert first.index("06:00:00") < first.index('class="obs-detail"') < first.index("21:00:00") < first.index("未选中")
    assert first.count('class="obs-detail"') == 3
    assert "2026年1月2日" in second and "已安排 1 次" in second
    assert second.count('class="obs-detail"') == 1


def test_midnight_overlap_keeps_each_pass_on_its_start_day(interval):
    items = [interval("late", 299, 302, 7), interval("early", 301, 303, 2)]
    html = schedule_html(weighted_interval_schedule(items), items, "America/Detroit")
    _, first, second = html.split('<details class="obs-day" open>')
    assert "2025年12月31日" in first and "23:59:00 – 次日 00:02:00" in first
    assert "2026年1月1日" in second and "00:01:00 – 00:03:00" in second
    assert "已安排 0 次" in second and "未选中" in second and 'class="obs-entry skipped"' in second


def test_guide_marks_midnight_and_escapes_names(interval, omm):
    target = SatelliteRecord({**omm, "OBJECT_NAME": "<b>A&B</b>"})
    item = replace(interval("A", 299, 301, 5), satellite=target)
    html = schedule_html(ObservationSchedule((item,), "dp"), [item], "America/Detroit")
    assert "2025年12月31日" in html and "23:59:00 – 次日 00:01:00" in html
    assert "次日 00:00:00" in html
    assert "&lt;b&gt;A&amp;B&lt;/b&gt;" in html and "<b>A&B</b>" not in html


def test_guide_preserves_elapsed_time_across_dst_fallback(interval):
    start = datetime(2026, 11, 1, 5, 59, tzinfo=UTC)
    item = replace(interval("A", 0, 2, 5), start=start, end=start + timedelta(minutes=2), peak_time=None)
    html = schedule_html(ObservationSchedule((item,), "dp"), [item], "America/Detroit")
    assert "01:59:00 EDT – 01:01:00 EST" in html
    assert "2 分 0 秒" in html


def test_track_clocks_follow_local_dates_but_playback_follows_elapsed_time(interval):
    for start, expected in [
        (datetime(2026, 1, 1, 4, 59, tzinfo=UTC), ["23:59:00", "次日 00:00:00", "次日 00:01:00"]),
        (datetime(2026, 11, 1, 5, 59, tzinfo=UTC), ["01:59:00 EDT", "01:00:00 EST", "01:01:00 EST"]),
    ]:
        samples = tuple(SkySample(start + timedelta(minutes=i), 20 * i, el, 800)
                        for i, el in enumerate([20, 45, 25]))
        item = replace(interval("A", 0, 2, 5), start=start, end=samples[-1].time, peak_time=samples[1].time,
                       max_elevation=45, peak_azimuth=20, end_azimuth=40, track=samples)
        html = schedule_html(ObservationSchedule((item,), "dp"), [item], "America/Detroit")
        payload = re.search(r'data-track="([^"]+)" data-peak="1"', html).group(1)
        track = json.loads(unescape(payload))
        assert [s[0] for s in track] == expected
        assert [s[4] for s in track] == [0, 60, 120]


def test_multiple_groups_default_replay_and_export_sources():
    app = chinese_app()
    assert len(cards(app)) == 169
    click(app, "select_all", "next_targets", "next_priorities")
    pick_city(app)
    click(app, "generate")
    assert not app.exception and not app.error
    assert app.session_state["step"] == 4
    saved = app.session_state["last_plan"]
    result = saved["result"]
    assert len(result.prediction.intervals) == 108
    assert result.dp.observation_count == 46
    heading = next(h.proto.body for h in app.get("html") if '<div class="plan-heading">' in h.proto.body)
    assert all(text in heading for text in ("你的观测日程", "Ann Arbor 安娜堡", "America/Detroit",
                                           "2026-12-13 19:00 – 2026-12-14 19:00", "已安排 46 次观测"))
    controls, = [b for b in app.get("flex_container") if b.proto.id.endswith("-plan_controls")]
    assert [child.type for child in controls.children.values()] == ["radio", "download_button"]
    plain = guide(app)
    assets, = [h.proto for h in app.get("html") if "sky-path-template" in h.proto.body]
    assert assets.unsafe_allow_javascript and "satellitePathObserver" in assets.body
    assert "天空方向" not in assets.body and "sky-modes" not in assets.body
    assert "外圈半径" in assets.body and "斜距" in assets.body
    assert '<template id="sky-path-template">' in assets.body and 'data-track="' not in assets.body
    assert not next(h.proto.unsafe_allow_javascript for h in app.get("html") if h.proto.body == plain)
    assert '<div class="obs-guide">' in plain
    assert plain.count('class="obs-detail"') == 108
    assert plain.count('data-track="') == 108
    assert plain.count("未选中") == 62
    assert plain.count('class="obs-entry skipped"') == 62
    assert "repeating-linear-gradient" not in plain
    rows = schedule_rows(result.dp, saved["timezone"], saved["metadata"])
    for row in rows:
        src = saved["metadata"]["by_norad"][row["norad_id"]]
        assert row["source_url"] == src["source_url"] and row["snapshot_sha256"] == src["sha256"]
    app.button(key="edit_search").click().run()
    app.checkbox(key="group_weather").check()
    app.checkbox(key="group_science").check().run()
    assert len(cards(app)) == 286
    assert app.session_state["last_plan"]["metadata"] == saved["metadata"]
    app.text_input(key="query").set_value("20580").run()
    assert len(cards(app)) == 1
    assert "明亮目标 · 科学卫星" in cards(app)[0].label
    app.checkbox(key="group_visual").uncheck().run()
    assert "科学卫星" in cards(app)[0].label and "明亮目标" not in cards(app)[0].label
    assert 20580 in app.session_state.picked and 694 not in app.session_state.picked
    app.checkbox(key="group_stations").uncheck()
    app.checkbox(key="group_science").uncheck()
    app.checkbox(key="group_weather").uncheck().run()
    assert not app.exception and any("至少勾选" in i.value for i in app.info)


def test_forecast_refresh_stops_at_first_error_and_uses_local_files(monkeypatch):
    import data_source
    calls = []
    def failure(group):
        calls.append(group)
        raise data_source.DataSourceError("offline")
    monkeypatch.setattr(data_source, "fetch_group", failure)
    app = AppTest.from_file(ROOT / "app.py").run(timeout=30)
    app.radio(key="mode").set_value("当前预报").run()
    before = len(cards(app))
    app.button(key="refresh").click().run()
    assert calls == ["stations"]
    assert not app.exception and any("offline" in e.value for e in app.error)
    assert len(cards(app)) == before
