"""Streamlit interface; orbital calculations and scheduling are independent modules."""

import json
from datetime import datetime, timedelta
from html import escape
from zoneinfo import ZoneInfo, available_timezones

import streamlit as st

from models import Observer, SatelliteRecord, UTC, local_to_utc
from data_source import (ROOT, DEFAULT_GROUPS, GROUPS, DataSourceError, fetch_ephemeris,
                         fetch_group, list_snapshots, merge_catalogs, read_snapshot)
from export import EN, ZH, schedule_csv, schedule_html
from prediction import create_plan

STATIC = ROOT / "static"
LANGUAGES = ("English", "简体中文")
# Streamlit runs this script in a separate namespace for each session and rerun.
tr = EN if st.session_state.get("language", LANGUAGES[0]) == "English" else ZH


def forecast_paths(groups):
    """Refresh only on demand. Never silently drop a missing group."""
    paths = {}
    with st.sidebar:
        st.subheader(tr("当前预报数据"))
        if st.button(tr("刷新所选目录"), key="refresh"):
            try:
                with st.spinner(tr("下载并校验所选目录…")):
                    for group in groups:
                        fetch_group(group)
                st.success(tr("目录已就绪。每类在 2 小时内复用已有下载。"))
            except (DataSourceError, OSError) as exc:
                st.error(tr("{name}刷新失败，已停止下载。{error}", name=tr(GROUPS[group]), error=tr.error(exc)))
        for group in groups:
            options = list_snapshots(group=group)
            if not options:
                st.warning(tr("缺少{name}快照，请刷新目录或取消勾选。", name=tr(GROUPS[group])))
                continue
            paths[group] = options[0]
    if len(paths) != len(groups):
        st.info(tr("所选分类缺少数据，请先在左侧刷新所选目录。"))
        st.stop()
    return paths


def snapshot_dates(snapshots):
    by_date = {}
    for group, snapshot in snapshots.items():
        day = snapshot.fetched_at.date().isoformat()
        by_date.setdefault(day, []).append(tr(GROUPS[group]))
    if len(by_date) == 1:
        return tr("快照日期（UTC）") + " " + next(iter(by_date))
    separator = ", " if tr.english else "、"
    return tr("快照（UTC）") + " " + " · ".join(f"{separator.join(names)} {day}" for day, names in by_date.items())


def satellite_info(saved):
    """Index the frozen inputs and full geometric passes by NORAD ID."""
    report = saved["result"].prediction
    info = {r.norad_id: {
        "groups": [GROUPS[g] for g in saved["groups"][r.norad_id]],
        "source": saved["metadata"]["by_norad"][r.norad_id],
        "issue": report.satellite_issues.get(r.norad_id),
        "passes": [],
    } for r in saved["records"]}
    for prediction in report.passes:
        info[prediction.satellite.norad_id]["passes"].append(prediction)
    return info


def show_results(saved):
    result = saved["result"]
    zone = ZoneInfo(saved["timezone"])
    start, end = saved["start"].astimezone(zone), saved["end"].astimezone(zone)
    submitted = saved["conditions"]
    candidates = result.prediction.intervals
    city = escape(tr.city(submitted.get("city", "")))
    end_label = end.strftime("%H:%M" if start.date() == end.date() else "%Y-%m-%d %H:%M")
    heading = st.empty()
    with st.container(horizontal=True, vertical_alignment="center", key="plan_controls"):
        algorithm = st.radio(tr("选择要查看和导出的日程"), ["动态规划 DP", "最早结束贪心"],
                             format_func=lambda name: tr("总优先级最高 · DP") if name == "动态规划 DP" else tr("观测次数最多 · 贪心"),
                             horizontal=True, key="algorithm", persist_state="session", label_visibility="collapsed")
        schedule = result.dp if algorithm == "动态规划 DP" else result.greedy
        st.download_button(tr("下载日程 CSV"), schedule_csv(schedule, saved["timezone"], saved["metadata"]),
                           file_name=f"observations_{schedule.algorithm}.csv", mime="text/csv", key="download")
    heading.html(f"""
    <div class="plan-heading">
      <h3>{tr('你的观测日程')}</h3>
      <div class="plan-location">
        <span>{city}</span>
        <span>{start:%Y-%m-%d %H:%M} – {end_label}</span>
        <span>{escape(str(zone))} {tr('当地时间')}</span>
      </div>
      <strong>{tr("已安排 {n} 次观测", n=schedule.observation_count)}</strong>
    </div>""")
    if candidates:
        st.html(schedule_html(schedule, candidates, saved["timezone"], satellite_info(saved), tr=tr))
    elif result.prediction.diagnostics.get("stale_satellites") == len(submitted["targets"]):
        st.info(tr("所选目标的轨道数据都与观测日期相距过远。请刷新目录并选择新快照，或切回离线回放。"))
    else:
        st.info(tr("没有符合条件的观测区间。请调整观测时间或降低最低仰角。"))
    show_plan_notes(submitted, result)


