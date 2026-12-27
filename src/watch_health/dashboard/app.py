from __future__ import annotations

import json
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from watch_health.analytics.summary import HealthAnalyzer
from watch_health.config import AppConfig
from watch_health.ingest.demo import DemoDataConnector
from watch_health.ingest.mi_crypto import MiSessionToken
from watch_health.ingest.mi_fitness_cloud import MiFitnessCloudConnector
from watch_health.ingest.sync_service import SyncService
from watch_health.ingest.xiaomi_export import XiaomiExportConnector
from watch_health.dashboard.family_ui import render_family_tab, render_records_tab
from watch_health.models import (
    MetricType,
    format_source_label_zh,
    format_workout_type_zh,
)
from watch_health.storage.repository import HealthRepository


def run_dashboard() -> None:
    try:
        import pandas as pd
        import plotly.express as px
        import streamlit as st
    except ImportError as exc:
        raise RuntimeError(
            "运行本地网页看板需要安装 dashboard 可选依赖：\n"
            '  uv sync --extra dashboard  或  pip install -e ".[dashboard]"'
        ) from exc

    st.set_page_config(
        page_title="家庭健康数据分析看板",
        page_icon="⌚",
        layout="wide",
    )

    config = AppConfig.from_env()
    env_labels = {"real": "真实数据", "demo": "测试数据"}
    st.session_state.setdefault("data_env", config.data_env)

    with st.sidebar:
        st.header("控制面板")
        picked_env = st.segmented_control(
            "数据环境",
            options=list(env_labels),
            format_func=lambda key: env_labels[key],
            selection_mode="single",
            key="data_env",
            persist_state="session",
            width="stretch",
        )
        active_env = picked_env if picked_env in env_labels else config.data_env

    storage_root = (
        config.db_path if config.data_dir == config.db_path.parent else config.data_dir
    )
    repo = HealthRepository(storage_root, env=active_env)
    repo.init_db()
    analyzer = HealthAnalyzer(repo, tz=config.local_tz)
    sync_service = SyncService(repo)

    persons = repo.list_persons()
    person_ids = [p.id for p in persons]
    person_by_id = {p.id: p for p in persons}
    person_state_key = f"selected_person_id_{active_env}"
    if person_state_key not in st.session_state or st.session_state[person_state_key] not in person_by_id:
        st.session_state[person_state_key] = repo.get_default_person().id

    with st.sidebar:
        selected_person_id = st.selectbox(
            "家庭成员",
            options=person_ids,
            format_func=lambda pid: person_by_id[pid].display_name,
            key=person_state_key,
            persist_state="session",
        )
        selected_person = person_by_id[int(selected_person_id)]
        days = st.selectbox("统计时间窗口", options=[7, 14, 30, 90], index=1, format_func=lambda d: f"最近 {d} 天")

        available_sources = repo.list_sources(person_id=selected_person.id)
        source_options: list[str | None] = [None, *available_sources]
        selected_source = st.selectbox(
            "数据来源筛选",
            options=source_options,
            format_func=lambda src: "全部来源" if src is None else format_source_label_zh(src),
        )

        if active_env == "demo":
            if st.button("生成/刷新 14 天测试数据", width="stretch"):
                result = sync_service.run_once(
                    DemoDataConnector(
                        days=14,
                        seed=42 + selected_person.id * 101,
                        tz=config.local_tz,
                    ),
                    full_refresh=True,
                    person_id=selected_person.id,
                )
                st.session_state["_flash_notice"] = (
                    "success" if result.status == "success" else "error",
                    result.message,
                )
                st.rerun()

            if st.button("清空当前成员测试数据", width="stretch"):
                removed = repo.delete_by_source(
                    DemoDataConnector.source_name, person_id=selected_person.id
                )
                st.session_state["_flash_notice"] = (
                    "info",
                    f"已清理 {selected_person.display_name} 的测试数据 {removed} 条记录",
                )
                st.rerun()
        elif DemoDataConnector.source_name in available_sources:
            if st.button("清理历史残留演示数据", width="stretch"):
                removed = repo.delete_by_source(
                    DemoDataConnector.source_name, person_id=selected_person.id
                )
                st.session_state["_flash_notice"] = (
                    "info",
                    f"已清理 {selected_person.display_name} 的历史残留演示数据 {removed} 条",
                )
                st.rerun()

        st.divider()
        counts = repo.get_table_counts(person_id=selected_person.id)
        st.subheader("当前成员数据量")
        st.caption(f"独立库：`{repo.person_db_path(selected_person.id).name}`")
        st.write(
            {
                "时序采样": counts["metric_samples"],
                "睡眠记录": counts["sleep_sessions"],
                "运动记录": counts["workouts"],
                "病例记录": counts["medical_records"],
                "同步日志": counts["sync_runs"],
            }
        )

    st.title("家庭健康数据分析看板")
    st.caption(
        f"当前环境：{env_labels[active_env]} | 成员数据文件：{repo.person_db_path(selected_person.id)} | 默认设备：{config.device_name}"
    )

    if active_env == "demo":
        st.info(
            f"当前处于【测试数据】独立环境（{repo.env_dir}），家庭成员、病例与演示健康数据均与真实数据分目录、分文件隔离，可放心体验。"
        )

    flash = st.session_state.pop("_flash_notice", None)
    if flash:
        level, message = flash
        getattr(st, level, st.info)(message)

    end_dt = datetime.now(tz=config.local_tz)
    start_dt = end_dt - timedelta(days=days)
    report = analyzer.build_report(
        days=days, end_time=end_dt, source=selected_source, person_id=selected_person.id
    )
    st.caption(f"正在查看：{selected_person.display_name}")

    tabs = st.tabs(
        ["总览", "睡眠分析", "心率分析", "血氧与压力", "活力与体征", "运动记录", "病例记录", "家庭成员", "同步与导入"]
    )

    # 1. 总览
    with tabs[0]:
        def _fmt(v: float | int | None, suffix: str = "") -> str:
            return "-" if v is None else f"{v}{suffix}"

        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("日均睡眠", _fmt(report.sleep.avg_total_hours, " h"), f"评分 {_fmt(report.sleep.avg_score)}")
        c2.metric("静息心率均值", _fmt(report.heart_rate.avg_resting_bpm, " bpm"), f"全天均值 {_fmt(report.heart_rate.avg_bpm)}")
        c3.metric("平均血氧", _fmt(report.spo2.avg_percent, " %"), f"最低 {_fmt(report.spo2.min_percent, ' %')}")
        c4.metric("平均压力", _fmt(report.stress.avg_score), f"高压力占比 {_fmt(report.stress.high_stress_ratio, '%')}")
        c5.metric("运动次数", f"{report.workouts.session_count} 次", f"{report.workouts.total_calories_kcal} kcal")

        b1, b2, b3, b4 = st.columns(4)
        ab = report.activity_body
        b1.metric("最新活力值", _fmt(ab.latest_vitality), "PAI / 7日累计")
        b2.metric("日均有效站立", _fmt(ab.avg_daily_stand_hours, " h"), "目标 12 h/天")
        b3.metric(
            "日均步数",
            _fmt(int(ab.avg_daily_steps) if ab.avg_daily_steps is not None else None, " 步"),
            "常规活动",
        )
        b4.metric("最新体重", _fmt(ab.latest_weight_kg, " kg"), f"BMI {_fmt(ab.latest_bmi)}")

        if report.alerts:
            st.subheader("健康提醒")
            for alert in report.alerts:
                st.warning(alert)
        else:
            st.info("当前统计窗口内未触发异常阈值提醒。")

    # 2. 睡眠分析
    with tabs[1]:
        sessions = repo.query_sleep_sessions(
            start=start_dt,
            end=end_dt,
            tz=config.local_tz,
            source=selected_source,
            person_id=selected_person.id,
        )
        if not sessions:
            st.info("暂无睡眠数据，可在左侧点击“生成演示数据”或在“同步与导入”页导入小米数据。")
        else:
            sleep_df = pd.DataFrame(
                [
                    {
                        "日期": s.end_time.strftime("%Y-%m-%d"),
                        "总时长(小时)": round(s.total_minutes / 60, 2),
                        "深睡(分)": s.deep_minutes,
                        "浅睡(分)": s.light_minutes,
                        "REM(分)": s.rem_minutes,
                        "清醒(分)": s.awake_minutes,
                        "评分": s.sleep_score,
                    }
                    for s in sessions
                ]
            )
            fig = px.bar(
                sleep_df,
                x="日期",
                y=["深睡(分)", "浅睡(分)", "REM(分)", "清醒(分)"],
                title="每日睡眠分期结构",
                barmode="stack",
            )
            st.plotly_chart(fig, width="stretch", alt="每日睡眠分期结构")
            st.dataframe(sleep_df, width="stretch", hide_index=True, alt="每日睡眠分期明细")

    # 3. 心率分析
    with tabs[2]:
        hr = repo.query_metrics(
            MetricType.HEART_RATE,
            start=start_dt,
            end=end_dt,
            tz=config.local_tz,
            source=selected_source,
            person_id=selected_person.id,
        )
        if not hr:
            st.info("暂无心率数据。")
        else:
            hr_df = pd.DataFrame([{"时间": s.timestamp, "心率(bpm)": s.value} for s in hr])
            fig = px.line(hr_df, x="时间", y="心率(bpm)", title="心率趋势曲线")
            st.plotly_chart(fig, width="stretch", alt="所选时间窗口内的心率变化")

    # 4. 血氧与压力
    with tabs[3]:
        col_left, col_right = st.columns(2)
        spo2 = repo.query_metrics(
            MetricType.SPO2,
            start=start_dt,
            end=end_dt,
            tz=config.local_tz,
            source=selected_source,
            person_id=selected_person.id,
        )
        stress = repo.query_metrics(
            MetricType.STRESS,
            start=start_dt,
            end=end_dt,
            tz=config.local_tz,
            source=selected_source,
            person_id=selected_person.id,
        )

        with col_left:
            if not spo2:
                st.info("暂无血氧数据。")
            else:
                spo2_df = pd.DataFrame([{"时间": s.timestamp, "血氧(%)": s.value} for s in spo2])
                fig = px.line(spo2_df, x="时间", y="血氧(%)", title="血氧饱和度趋势")
                fig.add_hline(y=95, line_dash="dash", line_color="red", annotation_text="95% 预警线")
                st.plotly_chart(fig, width="stretch", alt="血氧饱和度趋势，红色虚线为 95% 预警线")

        with col_right:
            if not stress:
                st.info("暂无压力数据。")
            else:
                stress_df = pd.DataFrame([{"时间": s.timestamp, "压力值": s.value} for s in stress])
                fig = px.area(stress_df, x="时间", y="压力值", title="压力波动趋势")
                fig.add_hline(y=70, line_dash="dash", line_color="orange", annotation_text="70 高压力线")
                st.plotly_chart(fig, width="stretch", alt="压力波动趋势，橙色虚线为高压力线")

    # 5. 活力与体征（活力值、有效站立、步数、体重/BMI）
    with tabs[4]:
        vit_samples = repo.query_metrics(
            MetricType.VITALITY,
            start=start_dt,
            end=end_dt,
            tz=config.local_tz,
            source=selected_source,
            person_id=selected_person.id,
        )
        stand_samples = repo.query_metrics(
            MetricType.VALID_STAND,
            start=start_dt,
            end=end_dt,
            tz=config.local_tz,
            source=selected_source,
            person_id=selected_person.id,
        )
        step_samples = repo.query_metrics(
            MetricType.STEPS,
            start=start_dt,
            end=end_dt,
            tz=config.local_tz,
            source=selected_source,
            person_id=selected_person.id,
        )
        weight_samples = repo.query_metrics(
            MetricType.WEIGHT,
            end=end_dt,
            tz=config.local_tz,
            source=selected_source,
            person_id=selected_person.id,
        )

        col_v1, col_v2 = st.columns(2)
        with col_v1:
            if not vit_samples:
                st.info("暂无活力值数据。")
            else:
                vit_rows = []
                for s in vit_samples:
                    raw = json.loads(s.raw_json) if s.raw_json else {}
                    vit_rows.append(
                        {
                            "日期": s.timestamp.strftime("%Y-%m-%d"),
                            "累计活力值": s.value,
                            "低强度": raw.get("daily_low_intensity_vitality", 0),
                            "中强度": raw.get("daily_medium_intensity_vitality", 0),
                            "高强度": raw.get("daily_high_intensity_vitality", 0),
                        }
                    )
                vit_df = pd.DataFrame(vit_rows).drop_duplicates(subset=["日期"], keep="last")
                fig_v = px.line(
                    vit_df,
                    x="日期",
                    y="累计活力值",
                    markers=True,
                    title="7日累计活力值趋势",
                )
                fig_v.add_hline(y=100, line_dash="dash", line_color="green", annotation_text="100 达标线")
                st.plotly_chart(fig_v, width="stretch", alt="7日累计活力值趋势")

                fig_vi = px.bar(
                    vit_df,
                    x="日期",
                    y=["低强度", "中强度", "高强度"],
                    title="每日活力值强度构成",
                    barmode="stack",
                )
                st.plotly_chart(fig_vi, width="stretch", alt="每日活力值强度构成")

        with col_v2:
            if not stand_samples:
                st.info("暂无有效站立数据。")
            else:
                stand_df = (
                    pd.DataFrame(
                        [{"日期": s.timestamp.strftime("%Y-%m-%d"), "站立小时数": s.value} for s in stand_samples]
                    )
                    .groupby("日期", as_index=False)["站立小时数"]
                    .sum()
                )
                fig_s = px.bar(stand_df, x="日期", y="站立小时数", title="每日有效站立小时数")
                fig_s.add_hline(y=12, line_dash="dash", line_color="green", annotation_text="12 小时目标")
                st.plotly_chart(fig_s, width="stretch", alt="每日有效站立小时数")

            if step_samples:
                step_df = (
                    pd.DataFrame(
                        [{"日期": s.timestamp.strftime("%Y-%m-%d"), "步数": s.value} for s in step_samples]
                    )
                    .groupby("日期", as_index=False)["步数"]
                    .sum()
                )
                fig_st = px.bar(step_df, x="日期", y="步数", title="每日步数统计")
                st.plotly_chart(fig_st, width="stretch", alt="每日步数统计")

        st.subheader("体重与 BMI 记录")
        if not weight_samples:
            st.info("暂无体重记录。")
        else:
            w_rows = []
            for s in weight_samples:
                raw = json.loads(s.raw_json) if s.raw_json else {}
                w_rows.append(
                    {
                        "时间": s.timestamp.strftime("%Y-%m-%d %H:%M"),
                        "体重(kg)": round(s.value, 2),
                        "BMI": round(float(raw["bmi"]), 1) if isinstance(raw.get("bmi"), (int, float)) else None,
                        "标准体重(kg)": raw.get("standard_weight"),
                        "体重控制建议(kg)": raw.get("weight_control"),
                    }
                )
            weight_df = pd.DataFrame(w_rows)
            if len(weight_df) > 1:
                fig_w = px.line(weight_df, x="时间", y="体重(kg)", markers=True, title="体重变化趋势")
                st.plotly_chart(fig_w, width="stretch", alt="体重变化趋势")
            st.dataframe(weight_df, width="stretch", hide_index=True, alt="体重与 BMI 记录")

        # 预留扩展卡片说明（血压、血管健康、ECG、HRV 等暂未在常规接口探测到数据）
        st.caption(
            "预留指标占位（血压、血管健康、ECG 心电图、睡眠 HRV、体温）："
            "已在 models.py 与 mi_fitness_cloud.py 中注释预留，后续确认独立接口或产生记录后可快速启用。"
        )

    # 6. 运动记录
    with tabs[5]:
        workouts = repo.query_workouts(
            start=start_dt,
            end=end_dt,
            tz=config.local_tz,
            source=selected_source,
            person_id=selected_person.id,
        )
        if not workouts:
            st.info("暂无运动记录。")
        else:
            w_df = pd.DataFrame(
                [
                    {
                        "开始时间": w.start_time.strftime("%Y-%m-%d %H:%M"),
                        "类型": format_workout_type_zh(w.workout_type),
                        "时长(分)": round(w.duration_seconds / 60, 1),
                        "距离(km)": round(w.distance_meters / 1000, 2) if w.distance_meters else None,
                        "消耗(kcal)": w.calories_kcal,
                        "平均心率": w.avg_heart_rate,
                        "最大心率": w.max_heart_rate,
                    }
                    for w in workouts
                ]
            )
            fig = px.bar(w_df, x="开始时间", y="消耗(kcal)", color="类型", title="运动消耗分布")
            st.plotly_chart(fig, width="stretch", alt="各次运动消耗分布")
            st.dataframe(w_df, width="stretch", hide_index=True, alt="运动记录明细")

    with tabs[6]:
        render_records_tab(st, repo, selected_person, config.local_tz)

    with tabs[7]:
        render_family_tab(st, repo, selected_person)

    # 同步与导入
    with tabs[8]:
        if active_env == "demo":
            st.info(
                "当前处于【测试数据】环境，不支持同步真实小米云端或导入真实导出包。"
                "请在左侧将「数据环境」切换为「真实数据」，或直接点击左侧「生成/刷新 14 天测试数据」。"
            )
        else:
            st.subheader("小米运动健康云端同步（路线 B 自研）")
            cached_token = MiSessionToken.load(config.mi_token_path)
            bound_uid = (cached_token.user_id if cached_token else None) or config.mi_user_id
            masked_uid = f"***{bound_uid[-4:]}" if bound_uid and len(bound_uid) > 4 else (bound_uid or "未配置")
            st.caption(f"当前本地小米云端账号：{masked_uid}（凭证文件：{config.mi_token_path.name}）")
            if not selected_person.is_default:
                st.warning(
                    f"当前选中的成员为「{selected_person.display_name}」，但本地仅维护一份共享的小米云端登录态。"
                    "若该账号属于其他家人，点击同步会导致手表数据写入当前成员名下；建议仅对对应账号的成员执行云端同步，或改用下方导入导出包。"
                )
            col_sync1, col_sync2 = st.columns(2)
            with col_sync1:
                if st.button("立即增量同步小米云端", width="stretch"):
                    res = sync_service.run_once(
                        MiFitnessCloudConnector(config, default_lookback_days=config.mi_sync_days),
                        person_id=selected_person.id,
                    )
                    st.session_state["_flash_notice"] = (
                        "success" if res.status == "success" else "error",
                        res.message,
                    )
                    st.rerun()
            with col_sync2:
                if st.button("诊断云端连接（mi-doctor）", width="stretch"):
                    diag = MiFitnessCloudConnector(config).doctor()
                    if diag.ok:
                        st.success(diag.message)
                    else:
                        st.error(diag.message)

            st.divider()
            st.subheader("导入小米隐私中心导出包（ZIP / CSV）")
            uploaded = st.file_uploader("上传小米导出文件（.zip 或 .csv）", type=["zip", "csv"])
            if uploaded is not None and st.button("开始导入"):
                suffix = Path(uploaded.name).suffix
                with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                    tmp.write(uploaded.getvalue())
                    tmp_path = Path(tmp.name)
                try:
                    res = sync_service.run_once(
                        XiaomiExportConnector(tmp_path, device_id=config.device_name),
                        full_refresh=True,
                        person_id=selected_person.id,
                    )
                    st.session_state["_flash_notice"] = (
                        "success" if res.status == "success" else "error",
                        res.message,
                    )
                finally:
                    tmp_path.unlink(missing_ok=True)
                st.rerun()

        st.subheader("最近同步日志")
        runs = repo.query_sync_runs(limit=20, tz=config.local_tz, person_id=selected_person.id)
        if runs:
            run_df = pd.DataFrame(
                [
                    {
                        "ID": r.id,
                        "来源": r.source,
                        "状态": r.status,
                        "写入条数": r.records_ingested,
                        "开始时间": r.started_at.strftime("%Y-%m-%d %H:%M:%S"),
                        "说明": r.message,
                    }
                    for r in runs
                ]
            )
            st.dataframe(run_df, width="stretch", hide_index=True, alt="当前成员最近同步日志")
        else:
            st.info("暂无同步记录。")


if __name__ == "__main__":
    run_dashboard()
