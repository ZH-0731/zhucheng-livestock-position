from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_page_loads_the_chat_assets_and_has_the_launcher_script():
    html = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    assert '<link rel="stylesheet" href="assets/chat.css">' in html
    assert '<script src="assets/chat.js"></script>' in html
    assert (ROOT / "docs" / "assets" / "chat.js").exists()
    assert (ROOT / "docs" / "assets" / "chat.css").exists()


def test_chat_uses_session_storage_and_never_embeds_a_key():
    js = (ROOT / "docs" / "assets" / "chat.js").read_text(encoding="utf-8")
    assert "sessionStorage" in js
    assert "localStorage" not in js
    assert "api.deepseek.com" in js and "api.github.com" in js
    assert "Authorization" in js
    # The code paths that make changes must be human-gated and path-restricted.
    assert "propose_file_edit" in js and "propose_new_file" in js
    assert "应用到 GitHub" in js and "pending_user_confirmation" in js
    assert "assertWritablePath" in js
    assert "p.startsWith(\".github/\")" in js
    assert "p.startsWith(\"data/\")" in js
    assert "applyPendingChanges" in js
    assert "zhu_mother_ratio_manual" in js
    # No real-looking secrets should be checked into the static assets.
    assert "sk-live" not in js and "ghp_real" not in js


def test_chat_workflow_push_trigger_is_present_and_builds_on_ai_commit():
    text = (ROOT / ".github" / "workflows" / "update.yml").read_text(encoding="utf-8")
    assert "  push:" in text
    assert 'branches: [main, master]' in text
    assert '"config/**"' in text and '"docs/**"' in text and '"tests/**"' in text
    assert "workflow_dispatch:" in text and "issues:" in text


def test_chat_is_documented_with_security_and_usage_boundaries():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for phrase in (
        "页面内 AI 助手：牧情助手",
        "sessionStorage",
        "Contents: Read and write",
        "应用到 GitHub",
        "不能修改 `.github/**`",
        "不能直接写仓库",
        "不预测价格",
    ):
        assert phrase in readme