def show_plan_notes(conditions, result):
    lat, lon, height, _ = conditions["observer"]
    city = escape(tr.city(conditions.get("city", "")))
    groups = (", " if tr.english else "、").join(tr(GROUPS[g]) for g in conditions["snapshots"])
    report = result.prediction
    rows = "".join(
        f"<tr><th scope='row'>{tr(label)}</th><td>{plan.total_priority}</td>"
        f"<td>{plan.observation_count}</td><td>{seconds * 1000:.3f}</td></tr>"
        for label, plan, seconds in [("动态规划 DP", result.dp, result.dp_seconds),
                                     ("最早结束贪心", result.greedy, result.greedy_seconds)]
    )
    st.html(f"""
    <div class="plan-notes">
      <section>
        <h3>{tr('观测条件与读图说明')}</h3>
        <p>{city} · {lat:.4f}°, {lon:.4f}° · {tr('椭球高')} {height:g} {tr('米')} · {tr('最低仰角')} {conditions["minimum"]}°</p>
        <p>{escape(tr(conditions["mode"]))} · {groups} · {tr("共 {n} 个目标", n=len(conditions["targets"]))}</p>
        <small>{tr('沿开始、最高点和结束的方向观测。仰角从地平线向上量，90° 是正头顶。方位角从正北顺时针量。')}
        {tr('最高点取自每 5 秒的采样。卫星亮度、天气、遮挡和光污染也会影响实际观测。')}</small>
      </section>
      <section>
        <h3>{tr('算法对比与计算耗时')}</h3>
        <table aria-label="{tr('两种调度算法的结果和耗时')}">
          <thead><tr><th>{tr('算法')}</th><th>{tr('总优先级')}</th><th>{tr('观测次数')}</th><th>{tr('调度耗时（毫秒）')}</th></tr></thead>
          <tbody>{rows}</tbody>
        </table>
        <small>{tr("动态规划优先提高总分，贪心优先增加观测次数。轨道与可见性计算耗时 {seconds:.3f} 秒，", seconds=report.elapsed_seconds)}
        {tr("共 {passes} 次几何过境，{intervals} 段合格候选。调度耗时含排序，不含下载。", passes=len(report.passes), intervals=len(report.intervals))}</small>
      </section>
    </div>""")


def selected_records(selection):
    """Restore frozen records if a Streamlit code reload replaced the model class."""
    records = selection["records"]
    if any(not isinstance(record, SatelliteRecord) for record in records):
        records = selection["records"] = [SatelliteRecord(record.omm) for record in records]
    return records


def result_page(saved):
    selected_records(saved)
    with st.container(horizontal=True):
        st.button(tr("上一步"), key="back_location", icon=":material/arrow_back:", on_click=go, args=(3,))
        st.button(tr("重新选择目标"), key="edit_search", on_click=go, args=(1,))
    show_results(saved)


