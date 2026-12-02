"""CaseLoop reviewer UI (Streamlit). Talks to the REST API only, over HTTP.

    uv run streamlit run src/caseloop/apps/ui/app.py

Paste your reviewer token (from scripts/seed_reviewer.py) in the sidebar.
"""

from __future__ import annotations

import json
import os
import time

import httpx
import streamlit as st

DEFAULT_API = os.environ.get("CASELOOP_API_URL", "http://localhost:8000")
AUTO_REFRESH_S = float(os.environ.get("CASELOOP_UI_REFRESH_S", "3"))  # 0 turns it off
RESULT_ICON = {"clear": "✅", "issue": "⚠️", "not_checked": "❓", "not_applicable": "➖"}
STATUS_ICON = {"open": "🟠", "resolved": "🟢"}

st.set_page_config(page_title="CaseLoop", page_icon="📋", layout="wide")


# ------------------------------------------------------------------ API client


class ApiError(Exception):
    pass


def api(method: str, path: str, **kwargs):
    headers = {"Authorization": f"Bearer {st.session_state.get('token', '')}"}
    try:
        r = httpx.request(method, st.session_state["api_url"].rstrip("/") + path,
                          headers=headers, timeout=120, **kwargs)
    except httpx.HTTPError as exc:
        raise ApiError(f"Cannot reach the API at {st.session_state['api_url']}: {exc}") from None
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail", r.text)
        except ValueError:
            detail = r.text
        raise ApiError(f"{r.status_code}: {detail}")
    return r.json() if r.content else None


def show_errors(fn):
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ApiError as exc:
            st.error(str(exc))
    return wrapper


# --------------------------------------------------------------------- sidebar


def sidebar() -> str | None:
    st.sidebar.title("📋 CaseLoop")
    st.session_state.setdefault("api_url", DEFAULT_API)
    st.session_state.setdefault("token", os.environ.get("CASELOOP_TOKEN", ""))
    st.sidebar.text_input("API URL", key="api_url")
    st.sidebar.text_input("Reviewer token", key="token", type="password")
    if not st.session_state["token"]:
        st.sidebar.info("Create a token with `uv run python scripts/seed_reviewer.py \"Your Name\"`")
        return None
    try:
        me = api("GET", "/me")
    except ApiError as exc:
        st.sidebar.error(str(exc))
        return None
    st.sidebar.success(f"Signed in as {me['name']}")
    # A page switch requested by an action (e.g. after creating a case) must be applied
    # before the radio widget is drawn; Streamlit forbids changing it afterwards.
    if "goto" in st.session_state:
        st.session_state["page"] = st.session_state.pop("goto")
    return st.sidebar.radio("Go to", ["Cases", "New case"], key="page")


# -------------------------------------------------------------------- new case


@show_errors
def new_case_page() -> None:
    st.header("New case")
    checklist = api("GET", "/checklists/account_v1")
    with st.form("new_case", clear_on_submit=False):
        st.subheader("Application form")
        fields = {f["id"]: st.text_input(f["label"], key=f"f_{f['id']}") for f in checklist["fields"]}
        st.subheader("Documents")
        uploads = {}
        for doc_type in checklist["doc_types"]:
            label = doc_type.replace("_", " ").capitalize()
            if doc_type == "other":
                uploads[doc_type] = st.file_uploader(label, type="pdf", accept_multiple_files=True)
            else:
                uploads[doc_type] = st.file_uploader(label, type="pdf")
        submitted = st.form_submit_button("Create case", type="primary")
    if not submitted:
        return
    files, doc_types = [], []
    for doc_type, value in uploads.items():
        for f in (value if isinstance(value, list) else [value] if value else []):
            files.append(("files", (f.name, f.getvalue(), "application/pdf")))
            doc_types.append(doc_type)
    if not files:
        st.warning("Attach at least one PDF.")
        return
    created = api("POST", "/cases", data={"application_fields": json.dumps(fields),
                                           "doc_types": doc_types}, files=files)
    st.session_state["case_id"] = created["case_id"]
    st.session_state["goto"] = "Cases"  # applied on the next run, before the menu is drawn
    st.rerun()


