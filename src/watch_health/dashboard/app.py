from __future__ import annotations

import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from watch_health.analytics.summary import HealthAnalyzer
from watch_health.config import AppConfig
from watch_health.ingest.demo import DemoDataConnector
from watch_health.ingest.sync_service import SyncService
from watch_health.ingest.xiaomi_export import XiaomiExportConnector
from watch_health.models import MetricType
from watch_health.storage.repository import HealthRepository


def run_dashboard() -> None:
    try:
        import pandas as pd
        import plotly.express as px
        import streamlit as st
    except ImportError as exc:
        raise RuntimeError(
            "运行本地网页看板需要安装 dashboard 可选依赖：\n"
            '  .\\.venv\\Scripts\\python.exe -m pip install -e ".[dashboard]"'
        ) from exc

    st.set_page_config(
        page_title="小米 Watch 6 健康数据看板",
        page_icon="⌚",
        layout="wide",
    )

    config = AppConfig.from_env()
    repo = HealthRepository(config.db_path)
    repo.init_db()
    analyzer = HealthAnalyzer(repo, tz=config.local_tz)
    sync_service = SyncService(repo)

    st.title("⌚ 小米 Watch 6 健康数据分析看板")
    st.caption(f"配对设备：{config.device_name} / {config.phone_model} | 数据库：{config.db_path}")

    with st.sidebar:
        st.header("控制面板")
        days = st.selectbox("统计时间窗口", options=[7, 14, 30, 90], index=1, format_func=lambda d: f"最近 {d} 天")

        if st.button("生成/刷新 14 天演示数据", use_container_width=True):
            result = sync_service.run_once(
                DemoDataConnector(days=14, tz=config.local_tz), full_refresh=True
            )
            st.success(result.message)
            st.rerun()

        st.divider()
        counts = repo.get_table_counts()
        st.subheader("本地数据量")
        st.write(
            {
                "时序采样": counts["metric_samples"],
                "睡眠记录": counts["sleep_sessions"],
                "运动记录": counts["workouts"],
                "同步日志": counts["sync_runs"],
            }
        )

    end_dt = datetime.now(tz=config.local_tz)
    start_dt = end_dt - timedelta(days=days)
    report = analyzer.build_report(days=days, end_time=end_dt)

    tabs = st.tabs(["总览", "睡眠分析", "心率分析", "血氧与压力", "运动记录", "同步与导入"])

    # 1. 总览
    with tabs[0]:
        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("日均睡眠", f"{report.sleep.avg_total_hours or '-'} h", f"评分 {report.sleep.avg_score or '-'}")
        c2.metric("静息心率均值", f"{report.heart_rate.avg_resting_bpm or '-'} bpm", f"全天均值 {report.heart_rate.avg_bpm or '-'}")
        c3.metric("平均血氧", f"{report.spo2.avg_percent or '-'} %", f"最低 {report.spo2.min_percent or '-'} %")
        c4.metric("平均压力", f"{report.stress.avg_score or '-'}", f"高压力占比 {report.stress.high_stress_ratio or 0}%")
        c5.metric("运动次数", f"{report.workouts.session_count} 次", f"{report.workouts.total_calories_kcal} kcal")

        if report.alerts:
            st.subheader("健康提醒")
            for alert in report.alerts:
                st.warning(alert)
        else:
            st.info("当前统计窗口内未触发异常阈值提醒。")

    # 2. 睡眠分析
    with tabs[1]:
        sessions = repo.query_sleep_sessions(start=start_dt, end=end_dt, tz=config.local_tz)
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
            st.plotly_chart(fig, use_container_width=True)
            st.dataframe(sleep_df, use_container_width=True)

    # 3. 心率分析
    with tabs[2]:
        hr = repo.query_metrics(MetricType.HEART_RATE, start=start_dt, end=end_dt, tz=config.local_tz)
        if not hr:
            st.info("暂无心率数据。")
        else:
            hr_df = pd.DataFrame([{"时间": s.timestamp, "心率(bpm)": s.value} for s in hr])
            fig = px.line(hr_df, x="时间", y="心率(bpm)", title="心率趋势曲线")
            st.plotly_chart(fig, use_container_width=True)

    # 4. 血氧与压力
    with tabs[3]:
        col_left, col_right = st.columns(2)
        spo2 = repo.query_metrics(MetricType.SPO2, start=start_dt, end=end_dt, tz=config.local_tz)
        stress = repo.query_metrics(MetricType.STRESS, start=start_dt, end=end_dt, tz=config.local_tz)

        with col_left:
            if not spo2:
                st.info("暂无血氧数据。")
            else:
                spo2_df = pd.DataFrame([{"时间": s.timestamp, "血氧(%)": s.value} for s in spo2])
                fig = px.line(spo2_df, x="时间", y="血氧(%)", title="血氧饱和度趋势")
                fig.add_hline(y=95, line_dash="dash", line_color="red", annotation_text="95% 预警线")
                st.plotly_chart(fig, use_container_width=True)

        with col_right:
            if not stress:
                st.info("暂无压力数据。")
            else:
                stress_df = pd.DataFrame([{"时间": s.timestamp, "压力值": s.value} for s in stress])
                fig = px.area(stress_df, x="时间", y="压力值", title="压力波动趋势")
                fig.add_hline(y=70, line_dash="dash", line_color="orange", annotation_text="70 高压力线")
                st.plotly_chart(fig, use_container_width=True)

    # 5. 运动记录
    with tabs[4]:
        workouts = repo.query_workouts(start=start_dt, end=end_dt, tz=config.local_tz)
        if not workouts:
            st.info("暂无运动记录。")
        else:
            w_df = pd.DataFrame(
                [
                    {
                        "开始时间": w.start_time.strftime("%Y-%m-%d %H:%M"),
                        "类型": w.workout_type,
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
            st.plotly_chart(fig, use_container_width=True)
            st.dataframe(w_df, use_container_width=True)

    # 6. 同步与导入
    with tabs[5]:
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
                )
                if res.status == "success":
                    st.success(res.message)
                else:
                    st.error(res.message)
            finally:
                tmp_path.unlink(missing_ok=True)
            st.rerun()

        st.subheader("最近同步日志")
        runs = repo.query_sync_runs(limit=20, tz=config.local_tz)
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
            st.dataframe(run_df, use_container_width=True)
        else:
            st.info("暂无同步记录。")


if __name__ == "__main__":
    run_dashboard()