STEPS = ("选择目标", "设置优先级", "位置与时间", "观测计划")
# Fixed observation points. Coordinates are rounded from IANA zone.tab except for
# the original Ann Arbor point and Beijing (GeoNames 11876380).
PLACES = {
    "Ann Arbor 安娜堡": (42.2808, -83.7430, "America/Detroit"),
    "Detroit 底特律": (42.3314, -83.0458, "America/Detroit"),
    "New York 纽约": (40.7142, -74.0064, "America/New_York"),
    "Chicago 芝加哥": (41.8500, -87.6500, "America/Chicago"),
    "Los Angeles 洛杉矶": (34.0522, -118.2428, "America/Los_Angeles"),
    "Denver 丹佛": (39.7392, -104.9842, "America/Denver"),
    "Anchorage 安克雷奇": (61.2181, -149.9003, "America/Anchorage"),
    "Honolulu 檀香山": (21.3083, -157.8583, "Pacific/Honolulu"),
    "Vancouver 温哥华": (49.2667, -123.1167, "America/Vancouver"),
    "Toronto 多伦多": (43.6500, -79.3833, "America/Toronto"),
    "Mexico City 墨西哥城": (19.4000, -99.1500, "America/Mexico_City"),
    "Lima 利马": (-12.0500, -77.0500, "America/Lima"),
    "São Paulo 圣保罗": (-23.5333, -46.6167, "America/Sao_Paulo"),
    "Buenos Aires 布宜诺斯艾利斯": (-34.6000, -58.4500, "America/Argentina/Buenos_Aires"),
    "Beijing 北京": (39.8906, 116.4155, "Asia/Shanghai"),
    "Shanghai 上海": (31.2333, 121.4667, "Asia/Shanghai"),
    "Hong Kong 香港": (22.2833, 114.1500, "Asia/Hong_Kong"),
    "Tokyo 东京": (35.6544, 139.7447, "Asia/Tokyo"),
    "Taipei 台北": (25.0500, 121.5000, "Asia/Taipei"),
    "Seoul 首尔": (37.5500, 126.9667, "Asia/Seoul"),
    "Singapore 新加坡": (1.2833, 103.8500, "Asia/Singapore"),
    "Kolkata 加尔各答": (22.5333, 88.3667, "Asia/Kolkata"),
    "Dubai 迪拜": (25.3000, 55.3000, "Asia/Dubai"),
    "Sydney 悉尼": (-33.8667, 151.2167, "Australia/Sydney"),
    "Perth 珀斯": (-31.9500, 115.8500, "Australia/Perth"),
    "Auckland 奥克兰": (-36.8667, 174.7667, "Pacific/Auckland"),
    "Paris 巴黎": (48.8667, 2.3333, "Europe/Paris"),
    "Berlin 柏林": (52.5000, 13.3667, "Europe/Berlin"),
    "Reykjavik 雷克雅未克": (64.1500, -21.8500, "Atlantic/Reykjavik"),
    "Moscow 莫斯科": (55.7558, 37.6178, "Europe/Moscow"),
    "Cairo 开罗": (30.0500, 31.2500, "Africa/Cairo"),
    "Nairobi 内罗毕": (-1.2833, 36.8167, "Africa/Nairobi"),
    "Johannesburg 约翰内斯堡": (-26.2500, 28.0000, "Africa/Johannesburg"),
    "London 伦敦": (51.5083, -0.1253, "Europe/London"),
}
DEFAULT_PLACE = "Ann Arbor 安娜堡"


def go(step):
    st.session_state.step = step


def sync_translated_options():
    # Streamlit sends formatted options to the browser. Resend the same underlying
    # values so a language change updates the active radio and city labels too.
    for key in ("mode", "place", "algorithm"):
        if key in st.session_state:
            st.session_state[key] = st.session_state[key]


