"""Launch the GUI; files dropped onto the EXE icon arrive as arguments."""

import argparse
from dataclasses import asdict
from pathlib import Path
import sys

from build_info import get_build_info


def check_ai(action, output):
    """Exercise the installed GUI's transport without opening a window or a book."""
    import json
    import ssl
    from threading import Event

    # Create a new report before any request, including the optional paid sample.
    with Path(output).open("x", encoding="utf-8") as report:
        result = {"action": action, "ok": False}
        try:
            context = ssl.create_default_context()
            if not context.check_hostname or context.verify_mode != ssl.CERT_REQUIRED:
                raise ValueError("HTTPS 证书或主机名校验未启用。")
            if action != "tls":
                from config_manager import read_config, settings_path
                from recognition_settings import RecognitionPreferences
                from vision_review import list_models, official_vision_models, probe_service
                path = settings_path()
                base, model, key = RecognitionPreferences(read_config(path), path).credentials()
                if action == "models":
                    names, _ = list_models(base, key, Event())
                    result.update(count=len(names), configured_model_listed=model in names,
                                  official_matches=[name for name in official_vision_models(base) if name in names])
                elif action == "sample":
                    result["message"] = probe_service(base, model, key, Event())
            result["ok"] = True
        except ValueError as error:
            result["error"] = str(error)
        except OSError as error:
            result["error"] = f"读取本机凭据或证书失败（{type(error).__name__}）。"
        json.dump(result, report, ensure_ascii=False, indent=2)
        report.write("\n")
    return 0 if result["ok"] else 1


def await_update_commit(window, transaction_dir):
    """Keep PDF tasks disabled until the helper durably commits this update."""
    from updater import UpdateError
    from updater.manifest import load_json
    if window.closed:
        return
    directory = Path(transaction_dir)
    try:
        committed = not directory.exists() or load_json(directory / "journal.json").get("state") == "committed"
    except (OSError, UpdateError):
        committed = False
    if committed:
        window._set_busy(False)
        window.status.set("更新已完成，可以继续处理 PDF。")
    else:
        window.root.after(150, await_update_commit, window, transaction_dir)


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-info-json", metavar="PATH", help="write embedded build identity and exit")
    parser.add_argument("--check-ai", nargs=2, metavar=("ACTION", "NEW_REPORT.json"),
                        help="check TLS, list account models, or send the built-in image (tls/models/sample)")
    parser.add_argument("--update-transaction", metavar="PATH")
    parser.add_argument("--update-token")
    parser.add_argument("paths", nargs="*")
    args = parser.parse_args(arguments)
    if args.check_ai:
        action, output = args.check_ai
        if (action not in {"tls", "models", "sample"} or Path(output).suffix.lower() != ".json"
                or args.paths or args.build_info_json or args.update_transaction or args.update_token):
            parser.error("--check-ai requires tls, models or sample and a new JSON report, without other actions")
        try:
            return check_ai(action, output)
        except OSError:
            return 1
    info = get_build_info()
    if args.build_info_json:
        from updater.journal import atomic_json
        atomic_json(Path(args.build_info_json), asdict(info))
        return
    if bool(args.update_transaction) != bool(args.update_token):
        parser.error("update transaction and token must be used together")
    from updater.launcher import resume_pending_update
    if not args.update_transaction and resume_pending_update(info):
        return
    config_path = None
    on_ready = None
    if args.update_transaction:
        from config_manager import migrate_config, read_config
        from updater.healthcheck import ack_health, validate_health_start
        data = validate_health_start(args.update_transaction, args.update_token, info)
        config_path = data["config_path"]
        try:
            migrate_config(config_path, backup_dir=Path(args.update_transaction) / "backup" / "config_migration")
            read_config(config_path, strict=True)
        except OSError as error:
            from updater.journal import atomic_json
            atomic_json(Path(args.update_transaction) / "health-failure.json", {"message": str(error)})
            return 1

        def on_ready(window):
            window._set_busy(True)
            window.status.set("正在完成程序更新，请稍候…")
            # Exercise the PDF engine explicitly before acknowledging an update.
            import bookmarks_core
            import pymupdf
            with pymupdf.open() as document:
                document.new_page(width=20, height=20)
                if document.page_count != 1 or not callable(bookmarks_core.write_plan):
                    raise RuntimeError("PDF core initialization failed")
            ack_health(args.update_transaction, args.update_token, info,
                       config_ready=True, gui_ready=bool(window.root.winfo_exists()), core_ready=True)
            window.root.after(150, await_update_commit, window, args.update_transaction)

    from bookmarks_gui import launch
    try:
        launch(args.paths, settings_path=config_path, on_ready=on_ready)
    except Exception as error:
        if not args.update_transaction:
            raise
        from updater.journal import atomic_json
        atomic_json(Path(args.update_transaction) / "health-failure.json", {"message": str(error)})
        return 1
    return 0


if __name__ == "__main__":
    from multiprocessing import freeze_support
    freeze_support()
    raise SystemExit(main(sys.argv[1:]))
