from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_JS = (ROOT / "src" / "ankiauto" / "webui" / "app.js").read_text(encoding="utf-8")
INDEX_HTML = (ROOT / "src" / "ankiauto" / "webui" / "index.html").read_text(encoding="utf-8")
APP_CSS = (ROOT / "src" / "ankiauto" / "webui" / "app.css").read_text(encoding="utf-8")


def test_progress_poll_reuses_unchanged_chunk_rows_and_icon():
    assert "if (signature === state.chunkListSignature) return;" in APP_JS
    assert "state.chunkListSignature = signature;" in APP_JS
    assert "const fragment = document.createDocumentFragment();" in APP_JS
    assert "list.replaceChildren(fragment);" in APP_JS
    assert "if (icon.dataset.kind === kind) return;" in APP_JS
    # The keyed signature includes live fields but not elapsed time, so timer
    # updates cannot restart row spinners on every poll.
    start = APP_JS.index("const signature = `${job.id}|")
    end = APP_JS.index("if (signature === state.chunkListSignature)", start)
    signature = APP_JS[start:end]
    assert "row.status" in signature and "row.kept" in signature and "elapsed" not in signature


def test_web_results_have_visible_intermediate_file_tab_with_raw_content():
    assert 'id="tabFiles"' in INDEX_HTML and ">中间文件 " in INDEX_HTML
    assert 'id="filesView"' in INDEX_HTML and 'id="intermediateFiles"' in INDEX_HTML
    assert "renderIntermediateFiles(result);" in APP_JS
    assert "output.role === 'intermediate' && output.preview_url" in APP_JS
    assert "await api(output.preview_url)" in APP_JS
    assert "preview.textContent = data.content" in APP_JS
    assert "$('tabFiles').addEventListener('click'" in APP_JS
    assert "if (tab === 'files' && !hasFiles) tab = 'cards';" in APP_JS
    assert ".intermediate-file-content" in APP_CSS and "white-space: pre-wrap" in APP_CSS


def test_web_has_manual_plan_review_before_generating_politics_cards():
    assert 'id="planReviewPanel"' in INDEX_HTML and 'id="planApproveBtn"' in INDEX_HTML
    assert 'id="planReviewList"' in INDEX_HTML and 'id="planRawContent"' in INDEX_HTML
    assert "staged_plan: state.profile === 'politics' && !mock" in APP_JS
    assert "if (snap.status === 'awaiting_review')" in APP_JS
    assert "/plan/approve" in APP_JS and "state.planSelected" in APP_JS
    assert "人工审核未选入本次制卡" in (ROOT / "src" / "ankiauto" / "service.py").read_text(encoding="utf-8")
    assert ".plan-point input" in APP_CSS
    assert "if (planStage) {" in APP_JS
    assert "正在生成知识计划" in APP_JS and "只提取候选知识点，暂不制卡" in APP_JS
    assert "正在生成卡片 · 第" in APP_JS
    assert "提取 ${row.points} 条候选知识点" in APP_JS
    assert "job.stage || 'cards'" in APP_JS


def test_web_uses_four_step_workflow_shell_and_two_pane_plan_review():
    for step in (1, 2, 3, 4):
        assert f'id="workflowStep{step}"' in INDEX_HTML and f'data-step="{step}"' in INDEX_HTML
    assert 'id="previewBackBtn"' in INDEX_HTML and 'id="step2BuildBtn"' in INDEX_HTML
    assert 'class="plan-workspace"' in INDEX_HTML and 'class="plan-confirm-dock"' in INDEX_HTML
    assert 'id="planDockCount"' in INDEX_HTML
    assert "state.workflowStep = step;" in APP_JS and "applyWorkflowStep();" in APP_JS
    assert "classList.toggle('is-step-hidden'" in APP_JS
    assert "&& Boolean(state.preview)" in APP_JS
    assert "v0.4 workflow redesign" in APP_CSS
    assert ".workflow-nav" in APP_CSS and "position: sticky" in APP_CSS
    assert ".plan-workspace { display: grid;" in APP_CSS
    assert "@media (max-width: 940px)" in APP_CSS


def test_retry_channel_and_apply_kind_are_visible_in_web_contracts():
    assert 'id="step2BuildBtn"' in INDEX_HTML and 'id="previewBackBtn"' in INDEX_HTML
    assert 'id="retryJobBtn"' in INDEX_HTML and 'id="planRetryBtn"' in INDEX_HTML
    assert "function retryCurrentJob()" in APP_JS and "/retry`" in APP_JS
    assert "state.job.plan_selections" in APP_JS
    assert "apply: '变式出题'" in APP_JS
    assert 'apply": "变式出题"' in (ROOT / "src" / "ankiauto" / "constants.py").read_text(encoding="utf-8")


def test_audit_ui_filters_unsafe_suggestions_and_exposes_accept_all():
    assert 'id="auditAcceptAllBtn"' in INDEX_HTML
    assert "accept-all`" in APP_JS
    assert "async function acceptAllAuditSuggestions()" in APP_JS
    assert "exclude_ids: [...state.auditIgnored]" in APP_JS
    assert "['suggested', 'drop_suggested', 'accepted'].includes(item.status)" in APP_JS
    assert "条已自动过滤" in APP_JS
    assert ".audit-accept-all" in APP_CSS