def progress(step):
    # Streamlit's HTML shell declares English. Browser translation can replace
    # text nodes React needs on the next render. Only use fixed UI text here.
    items = []
    for number, title in enumerate(STEPS, 1):
        state = "current" if number == step else "done" if number < step else "pending"
        marker = "✓" if number < step else number
        items.append(f'<li class="{state}"><span>{marker}</span>{tr(title)}</li>')
    # Keep executable code separate from the sanitized timeline and catalogue fields.
    path_assets = ""
    path_script = ""
    if step == 4:
        path_script = (STATIC / "sky_path.js").read_text(encoding="utf-8")
        path_assets = "<style>" + (STATIC / "sky_path.css").read_text(encoding="utf-8") + f"""</style>
        <template id="sky-path-template">
        <div class="sky-widget">
          <div class="sky-toolbar">
            <strong>{tr('三维轨迹')}</strong>
            <button type="button" class="sky-top">{tr('俯视')}</button>
            <button type="button" class="sky-reset">{tr('复位')}</button>
          </div>
          <div class="sky-scene">
            <div class="sky-view">
              <canvas tabindex="0" aria-label="{tr('卫星轨迹，拖动或用方向键旋转，双击复位')}"></canvas>
              <div class="sky-hint"></div>
            </div>
            <div class="sky-stops"></div>
          </div>
          <div class="sky-player">
            <button type="button" class="sky-play" title="{tr('按 30 倍速度回放')}">{tr('播放')}</button>
            <input type="range" min="0" step="1" aria-label="{tr('选择轨迹采样时间')}">
            <output></output>
          </div>
        </div>
        </template>"""
    st.html(path_assets + f"""
    <script>
    document.documentElement.lang = "{'en' if tr.english else 'zh-CN'}";
    document.documentElement.translate = false;
    document.body.classList.add("notranslate");
    """ + path_script + """
    </script>
    <style>
    .stApp {
        background: #050e1c url("app/static/orbital-night.png") 65% bottom / cover no-repeat;
        --sky-panel:rgba(11,28,48,.83);
        --sky-accent:#60e4d6;
        --sky-ink:#04252d;
    }
    .stApp .stAppHeader {background:linear-gradient(#030914ee, #03091499 70%, transparent)}
    .stApp [data-testid="stSidebar"] {border-right:1px solid #98c9f51f}
    .stApp [data-testid="stCaptionContainer"] {
        color:#bed2e8; opacity:1; text-shadow:0 1px 4px #020a16}
    .stApp .obs-chart, .stApp .st-key-priorities {
        background:var(--sky-panel); border-color:#88c2ed40}
    .stApp .obs-chart {border:1px solid #88c2ed30}
    .st-key-location_heading h2 {font-size:1.45rem; padding:0}
    .st-key-globe_view {
        position:relative; container-type:inline-size;
        --globe-height:clamp(380px, 100dvh - 260px, 960px)}
    @media (max-width:640px) {
        .st-key-globe_view {--globe-height:clamp(330px, 112vw, 100dvh - 255px)}
    }
    .stApp .st-key-city_panel {
        position:absolute; top:50%; left:calc(50% + 28px); transform:translateY(-50%);
        width:min(382px, 50% - 32px); z-index:4;
        max-height:100%; overflow:auto; scrollbar-width:thin;
        padding:1rem; gap:.65rem; border:1px solid #67e5d778; border-radius:18px;
        background:linear-gradient(145deg,#102b43f5,#061428f5 80%);
        backdrop-filter:blur(15px); box-shadow:0 16px 48px #01081899;
        transition:opacity .18s}
    .st-key-globe_view:has([data-globe-moving]) .st-key-city_panel {
        opacity:0; visibility:hidden; pointer-events:none}
    .st-key-city_panel .st-key-city_title {justify-content:space-between; flex-wrap:nowrap}
    .st-key-city_title strong {color:var(--sky-accent); font-size:1.1rem}
    .st-key-city_title button {min-height:2rem; padding:.25rem; color:#c9deef}
    .st-key-city_panel .st-key-city_times .stColumn {min-width:0; flex:1 1 0}
    .st-key-city_panel .st-key-city_times .stVerticalBlock {gap:.55rem}
    @container (max-width:760px) {
        .stApp .st-key-city_panel {
            position:relative; top:auto; left:auto; transform:none;
            width:min(382px,100%); max-height:none;
            margin:calc(28px - var(--globe-height)/2) auto 0}
    }
    .plan-heading, .plan-location {display:flex; align-items:center; flex-wrap:wrap; gap:.35rem 1rem}
    .plan-heading {container-type:inline-size}
    .plan-heading h3 {margin:0; padding:0; font-size:1.45rem}
    .plan-location {color:#bed2e8; font-size:.86rem; gap:.25rem .8rem}
    .plan-location span {overflow-wrap:anywhere}
    .plan-heading strong {margin-left:auto; font-size:.95rem; color:var(--sky-accent)}
    .st-key-plan_controls {row-gap:.45rem}
    .st-key-plan_controls .st-key-download {margin-left:auto}
    @container (min-width:480px) and (max-width:880px) {
        .plan-heading .plan-location {display:contents}
        .plan-location span:not(:first-child) {order:1}
    }
    @container (max-width:479px) {
        .plan-heading .plan-location {order:1; flex-basis:100%}
        .plan-heading h3 {font-size:1.14rem}
        .plan-heading strong {font-size:.83rem}
    }
    .plan-notes {display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,27rem),1fr)); gap:1rem}
    .plan-notes section {min-width:0; padding:1rem; border:1px solid #88c2ed40;
        border-radius:14px; background:var(--sky-panel)}
    .plan-notes section h3 {font-size:1.05rem; margin:0 0 .75rem; padding:0}
    .plan-notes section p {font-size:.9rem; margin:0 0 .55rem}
    .plan-notes small {display:block; color:#bed2e8; font-size:.82rem; line-height:1.6}
    .plan-notes section table {width:100%; margin:0 0 .65rem; font-size:.85rem;
        border-collapse:collapse; font-variant-numeric:tabular-nums}
    .plan-notes table :is(th,td) {border:0; border-bottom:1px solid #88c2ed35; text-align:right;
        padding:.35rem .15rem; font-weight:400}
    .plan-notes table th:first-child {text-align:left}
    .plan-notes table thead th {color:var(--sky-accent)}
    .stApp .obs-guide {--accent:var(--sky-accent); --soft:#97c6f01c}
    .stMainBlockContainer {padding-top:3.75rem; padding-bottom:2rem; max-width:1190px}
    .st-key-masthead {position:relative}
    .st-key-masthead .st-key-language {position:absolute; top:0; right:0}
    .st-key-language [data-baseweb="select"] > div {
        font-size:.85rem; background:#0b1c30d9; border-color:#88c2ed40; min-height:2.1rem}
    .sky-header {display:flex; flex-wrap:wrap; align-items:center; gap:.7rem; padding:.5rem 0 .85rem;
        container-type:inline-size;
        border-bottom:1px solid color-mix(in srgb,currentColor 14%,transparent)}
    .sky-header strong {font-size:1rem; letter-spacing:.04em}
    .sky-header .sky-steps {flex:1; display:flex; align-items:center; list-style:none; margin:0 9.25rem 0 0; padding:0; gap:.6rem}
    .sky-steps li {display:flex; align-items:center; gap:.45rem; font-size:.9rem;
        white-space:nowrap; margin:0; font-weight:550}
    .sky-steps li:before {content:""; width:clamp(.8rem,4vw,4rem); height:1px;
        background:color-mix(in srgb,currentColor 18%,transparent)}
    .sky-steps li:first-child:before {display:none}
    .sky-steps li:first-child {margin-left:auto}
    .sky-steps span {display:grid; place-items:center; border-radius:50%; width:1.7rem;
        height:1.7rem; font-size:.82rem; background:color-mix(in srgb,currentColor 8%,transparent)}
    .sky-steps .current span {color:var(--sky-ink); background:var(--sky-accent)}
    .sky-steps .done span {color:var(--sky-accent); background:#49e7d423}
    .sky-steps .pending {color:#a3b7cf}
    .st-key-query input {font-size:1.13rem; min-height:3.35rem}
    .st-key-query [data-baseweb="input"], .st-key-query div:has(> input) {min-height:3.35rem}
    .st-key-query [data-baseweb="input"] {border-radius:14px; border:1px solid #5ca4cf88}
    .st-key-query [data-baseweb="input"]:focus-within {border-color:var(--sky-accent)}
    .st-key-catalog button {justify-content:flex-start; text-align:left; min-height:4.1rem;
        border-radius:10px; padding:.45rem .7rem; gap:.65rem; width:100%;
        background:var(--sky-panel); border-color:#86beed40; color:#b5cee5}
    .st-key-catalog button p {font-size:.8rem; line-height:1.45; overflow-wrap:anywhere}
    .st-key-catalog button strong {display:block; font-size:.94rem; color:#f0f6ff}
    .st-key-catalog button:hover {border-color:var(--sky-accent); background:#123248; color:#ddfaff}
    .st-key-catalog button[kind="primary"] {border-color:var(--sky-accent); background:#0b4149ed;
        color:#8cf5e8}
    .st-key-catalog div:has(> .stElementContainer[class*="st-key-pick_"]) {
        display:grid; grid-template-columns:repeat(auto-fill,minmax(min(100%,210px),1fr)); gap:.55rem}
    .st-key-wizard_nav button[kind="primary"] {background:var(--sky-accent); border-color:var(--sky-accent);
        min-width:9rem; color:var(--sky-ink)}
    .st-key-wizard_nav button[kind="primary"]:hover {background:#93f5e9}
    .st-key-wizard_nav button[kind="primary"]:disabled {
        background:#162c3d; border-color:#304c63; color:#96afc0; opacity:1}
    @container (max-width:980px) {
      .sky-header strong {max-width:calc(100% - 9rem); min-height:1.8rem}
      .sky-header .sky-steps {margin-right:0; flex-basis:100%; justify-content:space-between; gap:.2rem}
      .sky-steps li {flex-direction:column; font-size:.78rem}
      .sky-steps li:first-child {margin-left:0}
      .sky-steps li:before {display:none}
    }
    @container (max-width:320px) {
      .sky-header .sky-steps {display:grid; grid-template-columns:1fr 1fr}
      .sky-steps li {flex-direction:row}
    }
    </style>""" + f"""
    <div class="sky-header"><strong>🛰️　{tr('卫星观测规划')}</strong>
    <ol class="sky-steps" aria-label="{tr('规划步骤')}">""" + "".join(items) + "</ol></div>",
            unsafe_allow_javascript=True)


