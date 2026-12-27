"""家庭成员与病例记录的看板界面。"""

from __future__ import annotations

from datetime import datetime, time

from watch_health.models import (
    MEDICAL_STATUS_LABELS_ZH,
    MEDICAL_TYPE_LABELS_ZH,
    RELATION_LABELS_ZH,
    SEX_LABELS_ZH,
    MedicalRecord,
    Person,
    format_medical_status_zh,
    format_medical_type_zh,
    format_relation_zh,
    format_sex_zh,
)
from watch_health.storage.repository import HealthRepository, PersonLookupError


def render_family_tab(st, repo: HealthRepository, selected: Person) -> None:
    env_label = "测试数据" if repo.env == "demo" else "真实数据"
    st.subheader(f"家庭成员档案（{env_label}）")
    st.caption(
        f"当前环境目录：{repo.env_dir}；每位成员均拥有独立的 SQLite 数据库文件，互不混写。"
    )

    persons = repo.list_persons()
    if persons:
        import pandas as pd

        person_df = pd.DataFrame(
            [
                {
                    "ID": p.id,
                    "姓名": p.name,
                    "关系": format_relation_zh(p.relation),
                    "性别": format_sex_zh(p.sex),
                    "出生年": str(p.birth_year) if p.birth_year is not None else "-",
                    "默认成员": "是" if p.is_default else "否",
                    "独立数据文件": f"persons/{repo.person_db_path(p.id).name}",
                    "备注": p.notes or "-",
                }
                for p in persons
            ]
        )
        st.dataframe(person_df, hide_index=True, alt="家庭成员档案列表")

    add_form_v = int(st.session_state.get(f"add_person_form_v_{repo.env}", 0))
    current_year = datetime.now().year
    add_suffix = f"{repo.env}_{add_form_v}"
    with st.form(f"add_person_form_{add_suffix}"):
        st.markdown("**新增家庭成员**")
        name = st.text_input("姓名", key=f"add_person_name_{add_suffix}")
        col1, col2, col3 = st.columns(3)
        with col1:
            relation = st.selectbox(
                "关系",
                options=list(RELATION_LABELS_ZH),
                format_func=format_relation_zh,
                index=list(RELATION_LABELS_ZH).index("other"),
                key=f"add_person_relation_{add_suffix}",
            )
        with col2:
            sex = st.selectbox(
                "性别",
                options=list(SEX_LABELS_ZH),
                format_func=format_sex_zh,
                key=f"add_person_sex_{add_suffix}",
            )
        with col3:
            birth_year = st.number_input(
                "出生年",
                min_value=1900,
                max_value=current_year,
                value=None,
                step=1,
                key=f"add_person_birth_{add_suffix}",
            )
        notes = st.text_input("备注", key=f"add_person_notes_{add_suffix}")
        make_default = st.checkbox("设为默认成员", key=f"add_person_default_{add_suffix}")
        submitted = st.form_submit_button("添加成员", icon=":material/person_add:")
        if submitted:
            try:
                created = repo.add_person(
                    name=name,
                    relation=relation,
                    sex=sex,
                    birth_year=int(birth_year) if birth_year is not None else None,
                    notes=notes,
                    make_default=make_default,
                )
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.session_state[f"add_person_form_v_{repo.env}"] = add_form_v + 1
                st.session_state["_flash_notice"] = ("success", f"已添加 {created.display_name}")
                st.rerun()

    pid = selected.id
    ekey = f"{repo.env}_{pid}"
    min_birth = min(1900, selected.birth_year) if selected.birth_year is not None else 1900
    max_birth = max(current_year, selected.birth_year) if selected.birth_year is not None else current_year
    with st.form(f"edit_person_form_{ekey}"):
        st.markdown(f"**编辑当前成员：{selected.display_name}**")
        edit_name = st.text_input("姓名", value=selected.name, key=f"edit_person_name_{ekey}")
        edit_relation = st.selectbox(
            "关系",
            options=list(RELATION_LABELS_ZH),
            format_func=format_relation_zh,
            index=list(RELATION_LABELS_ZH).index(selected.relation)
            if selected.relation in RELATION_LABELS_ZH
            else list(RELATION_LABELS_ZH).index("other"),
            key=f"edit_person_relation_{ekey}",
        )
        edit_sex = st.selectbox(
            "性别",
            options=list(SEX_LABELS_ZH),
            format_func=format_sex_zh,
            index=list(SEX_LABELS_ZH).index(selected.sex) if selected.sex in SEX_LABELS_ZH else 0,
            key=f"edit_person_sex_{ekey}",
        )
        edit_birth = st.number_input(
            "出生年",
            min_value=min_birth,
            max_value=max_birth,
            value=selected.birth_year,
            step=1,
            key=f"edit_person_birth_{ekey}",
        )
        edit_notes = st.text_input("备注", value=selected.notes, key=f"edit_person_notes_{ekey}")
        edit_default = st.checkbox(
            "设为默认成员",
            value=selected.is_default,
            disabled=selected.is_default,
            help="如需切换默认成员，请在其他成员资料中勾选此项",
            key=f"edit_person_default_{ekey}",
        )
        edit_submitted = st.form_submit_button("保存成员资料", icon=":material/save:")
        if edit_submitted:
            try:
                repo.update_person(
                    selected.id,
                    name=edit_name,
                    relation=edit_relation,
                    sex=edit_sex,
                    birth_year=int(edit_birth) if edit_birth is not None else None,
                    notes=edit_notes,
                    make_default=bool(edit_default) and not selected.is_default,
                )
            except (PersonLookupError, ValueError) as exc:
                st.error(str(exc))
            else:
                st.session_state["_flash_notice"] = ("success", "成员资料已更新")
                st.rerun()

    if len(persons) > 1:
        confirm = st.checkbox(
            f"确认删除 {selected.display_name} 及其独立数据库文件（{repo.person_db_path(pid).name}）",
            key=f"confirm_delete_person_{ekey}",
        )
        if st.button(
            "删除当前成员",
            icon=":material/person_remove:",
            disabled=not confirm,
            key=f"delete_person_{ekey}",
        ):
            try:
                repo.delete_person(selected.id)
            except (PersonLookupError, ValueError) as exc:
                st.error(str(exc))
            else:
                st.session_state.pop(f"selected_person_id_{repo.env}", None)
                st.session_state["_flash_notice"] = ("success", f"已删除 {selected.display_name}")
                st.rerun()