# ----------------------------------------------------------------------- cases


def describe(e: dict) -> str:
    p, t = e["payload"], e["event_type"]
    item = p.get("checklist_item", "")
    return {
        "case_created": "Case created",
        "document_uploaded": f"Uploaded **{p.get('filename')}** as {p.get('doc_type')}"
                             + ("" if p.get("extract_status") == "ok"
                                else f" (⚠️ {p.get('extract_status')})"),
        "review_published": "Review published"
                            + (f": opened {', '.join(p['opened'])}" if p.get("opened") else "")
                            + (f"; resolved {', '.join(p['resolved'])}" if p.get("resolved") else ""),
        "review_outdated": f"Review discarded: the case moved on to version {p.get('case_version_now')}",
        "review_dead": "Review failed after all retries",
        "issue_opened": f"Issue opened: **{item}**: {p.get('summary', '')}",
        "issue_resolved": f"Issue resolved: **{item}** (check is clear)",
        "issue_reopened": f"Issue reopened: **{item}**: {p.get('summary', '')}",
        "task_proposed": f"Task proposed: {p.get('text')}",
        "task_withdrawn": f"Task withdrawn ({p.get('reason', '')})",
        "task_approved": f"Task approved: {p.get('text')}",
        "task_rejected": f"Task rejected: {p.get('text')}",
        "case_needs_human": f"Needs a human: not checked {', '.join(p.get('not_checked', []))}",
    }.get(t, t)


@show_errors
def cases_page() -> None:
    cases = api("GET", "/cases")
    if not cases:
        st.info("No cases yet. Create one under **New case**.")
        return
    labels = {c["id"]: f"{c['applicant'] or '(no name)'} · v{c['current_version']} · {c['status']}"
                       f" · {c['open_issues']} open issue(s)" for c in cases}
    ids = list(labels)
    current = st.session_state.get("case_id")
    case_id = st.selectbox("Case", ids, index=ids.index(current) if current in ids else 0,
                           format_func=labels.get)
    st.session_state["case_id"] = case_id
    case_view(case_id)


def case_view(case_id: str) -> None:
    case = api("GET", f"/cases/{case_id}")
    review, job = case["review"], case["latest_job"]
    name = case["application_fields"].get("full_name") or "(no name)"
    st.header(f"{name}")

    cols = st.columns(3)
    cols[0].metric("Case version", case["current_version"])
    cols[1].metric("Reviewed version", review["case_version"] if review else "–")
    cols[2].metric("Status", "needs human" if case["status"] == "needs_human" else "open")
    if case["status"] == "needs_human":
        st.warning("Some checks could not be done (for example an unreadable document). "
                   "A human needs to look at this case.")
    if review is None:
        st.info(f"Not reviewed yet. Review job: {job['status'] if job else 'none'}.")
    elif review["case_version"] != case["current_version"]:
        st.warning(f"The review shown is for version {review['case_version']}; the case is at "
                   f"version {case['current_version']} (review job: {job['status'] if job else '–'}).")

    actions(case)

    tab_issues, tab_checks, tab_docs, tab_form, tab_time = st.tabs(
        ["Issues & tasks", "Checks", "Documents", "Form", "Timeline"])
    with tab_issues:
        issues_tab(case)
    with tab_checks:
        if review:
            st.dataframe([{"": RESULT_ICON.get(c["result"], ""), "check": c["description"],
                           "result": c["result"], "note": c["note"] or ""}
                          for c in review["checks"]], hide_index=True, use_container_width=True)
        else:
            st.caption("No review yet.")
    with tab_docs:
        st.dataframe([{"file": d["filename"], "type": d["doc_type"], "pages": d["page_count"],
                       "text": d["extract_status"], "uploaded": d["uploaded_at"][:19]}
                      for d in case["documents"]], hide_index=True, use_container_width=True)
    with tab_form:
        st.table({"field": list(case["application_fields"]),
                  "value": list(case["application_fields"].values())})
    with tab_time:
        for e in reversed(api("GET", f"/cases/{case_id}/timeline")):
            version = f"v{e['case_version']}" if e["case_version"] else ""
            st.markdown(f"`{e['created_at'][11:19]}` `{version}` {describe(e)}")

    if AUTO_REFRESH_S > 0 and job is not None and job["status"] in ("queued", "running"):
        time.sleep(AUTO_REFRESH_S)  # the page is drawn; check again for the result
        st.rerun()