def data_settings(manifest):
    with st.sidebar:
        st.header(tr("观测数据"))
        mode = st.radio(tr("使用模式"), ["离线回放", "当前预报"], format_func=tr, key="mode", persist_state="session")
        if st.button(tr("下载 / 验证星历"), key="ephemeris", icon=":material/download:", width="stretch"):
            try:
                with st.spinner(tr("正在检查星历…")):
                    fetch_ephemeris()
                st.success(tr("星历已就绪。"))
            except (DataSourceError, OSError) as exc:
                st.error(tr.error(exc))
    return mode, manifest["multi"] if mode == "离线回放" else None


def choose_catalog(replay):
    with st.container(horizontal=True, gap="medium"):
        groups = [g for g, label in GROUPS.items()
                  if st.checkbox(tr(label), key=f"group_{g}", value=g in DEFAULT_GROUPS, persist_state="session")]
    if not groups:
        st.session_state.picked = set()
        st.info(tr("请至少勾选一种卫星类型。"))
        return None, {}
    paths = ({g: ROOT / replay["snapshots"][g] for g in groups} if replay else forecast_paths(groups))
    try:
        snapshots = {g: read_snapshot(path) for g, path in paths.items()}
        if not replay:
            st.sidebar.caption(snapshot_dates(snapshots))
        return merge_catalogs(snapshots), {g: s.metadata["sha256"] for g, s in snapshots.items()}
    except DataSourceError as exc:
        st.error(tr.error(exc))
        return None, {}