def render_records_tab(st, repo: HealthRepository, selected: Person, tz) -> None:
    st.subheader(f"{selected.display_name} 的病例记录")
    st.caption("可记录就诊、病程、体检和用药，并按成员分开查看。")

    status_filter = st.selectbox(
        "病程状态",
        options=[None, *MEDICAL_STATUS_LABELS_ZH],
        format_func=lambda value: "全部状态" if value is None else format_medical_status_zh(value),
        key=f"record_status_filter_{repo.env}_{selected.id}",
    )
    records = repo.query_medical_records(
        person_id=selected.id, status=status_filter, tz=tz
    )
    if not records:
        st.info("当前成员还没有病例记录，可在下方新增。")
    else:
        import pandas as pd

        record_df = pd.DataFrame(
            [
                {
                    "ID": r.id,
                    "日期": r.occurred_at.strftime("%Y-%m-%d"),
                    "类型": format_medical_type_zh(r.record_type),
                    "标题": r.title,
                    "医院": r.hospital or "-",
                    "科室": r.department or "-",
                    "诊断": r.diagnosis or "-",
                    "状态": format_medical_status_zh(r.status),
                }
                for r in records
            ]
        )
        st.dataframe(record_df, hide_index=True, alt=f"{selected.display_name}的病例记录")
        _render_record_detail(st, repo, records)

    pid = selected.id
    rec_form_v = int(st.session_state.get(f"add_record_form_v_{repo.env}_{pid}", 0))
    suffix = f"{repo.env}_{pid}_{rec_form_v}"
    with st.form(f"add_record_form_{suffix}"):
        st.markdown("**新增病例**")
        title = st.text_input("标题", key=f"record_title_{suffix}")
        occurred_date = st.date_input(
            "日期", value=datetime.now(tz=tz).date(), key=f"record_date_{suffix}"
        )
        record_type = st.selectbox(
            "类型",
            options=list(MEDICAL_TYPE_LABELS_ZH),
            format_func=format_medical_type_zh,
            key=f"record_type_{suffix}",
        )
        hospital = st.text_input("医院", key=f"record_hospital_{suffix}")
        department = st.text_input("科室", key=f"record_department_{suffix}")
        doctor = st.text_input("医生", key=f"record_doctor_{suffix}")
        complaint = st.text_area("主诉 / 症状", key=f"record_complaint_{suffix}")
        diagnosis = st.text_area("诊断", key=f"record_diagnosis_{suffix}")
        treatment = st.text_area("处理 / 治疗", key=f"record_treatment_{suffix}")
        medications = st.text_area("用药", key=f"record_medications_{suffix}")
        status = st.selectbox(
            "状态",
            options=list(MEDICAL_STATUS_LABELS_ZH),
            format_func=format_medical_status_zh,
            key=f"record_new_status_{suffix}",
        )
        notes = st.text_area("备注", key=f"record_notes_{suffix}")
        submitted = st.form_submit_button("保存病例", icon=":material/note_add:")
        if submitted:
            try:
                occurred_at = datetime.combine(occurred_date, time(0, 0), tzinfo=tz)
                created = repo.add_medical_record(
                    person_id=selected.id,
                    occurred_at=occurred_at,
                    title=title,
                    record_type=record_type,
                    hospital=hospital,
                    department=department,
                    doctor=doctor,
                    chief_complaint=complaint,
                    diagnosis=diagnosis,
                    treatment=treatment,
                    medications=medications,
                    status=status,
                    notes=notes,
                )
            except (PersonLookupError, ValueError) as exc:
                st.error(str(exc))
            else:
                st.session_state[f"add_record_form_v_{repo.env}_{pid}"] = rec_form_v + 1
                st.session_state["_flash_notice"] = (
                    "success",
                    f"已保存病例 #{created.id}：{created.title}",
                )
                st.rerun()


