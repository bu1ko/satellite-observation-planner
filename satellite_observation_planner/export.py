"""Bilingual interface labels, observation guide and CSV export."""

import csv
import io
import json
import re
from dataclasses import dataclass
from datetime import timedelta
from html import escape
from itertools import groupby
from zoneinfo import ZoneInfo

from models import ObservationSchedule


@dataclass(frozen=True)
class Language:
    """Choose labels per session without changing process-wide locale settings."""

    english: bool = False

    def __call__(self, text, **values):
        label = _EN.get(text, text) if self.english else text
        return label.format(**values) if values else label

    def city(self, name):
        return name.rsplit(" ", 1)[0] if self.english else name

    def error(self, error):
        text = str(error)
        if self.english:
            for pattern, message in _ERRORS:
                match = re.fullmatch(pattern, text, re.DOTALL)
                if match:
                    return message.format(*(self.error(part) for part in match.groups()))
        return self(text)


ZH = Language()
EN = Language(english=True)

CSV_FIELDS = [
    "satellite_name", "norad_id", "start_utc", "end_utc", "start_local", "end_local",
    "timezone", "utc_offset_start", "utc_offset_end", "priority", "max_elevation_deg",
    "peak_utc", "start_azimuth_deg", "peak_azimuth_deg", "end_azimuth_deg",
    "start_direction", "end_direction", "algorithm", "snapshot_sha256", "source_url",
]