def change_picks(action, identifiers=()):
    picked = st.session_state.picked
    if action == "clear":
        picked.clear()
    elif action == "all":
        picked.update(identifiers)
    else:
        picked.symmetric_difference_update(identifiers)


def matches_query(record, query):
    return query in record.name.casefold() or query in str(record.norad_id)


def confirm_targets(catalog, mode, replay, hashes):
    # Freeze the displayed orbits before switching pages or refreshing the directory.
    picked = st.session_state.picked
    st.session_state.selection = {
        "records": [r for r in catalog.records if r.norad_id in picked],
        "groups": {i: catalog.groups[i] for i in picked},
        "metadata": {"by_norad": {i: catalog.sources[i] for i in picked}},
        "mode": mode, "replay": replay, "snapshots": hashes,
    }
    go(2)


def choose_targets(manifest):
    mode, replay = data_settings(manifest)
    st.header(tr("选择观测目标"))
    query = st.text_input(tr("搜索卫星"), type="search", live=True, key="query", persist_state="session",
                          label_visibility="collapsed", placeholder=tr("搜索卫星名称或 NORAD 编号，例如 ISS、25544")).strip().casefold()
    catalog, hashes = choose_catalog(replay)
    if catalog is None:
        return
    matches = [r for r in catalog.records if matches_query(r, query)]
    picked = st.session_state.setdefault("picked", set())
    picked.intersection_update(r.norad_id for r in catalog.records)
    with st.container(horizontal=True, vertical_alignment="center"):
        st.markdown(tr("**匹配目录　{matches}**　 · 　已选 **{picked}**", matches=len(matches), picked=len(picked)), width="content")
        st.button(tr("全选匹配"), key="select_all", type="tertiary", disabled=not matches,
                  on_click=change_picks, args=("all", [r.norad_id for r in matches]))
        st.button(tr("清空已选"), key="clear", type="tertiary", disabled=not picked,
                  on_click=change_picks, args=("clear",))

    with st.container(height=288, border=False, key="catalog"):
        if not matches:
            st.info(tr("没有匹配目标。请修改关键词或卫星类型。"))
        with st.container(horizontal=True, gap="small"):
            for record in matches:
                identifier = record.norad_id
                chosen = identifier in picked
                labels = " · ".join(tr(GROUPS[g]) for g in catalog.groups[identifier])
                name = record.name.replace("[", "［").replace("]", "］")
                st.button(f"**{name}** {identifier} · {labels}", key=f"pick_{identifier}",
                          type="primary" if chosen else "secondary", width="stretch",
                          icon=":material/check_circle:" if chosen else ":material/add_circle_outline:",
                          on_click=change_picks, args=("toggle", (identifier,)))
    with st.container(horizontal=True, key="wizard_nav", vertical_alignment="center"):
        st.button(tr("Next　下一步"), type="primary", key="next_targets", disabled=not picked,
                  on_click=confirm_targets, args=(catalog, mode, replay, hashes))
        if picked:
            st.caption(tr("已选 {n} 个目标，下一步设置优先级", n=len(picked)))


