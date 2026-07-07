"""Static checks that the audit viewer escapes ingest-controlled strings."""

from pathlib import Path

_VIEWER = Path(__file__).resolve().parents[1] / "runlayer_replica" / "static" / "index.html"


def test_viewer_escapes_untrusted_ingest_fields():
    html = _VIEWER.read_text(encoding="utf-8")

    # Tool event: command and tool_name must be escaped before innerHTML.
    assert 'escapeHtml(payload.tool_name || "tool")' in html
    assert "${escapeHtml(String(cmd)" in html

    # Unknown event labels fall back to raw event names from ingest.
    assert "${escapeHtml(meta.label)}" in html

    # Agent responses are ingest-controlled assistant text.
    assert "dev.agent.responded" in html
    assert "escapeHtml(previewText(resp))" in html
    assert 'payload.response || payload.text' in html

    # Prompts use the same preview+escape path.
    assert "escapeHtml(previewText(payload.prompt" in html