def actions(case: dict) -> None:
    """Reviews start automatically after every upload (outbox -> relay -> worker).
    While one is queued or running, the page refreshes itself every few seconds."""
    job = case["latest_job"]
    in_progress = job is not None and job["status"] in ("queued", "running")
    left, right = st.columns(2)
    with left:
        if in_progress:
            label = "waiting for a worker" if job["status"] == "queued" else "AI is reviewing"
            st.info(f"⏳ Review of version {job['case_version']} in progress ({label})…")
        elif job is not None and job["status"] == "dead":
            st.error("The review failed after all retries. A human needs to look at this case.")
        if st.button("↻ Refresh", use_container_width=True):
            st.rerun()
    with right:
        with st.expander(f"Upload (makes v{case['current_version'] + 1})"):
            with st.form("upload", clear_on_submit=True):
                doc_type = st.selectbox("Document type",
                                        ["bank_statement", "utility_bill", "photo_id", "other"])
                f = st.file_uploader("PDF", type="pdf")
                if st.form_submit_button("Upload") and f is not None:
                    api("POST", f"/cases/{case['id']}/documents", data={"doc_types": [doc_type]},
                        files=[("files", (f.name, f.getvalue(), "application/pdf"))])
                    st.toast("Uploaded. The AI review starts automatically.")
                    st.rerun()


def issues_tab(case: dict) -> None:
    if not case["issues"]:
        st.success("No issues found." if case["review"] else "No review yet.")
        return
    tasks_by_issue = {t["issue_id"]: t for t in case["tasks"]}
    for issue in sorted(case["issues"], key=lambda i: i["status"] != "open"):
        with st.container(border=True):
            title = f"{issue['field'].replace('_', ' ').capitalize()}: " \
                    f"{issue['issue_type'].replace('_', ' ')}"
            st.markdown(f"{STATUS_ICON.get(issue['status'], '')} **{title}** · {issue['status']}"
                        + (" · _uncertain_" if issue["uncertain"] else ""))
            st.caption(f"Check: {issue['description']} (`{issue['checklist_item']}`)")
            resolved = issue["status"] == "resolved"
            if resolved:
                st.success(f"Resolved by the review of version {issue['resolved_in_version']}: "
                           "this check is now clear.")
            elif not issue["found_in_current_review"]:
                st.caption("Not confirmed by the latest review (it could not check this item).")
            if issue["summary"]:
                if resolved:
                    st.markdown(f"_What was found in version {issue['last_seen_version']}:_")
                st.write(issue["summary"])
            for e in issue["evidence"]:
                st.markdown(f"📄 **{e['filename']}** ({e['doc_type']}), page {e['page']}")
                st.code(e["quote"], language=None)
            task = tasks_by_issue.get(issue["id"])
            if task:
                task_row(task)


def task_row(task: dict) -> None:
    st.markdown(f"**Suggested task:** {task['text']}  \nstatus: `{task['status']}`")
    if task["status"] != "active":
        return
    if not task["approvable"]:
        st.caption("From an older review; it can be approved once a new review confirms it.")
        return
    a, r = st.columns(2)
    if a.button("Approve", key=f"approve_{task['id']}", type="primary", use_container_width=True):
        api("POST", f"/tasks/{task['id']}/approve")
        st.rerun()
    if r.button("Reject", key=f"reject_{task['id']}", use_container_width=True):
        api("POST", f"/tasks/{task['id']}/reject")
        st.rerun()


# ------------------------------------------------------------------------ main

page = sidebar()
if page is None:
    st.title("CaseLoop")
    st.write("An AI agent that keeps up as applications change. Sign in with your reviewer "
             "token in the sidebar.")
elif page == "New case":
    new_case_page()
else:
    cases_page()