def confirm_priorities():
    selection = st.session_state.selection
    selection["priorities"] = {r.norad_id: st.session_state.get(f"priority_{r.norad_id}", 5)
                               for r in selection["records"]}
    go(3)


def choose_priorities(selection):
    records = selection["records"]
    st.header(tr("设置优先级"))
    query = ""
    if len(records) > 8:
        query = st.text_input(tr("查找已选目标"), type="search", live=True, key="priority_query",
                              label_visibility="collapsed", placeholder=tr("搜索要调整的目标")).strip().casefold()
    visible = [r for r in records if matches_query(r, query)]
    with st.container(height=340 if len(records) > 8 else "content", border=True, key="priorities"):
        if not visible:
            st.info(tr("没有匹配的已选目标。清空搜索框可查看全部。"))
        for index, record in enumerate(visible):
            if index % 2 == 0:
                columns = st.columns(2, gap="medium")
            columns[index % 2].number_input(
                f"{record.name} · {record.norad_id}", 1, 10, 5, step=1,
                key=f"priority_{record.norad_id}", persist_state="session")
    with st.container(horizontal=True, key="wizard_nav"):
        st.button(tr("Next　下一步"), type="primary", key="next_priorities", on_click=confirm_priorities)
        st.button(tr("上一步"), key="back_targets", on_click=go, args=(1,))


def apply_place():
    if st.session_state.place in PLACES:
        st.session_state.timezone = PLACES[st.session_state.place][2]


def clear_place():
    st.session_state.place = None


def city_picker():
    return st.selectbox(tr("观测城市"), list(PLACES), index=None, key="place", format_func=tr.city,
                        placeholder=tr("搜索城市中文名或英文名"), on_change=apply_place,
                        persist_state="session")


def select_globe_city():
    # Accept only a preset identity from the browser, never a client coordinate.
    city = st.session_state.city_globe.city
    if isinstance(city, str) and city in PLACES:
        st.session_state.place = city
        apply_place()


def show_globe(city):
    globe = st.components.v2.component(
        "city_globe",
        js=(STATIC / "globe.js").read_text(encoding="utf-8"),
        css=(STATIC / "globe.css").read_text(encoding="utf-8"),
    )
    cities = [{"name": name, "lat": lat, "lon": lon} for name, (lat, lon, _) in PLACES.items()]
    globe(key="city_globe", data={"cities": cities, "selected": city, "home": DEFAULT_PLACE, "english": tr.english},
          on_city_change=select_globe_city, on_dismiss_change=clear_place)


