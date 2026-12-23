"""Move several people in one job to another stage in one action, with one undo.

The job table's "Move N ticked to [stage]" bar uses this. Each person's move is an ordinary stage entry on their
timeline (so their own history is right); the batch is remembered as one setting so Changes and the status line
can offer a single Undo. The AI has no tool for this."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from .store import NotFound, Store

PREFIX = "bulk_move:"
MAX_PEOPLE = 5000


def _put(store: Store, key: str, value: str) -> None:
    with store._lock, store._conn:
        store._conn.execute(
            "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value))


def _people(n: int) -> str:
    return f"{n} {'person' if n == 1 else 'people'}"



def move_many(store: Store, job_id: int, candidate_ids: list[int], stage: str, by: str = "app", *,
              skip_ended: bool = False, backup: bool = False) -> dict[str, Any]:
    """Move these people (who are in the job) to the stage. Returns moved, same (already there), missing (not in the
    job), ended (left alone because they are hired, rejected or withdrawn there, with skip_ended), ended_stages
    ({stage: count} of those), the stage name and the batch id (None when nobody moved). Raises ValueError for an
    unknown stage, or when backup is asked for and can't be saved (then nobody is moved).

    With backup, a copy of the data is saved before the first move. When the newest import could still be undone
    right before this move, undoing this move (with nothing else changed in between) gives that import its Undo
    back, so a move and its Undo don't cost the import's."""
    job = store.get_job(job_id)
    target = store.resolve_stage(job_id, stage)
    outcome = {s["name"].lower(): s["outcome"] for s in store.job_stages(job_id)}
    plan: list[tuple[int, str]] = []
    same = missing = 0
    ended: dict[str, int] = {}
    for cid in list(dict.fromkeys(candidate_ids))[:MAX_PEOPLE]:
        row = store._row("SELECT stage FROM applications WHERE candidate_id = ? AND job_id = ?", (cid, job_id))
        if row is None:
            missing += 1
            continue
        if row["stage"] == target["name"]:
            same += 1
            continue
        if skip_ended and outcome.get(row["stage"].lower(), "open") != "open":
            ended[row["stage"]] = ended.get(row["stage"], 0) + 1
            continue
        plan.append((cid, row["stage"]))
    import_backup = None
    if plan:
        import_backup = _undoable_import(store)
        if backup:
            from .importers import backup_before_import
            backup_before_import(store, reason="bulk-move")
    moves: list[dict[str, Any]] = []
    for cid, was in plan:
        store.move_stage(cid, job_id, target["name"], by=by)
        entry = store._row("SELECT id FROM timeline WHERE candidate_id = ? AND job_id = ? AND kind = 'stage'"
                           " ORDER BY id DESC LIMIT 1", (cid, job_id))
        moves.append({"candidate_id": cid, "from": was, "timeline_id": entry["id"] if entry else None})
    batch_id = None
    if moves:
        rows = store._rows(f"SELECT key FROM settings WHERE key LIKE '{PREFIX}%'")
        batch_id = 1 + max((int(r["key"][len(PREFIX):]) for r in rows if r["key"][len(PREFIX):].isdigit()), default=0)
        rec: dict[str, Any] = {"job_id": job_id, "at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
                               "stage": target["name"], "moves": moves, "skipped_ended": sum(ended.values())}
        if import_backup:
            from .backups import content_digest
            rec.update(import_backup=import_backup, digest_after=content_digest(store))
        _put(store, f"{PREFIX}{batch_id}", json.dumps(rec))
    return {"moved": len(moves), "same": same, "missing": missing, "ended": sum(ended.values()),
            "ended_stages": ended, "stage": target["name"], "batch_id": batch_id, "job_title": job["title"]}


def _undoable_import(store: Store) -> str | None:
    """The backup that undoes the newest import, while that Undo still works (nothing changed since)."""
    from .backups import UNDO_KEY, import_undo_state
    raw = store.setting(UNDO_KEY)
    try:
        name = (json.loads(raw) or {}).get("backup") if raw else None
    except (ValueError, AttributeError):
        return None
    return name if name and import_undo_state(store, name) == "ok" else None


def summary(res: dict[str, Any]) -> str:
    """The status line: 'Moved 12 people to Screening. 2 were already there.'"""
    if not res["moved"]:
        text = f"Nobody moved. {_people(res['same'])} {'was' if res['same'] == 1 else 'were'} already there, in {res['stage']}." \
            if res["same"] else "Nobody moved."
    else:
        text = f"Moved {_people(res['moved'])} to {res['stage']}."
        if res["same"]:
            text += f" {res['same']} {'was' if res['same'] == 1 else 'were'} already there."
    if res.get("ended"):
        k = res["ended"]
        where = ", ".join(f"{n} {s}" for s, n in sorted((res.get("ended_stages") or {}).items(), key=lambda x: -x[1]))
        text += (f" Skipped {_people(k)} who {'is' if k == 1 else 'are'} hired, rejected or withdrawn here"
                 f" ({where}), so their outcome stays. Tick \"Also move hired, rejected and withdrawn people\" to"
                 " move them too.")
    if res["missing"]:
        text += f" {res['missing']} {'was' if res['missing'] == 1 else 'were'} not in this job and left alone."
    return text


def batch(store: Store, batch_id: int) -> dict[str, Any] | None:
    raw = store.setting(f"{PREFIX}{batch_id}")
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def batches(store: Store, since: str | None = None) -> list[dict[str, Any]]:
    """Bulk moves, newest first, each with a Changes line and whether it can still be undone."""
    out = []
    for r in store._rows(f"SELECT key, value FROM settings WHERE key LIKE '{PREFIX}%'"):
        bid = r["key"][len(PREFIX):]
        try:
            b = json.loads(r["value"])
        except ValueError:
            continue
        if not bid.isdigit() or not isinstance(b, dict) or (since and (b.get("at") or "") < since):
            continue
        job = store._row("SELECT title, company FROM jobs WHERE id = ?", (b.get("job_id"),))
        if not job:
            continue
        n = len(b.get("moves") or [])
        k = int(b.get("skipped_ended") or 0)
        out.append({**b, "id": int(bid), "job_title": job["title"],
                    "text": f"Moved {_people(n)} to {b.get('stage')} in {job['title']}"
                            + (f" ({job['company']})" if job["company"] else "")
                            + (f", skipped {k} hired, rejected or withdrawn" if k else ""),
                    "undoable": not b.get("undone_at")})
    return sorted(out, key=lambda b: (b["at"], b["id"]), reverse=True)


def undo(store: Store, batch_id: int, by: str = "app") -> str:
    """Put everyone back in the stage they were in, unless they were moved again since. Returns the notice.
    Raises NotFound or ValueError (already undone)."""
    key = f"{PREFIX}{batch_id}"
    b = batch(store, batch_id)
    if not b:
        raise NotFound("That move is gone. Reload the page.")
    if b.get("undone_at"):
        raise ValueError("That move was already undone.")
    from .backups import content_digest, remember_import
    untouched = bool(b.get("import_backup")) and b.get("digest_after") == content_digest(store)
    back = stayed = 0
    for m in b.get("moves") or []:
        try:
            if not m.get("timeline_id"):
                raise ValueError("no entry")
            store.undo_change(m["timeline_id"], by=by)
            back += 1
        except (ValueError, NotFound):
            stayed += 1
    b["undone_at"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    _put(store, key, json.dumps(b))
    if untouched and not stayed:  # everything is back as the import left it: its Undo works again
        from .backups import backup_file
        if backup_file(b["import_backup"]) is not None:
            remember_import(store, b["import_backup"])
    notice = f"Undid the move. {_people(back)} back in the stage they were in."
    if stayed:
        notice += f" {stayed} {'person was' if stayed == 1 else 'people were'} moved again since, so they stay put."
    return notice
