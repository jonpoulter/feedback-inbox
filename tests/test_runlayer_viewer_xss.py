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


def test_viewer_does_not_render_raw_pr_urls_in_href_attributes():
    html = _VIEWER.read_text(encoding="utf-8")

    # Dedicated PR links must use the same URL-scheme allowlist as generic
    # values; HTML escaping alone does not neutralize javascript: URLs.
    assert 'href="${escapeHtml(payload.pr_url)}"' not in html
    assert "safeExternalLink(payload.pr_url, \"open on GitHub\")" in html


def test_viewer_verifies_chain_with_server_endpoint():
    html = _VIEWER.read_text(encoding="utf-8")

    # Client-side JSONL parsing drops malformed lines, so the visible verifier
    # must use the server endpoint that reports parse errors.
    assert 'fetch("/api/verify-chain?"' in html
    assert "verifyChain(latestRecords)" not in html
