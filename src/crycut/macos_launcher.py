"""Start the editor inside the standalone macOS application."""

import argparse
import os
import sys
import threading
from pathlib import Path


def main() -> int:
    """Serve the editor until the parent application exits."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--printer-config", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8798)
    parser.add_argument("--disable-printing", action="store_true")
    args = parser.parse_args()

    resources = Path(__file__).resolve().parent
    sys.path.insert(0, str(resources / "editor" / "src"))

    from crycut.editor.server import Editor, EditorServer

    editor = Editor(
        args.data_dir,
        args.printer_config,
        allow_printing=not args.disable_printing,
    )
    try:
        server = EditorServer(args.port, editor)
    except OSError:
        if args.port == 0:
            raise
        server = EditorServer(0, editor)

    def watch_parent() -> None:
        try:
            while sys.stdin.buffer.read(1):
                pass
        finally:
            os._exit(0)

    threading.Thread(target=watch_parent, daemon=True).start()
    sys.stdout.write(f"crycut editor: http://127.0.0.1:{server.server_address[1]}/\n")
    sys.stdout.flush()
    try:
        server.serve_forever()
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
