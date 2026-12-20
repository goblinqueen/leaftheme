"""Replay the local change log on top of a fresh copy of the dictionary from Drive.

Each change is {uid, field, from, to}. For every change, compare what Drive has now (G):

* G == to   — already there (e.g. a retried sync); counts as applied, nothing to do.
* G == from — Drive hasn't touched it; apply the change.
* otherwise — someone else changed it (usually the phone); skip it and report it.

Changes are applied in order, so a skipped change makes later changes to the same field
skip too (their `from` is the skipped change's `to`, which never reached G).

Notes are compared one by one (by note uid), so different notes on a word never conflict. Deleting
a word is skipped if its notes changed on Drive.

A theme added here is added to Drive's copy too. If Drive already has one with the same name, that
one is used instead, and changes pointing at ours are redirected to it.

Extra rules: Finnish spellings stay unique (an add or spelling edit that would clash with
another word on Drive is skipped), and a change pointing at a theme that no longer exists is
skipped. Applied changes go through the Dictionary mutators, so modified dates are bumped and
the Android app sees them as newer than its own copy.

Deletions reach the phone through removed.txt inside the .wt: it keeps any word that is merely
missing. Drive's list is permanent, and every upload only adds to it (see _removed_list), so it
doesn't matter how many uploads happen before the phone syncs.
"""
import json
import os
from collections import namedtuple

from . import drive, store
from .dictionary import Dictionary, removed_line

ReplayResult = namedtuple('ReplayResult', 'applied skipped')
Skipped = namedtuple('Skipped', 'op reason drive_value')
# wt / lt: what happened to the dictionary / leaftheme.json —
# 'unchanged', 'pulled' (Drive → local), 'pushed' (local → Drive) or 'merged' (replayed, then pushed)
SyncResult = namedtuple('SyncResult', 'wt lt skipped')

MAX_ATTEMPTS = 3


def sync(d, session_dir):
    """Bring the session dir and Drive in line. d is a drive.Drive.

    Dictionary (.wt):
      * Drive unchanged since the last sync, local changes → push the local copy.
      * Drive changed, no local changes (or no local copy) → pull.
      * Both changed → replay the change log on top of Drive's copy, push the result.
    A push always downloads Drive's copy first, to keep its list of deletions.
    leaftheme.json (reviews): local wins if it has unsynced reviews, otherwise take Drive's.

    State is saved after each file, so a failure halfway keeps what already succeeded.
    Raises drive.NeedsLogin / drive.DriveFailure.
    """
    os.makedirs(session_dir, exist_ok=True)
    state = store.load_state(session_dir)
    location = d.locate(state['wt_file_id'])
    state.update(wt_file_id=location.wt_id, folder_id=location.folder_id)

    wt_action, skipped = _sync_dictionary(d, session_dir, state, location)
    store.save_state(session_dir, state)
    lt_action = _sync_leaftheme(d, session_dir, state, location)
    store.save_state(session_dir, state)
    return SyncResult(wt_action, lt_action, skipped)