def direction(degrees):
    return ("N", "NE", "E", "SE", "S", "SW", "W", "NW")[int((degrees + 22.5) // 45) % 8]


_COMPASS = {"N": "北", "NE": "东北", "E": "东", "SE": "东南",
            "S": "南", "SW": "西南", "W": "西", "NW": "西北"}


def _clock(instant, origin, zone, tr, fmt="%H:%M:%S"):
    local = instant.astimezone(zone)
    day = tr("次日 ") if local.date() > origin.astimezone(zone).date() else ""
    # Distinguish the two occurrences of the repeated hour at the end of DST.
    ambiguous = local.replace(fold=0).utcoffset() != local.replace(fold=1).utcoffset()
    return day + local.strftime(fmt) + (f" {local.tzname()}" if ambiguous else "")


def _pass_table(passes, zone, tr):
    def local(instant):
        return instant.astimezone(zone).isoformat(sep=" ", timespec="seconds")

    rows = "".join(
        f"<tr><td>{local(p.start)}</td><td>{local(p.peak_time)}</td><td>{local(p.end)}</td>"
        f"<td>{p.max_elevation:.2f}°</td><td>{p.start_azimuth:.2f}°</td>"
        f"<td>{p.peak_azimuth:.2f}°</td><td>{p.end_azimuth:.2f}°</td>"
        f"<td>{p.accepted_intervals}</td><td>{escape(json.dumps(p.rejected_samples))}</td></tr>"
        for p in passes
    )
    return f"""
      <details class="obs-more">
        <summary>{tr("全部几何过境 · {n} 次", n=len(passes))}</summary>
        <small>{tr('包含未满足观测条件的时段。完整过境的最高点可能在可观测时段之外。')}</small>
        <div class="obs-scroll" tabindex="0"><table>
          <thead><tr><th>{tr('开始')}</th><th>{tr('最高点时间')}</th><th>{tr('结束')}</th><th>{tr('最大仰角')}</th>
          <th>{tr('起始方位角')}</th><th>{tr('最高点方位角')}</th><th>{tr('结束方位角')}</th>
          <th>{tr('合格片段')}</th><th>{tr('筛除采样统计')}</th></tr></thead>
          <tbody>{rows}</tbody>
        </table></div>
      </details>"""


def _satellite_profile(record, zone, tr, groups=(), source=None, passes=(), issue=None):
    categories = escape(" · ".join(tr(g) for g in groups))
    epoch = record.epoch.isoformat()
    extra = ""
    if passes:
        extra += _pass_table(passes, zone, tr)
    if issue:
        extra += f'<small>{escape(tr.error(issue))}</small>'
    if source:
        raw = escape(json.dumps(record.omm, ensure_ascii=False, indent=2))
        extra += f"""
          <details class="obs-more">
            <summary>{tr('数据来源与原始轨道字段')}</summary>
            <small>{tr('轨道历元（UTC）')} {epoch}</small>
            <small>{tr('获取时间（UTC）')} {escape(source["fetched_at"])}</small>
            <small>{tr('来源')}　{escape(source["source_url"])}</small>
            <small>{tr('快照 SHA-256')}　{escape(source["sha256"])}</small>
            <pre>{raw}</pre>
          </details>"""
    return f"""
      <section class="obs-profile">
        <div class="obs-meta"><strong>{tr('卫星资料')}</strong><span>NORAD {record.norad_id}</span>
          <span>{categories}</span><span>{tr('轨道倾角')} {record.inclination:.2f}°</span></div>
        {extra}
      </section>"""


def _sky_path(item, zone, route, tr):
    # Older plans in a live session and synthetic examples may only have three stops.
    track = getattr(item, "track", ())
    if len(track) < 2:
        return route
    peak = next(i for i, sample in enumerate(track) if sample.time == item.peak_time)
    samples = [[_clock(s.time, item.start, zone, tr), round(s.azimuth, 5), round(s.elevation, 5),
                round(s.distance_km, 3), (s.time - item.start).total_seconds()] for s in track]
    payload = escape(json.dumps(samples, ensure_ascii=False, separators=(",", ":"), allow_nan=False))
    return f'<div class="sky-pass" data-track="{payload}" data-peak="{peak}">{route}</div>'


def _observation_details(item, zone, profile, tr):
    minutes, seconds = divmod(round((item.end - item.start).total_seconds()), 60)
    minute, second = ("min", "s") if tr.english else ("分", "秒")
    duration = (f"{minutes} {minute} " if minutes else "") + f"{seconds} {second}"
    stops = (("开始", item.start, item.start_azimuth),
             ("最高点", item.peak_time, item.peak_azimuth),
             ("结束", item.end, item.end_azimuth))
    route = "".join(
        f'<div><small>{tr(label)}</small><strong>{_clock(t, item.start, zone, tr)}</strong>'
        f'<span>{direction(angle) if tr.english else _COMPASS[direction(angle)] + "方"} · {angle % 360:.1f}°</span></div>'
        for label, t, angle in stops
    )
    path = _sky_path(item, zone, f'<div class="obs-route">{route}</div>', tr)
    return f"""
      <div class="obs-detail">
        <div class="obs-stats">
          <span>{tr('观测时长')} <b>{duration}</b></span>
          <span>{tr('最大仰角')} <b>{item.max_elevation:.1f}°</b></span>
          <span>{tr('优先级')} {item.priority}/10</span>
        </div>
        {path}
        {profile}
      </div>"""


def _time_groups(items):
    """Split a sorted local day at long gaps so short passes stay readable."""
    group = []
    for item in items:
        if group and item.start - end > timedelta(minutes=45):
            yield group, end
            group = []
        end = max(end, item.end) if group else item.end
        group.append(item)
    if group:
        yield group, end


def _timeline(group, end, zone, chosen, label, profiles, tr):
    origin = group[0].start.replace(second=0, microsecond=0)
    # Measure elapsed time in UTC even if the local clock changes mid-pass.
    limit = end.replace(second=0, microsecond=0)
    if limit < end:
        limit += timedelta(minutes=1)
    span = (limit - origin).total_seconds()
    tracks = []
    for item in group:
        selected = item.interval_id in chosen
        left = (item.start - origin).total_seconds() / span * 100
        width = (item.end - item.start).total_seconds() / span * 100
        status = tr("已安排" if selected else "未选中")
        start, finish = (_clock(t, origin, zone, tr) for t in (item.start, item.end))
        tracks.append(f"""
          <details class="obs-entry {'chosen' if selected else 'skipped'}">
            <summary class="obs-track">
              <span class="obs-name"><strong>{escape(item.satellite.name)}</strong>
                <small>{start} – {finish}</small></span>
              <span class="obs-rail"><span style="left:{left:.5f}%;width:{width:.5f}%"></span></span>
              <b>{status}</b>
            </summary>
            {_observation_details(item, zone, profiles[item.satellite.norad_id], tr)}
          </details>""")
    return f"""
      <div class="obs-period">
        <div class="obs-track obs-axis"><div>{label}</div>
          <div class="obs-line"><span>{_clock(origin, origin, zone, tr, '%H:%M')}</span>
            <span>{_clock(limit, origin, zone, tr, '%H:%M')}</span></div></div>
        {''.join(tracks)}
      </div>"""


def schedule_html(schedule, candidates, timezone_name, satellite_info=None, *, tr=ZH):
    """Each timeline row expands in place, with times specific to that interval."""
    zone = ZoneInfo(timezone_name)
    chosen = {item.interval_id for item in schedule.intervals}
    parts = [_GUIDE_STYLE, '<div class="obs-guide">']
    ordered = sorted(candidates, key=lambda item: item.start)
    profiles = {}
    for item in ordered:
        record = item.satellite
        if record.norad_id not in profiles:
            info = (satellite_info or {}).get(record.norad_id, {})
            profiles[record.norad_id] = _satellite_profile(record, zone, tr, **info)
    for day, items in groupby(ordered, key=lambda item: item.start.astimezone(zone).date()):
        if tr.english:
            weekday = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")[day.weekday()]
            date = f"{day.isoformat()} · {weekday}"
        else:
            date = f"{day.year}年{day.month}月{day.day}日 · 星期{'一二三四五六日'[day.weekday()]}"
        periods = list(_time_groups(items))
        timelines = []
        count = 0
        for index, (group, end) in enumerate(periods, 1):
            label = tr("时段 {n}", n=index) if len(periods) > 1 else tr("观测时间轴")
            timelines.append(_timeline(group, end, zone, chosen, label, profiles, tr))
            count += sum(item.interval_id in chosen for item in group)
        title = f'<div class="obs-chart-title">{tr("观测时间轴")}</div>' if len(periods) > 1 else ""
        parts.append(f"""
          <details class="obs-day" open>
            <summary><strong>{date}</strong><small>{tr("已安排 {n} 次", n=count)}</small></summary>
            <div class="obs-chart">{title}{''.join(timelines)}</div>
          </details>""")
    return "".join(parts) + "</div>"


_GUIDE_STYLE = """
<style>
.obs-guide {container-type:inline-size; font-variant-numeric:tabular-nums;
  --rule:color-mix(in srgb,currentColor 17%,transparent);
  --soft:color-mix(in srgb,currentColor 5%,transparent);
  --accent:color-mix(in srgb,#00a499 55%,currentColor)}
.obs-day + .obs-day {margin-top:1.3rem; border-top:1px solid var(--rule); padding-top:1.3rem}
.obs-day > summary {cursor:pointer; display:flex; align-items:center; flex-wrap:wrap; gap:.5rem}
.obs-day > summary::-webkit-details-marker {display:none}
.obs-day > summary::before {content:"▸"; color:var(--accent)}
.obs-day[open] > summary::before {content:"▾"}
.obs-day > summary strong {font-size:1.1rem}
.obs-day > summary small {margin-left:auto}
.obs-chart-title {font-weight:600; margin-bottom:.65rem}
.obs-period + .obs-period {border-top:1px solid var(--rule); padding-top:1rem; margin-top:1rem}
.obs-guide small {display:block; font-size:.83rem; opacity:.78}
.obs-line {display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:.5rem}
.obs-guide summary {cursor:pointer; border-radius:8px}
.obs-guide summary:focus-visible {outline:2px solid var(--accent); outline-offset:2px}
.obs-chart {margin:.65rem 0 1rem; background:var(--soft); border-radius:14px; padding:.85rem}
.obs-track {display:grid; grid-template-columns:14rem minmax(0,1fr) 3.5rem;
  align-items:center; gap:1rem; font-size:.9rem; overflow-wrap:anywhere; padding:.6rem .7rem}
:lang(en).obs-guide .obs-track {grid-template-columns:14rem minmax(0,1fr) 6.2rem}
.obs-axis {opacity:.75; font-size:.8rem; padding-block:.2rem}
.obs-entry {--signal:var(--accent); border-radius:10px}
.obs-entry.skipped {--signal:#ffbf78}
.obs-entry + .obs-entry {margin-top:.25rem}
.obs-entry[open] {background:color-mix(in srgb,var(--signal) 6%,transparent);
  box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--signal) 35%,transparent)}
.obs-entry > summary:hover {background:var(--soft)}
.obs-entry > summary::-webkit-details-marker {display:none}
.obs-name {position:relative; padding-left:1.25rem}
.obs-name::before {content:""; position:absolute; top:.42rem; left:.16rem; width:.42rem; height:.42rem;
  border:solid var(--signal); border-width:0 2px 2px 0; transform:rotate(-45deg)}
.obs-entry[open] .obs-name::before {transform:rotate(45deg)}
.obs-name strong {font-size:.96rem; color:var(--signal); font-weight:650}
.obs-entry > summary:hover strong {text-decoration:underline; text-underline-offset:3px}
.obs-track b {text-align:right; font-size:.85rem; color:var(--signal)}
.obs-rail {height:11px; position:relative; background:var(--soft); border-radius:4px; overflow:hidden}
.obs-rail > span {height:100%; position:absolute; background:var(--signal); border-radius:4px; min-width:2px}
.obs-detail {margin:0 .85rem; padding:.9rem .5rem; border-top:1px solid var(--rule)}
.obs-stats,.obs-meta {display:flex; gap:.5rem 1.3rem; align-items:baseline; flex-wrap:wrap; font-size:.9rem}
.obs-stats b {margin-left:.25rem; color:var(--signal); font-size:1rem}
.obs-stats span:last-child {margin-left:auto; opacity:.8}
.obs-route {display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); margin:.9rem 0;
  border-radius:10px; background:#020b175c; padding:.85rem 0; text-align:center; font-size:.88rem}
.obs-route > div {position:relative; display:grid; gap:.15rem; align-content:start}
.obs-route strong {font-size:1.15rem; line-height:1.4; overflow-wrap:anywhere}
.obs-route > div:nth-child(2) strong {color:var(--signal)}
.obs-route > div + div::before {content:"→"; color:var(--signal); position:absolute;
  top:50%; left:0; transform:translate(-50%,-50%); font-size:1.3rem}
.obs-meta {margin-bottom:.5rem; gap:.3rem 1rem}
.obs-meta span {opacity:.84}
.obs-more {font-size:.85rem; overflow-wrap:anywhere}
.obs-more summary {color:var(--accent); padding:.35rem 0; width:fit-content}
.obs-more small {margin:.25rem 0}
.obs-more pre,.obs-scroll {overflow:auto; max-height:18rem; margin:.65rem 0}
.obs-scroll table {font-size:.8rem; white-space:nowrap; border-collapse:collapse}
.obs-scroll th,.obs-scroll td {padding:.4rem .55rem; border:1px solid var(--rule)}
@media (prefers-reduced-motion:no-preference) {
  .obs-name::before {transition:transform .18s}
  @supports (interpolate-size:allow-keywords) {
    .obs-entry::details-content {interpolate-size:allow-keywords; block-size:0; overflow:clip;
      transition:block-size .22s ease, content-visibility .22s allow-discrete}
    .obs-entry[open]::details-content {block-size:auto}
  }
}
@container (max-width: 600px) {
  .obs-chart {padding:.65rem .45rem}
  .obs-track, :lang(en).obs-guide .obs-track {grid-template-columns:1fr auto; gap:.35rem; padding:.55rem}
  .obs-rail {grid-column:1/-1; grid-row:2}
  .obs-axis {display:block; padding-block:.15rem}
  .obs-detail {margin:0 .55rem; padding:.65rem 0}
  .obs-stats {gap:.25rem .75rem}
  .obs-stats span:last-child {margin-left:0}
  .obs-route {grid-template-columns:1fr; gap:.65rem; padding:.7rem; text-align:left}
  .obs-route > div {grid-template-columns:3.4rem 1fr 1fr; align-items:center}
  .obs-route strong {font-size:.95rem}
  .obs-route span {text-align:right; font-size:.8rem}
  .obs-route > div + div::before {display:none}
}
</style>"""


def schedule_rows(schedule: ObservationSchedule, timezone_name: str, metadata=None):
    metadata = metadata or {}
    zone = ZoneInfo(timezone_name)
    rows = []
    for interval in schedule.intervals:
        source = metadata.get("by_norad", {}).get(interval.satellite.norad_id, metadata)
        local_start, local_end = interval.start.astimezone(zone), interval.end.astimezone(zone)
        rows.append({
            "satellite_name": interval.satellite.name, "norad_id": interval.satellite.norad_id,
            "start_utc": interval.start.isoformat(), "end_utc": interval.end.isoformat(),
            "start_local": local_start.isoformat(), "end_local": local_end.isoformat(),
            "timezone": timezone_name, "utc_offset_start": local_start.strftime("%z"),
            "utc_offset_end": local_end.strftime("%z"), "priority": interval.priority,
            "max_elevation_deg": round(interval.max_elevation, 4), "peak_utc": interval.peak_time.isoformat(),
            "start_azimuth_deg": round(interval.start_azimuth, 4),
            "peak_azimuth_deg": round(interval.peak_azimuth, 4), "end_azimuth_deg": round(interval.end_azimuth, 4),
            "start_direction": direction(interval.start_azimuth), "end_direction": direction(interval.end_azimuth),
            "algorithm": schedule.algorithm, "snapshot_sha256": source.get("sha256", ""),
            "source_url": source.get("source_url", ""),
        })
    return rows


def schedule_csv(schedule, timezone_name, metadata=None) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=CSV_FIELDS)
    writer.writeheader()
    writer.writerows(schedule_rows(schedule, timezone_name, metadata))
    return output.getvalue().encode("utf-8-sig")


# Messages containing source names, record numbers or nested exceptions.
_ERRORS = (
    (r"轨道传播失败：(.*)", "Orbit propagation failed. {}"),
    (r"轨道或星历计算失败：(.*)", "Orbit or ephemeris calculation failed. {}"),
    (r"CSV 第 (\d+) 行列数不匹配。", "Unexpected number of fields on CSV row {}."),
    (r"记录 (\d+): (.*)", "Record {}. {}"),
    (r"NORAD (\d+) 同历元轨道冲突。", "Conflicting orbital data for NORAD {} at the same epoch."),
    (r"快照分类与所选目录不符：(.*)", "Snapshot type does not match the selected catalog {}."),
    (r"无法载入快照 (.*?): (.*)", "Could not load snapshot {}. {}"),
    (r"下载失败，HTTP (\d+)。", "Download failed (HTTP {})."),
    (r"下载失败，请使用已有快照：(.*)", "Download failed. Use an existing snapshot. {}"),
)

_EN = {
    "卫星观测规划": "Satellite Planner",
    "选择目标": "Targets",
    "设置优先级": "Set priorities",
    "位置与时间": "Location & time",
    "观测计划": "Schedule",
    "规划步骤": "Planning steps",
    "三维轨迹": "3D trajectory",
    "俯视": "Top view",
    "复位": "Reset",
    "卫星轨迹，拖动或用方向键旋转，双击复位": "Satellite trajectory. Drag or use arrow keys to rotate. Double-click to reset.",
    "按 30 倍速度回放": "Play at 30× speed",
    "播放": "Play",
    "选择轨迹采样时间": "Select a time on the trajectory",
    "当前预报数据": "Forecast data",
    "刷新所选目录": "Refresh selected catalogs",
    "下载并校验所选目录…": "Downloading and checking catalogs…",
    "目录已就绪。每类在 2 小时内复用已有下载。": "Catalogs ready. Downloads are reused for two hours.",
    "所选分类缺少数据，请先在左侧刷新所选目录。": "Some catalogs are missing. Refresh the selected catalogs in the sidebar.",
    "空间站": "Space stations",
    "明亮目标": "Bright objects",
    "气象卫星": "Weather satellites",
    "科学卫星": "Science satellites",
    "选择要查看和导出的日程": "Choose a schedule to view and export",
    "总优先级最高 · DP": "Highest total priority · DP",
    "观测次数最多 · 贪心": "Most observations · Greedy",
    "动态规划 DP": "Dynamic programming (DP)",
    "最早结束贪心": "Earliest finish (greedy)",
    "下载日程 CSV": "Download CSV",
    "你的观测日程": "Your schedule",
    "当地时间": "local time",
    "已安排 {n} 次观测": "Scheduled observations · {n}",
    "已安排 {n} 次": "Scheduled · {n}",
    "所选目标的轨道数据都与观测日期相距过远。请刷新目录并选择新快照，或切回离线回放。": "The orbital data is too far from your observation dates. Refresh the catalogs or switch to offline replay.",
    "没有符合条件的观测区间。请调整观测时间或降低最低仰角。": "No passes meet your criteria. Change the time window or lower the minimum elevation.",
    "观测条件与读图说明": "Observing conditions and chart guide",
    "椭球高": "Ellipsoidal height",
    "米": "m",
    "最低仰角": "Minimum elevation",
    "共 {n} 个目标": "Targets · {n}",
    "算法对比与计算耗时": "Algorithm comparison and runtime",
    "两种调度算法的结果和耗时": "Results and runtime for both scheduling algorithms",
    "算法": "Algorithm",
    "总优先级": "Total priority",
    "观测次数": "Observations",
    "调度耗时（毫秒）": "Runtime (ms)",
    "上一步": "Back",
    "重新选择目标": "Edit targets",
    "观测数据": "Observation data",
    "使用模式": "Data mode",
    "离线回放": "Offline replay",
    "当前预报": "Current forecast",
    "下载 / 验证星历": "Download / verify ephemeris",
    "正在检查星历…": "Checking ephemeris…",
    "星历已就绪。": "Ephemeris ready.",
    "请至少勾选一种卫星类型。": "Select at least one satellite type.",
    "选择观测目标": "Choose observation targets",
    "搜索卫星": "Search satellites",
    "搜索卫星名称或 NORAD 编号，例如 ISS、25544": "Search by satellite name or NORAD ID, e.g. ISS or 25544",
    "全选匹配": "Select all matches",
    "清空已选": "Clear selection",
    "没有匹配目标。请修改关键词或卫星类型。": "No matches. Try a different name, ID or satellite type.",
    "Next　下一步": "Next",
    "查找已选目标": "Search selected targets",
    "搜索要调整的目标": "Search targets to adjust priority",
    "没有匹配的已选目标。清空搜索框可查看全部。": "No selected targets match. Clear the search to see them all.",
    "观测城市": "Observing city",
    "搜索城市中文名或英文名": "Search by city name",
    "选择您的观测位置": "Choose your observing location",
    "搜索城市": "Find a city",
    "关闭观测设置": "Close observation settings",
    "观测时间所用时区": "Time zone",
    "离线回放已匹配历史日期。近期观测请在第一步选择「当前预报」。": "Offline replay uses historical dates. For upcoming passes, choose Current forecast in step 1.",
    "当前预报仅使用距离观测窗口两端均不超过 7 天的轨道数据。": "Orbital data must be within 7 days of both the start and end times.",
    "可跨午夜，最长 7 天。": "The window can cross midnight and last up to 7 days.",
    "开始日期": "Start date",
    "开始时间": "Start time",
    "结束日期": "End date",
    "结束时间": "End time",
    "最低仰角（°）": "Minimum elevation (°)",
    "Next　生成观测计划": "Generate schedule",
    "次日 ": "Next day ",
    "全部几何过境 · {n} 次": "All geometric passes · {n}",
    "包含未满足观测条件的时段。完整过境的最高点可能在可观测时段之外。": "Includes passes that fail the visibility checks. A pass may peak outside the visible interval.",
    "开始": "Start",
    "最高点时间": "Peak time",
    "最高点": "Peak",
    "结束": "End",
    "最大仰角": "Max elevation",
    "起始方位角": "Start azimuth",
    "最高点方位角": "Peak azimuth",
    "结束方位角": "End azimuth",
    "合格片段": "Visible intervals",
    "筛除采样统计": "Rejected samples",
    "数据来源与原始轨道字段": "Data source and raw orbital elements",
    "轨道历元（UTC）": "Orbital epoch (UTC)",
    "获取时间（UTC）": "Retrieved (UTC)",
    "来源": "Source",
    "快照 SHA-256": "Snapshot SHA-256",
    "卫星资料": "Satellite details",
    "轨道倾角": "Inclination",
    "观测时长": "Duration",
    "优先级": "Priority",
    "已安排": "Scheduled",
    "未选中": "Unscheduled",
    "时段 {n}": "Window {n}",
    "观测时间轴": "Observation timeline",
    "时间必须包含时区。": "A time zone is required.",
    "本地输入应为无时区的日期时间。": "Enter a local date and time without a time zone.",
    "该本地时间不存在或有夏令时歧义，请换一个时间或使用 UTC。": "This time is skipped or repeated during a daylight saving change. Choose another time or use UTC.",
    "结束时间必须晚于开始时间。": "The end time must be after the start time.",
    "观测窗口不能超过 7 天。": "The observation window cannot exceed 7 days.",
    "最低仰角必须在 0–90°。": "Minimum elevation must be between 0° and 90°.",
    "每颗卫星的优先级必须为 1–10 的整数。": "Each priority must be a whole number from 1 to 10.",
    "轨道历元与窗口相距超过 7 天；请更新数据或选择匹配的历史日期。": "The orbital epoch is over 7 days from the window. Update the data or choose matching historical dates.",
    "窗口内没有达到最低仰角的过境。": "No pass reaches the minimum elevation during this window.",
    "过境内全部采样点传播失败。": "Orbit propagation failed for every sample in this pass.",
    "轨道 JSON 必须是列表。": "Orbital JSON must contain a list.",
    "无效的轨道 CSV 表头。": "Invalid orbital CSV header.",
    "无法解析轨道数据。": "Unable to parse orbital data.",
    "轨道快照哈希不匹配，请重新获取数据。": "Snapshot checksum mismatch. Download the catalog again.",
    "快照记录数与元数据不匹配。": "The snapshot record count differs from its metadata.",
    "快照缺少 HTTPS 来源 URL。": "The snapshot is missing an HTTPS source URL.",
    "未知的卫星分类。": "Unknown satellite type.",
    "无效的分类或数据来源。": "Invalid satellite type or source.",
    "CelesTrak 返回空目录；已有快照未被替换。": "CelesTrak returned an empty catalog. The previous snapshot was kept.",
    "星历哈希不匹配。": "Ephemeris checksum mismatch.",
    "缺少有效星历，请显式下载 de421.bsp。": "A valid ephemeris is missing. Download de421.bsp from the sidebar.",
    "星历响应不是 SPK 文件。": "The downloaded ephemeris is not an SPK file.",
    "快照日期（UTC）": "Snapshot date (UTC)",
    "快照（UTC）": "Snapshots (UTC)",
    "**匹配目录　{matches}**　 · 　已选 **{picked}**": "**Matches · {matches}**　 · 　Selected **{picked}**",
    "已选 {n} 个目标，下一步设置优先级": "{n} selected · Set priorities next",
    "正在计算 {n} 个目标的过境和可观测时间…": "Calculating passes and visibility for {n} selected…",
    "{name}刷新失败，已停止下载。{error}": "Could not refresh {name}. Download stopped. {error}",
    "缺少{name}快照，请刷新目录或取消勾选。": "No snapshot for {name}. Refresh the catalogs or deselect this type.",
    "沿开始、最高点和结束的方向观测。仰角从地平线向上量，90° 是正头顶。方位角从正北顺时针量。": "Follow the directions at the start, peak and end. Elevation runs from 0° at the horizon to 90° overhead. Azimuth runs clockwise from north.",
    "最高点取自每 5 秒的采样。卫星亮度、天气、遮挡和光污染也会影响实际观测。": "The peak is based on 5-second samples. Brightness, weather, obstructions and light pollution can affect visibility.",
    "动态规划优先提高总分，贪心优先增加观测次数。轨道与可见性计算耗时 {seconds:.3f} 秒，": "DP maximizes total priority. The greedy algorithm maximizes the number of observations. Computing orbits and visibility took {seconds:.3f} s.",
    "共 {passes} 次几何过境，{intervals} 段合格候选。调度耗时含排序，不含下载。": "Geometric passes · {passes}. Eligible intervals · {intervals}. Scheduling time includes sorting and excludes downloads."
}
