"""The local editor accepts project drafts larger than the old 80 MiB limit."""

import json
import urllib.error
import urllib.request

from test_editor import editor, request  # noqa: F401

from crycut.editor import server


def test_request_limit_accepts_drafts_over_80_mib(editor) -> None:  # noqa: F811
    """Keep the previous 80 MiB cap from rejecting a large but valid draft."""
    assert server.MAX_BODY == 128 * 1024 * 1024
    body = json.dumps({"project": None, "pad": "x" * (81 * 1024 * 1024)}).encode()
    assert 80 * 1024 * 1024 < len(body) < server.MAX_BODY
    req = urllib.request.Request(
        editor.url + "/api/projects/validate",
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-Crycut-Token": editor.token,
        },
        method="POST",
    )
    try:
        urllib.request.urlopen(req, timeout=60)
        raise AssertionError("An invalid project should not validate")
    except urllib.error.HTTPError as error:
        payload = json.loads(error.read().decode())
        assert error.code == 400
        assert payload["error"] != "Request is empty or too large"