def _sync_dictionary(d, session_dir, state, location):
    dict_path = os.path.join(session_dir, drive.DICTIONARY_FILE_NAME)
    ops = store.load_ops(session_dir)
    has_local = os.path.exists(dict_path)
    local_changes = bool(ops) or state['wt_dirty']

    for _ in range(MAX_ATTEMPTS):
        remote = d.metadata(location.wt_id).get('md5Checksum')
        drive_unchanged = has_local and remote == state['wt_base']
        if drive_unchanged and not local_changes:
            return 'unchanged', []
        g_bytes = d.download(location.wt_id)
        g = json.loads(drive.read_wt(g_bytes))
        if not has_local or not local_changes:
            _write_dictionary(session_dir, g)
            store.atomic_write(os.path.join(session_dir, 'dictionary.wt'), g_bytes)  # for debugging
            state.update(wt_base=remote, wt_dirty=False)
            _reset_local_log(session_dir)
            return 'pulled', []

        if drive_unchanged:
            with open(dict_path, encoding='utf-8') as f:
                data = json.load(f)
            action, skipped = 'pushed', []
        else:
            g_dict = Dictionary(g)
            result = replay(g_dict, ops)
            skipped = list(result.skipped)
            if state['wt_dirty'] and not ops:
                skipped.append(Skipped({'field': 'unlogged'},
                                       'Local changes made outside the app could not be merged', None))
            data = g_dict.to_dict()
            action = 'merged'
        # Drive must not have moved again in the meantime
        if d.metadata(location.wt_id).get('md5Checksum') != remote:
            continue

        pending = _read(os.path.join(session_dir, drive.REMOVED_FILE_NAME))
        removed = _removed_list(drive.read_removed(g_bytes), pending, data)
        dict_bytes = json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        wt_bytes = drive.build_wt(dict_bytes, removed)
        meta = d.update(location.wt_id, wt_bytes, 'application/zip')
        _write_dictionary(session_dir, data)
        store.atomic_write(os.path.join(session_dir, 'dictionary.wt'), wt_bytes)  # for sideloading/debugging
        state.update(wt_base=meta.get('md5Checksum'), wt_dirty=False)
        _reset_local_log(session_dir)
        return action, skipped

    raise drive.DriveFailure('The dictionary on Google Drive kept changing during sync. Try again.')


def _sync_leaftheme(d, session_dir, state, location):
    lt_path = os.path.join(session_dir, drive.LEAFTHEME_FILE_NAME)
    has_local = os.path.exists(lt_path)

    if state['lt_dirty'] and has_local:
        data = _read(lt_path)
        if location.lt_id:
            meta = d.update(location.lt_id, data, 'application/json')
        else:
            meta = d.create(location.folder_id, drive.LEAFTHEME_FILE_NAME, data, 'application/json')
        state.update(lt_file_id=meta['id'], lt_base=meta.get('md5Checksum'), lt_dirty=False)
        return 'pushed'

    state.update(lt_file_id=location.lt_id, lt_dirty=False)
    if location.lt_id is None:
        if not has_local:
            store.atomic_write(lt_path, json.dumps(store.EMPTY_LEAFTHEME))
        return 'unchanged'
    remote = d.metadata(location.lt_id).get('md5Checksum')
    if has_local and remote == state['lt_base']:
        return 'unchanged'
    store.atomic_write(lt_path, d.download(location.lt_id))
    state.update(lt_base=remote)
    return 'pulled'


def _removed_list(on_drive, pending, data):
    """removed.txt for an upload: Drive's lines as they are, then our pending deletions.

    Anything still in data (the dictionary being uploaded) is left out, so the phone is never told
    to delete something that exists: a skipped deletion, a restored word, a duplicate's shared uid.
    Our lines are dated now, not when the deletion was made: the phone may have synced since."""
    kept = set()
    for word in data['lword']:
        kept.add(word.get('uid'))
        for group in word.get('gcl') or []:
            kept.add(group.get('uid'))
            kept.update(note.get('uid') for note in group.get('lcw') or [])

    lines = {}  # (kind, uid) → line
    for line in on_drive.decode('utf-8').splitlines():
        lines.setdefault(tuple(line.split(';')[:2]), line + '\n')
    for line in pending.decode('utf-8').splitlines():
        kind, uid = line.split(';')[:2]
        lines.setdefault((kind, uid), removed_line(kind, uid))
    return ''.join(line for key, line in lines.items() if key[-1] not in kept).encode('utf-8')


def _write_dictionary(session_dir, data):
    store.atomic_write(os.path.join(session_dir, drive.DICTIONARY_FILE_NAME),
                       json.dumps(data, ensure_ascii=False, separators=(',', ':')))


