"""chat.*: Claude Code sessions in the vault (see `watchdog.gui.chat`)."""

from __future__ import annotations

from watchdog.gui import chat
from watchdog.gui.rpc import SHUTDOWN_HOOKS, method
from watchdog.gui.vaultio import require_vault


@method("chat.start")
def start(vault, mode, model=None, prompt=None, confirmed=False) -> dict:
    return chat.MANAGER.start(require_vault(vault), mode, model, prompt, confirmed=confirmed is True)


@method("chat.send")
def send(session, text) -> dict:
    chat.MANAGER.send(session, text)
    return {"ok": True}


@method("chat.interrupt")
def interrupt(session) -> dict:
    chat.MANAGER.interrupt(session)
    return {"ok": True}


@method("chat.close")
def close(session) -> dict:
    return chat.MANAGER.close(session)


@method("chat.leave")
def leave(session: str):
    return chat.MANAGER.leave(session)


@method("chat.working")
def working():
    return chat.MANAGER.working()


@method("chat.closeVault")
def close_vault(vault) -> dict:
    """Close the investigation's open chats before its folder is renamed or moved. The folder is
    taken as given, not checked: it must still close them when the folder has gone."""
    from pathlib import Path
    return {"closed": chat.MANAGER.close_vault(Path(vault))}


@method("chat.permission")
def permission(session, request_id, allow, for_conversation=False) -> dict:
    chat.MANAGER.answer(session, request_id, allow, for_conversation)
    return {"ok": True}


@method("chat.list")
def list_chats(vault) -> list:
    return chat.MANAGER.list(require_vault(vault))


@method("chat.get")
def get(session) -> dict:
    return chat.MANAGER.get(session)


@method("chat.resume")
def resume(session) -> dict:
    return chat.MANAGER.resume(session)


@method("chat.delete")
def delete(session) -> dict:
    chat.MANAGER.delete(session)
    return {"ok": True}


SHUTDOWN_HOOKS.append(chat.MANAGER.shutdown)