def _render_record_detail(st, repo: HealthRepository, records: list[MedicalRecord]) -> None:
    options = {f"#{r.id} {r.occurred_at:%Y-%m-%d} {r.title}": r for r in records}
    owner_id = records[0].person_id
    picked = st.selectbox(
        "查看病例详情",
        options=list(options),
        key=f"record_detail_pick_{repo.env}_{owner_id}",
    )
    record = options[picked]
    with st.container(border=True):
        st.markdown(f"**{record.title}**")
        st.caption(
            f"{record.occurred_at:%Y-%m-%d} · {format_medical_type_zh(record.record_type)} · "
            f"{format_medical_status_zh(record.status)}"
        )
        if record.hospital or record.department or record.doctor:
            st.write(
                " / ".join(
                    part for part in (record.hospital, record.department, record.doctor) if part
                )
            )
        if record.chief_complaint:
            st.write(f"主诉：{record.chief_complaint}")
        if record.diagnosis:
            st.write(f"诊断：{record.diagnosis}")
        if record.treatment:
            st.write(f"处理：{record.treatment}")
        if record.medications:
            st.write(f"用药：{record.medications}")
        if record.notes:
            st.write(f"备注：{record.notes}")

        rkey = f"{repo.env}_{record.person_id}_{record.id}"
        new_status = st.selectbox(
            "更新状态",
            options=list(MEDICAL_STATUS_LABELS_ZH),
            format_func=format_medical_status_zh,
            index=list(MEDICAL_STATUS_LABELS_ZH).index(record.status)
            if record.status in MEDICAL_STATUS_LABELS_ZH
            else 0,
            key=f"record_status_{rkey}",
        )
        col_update, col_delete = st.columns(2)
        with col_update:
            if st.button("保存状态", key=f"save_status_{rkey}", width="stretch"):
                repo.update_medical_record(
                    record.id, person_id=record.person_id, status=new_status
                )
                st.session_state["_flash_notice"] = ("success", "病例状态已更新")
                st.rerun()
        with col_delete:
            if st.button("删除这条病例", key=f"delete_record_{rkey}", width="stretch"):
                repo.delete_medical_record(record.id, person_id=record.person_id)
                st.session_state["_flash_notice"] = ("success", f"已删除病例 #{record.id}")
                st.rerun()