def _reset_local_log(session_dir):
    """Local dictionary now matches Drive: nothing left to replay or to add to its removed.txt."""
    store.clear_ops(session_dir)
    removed_path = os.path.join(session_dir, drive.REMOVED_FILE_NAME)
    if os.path.exists(removed_path):
        os.remove(removed_path)


def _read(path):
    if not os.path.exists(path):
        return b''
    with open(path, 'rb') as f:
        return f.read()


_APPLIED = 'applied'
_ALREADY = 'already'


def replay(d, ops):
    """Apply ops to Dictionary d (in place).

    Returns ReplayResult: applied — number of changes applied or already present,
    skipped — list of Skipped.
    """
    applied, skipped = 0, []
    theme_uids = {}  # our uid of a new theme → uid of the same-named theme already on Drive
    for op in ops:
        op = _redirect_themes(op, theme_uids)
        if op['field'] == 'new_theme':
            existing = d.theme_by_uid(op['uid']) or d.theme_by_name(op['to'])
            if existing is None:
                d.add_theme(op['to'], uid=op['uid'])
            elif existing.uid != op['uid']:
                theme_uids[op['uid']] = existing.uid
            applied += 1
            continue
        outcome = _apply(d, op)
        if isinstance(outcome, Skipped):
            skipped.append(outcome)
        else:
            applied += 1
    d.ops.clear()  # the replay's own mutations are not new local changes
    return ReplayResult(applied, skipped)


def _redirect_themes(op, theme_uids):
    """Return op with its theme uids replaced according to theme_uids."""
    def redirect(value):
        if op['field'] == 'theme':
            return theme_uids.get(value, value)
        if op['field'] == 'word' and value:
            return {**value, 'theme': theme_uids.get(value['theme'], value['theme'])}
        return value

    return {**op, 'from': redirect(op['from']), 'to': redirect(op['to'])} if theme_uids else op


def _apply(d, op):
    uid, field, old, new = op['uid'], op['field'], op['from'], op['to']
    word = d.word_by_uid(uid)

    if field == 'word':
        current = d.snapshot(word)
        if current == new:
            return _ALREADY
        if current != old:
            reason = 'Word already exists on Drive' if old is None else 'Word was changed on Drive'
            return Skipped(op, reason, current)
        if new is None:
            d.remove_word(word.id)
            return _APPLIED
        theme = d.theme_by_uid(new['theme'])
        if theme is None:
            return Skipped(op, 'Theme no longer exists on Drive', None)
        clash = d.find_spelling(new['m'])
        if clash is not None:
            return Skipped(op, 'Spelling already exists on Drive', d.snapshot(clash))
        d.add_word(theme.id, new['m'], new['t'], uid=uid)
        return _APPLIED

    if word is None:
        return Skipped(op, 'Word no longer exists on Drive', None)

    if field == 'm':
        current = word.word
    elif field == 't':
        current = word.translation
    elif field == 'theme':
        current = d.snapshot(word)['theme']
    elif field == 'note':
        note = word.find_note(op['note'])[1]
        current = note.get('l') if note is not None else None
    else:
        return Skipped(op, f'Unknown change type {field!r}', None)

    if current == new:
        return _ALREADY
    if current != old:
        return Skipped(op, 'Changed on Drive', current)

    if field == 'm':
        clash = d.find_spelling(new, exclude_uid=uid)
        if clash is not None:
            return Skipped(op, 'Spelling already exists on Drive', d.snapshot(clash))
        d.edit_word(word.id, word_str=new)
    elif field == 't':
        d.edit_word(word.id, translation=new)
    elif field == 'note':
        if new is None:
            d.remove_note(word.id, op['note'])
        elif old is None:
            d.add_note(word.id, op['type'], new, uid=op['note'])
        else:
            d.edit_note(word.id, op['note'], new)
    else:
        theme = d.theme_by_uid(new)
        if theme is None:
            return Skipped(op, 'Theme no longer exists on Drive', None)
        d.move_word(word.id, theme.id)
    return _APPLIED