def choose_location(selection):
    city = st.session_state.get("place")
    if city is not None and city not in PLACES:
        clear_place()
        city = None
    with st.container(horizontal=True, vertical_alignment="center", key="location_heading"):
        st.header(tr("选择您的观测位置"))
        with st.popover(tr("搜索城市"), icon=":material/search:"):
            city_picker()

    # Keep the globe in the same block so its camera survives city changes.
    with st.container(key="globe_view", gap=None):
        show_globe(city)
        if city:
            settings = st.container(key="city_panel")
    st.button(tr("上一步"), key="back_priorities", on_click=go, args=(2,))
    if city is None:
        return

    with settings:
        with st.container(horizontal=True, vertical_alignment="center", key="city_title", gap=None):
            st.markdown(f"**{tr.city(city)}**")
            st.button("", icon=":material/close:", help=tr("关闭观测设置"), key="close_city",
                      type="tertiary", on_click=clear_place)
        latitude, longitude, city_zone = PLACES[city]
        if tr.english:
            st.caption(f"{abs(latitude):.4f}° {'N' if latitude >= 0 else 'S'}　"
                       f"{abs(longitude):.4f}° {'E' if longitude >= 0 else 'W'}")
        else:
            st.caption(f"{'北纬' if latitude >= 0 else '南纬'} {abs(latitude):.4f}°　"
                       f"{'东经' if longitude >= 0 else '西经'} {abs(longitude):.4f}°")
        zones = list(dict.fromkeys([city_zone, "UTC", *sorted(available_timezones())]))
        zone = st.selectbox(tr("观测时间所用时区"), zones, key="timezone", persist_state="session")
    replay = selection["replay"]
    if replay:
        start = datetime.fromisoformat(replay["start_utc"])
        end = datetime.fromisoformat(replay["end_utc"])
        hint = tr("离线回放已匹配历史日期。近期观测请在第一步选择「当前预报」。")
    else:
        start = selection.setdefault("anchor", datetime.now(UTC).replace(second=0, microsecond=0))
        end = start + timedelta(hours=24)
        hint = tr("当前预报仅使用距离观测窗口两端均不超过 7 天的轨道数据。")
    start, end = start.astimezone(ZoneInfo(zone)), end.astimezone(ZoneInfo(zone))
    suffix = (replay["start_utc"] if replay else "forecast") + "_" + zone
    left, right = settings.container(key="city_times").columns(2, gap="small")
    start_date = left.date_input(tr("开始日期"), start.date(), key=f"start_date_{suffix}", persist_state="session")
    start_time = left.time_input(tr("开始时间"), start.time(), key=f"start_time_{suffix}", persist_state="session")
    end_date = right.date_input(tr("结束日期"), end.date(), key=f"end_date_{suffix}", persist_state="session")
    end_time = right.time_input(tr("结束时间"), end.time(), key=f"end_time_{suffix}", persist_state="session")
    minimum = settings.slider(tr("最低仰角（°）"), 0, 90, 20, key="minimum_elevation", persist_state="session")
    settings.caption(hint + " " + tr("可跨午夜，最长 7 天。"))
    with settings.container(key="wizard_nav"):
        generate = st.button(tr("Next　生成观测计划"), type="primary", key="generate", width="stretch")
    if not generate:
        return
    try:
        observer = Observer(latitude, longitude, 0.0, zone)
        start = local_to_utc(datetime.combine(start_date, start_time), zone)
        end = local_to_utc(datetime.combine(end_date, end_time), zone)
        records, priorities = selected_records(selection), selection["priorities"]
        with st.spinner(tr("正在计算 {n} 个目标的过境和可观测时间…", n=len(records))):
            result = create_plan(records, observer, start, end, priorities, minimum)
    except (ValueError, OSError) as exc:
        settings.error(tr.error(exc))
        return
    conditions = {"mode": selection["mode"], "snapshots": selection["snapshots"],
                  "city": city, "observer": [latitude, longitude, observer.elevation_m, zone], "targets": sorted(priorities),
                  "priorities": priorities, "minimum": minimum}
    st.session_state.last_plan = {"result": result, "conditions": conditions, "start": start, "end": end,
                                  "timezone": zone, "records": records, "groups": selection["groups"],
                                  "metadata": selection["metadata"]}
    go(4)
    st.rerun()


def main():
    st.set_page_config(page_title=tr("卫星观测规划"), page_icon="🛰️", layout="wide")
    step = st.session_state.setdefault("step", 1)
    with st.container(key="masthead", gap=None):
        progress(step)
        st.selectbox("Language", LANGUAGES, key="language", icon=":material/language:",
                     label_visibility="collapsed", width=132, required=True, persist_state="session",
                     on_change=sync_translated_options)
    # Replace the whole step instead of reusing headings and inputs across pages.
    with st.container(key=f"wizard_step_{step}"):
        if step == 1:
            manifest = json.loads((ROOT / "data" / "demo.json").read_text())
            choose_targets(manifest)
        elif step == 2:
            choose_priorities(st.session_state.selection)
        elif step == 3:
            choose_location(st.session_state.selection)
        else:
            result_page(st.session_state.last_plan)


if __name__ == "__main__":
    main()
