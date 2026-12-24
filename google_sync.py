from __future__ import annotations

import contextlib
import datetime
import http.client
import itertools
import json
import logging
import os
import random
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Collection, Iterator, Mapping
from dataclasses import dataclass, field
from http.client import HTTPMessage
from typing import IO, Any

import models
import phoneutil
import photos
from settings import stored_region

log = logging.getLogger(__name__)

# Citations in this module: a bare "INV-n" or "§n" is in the two-way sync spec,
# docs/specs/2026-07-02-two-way-google-sync.md. Rules from the photo spec,
# docs/specs/2026-07-01-contact-photos-design.md, are cited as "photos spec INV-n", and
# from docs/specs/CL-0299-several-phones-emails.md as "several values spec §n".


@dataclass
class SyncResult:
    """Outcome of one bidirectional sync (CL-0033)."""
    pulled: int = 0            # contacts imported/updated from Google
    deleted: int = 0           # contacts deleted here because Google no longer has them
    created: int = 0           # local-only contacts created on Google
    updated: int = 0           # linked contacts updated on Google
    conflicts_google: int = 0  # conflicts resolved Google-wins
    conflicts_local: int = 0   # conflicts resolved local-wins
    skipped: int = 0           # per-contact push failures (logged, not fatal)
    not_imported: int = 0      # Google contacts the pull could not store (logged)
    push_no_time: int = 0      # linked contacts whose Google updateTime was absent
    # Names given Google's copy after NO_TIME_GIVE_UP misses (spec §7, CL-0126).
    no_time_google: list[str] = field(default_factory=list)
    error: str | None = None   # fatal error (else None)

# Read-WRITE scope (CL-0033): covers reading too, so the old .readonly scope is
# dropped. Single source of truth — google_auth.py imports this constant, so the
# two modules can never request different scopes (INV-5).
SCOPES = ['https://www.googleapis.com/auth/contacts']

class GoogleUnreachable(Exception):
    """A token refresh failed for a network or temporary reason (CL-0070).

    Distinct from a lost grant: the token is kept and the user is not sent to
    reconnect, because a temporary outage would otherwise invite a full re-auth.
    """


# §9: surfaced verbatim to the user, so the wording is part of the contract.
_UNREACHABLE_MESSAGE = "Couldn't reach Google. Check your connection and try again."

# Retries per People API call on 429, 5xx and a rate-limit 403 (CL-0070); a create
# skips the 5xx (_execute_create). The
# client library backs off rand() * 2**n seconds before retry n, so six retries
# average about a minute of waiting -- enough to outlast a per-minute write
# quota, which the one-time bulk create of every local-only contact trips.
_API_RETRIES = 6


# ---------------------------------------------------------------------------
# Credential helpers
# ---------------------------------------------------------------------------

def has_credentials(config: dict) -> bool:
    """True when the app's OAuth client secret (``GOOGLE_CREDENTIALS_FILE``) is
    present. This is not the user's login: that is the token file, which
    ``_load_credentials`` reads and ``revoke_credentials`` removes."""
    return os.path.isfile(config['GOOGLE_CREDENTIALS_FILE'])


def _token_has_write_scope(config: dict) -> bool:
    """True iff a token file exists AND its OWN recorded scopes include the write
    scope. Reads the token file's scopes via a throwaway probe with the scopes
    arg OMITTED — passing SCOPES would make ``creds.scopes`` echo the argument and
    ``has_scopes`` return True tautologically, masking a legacy read-only token
    (CL-0033 §3). A token file with no ``scopes`` key → probe.scopes is None →
    has_scopes False → treated as needing re-consent."""
    token_path = config['GOOGLE_TOKEN_FILE']
    if not os.path.isfile(token_path):
        return False
    from google.oauth2.credentials import Credentials
    try:
        probe = Credentials.from_authorized_user_file(token_path)
    except Exception:  # noqa: BLE001 -- any token file the library cannot load means "not connected"
        return False
    return bool(probe.has_scopes(SCOPES))


def needs_reconsent(config: dict) -> bool:
    """True when a token exists but lacks the write scope (a legacy read-only
    token, or one missing its scopes) — so the /sync page can prompt a reconnect
    rather than the plain first-time authorise. False when there is no token."""
    return os.path.isfile(config['GOOGLE_TOKEN_FILE']) and not _token_has_write_scope(config)


def is_authenticated(config: dict) -> bool:
    """True when Google can be synced with. Despite its name this is not a plain
    check: an expired token is refreshed over the network and token.json is
    rewritten. An outage counts as True."""
    try:
        creds = _load_credentials(config)
    except GoogleUnreachable:
        return True     # the grant is presumably fine, and a sync reports the outage
    return creds is not None and creds.valid


def _load_credentials(config: dict) -> Any:
    """Load and refresh stored OAuth credentials. Returns None if unavailable.

    Raises GoogleUnreachable when the refresh failed for a network or temporary
    reason. A refusal Google calls permanent (``invalid_grant``) returns None,
    because reconnecting is the fix there (CL-0070). So does any other failure
    of the refresh or of saving the refreshed token (a full disk, say), which
    is logged and reads to the caller as "not authenticated"."""
    token_path = config['GOOGLE_TOKEN_FILE']
    if not os.path.isfile(token_path):
        return None
    # A legacy token minted for the read-only scope can't authorise writes and
    # would 403; treat it as no token so the app shows the reconnect path.
    if not _token_has_write_scope(config):
        return None

    from google.oauth2.credentials import Credentials

    creds = Credentials.from_authorized_user_file(token_path, SCOPES)
    if creds.expired and creds.refresh_token:
        from google.auth.exceptions import RefreshError, TransportError
        from google.auth.transport.requests import Request

        try:
            creds.refresh(Request())
            _save_credentials(config, creds)
        except TransportError as exc:
            raise GoogleUnreachable('token refresh could not reach Google') from exc
        except RefreshError as exc:
            if getattr(exc, 'retryable', False):
                raise GoogleUnreachable('token refresh failed temporarily') from exc
            log.exception('Google refused the token refresh')
            return None
        except Exception:
            log.exception('Failed to refresh Google token')
            return None
    return creds if creds.valid else None


def _save_credentials(config: dict, creds: Any) -> None:
    from config import ensure_private_dir, write_private_text

    token_path = config['GOOGLE_TOKEN_FILE']
    ensure_private_dir(os.path.dirname(token_path))
    write_private_text(token_path, creds.to_json())


_REVOKE_URL = 'https://oauth2.googleapis.com/revoke'


def _stored_token_secret(token_path: str) -> str | None:
    """The refresh token (else the access token) in the token file, or None when
    the file is missing or unreadable. Read from the file, not through
    ``_load_credentials``, so a legacy read-only token or an expired one can be
    revoked too."""
    try:
        with open(token_path, encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    secret = data.get('refresh_token') or data.get('token') if isinstance(data, dict) else None
    return secret if isinstance(secret, str) and secret else None


def revoke_credentials(config: dict) -> bool:
    """Revoke the grant at Google, then delete the local token. False when Google
    did not confirm, so that the user can be told (CL-0349).

    Deleting the local file alone left the refresh token live at Google
    indefinitely, so any copy of token.json -- a backup, a synced home
    directory -- still granted full read-write contacts access after the user
    had "disconnected". DESIGN.md §6.2 and §9 both call this route a revoke.
    google-auth's Credentials has no revoke method, so the token is posted to
    Google's revoke endpoint.

    Revocation is best-effort: the local token is removed whether or not Google
    could be reached, because leaving it behind after the user asked to
    disconnect is the worse failure.
    """
    token_path = config['GOOGLE_TOKEN_FILE']
    secret = _stored_token_secret(token_path)
    revoked = True
    if secret is not None:
        try:
            request = urllib.request.Request(
                _REVOKE_URL, data=urllib.parse.urlencode({'token': secret}).encode(),
                headers={'Content-Type': 'application/x-www-form-urlencoded'})
            with urllib.request.urlopen(request, timeout=10):  # noqa: S310 -- constant https URL
                pass
        except (OSError, ValueError, http.client.HTTPException):
            # URLError and HTTPError are OSErrors; Google answers 400 for a
            # token it has already revoked. A malformed reply (for example from
            # a proxy) raises HTTPException, which is not an OSError.
            revoked = False
            log.warning(
                'Could not revoke the token at Google; removing the local copy '
                'anyway. The grant may still be listed in the Google account.',
                exc_info=True,
            )
    if os.path.isfile(token_path):
        os.remove(token_path)
    return revoked


# ---------------------------------------------------------------------------
# Contact sync
# ---------------------------------------------------------------------------

def _api_error_parts(exc: Exception) -> tuple[int | None, str]:
    """HTTP status and body text of a People API error, read by duck-typing so
    googleapiclient need not be imported at module load. Status is None when
    ``exc`` carries none; the body is "" when it carries none."""
    status = getattr(getattr(exc, 'resp', None), 'status', None)
    if status is None:
        status = getattr(exc, 'status_code', None)
    content = getattr(exc, 'content', b'') or b''
    if isinstance(content, bytes):
        content = content.decode('utf-8', 'replace')
    return status, content


def _is_expired_sync_token(exc: Exception) -> bool:
    """True if ``exc`` is the People API's expired-sync-token error.

    The People API returns HTTP 400 with the machine-readable reason
    ``EXPIRED_SYNC_TOKEN`` when a stored delta token is too old. Matching on the
    status + reason (not a substring of the human message) keeps self-healing
    working even if Google rewords the message (CL-0009).
    """
    status, content = _api_error_parts(exc)
    return status == 400 and 'EXPIRED_SYNC_TOKEN' in content


SYNC_RUNNING_MESSAGE = 'A sync is already running. Wait for it to finish.'

_sync_lock = threading.Lock()


@contextlib.contextmanager
def sync_held_off() -> Iterator[bool]:
    """Let no sync start meanwhile. Yields False when one is already running."""
    held = _sync_lock.acquire(blocking=False)
    try:
        yield held
    finally:
        if held:
            _sync_lock.release()


def sync_contacts(config: dict, db: sqlite3.Connection, region: str) -> SyncResult:
    """Bidirectional Google Contacts sync (CL-0033): pull changed Google contacts,
    then push local creates + edits back. Returns a SyncResult. Refused while
    another sync runs, which would create the same contacts twice (CL-0171)."""
    if not _sync_lock.acquire(blocking=False):
        return SyncResult(error=SYNC_RUNNING_MESSAGE)
    try:
        return _sync_contacts(config, db, region)
    finally:
        _sync_lock.release()


def _sync_contacts(config: dict, db: sqlite3.Connection, region: str) -> SyncResult:
    try:
        creds = _load_credentials(config)
    except GoogleUnreachable:
        log.warning('Google sync could not refresh the token', exc_info=True)
        return SyncResult(error=_UNREACHABLE_MESSAGE)
    if not creds:
        return SyncResult(error='Not authenticated with Google.')

    from googleapiclient.discovery import build

    service = build('people', 'v1', credentials=creds, cache_discovery=False)

    result = SyncResult()

    # --- Step 0: snapshot BEFORE the pull writes or Step 3 advances the baseline.
    # prev_sync is captured now because Step 3 overwrites last_synced_at; the dirty
    # sets are computed once here and never recomputed after that advance.
    # BEGIN IMMEDIATE waits for any edit still being saved, so every edit stamped
    # before `started` is in the snapshot; Step 3 marks the later ones (CL-0124).
    db.execute('BEGIN IMMEDIATE')
    started: str = db.execute(
        "SELECT strftime('%Y-%m-%dT%H:%M:%SZ', 'now')").fetchone()[0]
    row = db.execute(
        'SELECT sync_token, last_synced_at FROM sync_state WHERE id = 1'
    ).fetchone()
    sync_token: str | None = row['sync_token'] if row else None
    prev_sync: str | None = row['last_synced_at'] if row else None
    dirty_linked = models.get_dirty_linked(db, prev_sync)
    dirty_google_ids = frozenset(
        r['google_id'] for r in dirty_linked if r['google_id']
    )
    # resourceName -> contact id
    held: dict[str, int] = {
        r['google_id']: r['id'] for r in db.execute(
            'SELECT google_id, id FROM contacts WHERE google_id IS NOT NULL')}
    linked_before = frozenset(held)
    here_before = frozenset(held.values())
    local_only = models.get_local_only_ids(db)
    echoes = models.get_push_echoes(db)
    db.commit()

    log.info('Starting Google Contacts sync')

    # Gone here now means deleted here, whether during this sync (CL-0173) or
    # since this app last wrote the contact to Google (CL-0295).
    not_added = linked_before.union(echoes)

    # --- Step 1: pull. Pages are committed one at a time (a later API error keeps
    # the earlier pages), each contact in its own savepoint, and photos are
    # fetched only after their page commits.
    synced = 0
    listed: set[str] = set()    # every resourceName this pull returned
    gone: set[str] = set()      # those it marked deleted
    next_page_token: str | None = None
    new_sync_token: str | None = None

    while True:
        kwargs: dict = {
            'resourceName': 'people/me',
            'pageSize': 1000,
            'personFields': _PULL_FIELDS,
            'requestSyncToken': True,
        }
        if sync_token:
            kwargs['syncToken'] = sync_token
        if next_page_token:
            kwargs['pageToken'] = next_page_token

        try:
            results = service.people().connections().list(**kwargs).execute(
                num_retries=_API_RETRIES)
        except Exception as exc:
            if sync_token and synced == 0 and _is_expired_sync_token(exc):
                # Expired sync token: restart a clean full resync from page 1.
                # Drop the page cursor too, or the retry would reuse a stale
                # pageToken from the delta attempt. The People API validates the
                # token on the first request, so it fails before any page of
                # this run has been imported; `synced == 0` checks that in code,
                # so the restart can never discard an imported page.
                sync_token = None
                next_page_token = None
                # Clear the TOKEN only, never the sync_state row. last_synced_at
                # is the dirty-set baseline (spec §5 Step 3): if the restarted
                # full pull fails on a later page, Step 3 never runs, and a
                # NULL baseline would make the next sync's dirty set empty, so
                # Google's copy would overwrite every local edit unpushed.
                db.execute('UPDATE sync_state SET sync_token = NULL WHERE id = 1')
                db.commit()
                continue
            # Log the detail server-side; don't surface raw API error text
            # (which can include request URLs / error JSON) to the user. Return
            # what was already committed rather than 0 (CL-0020).
            log.exception('Google Contacts sync failed')
            result.pulled = synced
            result.error = 'A Google API error occurred. Check the logs for details.'
            return result

        # Photos are fetched after the page commits (CL-0070): a download inside
        # the page's transaction held SQLite's write lock across the network.
        photo_jobs: list[tuple[int, dict]] = []
        page_gone: set[str] = set()
        # Look again for edits saved since Step 0, holding the write lock so that
        # none lands before this page commits (CL-0322).
        db.execute('BEGIN IMMEDIATE')
        dirty_google_ids |= _link_lost_creates(
            db, results.get('connections', []), region, started)
        for old, new in _listed_renames(results.get('connections', [])):
            models.rename_trashed(db, old, new)
            if _relink_renamed(db, old, new, here_before):
                if old in held:
                    held[new] = held[old]
                if old in dirty_google_ids:
                    dirty_google_ids |= {new}
            elif old in not_added and old not in gone:
                not_added |= {new}      # deleted here by the user, not by this pull
        not_added |= models.get_trashed_google_ids(db)
        edited = dirty_google_ids | models.get_edited_google_ids(db, started)
        for person in results.get('connections', []):
            if google_id := person.get('resourceName'):
                metadata = person.get('metadata', {})
                # Google can rename a contact; one it renamed is not missing.
                listed.update([google_id], metadata.get('previousResourceNames', []))
                if metadata.get('deleted'):
                    page_gone.add(google_id)
            # Isolate each contact in its own SAVEPOINT: a malformed record must
            # not abort the run, nor leave a half-applied upsert behind (the
            # upsert does UPDATE + DELETE custom_fields + INSERT, which has to be
            # all-or-nothing or the contact silently loses its custom fields).
            # NOTE: the SAVEPOINT/ROLLBACK isolation relies on Python 3.12+
            # sqlite3 transaction semantics (see DESIGN.md §3); on legacy
            # (<=3.11) sqlite3 a SAVEPOINT in autocommit can weaken the rollback.
            try:
                db.execute('SAVEPOINT person')
                imported = _upsert_person(
                    db, person, region, started, edited, not_added)
                if person.get('resourceName') in edited - dirty_google_ids:
                    # Not pushed this time, so a Google change made since the
                    # sync began still counts next time.
                    models.mark_linked_pending(db, person['resourceName'], started)
                db.execute('RELEASE SAVEPOINT person')
            except Exception:
                db.execute('ROLLBACK TO SAVEPOINT person')
                db.execute('RELEASE SAVEPOINT person')
                log.exception('Skipping a contact that failed to import')
                result.not_imported += 1
            else:
                if imported is not None:
                    synced += 1
                    photo_jobs.append((imported, person))

        # Commit each page before fetching the next, so a transient API error on
        # a later page can't discard contacts already imported. Safe because the
        # upsert is idempotent on google_id — a re-run re-applies cleanly (CL-0020).
        db.commit()

        gone |= page_gone
        result.deleted += _settle_deleted(db, held, page_gone)
        for contact_id, person in photo_jobs:
            try:
                _store_person_photo(config, db, contact_id, person)
            except Exception:
                db.rollback()
                log.exception('Skipping the photo for contact %s', contact_id)

        next_page_token = results.get('nextPageToken')
        # Never let a None on a later page clobber a token seen earlier.
        new_sync_token = results.get('nextSyncToken') or new_sync_token

        if not next_page_token:
            break

    result.pulled = synced

    # A deletion Google did not list (CL-0320). Before the push, which creates
    # an edited contact again once it is unlinked here (INV-9).
    unlisted = _unlisted_contacts(
        linked_before, listed, frozenset(echoes), models.get_google_seen(db),
        full_list=sync_token is None,
        echoes_settled=_is_before(prev_sync, started, _GOOGLE_LAG))
    missing, unanswered = _settle_unlisted(
        service, config, db, region, unlisted, here_before, dirty_google_ids, started)
    result.deleted += _settle_deleted(db, held, missing)
    gone |= missing

    # --- Step 2: push local changes back to Google (per-contact commits inside).
    _push_local_changes(service, db, region, dirty_linked, local_only, started, result)

    # --- Step 3: finalise. The pull has committed, so its sync token is saved
    # whatever the push did, unless a contact failed to import: Google would not
    # list that one again until it changes (CL-0337). last_synced_at is the
    # dirty-set baseline, and it always advances: an edit Step 2 left unpushed is
    # marked in sync_pending with the baseline it dates from, so the next sync still sees it (spec
    # 2026-07-02-two-way-google-sync.md, partial run; CL-0121). Holding the
    # shared baseline instead kept every contact pushed this run dirty too.
    db.execute(
        """INSERT INTO sync_state (id, sync_token, last_synced_at)
           VALUES (1, ?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
           ON CONFLICT(id) DO UPDATE SET
               sync_token = COALESCE(excluded.sync_token, sync_state.sync_token),
               last_synced_at = excluded.last_synced_at""",
        [None if result.not_imported else new_sync_token],
    )
    # An edit saved after Step 0 is in no snapshot, and Step 2 may have pushed
    # its contact as it was before the edit: mark it pending (CL-0124).
    models.mark_edited_during_sync(db, started)
    # Only now: a pull that failed part-way returns the same echoes again.
    models.clear_push_echoes(
        db, [echoes[google_id] for google_id in echoes.keys() & (listed | gone)])
    models.record_google_seen(db, listed - gone)
    for google_id in unanswered - echoes.keys():
        models.record_push_echo(db, google_id)  # so the next sync asks again
    db.commit()
    log.info('Sync complete: pulled=%d deleted=%d created=%d updated=%d',
             result.pulled, result.deleted, result.created, result.updated)
    return result


# How long a write may take to reach Google's lists: "several minutes", it says.
_GOOGLE_LAG = datetime.timedelta(minutes=10)


def _is_before(earlier: str | None, now: str, gap: datetime.timedelta) -> bool:
    """True when `earlier` is at least `gap` before `now`. False without a time."""
    then, current = _parse_dt(earlier), _parse_dt(now)
    return then is not None and current is not None and current - then >= gap


def _unlisted_contacts(
    linked: frozenset[str], listed: set[str], echoes: frozenset[str], seen: set[str],
    *, full_list: bool, echoes_settled: bool,
) -> set[str]:
    """The linked contacts a finished pull should have listed and did not.

    A full list should hold every contact this Google account is known to have:
    one it listed before (`seen`) or this app wrote there (`echoes`). A list of
    changes should hold the echoes, but can leave out a contact both added and
    deleted since the last one. Echoes wait until Google has had time to list them."""
    if not full_list:
        return set(linked & echoes) - listed if echoes_settled else set()
    if linked and not linked & listed:
        # Probably another account's sign-in, put in place by hand.
        log.warning('Google listed none of the %d linked contacts; '
                    'not looking for deleted ones', len(linked))
        return set()
    known = linked & (seen | echoes)
    return set(known) - listed - (frozenset() if echoes_settled else echoes)


def _listed_renames(people: list[dict]) -> list[tuple[str, str]]:
    """(old, new) resourceName pairs. Google gives the old names in a list of
    changes only, not in a full list."""
    return [(old, person['resourceName']) for person in people if person.get('resourceName')
            for old in person.get('metadata', {}).get('previousResourceNames', [])]


def _relink_renamed(
    db: sqlite3.Connection, old: str, new: str, here_before: frozenset[int],
) -> bool:
    """Google renamed a contact: link the one here to its new name, so its tags
    and favourite mark stay (CL-0323). Drops a second copy this sync added under
    that name. Nothing moves when the contact there was here before the sync
    (`here_before`, contact ids), was edited since, or came back from the trash
    since, which leaves it pending. Caller commits."""
    if not db.execute('SELECT 1 FROM contacts WHERE google_id = ?', [old]).fetchone():
        return False
    there = db.execute('SELECT id FROM contacts WHERE google_id = ?', [new]).fetchone()
    if there:
        if (there['id'] in here_before or models.get_edited_at(db, there['id'])
                or db.execute('SELECT 1 FROM sync_pending WHERE contact_id = ?',
                              [there['id']]).fetchone()):
            return False
        db.execute('DELETE FROM contacts WHERE id = ?', [there['id']])
    db.execute('UPDATE contacts SET google_id = ? WHERE google_id = ?', [new, old])
    return True


def _follow_unlisted_rename(
    db: sqlite3.Connection, region: str, old: str, person: dict,
    here_before: frozenset[int], edited: frozenset[str], started: str,
) -> sqlite3.Row | None:
    """Relink a contact Google answered for under another name, and import that
    answer unless the contact was edited here. Returns the id and photo type of
    the copy that was dropped, if any. Caller commits."""
    new = person['resourceName']
    copy = db.execute(
        'SELECT c.id, p.ext FROM contacts c LEFT JOIN contact_photos p '
        'ON p.contact_id = c.id WHERE c.google_id = ?', [new]).fetchone()
    if not _relink_renamed(db, old, new, here_before):
        return None
    if old not in edited:
        _upsert_person(db, person, region, started)
    return copy


def _settle_unlisted(
    service: Any, config: dict, db: sqlite3.Connection, region: str, google_ids: set[str],
    here_before: frozenset[int], edited: frozenset[str], started: str,
) -> tuple[set[str], set[str]]:
    """Ask Google for each contact by name, and treat a "not found" as a delete
    tombstone. An answer under another name means Google renamed it. Any other
    answer changes nothing. One edited here since `started` counts as edited
    too. Returns the ones gone, and those left unanswered."""
    gone: set[str] = set()
    unanswered: set[str] = set()
    people: dict[str, dict] = {}    # Google's answers, by the name asked for
    for chunk in itertools.batched(sorted(google_ids), _BATCH_SIZE):
        try:
            missing = _run_batch(
                list(chunk), lambda ids: _read_live(service, ids, people),
                lambda _i, google_id: google_id)
        except Exception:
            log.exception('Could not ask Google which contacts are gone')
            unanswered.update(chunk)
            continue
        for google_id, exc in missing:
            if _api_error_parts(exc)[0] != 404:
                log.warning('Google did not say whether a contact is gone', exc_info=exc)
                unanswered.add(google_id)
                continue
            try:
                db.execute('BEGIN IMMEDIATE')   # no edit lands between check and delete
                _upsert_person(
                    db, {'resourceName': google_id, 'metadata': {'deleted': True}}, region,
                    started, edited | models.get_edited_google_ids(db, started))
                db.commit()
            except Exception:
                db.rollback()
                log.exception('Could not delete a contact that is gone from Google')
                unanswered.add(google_id)
            else:
                gone.add(google_id)
    for google_id, person in people.items():
        if person['resourceName'] == google_id:
            continue
        try:
            db.execute('BEGIN IMMEDIATE')
            copy = _follow_unlisted_rename(
                db, region, google_id, person, here_before,
                edited | models.get_edited_google_ids(db, started), started)
            db.commit()
        except Exception:
            db.rollback()
            log.exception('Could not follow a contact that Google renamed')
            unanswered.add(google_id)
        else:
            if copy:
                with photos.change_lock:
                    photos.discard_photo(config, copy['id'], copy['ext'])
    return gone, unanswered


def _settle_deleted(
    db: sqlite3.Connection, held: dict[str, int], google_ids: set[str],
) -> int:
    """How many of these contacts really went to the trash here. An edited one was
    only unlinked."""
    return sum(models.get_contact(db, held[google_id]) is None
               for google_id in google_ids & held.keys())


# ---------------------------------------------------------------------------
# Push phase (local -> Google)
# ---------------------------------------------------------------------------

# The fields the app imports and pushes. updatePersonFields never lists anything
# outside this set, so Google-side data we don't manage is untouched (INV-2).
_MANAGED_FIELDS = (
    'names,emailAddresses,phoneNumbers,biographies,birthdays,addresses,organizations'
)

# The pull reads the managed fields plus photos, which it downloads but never
# pushes (photos spec), and the metadata that marks a deletion (CL-0320). Google
# wants a sync token used with the fields it was issued for, so a change here
# needs a migration that clears the token, as 016 does.
_PULL_FIELDS = f'{_MANAGED_FIELDS},photos,metadata'

# The push reads Google's live copy with its metadata: the edit time that decides
# a conflict, and the contact source every update must send back (CL-0318).
_LIVE_FIELDS = f'{_MANAGED_FIELDS},metadata'


def _parse_dt(value: str | None) -> datetime.datetime | None:
    """Parse an app timestamp ('...Z', second precision) or a Google RFC3339
    updateTime (fractional seconds / offset) into a UTC-aware datetime. Comparing
    parsed datetimes — not strings — avoids mis-ordering ...123456Z vs ...00Z."""
    if not value:
        return None
    text = value.strip()
    if text.endswith('Z'):
        text = text[:-1] + '+00:00'
    try:
        dt = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.UTC)
    return dt.astimezone(datetime.UTC)


def _contact_update_time(person: dict) -> datetime.datetime | None:
    """Google's last-edit time for a contact — the CONTACT-source updateTime, which
    needs `metadata` among the personFields read (_LIVE_FIELDS). None if absent."""
    for src in person.get('metadata', {}).get('sources', []):
        if src.get('type') == 'CONTACT' and src.get('updateTime'):
            return _parse_dt(src['updateTime'])
    return None


def _live_entries(person: dict, field_name: str) -> list[dict]:
    """The entries of Google's live copy that an update starts from. The copy also
    lists what the person's own Google profile says. An update may hold only one
    name, birthday and note, and Google refuses it when the profile's come too, so
    those are left out (CL-0333). In the other fields Google ignores them."""
    entries = person.get(field_name) or []
    if field_name not in ('names', 'birthdays', 'biographies'):
        return entries
    return [e for e in entries if _is_contacts_own(e)]


def _is_contacts_own(entry: dict) -> bool:
    """Not one from the person's own Google profile."""
    return entry.get('metadata', {}).get('source', {}).get('type', 'CONTACT') == 'CONTACT'


def _merge_primary(existing: list | None, value: str | dict, key: str) -> list:
    """Set the value of the FIRST entry (index 0) in place, preserving its other
    keys and every later entry — the multi-value-preservation guard (INV-2). If
    the list is empty, create one entry. For the fields the app holds one value of,
    which it imports from index 0; emails and phones go through _merge_values."""
    entries = [dict(e) for e in (existing or [])]
    if entries:
        entries[0][key] = value
    else:
        entries = [{key: value}]
    return entries


_NAME_PARTS = frozenset(
    {'givenName', 'middleName', 'familyName', 'honorificPrefix', 'honorificSuffix'})

# Google's name for each kind of value a contact here can have several of.
_VALUE_FIELDS = {'email': 'emailAddresses', 'phone': 'phoneNumbers'}


def _value_key(kind: str, value: str, region: str) -> str:
    """The same for two emails, or two phones, that are one, however each side
    writes it (several values spec §4.7)."""
    return models.value_key(
        kind, phoneutil.format_phone(value, region) if kind == 'phone' else value, region)


def _same_values(kind: str, value: str, others: Mapping[int, str], region: str) -> list[int]:
    """Which of `others`, values by place, are `value`. For a phone with none, those
    with the same digits but for the country code: Google keeps the spelling
    0825550101, which has another key once the phone region here has changed."""
    key = _value_key(kind, value, region)
    same = [i for i, other in others.items() if _value_key(kind, other, region) == key]
    if same or kind != 'phone':
        return same
    digits = phoneutil.national_digits(value)
    return [i for i, other in others.items()
            if digits and ('+' in value) != ('+' in other)
            and phoneutil.national_digits(other) == digits]


def _merge_values(
    kind: str, values: models.LabelledValues, live: list[dict], replaced: Collection[str],
    region: str,
) -> list[dict]:
    """Google's list of emails or phones with the ones here worked in (several
    values spec §4.7). `replaced` holds those the user replaced or removed here.
    Any other entry stays, for it was added at Google (INV-2). An entry keeps its
    other keys, and its label when there is none here: that may only mean this app
    never read it."""
    entries = [dict(entry) for entry in live]
    unused = {i: entry.get('value') or '' for i, entry in enumerate(entries)}
    unmatched: list[tuple[str, str]] = []
    for value, label in values:
        found = next(iter(_same_values(kind, value, unused, region)), None)
        if found is None:
            unmatched.append((value, label))
            continue
        del unused[found]       # Google's own spelling of the value stays
        if label:
            entries[found]['type'] = label
    gone = {i for value in replaced for i in _same_values(kind, value, unused, region)}
    # Only now, so that no value takes the entry of another one that is there.
    added: list[dict] = []
    for value, label in unmatched:
        new = {'value': value, 'type': label} if label else {'value': value}
        # Google ignores a change to an entry from the person's own profile.
        found = next((i for i in sorted(gone) if _is_contacts_own(entries[i])), None)
        if found is None:
            added.append(new)
        else:
            gone.remove(found)
            entries[found].update(new)
    return [entry for i, entry in enumerate(entries) if i not in gone] + added


def _notes_cleared_here(db: sqlite3.Connection, contact_id: int, google_notes: str) -> bool:
    """True when the notes on Google are ones the user has replaced or removed here
    since Google's copy last came in (§6.1, CL-0328)."""
    return any(
        field == 'notes'
        and models.unix_lines(value).strip() == models.unix_lines(google_notes).strip()
        for field, value in models.get_replaced_values(db, contact_id))


def _mark_at_google(
    db: sqlite3.Connection, contact_id: int, person: dict, region: str
) -> None:
    """Mark each extra email and phone that `person`, Google's copy, holds: once it
    has been there, its absence means it was removed there. Caller commits."""
    held = {kind: {i: entry.get('value') or ''
                   for i, entry in enumerate(person.get(field_name) or [])}
            for kind, field_name in _VALUE_FIELDS.items()}
    db.executemany(
        'UPDATE contact_extras SET at_google = 1 WHERE id = ?',
        [(row['id'],) for row in models.get_extras(db, contact_id)
         if _same_values(row['kind'], row['value'], held[row['kind']], region)])


def _birthday_to_google_date(value: str) -> dict | None:
    """'YYYY-MM-DD' or 'MM-DD' -> a People API date {year?, month, day}. None for
    anything else, and for a day that does not exist: Google would refuse it."""
    match = models._BIRTHDAY_RE.match((value or '').strip())
    if not match:
        return None
    year, month, day = match.group(1), int(match.group(2)), int(match.group(3))
    try:
        datetime.date(int(year) if year else 2000, month, day)  # 2000 has a 29 February
    except ValueError:
        return None
    date = {'month': month, 'day': day}
    if year:
        date['year'] = int(year)
    return date


def _person_body_for_push(
    db: sqlite3.Connection, contact: sqlite3.Row, region: str, existing: dict | None = None,
) -> tuple[dict, list[str]]:
    """Build a People API person body + the list of personFields being written,
    from a local contact. `existing` is the live Google person (update, to preserve
    what this app does not manage) or None (create). Only managed fields are ever
    written."""
    existing = existing or {}
    body: dict = {}
    fields: list[str] = []

    # names is NOT clearable: the contact form rejects a blank name, so the
    # empty case cannot arise and an empty local name would mean a bug, not a
    # user clear (§6.1).
    if contact['name']:
        names = _live_entries(existing, 'names')
        if names and names[0].get('displayName') != contact['name']:
            # Renamed here. The old first name and surname sent beside the new name
            # could win over it, and the next pull would bring the old name back.
            # Google works them out from a whole name, as for a new contact.
            names = [{k: v for k, v in names[0].items() if k not in _NAME_PARTS}, *names[1:]]
        body['names'] = _merge_primary(names, contact['name'], 'unstructuredName')
        fields.append('names')

    for kind, field_name in _VALUE_FIELDS.items():
        values = models.contact_values(db, contact['id'], kind)
        # One removed and typed in again is not removed.
        here = {_value_key(kind, value, region) for value, _ in values}
        replaced = [value for of, value in models.get_replaced_values(db, contact['id'])
                    if of == kind and _value_key(kind, value, region) not in here]
        live = existing.get(field_name) or []
        entries = _merge_values(kind, values, live, replaced, region)
        if entries != live:
            body[field_name] = entries
            fields.append(field_name)

    # Empty notes that the user cleared remove Google's entry 0. Leaving the field
    # out let Google keep the old value and put it back (§6.1, INV-8, CL-0064).
    notes = _live_entries(existing, 'biographies')
    if contact['notes']:
        body['biographies'] = _merge_primary(notes, contact['notes'], 'value')
        fields.append('biographies')
    elif notes and _notes_cleared_here(db, contact['id'], notes[0].get('value') or ''):
        body['biographies'] = notes[1:]
        fields.append('biographies')

    cf = {r['field_name'].lower(): r['field_value']
          for r in models.get_custom_fields(db, contact['id'])}
    date = _birthday_to_google_date(cf['birthday']) if cf.get('birthday') else None
    if date:
        # Via _merge_primary like every managed field, so a second birthday
        # entry, or a `text` field beside the date on entry 0, survives (INV-2).
        body['birthdays'] = _merge_primary(
            _live_entries(existing, 'birthdays'), date, 'date')
        fields.append('birthdays')
    if cf.get('address'):
        body['addresses'] = _merge_primary(
            existing.get('addresses'), cf['address'], 'formattedValue')
        fields.append('addresses')
    # organizations only from the explicit custom field; a type=company contact's
    # org name already lives in `name`->`names`, so don't duplicate it (§6).
    if cf.get('organization'):
        body['organizations'] = _merge_primary(
            existing.get('organizations'), cf['organization'], 'name')
        fields.append('organizations')

    return body, fields


def _apply_google_to_local(
    db: sqlite3.Connection, person: dict, region: str, started: str
) -> None:
    """Overwrite the local row with Google's copy (a Google-wins conflict). Reuses
    the pull's upsert, so it writes updated_at, never edited_at (INV-1)."""
    db.execute('SAVEPOINT applygoogle')
    try:
        _upsert_person(db, person, region, started)
        db.execute('RELEASE SAVEPOINT applygoogle')
    except Exception:
        db.execute('ROLLBACK TO SAVEPOINT applygoogle')
        db.execute('RELEASE SAVEPOINT applygoogle')
        raise


# §9: surfaced verbatim to the user, so the wording is part of the contract.
_SCOPE_DENIED_MESSAGE = 'Google needs the write permission — reconnect.'
# The People API's machine-readable reasons for a token lacking the scope.
_SCOPE_DENIED_REASONS = ('insufficientPermissions', 'ACCESS_TOKEN_SCOPE_INSUFFICIENT')


def _is_write_scope_denied(exc: Exception) -> bool:
    """True for a People API 403 whose reason is a missing scope.

    A token that has lost the write scope fails the same way on every contact,
    so without this the whole push reported as N per-contact skips with no clue
    that reconnecting is the fix.

    Only Google's scope reasons count (CL-0117). Any other 403 -- a rate limit,
    a daily quota, a read refused for one contact -- takes the per-contact
    path, since reconnecting would not fix it.
    """
    status, content = _api_error_parts(exc)
    return status == 403 and any(
        reason in content for reason in _SCOPE_DENIED_REASONS)


# Syncs a pending contact may go without a Google updateTime before Google's
# copy wins (spec §7, CL-0126). Settled by the user 2026-11-08.
NO_TIME_GIVE_UP = 3


# The most contacts Google takes in one batch read, create or update.
_BATCH_SIZE = 200

# Google refused the request itself, so it wrote nothing and one bad contact may
# be the reason: worth sending again without it. Not 429 or a 403 for a used-up
# limit, which would refuse every smaller batch too, nor 5xx, which may have
# been carried out.
_BATCH_REFUSED = (400, 403, 404, 409, 413)

_RPC_NOT_FOUND = 5      # google.rpc.Code.NOT_FOUND
# google.rpc.Code values that say the contact was not created: INVALID_ARGUMENT,
# NOT_FOUND, ALREADY_EXISTS, PERMISSION_DENIED, RESOURCE_EXHAUSTED,
# FAILED_PRECONDITION, OUT_OF_RANGE, UNAUTHENTICATED.
_RPC_REFUSED = (3, _RPC_NOT_FOUND, 6, 7, 8, 9, 11, 16)


def _is_limit_reached(exc: Exception) -> bool:
    """True when Google refused a call because a rate limit or quota is used up."""
    status, content = _api_error_parts(exc)
    return status == 429 or (
        status == 403 and ('LimitExceeded' in content or 'quotaExceeded' in content))


def _execute_create(request: Any) -> dict:
    """Run a batch create, repeating it only when Google surely did not do it.

    The client library's own retry also repeats after a 5xx or a lost
    connection. Google may have created the contacts by then, and has no key to
    recognise a repeat by, so each retry could add the whole batch again."""
    for attempt in range(1, _API_RETRIES + 1):
        try:
            return request.execute(num_retries=0)
        except Exception as exc:
            if not _is_limit_reached(exc):
                raise
            time.sleep(random.random() * 2 ** attempt)
    return request.execute(num_retries=0)


class _ContactRefused(Exception):
    """Google's answer for one contact of a batch, when it is not a success.
    _api_error_parts reads status_code."""

    def __init__(self, status: Mapping[str, Any], http_status: int | None = None) -> None:
        super().__init__(status.get('message') or 'Google gave no usable answer')
        self.status_code = 404 if status.get('code') == _RPC_NOT_FOUND else http_status
        self.rpc_code = status.get('code')


def _batch_contact_errors(exc: Exception) -> dict[str, dict]:
    """The contacts a refused batch names as the reason, or {} when it names none.
    Keyed as Google keys them: a create by its index, an update by resourceName."""
    try:
        details = json.loads(_api_error_parts(exc)[1])['error']['details']
        return {key: status for d in details
                for key, status in d.get('contactErrors', {}).items()}
    except (ValueError, KeyError, TypeError, AttributeError):
        return {}


def _run_batch[T](
    items: list[T], send: Callable[[list[T]], list[tuple[T, Exception]]],
    key: Callable[[int, T], str],
) -> list[tuple[T, Exception]]:
    """Send one batch and return the items that failed, each with its reason.

    `send` makes the call, saves each success at once, and returns the items
    Google answered with a failure. Google refuses a whole batch for one bad
    contact, so a refused batch goes again without the contacts it names, or in
    halves when it names none. `key` gives an item's name in those errors.
    A lost write scope is raised: it fails the same way for every contact."""
    try:
        return send(items)
    except Exception as exc:
        if _is_write_scope_denied(exc):
            raise
        if _api_error_parts(exc)[0] not in _BATCH_REFUSED or _is_limit_reached(exc):
            return [(item, exc) for item in items]
        errors = _batch_contact_errors(exc)
        refused: list[tuple[T, Exception]] = []
        rest: list[T] = []
        for i, item in enumerate(items):
            status = errors.get(key(i, item))
            if status is None:
                rest.append(item)
            else:
                refused.append((item, _ContactRefused(status)))
        if not refused and len(items) == 1:
            return [(items[0], exc)]
    if refused:
        return refused + (_run_batch(rest, send, key) if rest else [])
    half = len(items) // 2
    return _run_batch(items[:half], send, key) + _run_batch(items[half:], send, key)


def _answered_person(answer: Mapping[str, Any] | None) -> dict:
    """The person in one contact's batch answer (a PersonResponse). Raises
    _ContactRefused when there is none."""
    answer = answer or {}
    person = answer.get('person') or {}
    if not person.get('resourceName'):
        raise _ContactRefused(answer.get('status') or {}, answer.get('httpStatusCode'))
    return person


# What identifies a created contact in Google's answer, the strictest first: all
# that was sent, then less, for an answer in which Google reworded something.
_CREATED_KEYS: tuple[tuple[tuple[str, str], ...], ...] = (
    (('names', 'unstructuredName'), ('emailAddresses', 'value'), ('phoneNumbers', 'value'),
     ('biographies', 'value'), ('birthdays', 'date'), ('addresses', 'formattedValue'),
     ('organizations', 'name')),
    (('names', 'unstructuredName'), ('emailAddresses', 'value'), ('phoneNumbers', 'value')),
    (('names', 'unstructuredName'),),
)


def _identity(person: dict, keys: tuple[tuple[str, str], ...]) -> list:
    """What `person` holds under `keys`. Several emails or phones are one sorted
    list, for Google may answer in another order. A single one is not in a list, as
    in the creates_sent rows of before there could be several."""
    found: list = []
    for field_name, key in keys:
        entries = person.get(field_name) or [{}]
        if field_name in _VALUE_FIELDS.values() and len(entries) > 1:
            found.append(sorted(entry.get(key) or '' for entry in entries))
        else:
            found.append(entries[0].get(key))
    return found


def _sent_identity(person: dict) -> str:
    """What to know a contact again by: the name, emails and phones, or all
    that is sent when it has neither email nor phone."""
    brief = _identity(person, _CREATED_KEYS[1])
    return json.dumps(brief if any(brief[1:]) else _identity(person, _CREATED_KEYS[0]))


def create_identity(db: sqlite3.Connection, contact_id: int) -> str:
    """_sent_identity of the person this contact would be created as."""
    contact = models.get_contact(db, contact_id)
    if contact is None:
        raise LookupError(f'no contact {contact_id}')
    return _sent_identity(_person_body_for_push(db, contact, stored_region(db))[0])


def _link_lost_creates(
    db: sqlite3.Connection, people: list[dict], region: str, started: str,
) -> set[str]:
    """Link the contacts Google created although its answer never arrived
    (CL-0314). Returns the resourceNames of those edited here since they were sent.
    They are marked pending from this sync's start: Google's copy is still what was
    sent, so only a later change there can beat the edit. Caller commits."""
    waiting: dict[str, list[sqlite3.Row]] = {}
    for row in models.get_creates_sent(db).values():
        waiting.setdefault(row['identity'], []).append(row)
    edited: set[str] = set()
    if not waiting:
        return edited
    for person in people:
        google_id = person.get('resourceName')
        rows = waiting.get(_sent_identity(person))
        if not google_id or not rows or db.execute(
                'SELECT 1 FROM contacts WHERE google_id = :id '
                'UNION ALL SELECT 1 FROM trash WHERE google_id = :id',
                {'id': google_id}).fetchone():
            continue
        contact_id, sent_at = rows[0]['contact_id'], rows[0]['sent_at']
        del rows[0]
        models.link_google_contact(db, contact_id, google_id, person.get('etag'))
        models.forget_creates_sent(db, [contact_id])
        if (models.get_edited_at(db, contact_id) or '') >= sent_at:
            models.mark_sync_pending(db, contact_id, started)
            _mark_at_google(db, contact_id, person, region)    # the pull defers it
            edited.add(google_id)
    return edited


def _match_created(bodies: list[dict], answers: list[dict]) -> list[dict | None]:
    """Google's answer for each body sent, in the order sent; None where unknown.

    Google does not document the order of its answers, and a wrong link would
    push later edits onto another contact. So answers are matched on what was
    sent (_CREATED_KEYS). Order settles only ties, and what is left at the end
    when the numbers agree."""
    matched: list[dict | None] = [None] * len(bodies)
    open_slots = list(range(len(bodies)))
    left = answers
    for keys in _CREATED_KEYS:
        sent = [_identity(body, keys) for body in bodies]
        unknown: list[dict] = []
        for answer in left:
            got = _identity(answer.get('person') or {}, keys)
            slot = next((i for i in open_slots if sent[i] == got), None)
            if slot is None:
                unknown.append(answer)
            else:
                matched[slot] = answer
                open_slots.remove(slot)
        left = unknown
    if len(left) == len(open_slots):
        for slot, answer in zip(open_slots, left, strict=True):
            matched[slot] = answer
    return matched


def _surely_refused(exc: Exception) -> bool:
    """True when Google answered that it did not create the contact. After a lost
    connection or a server error it may have."""
    status = _api_error_parts(exc)[0]
    return (getattr(exc, 'rpc_code', None) in _RPC_REFUSED
            or (status is not None and 400 <= status < 500 and status != 408))


def _push_creates(
    service: Any, db: sqlite3.Connection, region: str, contact_ids: list[int], started: str,
    result: SyncResult,
) -> None:
    """Create local-only contacts on Google, a batch at a time. One sent before
    without an answer waits until Google has had time to list it (CL-0314).
    Raises only when the write scope is gone."""
    unanswered = models.get_creates_sent(db)
    refused: set[int] = set()   # Google said it did not create these

    def send(items: list[tuple[int, dict]]) -> list[tuple[tuple[int, dict], Exception]]:
        ids = [contact_id for contact_id, _body in items]
        refused.difference_update(ids)      # a refused batch comes here again, split
        try:
            reply = _execute_create(service.people().batchCreateContacts(body={
                'contacts': [{'contactPerson': body} for _id, body in items],
                'readMask': _MANAGED_FIELDS,    # what _match_created compares
            }))
        except Exception as exc:
            if _surely_refused(exc):
                refused.update(ids)
            raise
        answers = _match_created([body for _id, body in items],
                                 reply.get('createdPeople', []))
        failed: list[tuple[tuple[int, dict], Exception]] = []
        for item, answer in zip(items, answers, strict=True):
            try:
                created = _answered_person(answer)
                models.link_google_contact(
                    db, item[0], created['resourceName'], created.get('etag'))
                _mark_at_google(db, item[0], item[1], region)
                models.record_push_echo(db, created['resourceName'])
                models.clear_sync_pending(db, item[0])  # an unlinked dirty contact
                models.forget_creates_sent(db, [item[0]])
                db.commit()  # persist the link at once so a re-run never re-creates
                result.created += 1
            except Exception as exc:  # noqa: BLE001 -- returned, and logged by the caller
                db.rollback()
                failed.append((item, exc))
        return failed

    for chunk in itertools.batched(contact_ids, _BATCH_SIZE):
        items: list[tuple[int, dict]] = []
        db.execute('BEGIN IMMEDIATE')   # no edit or delete until all are noted
        for contact_id in chunk:
            try:
                contact = models.get_contact(db, contact_id)
                if not contact or contact['google_id']:
                    continue    # deleted, or linked since the snapshot (CL-0171)
                sent = unanswered.get(contact_id)
                if sent and not _is_before(sent['sent_at'], started, _GOOGLE_LAG):
                    log.info('Contact %s waits: Google may have created it', contact_id)
                    result.skipped += 1
                    continue
                items.append((contact_id, _person_body_for_push(db, contact, region)[0]))
            except Exception:
                log.exception('Failed to prepare contact %s for Google', contact_id)
                result.skipped += 1
        models.record_creates_sent(
            db, {contact_id: _sent_identity(body) for contact_id, body in items})
        db.commit()
        if not items:
            continue
        try:
            for (contact_id, _body), exc in _run_batch(items, send, lambda i, _item: str(i)):
                log.error('Failed to create Google contact for %s', contact_id, exc_info=exc)
                result.skipped += 1
                if _surely_refused(exc):
                    refused.add(contact_id)
        finally:
            models.forget_creates_sent(db, refused)
            db.commit()


@dataclass
class _Update:
    """One linked contact's edit, ready to send."""
    row: sqlite3.Row            # its get_dirty_linked row
    body: dict
    fields: tuple[str, ...]     # the person fields the body writes
    after: dict                 # Google's copy once the update is accepted
    google_changed: bool        # Google's copy changed too, and lost


def _resolve_update(
    db: sqlite3.Connection, region: str, row: sqlite3.Row, person: dict, started: str,
    result: SyncResult,
) -> _Update | None:
    """Decide one edited contact against Google's live copy (§7). Returns the
    update to send, or None when there is nothing to send: the contact is
    settled, or marked pending for want of a Google time. The caller holds the
    write lock, so no edit lands between the reads and the writes, and commits."""
    contact_id = row['id']
    contact = models.get_contact(db, contact_id)
    if contact is None:
        return None     # deleted here during the push (CL-0173)
    if person['resourceName'] != row['google_id']:
        # Google renamed it. The next pull relinks it, and the edit goes after
        # that (CL-0349).
        result.skipped += 1
        models.mark_sync_pending(db, contact_id, row['since'])
        return None
    prev_dt = _parse_dt(row['since'])
    google_dt = _contact_update_time(person)
    if google_dt is None:
        # Can't prove our edit is newer -> don't push. Counted so a
        # systematic absence is visible, not a silent one-way sync.
        result.push_no_time += 1
        models.mark_sync_pending(db, contact_id, row['since'])
        if models.count_no_time_miss(db, contact_id) >= NO_TIME_GIVE_UP:
            # The pull skips a pending contact, so give Google the win
            # rather than freeze it both ways; the report names it so
            # the edit can be redone (spec §7, CL-0126). The mark goes last, with
            # any made for an extra Google lacks: without a time it cannot be
            # sent. It waits here until a later pull brings the contact in.
            _apply_google_to_local(db, person, region, started)
            models.clear_sync_pending(db, contact_id)
            result.no_time_google.append(contact['name'])
        return None
    local_dt = _parse_dt(models.get_edited_at(db, contact_id))
    # Whole seconds, as the baseline has: a push this app made in the
    # baseline's own second is not a newer Google change (CL-0124).
    google_changed = (prev_dt is None
                      or google_dt.replace(microsecond=0) > prev_dt)
    if google_changed and not (local_dt is not None and local_dt > google_dt):
        # Both changed and Google is newer-or-equal -> Google wins.
        # The old mark goes first: applying Google's copy makes a new one for an
        # extra still to send.
        models.clear_sync_pending(db, contact_id)
        _apply_google_to_local(db, person, region, started)
        result.conflicts_google += 1
        return None
    body, fields = _person_body_for_push(db, contact, region, person)
    after = person | body
    if not fields:
        _mark_at_google(db, contact_id, after, region)
        models.clear_sync_pending(db, contact_id)
        return None
    body['etag'] = person.get('etag')
    # Google refuses an update that does not name the contact's source (CL-0318).
    body['metadata'] = {'sources': [
        s for s in person['metadata']['sources'] if s.get('type') == 'CONTACT']}
    return _Update(row, body, tuple(fields), after, google_changed)


def _read_live(
    service: Any, google_ids: list[str], people: dict[str, dict],
) -> list[tuple[str, Exception]]:
    """Read one batch of Google's live copies into `people`, by resourceName.
    Returns the ones Google gave no copy of, each with its reason."""
    reply = service.people().getBatchGet(
        resourceNames=google_ids, personFields=_LIVE_FIELDS,
    ).execute(num_retries=_API_RETRIES)
    answers = {a.get('requestedResourceName'): a for a in reply.get('responses', [])}
    failed: list[tuple[str, Exception]] = []
    for google_id in google_ids:
        try:
            people[google_id] = _answered_person(answers.get(google_id))
        except _ContactRefused as exc:
            failed.append((google_id, exc))
    return failed


def _push_updates(
    service: Any, db: sqlite3.Connection, region: str, unsettled: dict[int, sqlite3.Row],
    started: str, result: SyncResult,
) -> None:
    """Push edits to linked contacts, a batch at a time. `unsettled` holds the
    get_dirty_linked rows by contact id, and each leaves it once dealt with.
    Raises only when the write scope is gone; what is left then needs marking
    pending."""
    people: dict[str, dict] = {}    # Google's live copies, by resourceName

    def read(rows: list[sqlite3.Row]) -> list[tuple[sqlite3.Row, Exception]]:
        by_google_id = {row['google_id']: row for row in rows}
        return [(by_google_id[google_id], exc) for google_id, exc
                in _read_live(service, list(by_google_id), people)]

    def write(updates: list[_Update]) -> list[tuple[_Update, Exception]]:
        reply = service.people().batchUpdateContacts(body={
            'contacts': {u.row['google_id']: u.body for u in updates},
            'updateMask': ','.join(updates[0].fields),
            'readMask': 'names',    # an empty mask would return no etag
        }).execute(num_retries=_API_RETRIES)
        answers = reply.get('updateResult', {})
        failed: list[tuple[_Update, Exception]] = []
        for update in updates:
            contact_id, google_id = update.row['id'], update.row['google_id']
            try:
                updated = _answered_person(answers.get(google_id))
                models.set_contact_etag(db, contact_id, updated.get('etag'))
                _mark_at_google(db, contact_id, update.after, region)
                models.record_push_echo(db, google_id)
                models.clear_sync_pending(db, contact_id)
                db.commit()
            except Exception as exc:  # noqa: BLE001 -- returned, and logged by give_up
                db.rollback()
                failed.append((update, exc))
                continue
            del unsettled[contact_id]
            if update.google_changed:
                result.conflicts_local += 1  # local edit beat a concurrent Google edit
            else:
                result.updated += 1
        return failed

    def give_up(row: sqlite3.Row, exc: Exception) -> None:
        contact_id = row['id']
        del unsettled[contact_id]
        if _api_error_parts(exc)[0] == 404:
            # Deleted on Google, and its tombstone was never seen (an expired
            # token's full re-sync lists live contacts only). Treat it as one
            # (INV-9): unlink, so the next sync re-creates it (CL-0125).
            log.info('Contact %s is gone from Google; unlinked', contact_id)
            db.execute('UPDATE contacts SET google_id = NULL, etag = NULL '
                       'WHERE id = ?', [contact_id])
            models.clear_sync_pending(db, contact_id)
        else:
            log.error('Failed to push contact %s', contact_id, exc_info=exc)
            result.skipped += 1
            models.mark_sync_pending(db, contact_id, row['since'])
        db.commit()

    for chunk in itertools.batched(list(unsettled.values()), _BATCH_SIZE):
        rows = [row for row in chunk if models.get_contact(db, row['id']) is not None]
        if not rows:
            continue
        for row, reason in _run_batch(rows, read, lambda _i, row: row['google_id']):
            give_up(row, reason)

        # One update call has one field list for all its contacts, and clears a
        # listed field a contact leaves out. So only contacts writing the same
        # fields share a call (INV-2, INV-8).
        groups: dict[tuple[str, ...], list[_Update]] = {}
        for row in rows:
            if row['id'] not in unsettled:
                continue
            try:
                db.execute('BEGIN IMMEDIATE')
                update = _resolve_update(
                    db, region, row, people.pop(row['google_id']), started, result)
                db.commit()
            except Exception as exc:  # noqa: BLE001 -- logged by give_up
                db.rollback()
                give_up(row, exc)
                continue
            if update is None:
                del unsettled[row['id']]
            else:
                groups.setdefault(update.fields, []).append(update)
        for group in groups.values():
            for unsent, reason in _run_batch(
                    group, write, lambda _i, u: u.row['google_id']):
                give_up(unsent.row, reason)


def _push_local_changes(
    service: Any, db: sqlite3.Connection, region: str,
    dirty_linked: list[sqlite3.Row], local_only: list[int], started: str,
    result: SyncResult,
) -> None:
    """Step 2: create local-only contacts on Google, and push locally-edited
    linked contacts with per-contact conflict resolution (§7). Contacts travel in
    batches (CL-0221), but each is saved here on its own, and one that fails is
    logged + skipped, never fatal.

    The one exception is a 403 on write (§9): a token that has lost the write
    scope fails identically on every contact, so reporting it as N per-contact
    skips tells the user nothing about the cause. It is recorded once on the
    result and the push stops.

    An edit to a linked contact left unpushed -- an update failed, Google gave
    no timestamp, or a scope refusal came before its turn -- is marked pending
    with the baseline it dates from (models.mark_sync_pending, CL-0121), so the
    next sync retries it and its pull leaves it alone. A reconciled contact's
    mark is cleared. Failed creates need no mark: local-only contacts are
    recomputed every sync."""

    # §5 Step 2: a dirty contact the pull just unlinked (a tombstone, INV-9) is
    # local-only now, so it is created rather than updated -- a get on its old
    # resourceName would fail.
    creates = list(local_only)
    unsettled: dict[int, sqlite3.Row] = {}
    for row in dirty_linked:
        current = db.execute(
            'SELECT google_id FROM contacts WHERE id = ?', [row['id']]).fetchone()
        if current is None:
            continue    # deleted here during the pull (CL-0173)
        if current['google_id'] is None:
            creates.append(row['id'])
        elif current['google_id'] != row['google_id']:
            # Renamed by Google (CL-0323): the next sync has the new name.
            models.mark_sync_pending(db, row['id'], row['since'])
            db.commit()
        else:
            unsettled[row['id']] = row

    try:
        _push_creates(service, db, region, creates, started, result)
        _push_updates(service, db, region, unsettled, started, result)
    except Exception as exc:
        if not _is_write_scope_denied(exc):
            raise
        db.rollback()
        result.error = _SCOPE_DENIED_MESSAGE
        log.error('Google refused the write (403); token lacks the write scope')
        for row in unsettled.values():
            models.mark_sync_pending(db, row['id'], row['since'])
        db.commit()


def _is_allowed_photo_url(url: str) -> bool:
    """True for an https URL on Google's photo CDN (SSRF guard, photos spec INV-6)."""
    parsed = urllib.parse.urlparse(url)
    host = parsed.hostname or ''
    return parsed.scheme == 'https' and (
        host == 'googleusercontent.com' or host.endswith('.googleusercontent.com')
    )


class _PhotoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Re-applies the photo host guard to every redirect hop (CL-0070).

    urlopen follows redirects by default, so checking only the first URL let an
    approved host bounce the download to a local address."""

    def redirect_request(
        self, req: urllib.request.Request, fp: IO[bytes], code: int, msg: str,
        headers: HTTPMessage, newurl: str,
    ) -> urllib.request.Request | None:
        if not _is_allowed_photo_url(newurl):
            raise urllib.error.HTTPError(
                newurl, code, 'photo redirect to a disallowed host', headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_photo_opener = urllib.request.build_opener(_PhotoRedirectHandler)

# Whole-download budget. The socket timeout bounds each read, not the total, so
# a server trickling bytes could otherwise stall the sync indefinitely.
_PHOTO_DEADLINE_SECONDS = 30


def _fetch_photo_bytes(url: str) -> bytes:
    """Download at most MAX_PHOTO_BYTES + 1 bytes from a photo URL (stdlib only).

    The +1 lets the size check detect an oversize body without buffering the
    whole stream. Wrapped by the caller in try/except so a failure is non-fatal.
    """
    limit = photos.MAX_PHOTO_BYTES + 1
    deadline = time.monotonic() + _PHOTO_DEADLINE_SECONDS
    chunks: list[bytes] = []
    received = 0
    with _photo_opener.open(url, timeout=10) as resp:  # host checked by the caller and per redirect
        while received < limit:
            if time.monotonic() > deadline:
                raise TimeoutError('photo download exceeded its time budget')
            # read1 returns after one socket read; read() waits for the whole
            # block, past the deadline (CL-0174).
            chunk = resp.read1(min(65536, limit - received))
            if not chunk:
                break
            chunks.append(chunk)
            received += len(chunk)
    return b''.join(chunks)


def _store_person_photo(
    config: Mapping[str, Any], db: sqlite3.Connection, contact_id: int, person: dict
) -> None:
    """Download and store the first real (non-default) Google photo, if any.

    Non-fatal: any network/validation error is logged and swallowed so it never
    aborts the contact import (photos spec INV-5). Only https ``*.googleusercontent.com``
    URLs are fetched (SSRF guard, photos spec INV-6), on every redirect hop too. Call it with
    no transaction open: the download must not hold the write lock (CL-0070), and
    it commits its own change."""
    for entry in person.get('photos', []):
        if entry.get('default'):
            continue  # Google's generated silhouette — worse than our initials
        url = entry.get('url')
        if not url or not _is_allowed_photo_url(url):
            continue
        # Skip an unchanged photo that is still stored (CL-0088). The file check
        # keeps the old self-healing: a photo whose file went missing is fetched.
        stored_ext = models.get_contact_photo_ext(db, contact_id)
        if (stored_ext and models.get_photo_source(db, contact_id) == url
                and photos.photo_file_exists(config, contact_id, stored_ext)):
            return
        before = photos.photo_stamp(config, contact_id, stored_ext)
        try:
            data = _fetch_photo_bytes(url)
        except Exception:  # noqa: BLE001 -- a photo never aborts the import (photos spec INV-5); logged
            log.warning('Skipping photo for contact %s (download failed)', contact_id)
            return
        with photos.change_lock:
            old_ext = models.get_contact_photo_ext(db, contact_id)
            if (models.get_contact(db, contact_id) is None
                    or photos.photo_stamp(config, contact_id, old_ext) != before):
                return  # deleted, or its photo changed here, meanwhile (CL-0294)
            try:
                ext = photos.save_photo(config, contact_id, data)
            except Exception:  # noqa: BLE001 -- as above
                log.warning('Skipping photo for contact %s (not storable)', contact_id)
                return
            models.set_contact_photo(db, contact_id, ext)
            models.set_photo_source(db, contact_id, url)
            db.commit()
            if old_ext != ext:   # only once the row names the new file (CL-0166)
                photos.discard_photo(config, contact_id, old_ext)
        return  # first usable photo only


def _upsert_person(
    db: sqlite3.Connection, person: dict, region: str, started: str,
    skip_google_ids: frozenset[str] = frozenset(),
    not_added: frozenset[str] = frozenset(),
) -> int | None:
    """Import one Google person. Returns the contact's id if it was imported or
    updated, None for a delete tombstone, a record with no usable name, or a
    deferred one. It does not fetch the photo: the caller does that with
    ``_store_person_photo`` once its transaction has committed (CL-0070).
    ``started`` is when this sync began.

    A resourceName in skip_google_ids is a locally-edited contact whose pull we
    DEFER so the local edit survives for the push phase to resolve (CL-0033).
    One in not_added had a local contact: if that is gone now, the user deleted
    it, and it is not added again (CL-0173, CL-0295, CL-0300)."""
    metadata = person.get('metadata', {})
    google_id = person.get('resourceName')

    # The tombstone is checked BEFORE the deferral: a skipped tombstone is
    # consumed by the sync token and never resent (CL-0070, INV-9).
    if metadata.get('deleted'):
        if google_id in skip_google_ids:
            # Edited here since the last sync: keep the local edit and unlink,
            # so the push re-creates it on Google. Name and phone are untouched,
            # so the contact_lookup keys stay valid.
            db.execute(
                'UPDATE contacts SET google_id = NULL, etag = NULL WHERE google_id = ?',
                [google_id])
        elif google_id:
            models.trash_contacts(db, [row['id'] for row in db.execute(
                'SELECT id FROM contacts WHERE google_id = ?', [google_id])], 'google')
        return None

    if google_id in skip_google_ids:
        return None

    names = person.get('names', [])
    name = names[0].get('displayName', '') if names else ''
    etag = person.get('etag')
    emails = _google_values(person, 'email', region)
    phones = _google_values(person, 'phone', region)
    orgs = person.get('organizations', [])
    org_name = orgs[0].get('name', '') if orgs else ''
    name_fields = names[0] if names else {}
    has_personal_name = bool(name_fields.get('givenName') or name_fields.get('familyName'))
    contact_type = models.classify_contact_type(org_name, has_personal_name)
    bios = person.get('biographies', [])
    notes = bios[0].get('value') if bios else None
    cf = _google_fields(person, org_name)

    existing = db.execute(
        'SELECT id, type, name FROM contacts WHERE google_id = ?', [google_id]
    ).fetchone()
    # Google does not ask for a name, and this app does (CL-0337).
    name = name or (existing['name'] if existing else
                    org_name or next((value for value, _ in emails + phones), ''))
    if not name:
        log.warning('Left out a Google contact with no name, organization, email or phone')
        return None

    if existing:
        contact_id = existing['id']
        if existing['type'] == 'company':
            # Google splits a pushed company name into a given and a family name,
            # so its copy looks like a person's. Only an organization this app
            # did not already hold says otherwise (CL-0172).
            held = db.execute(
                'SELECT 1 FROM custom_fields WHERE contact_id = ? '
                "AND LOWER(field_name) = 'organization' AND field_value = ?",
                [contact_id, org_name]).fetchone()
            if not org_name or held:
                contact_type = 'company'
        db.execute(
            """UPDATE contacts
               SET type=?, name=?, notes=?, etag=?,
                   updated_at=strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
               WHERE id=?""",
            [contact_type, name, notes, etag, contact_id],
        )
        cf = _update_google_fields(db, contact_id, dict(cf))
        models.forget_replaced_values(db, contact_id)
    elif google_id in not_added:
        return None
    else:
        cursor = db.execute(
            'INSERT INTO contacts (type, name, notes, google_id, etag) VALUES (?, ?, ?, ?, ?)',
            [contact_type, name, notes, google_id, etag],
        )
        contact_id = cursor.lastrowid
        assert contact_id is not None  # lastrowid is always set after an INSERT

    _store_google_values(db, contact_id, person, region, started)

    # CL-0066: contacts.name and contacts.phone were written, so the
    # derived lookup keys have to be re-derived inside this same transaction.
    # A pulled contact that skipped this would be absent from the alpha nav's
    # counts and invisible to duplicate detection.
    models.sync_lookup(db, contact_id, name, models._main_phone(db, contact_id))

    if cf:
        models.insert_custom_fields(db, contact_id, cf)

    return contact_id


def _google_values(person: dict, kind: str, region: str) -> list[tuple[str, str]]:
    """Every email, or every phone, of Google's copy as (value, label)."""
    values = [(entry.get('value') or '', entry.get('type') or '')
              for entry in person.get(_VALUE_FIELDS[kind]) or []]
    return [(phoneutil.format_phone(value, region) if kind == 'phone' else value, label)
            for value, label in values if value.strip()]


def _store_google_values(
    db: sqlite3.Connection, contact_id: int, person: dict, region: str, started: str,
) -> None:
    """Give a contact Google's emails and phones in place of its own (several values
    spec §4.7). The main one stays the main one while Google has it. An extra
    Google has never had stays too, last, and the contact is marked pending, so
    the next sync sends it. Caller commits."""
    extras = models.get_extras(db, contact_id)
    new: dict[str, list[tuple[str, str]]] = {}
    unsent = False
    for kind in _VALUE_FIELDS:
        values = _google_values(person, kind, region)
        keys = [_value_key(kind, value, region) for value, _ in values]
        here = [_value_key(kind, value, region)
                for value, _ in models.contact_values(db, contact_id, kind)]
        # The order here, and new ones after it in Google's.
        order = {key: i for i, key in enumerate(here)}
        if keys and here and here[0] not in keys:
            order[keys[0]] = -1     # the main one is gone from Google
        ranked = sorted(zip(keys, values, strict=True),
                        key=lambda pair: order.get(pair[0], len(order)))
        waiting = [(row['value'], row['label']) for row in extras
                   if row['kind'] == kind and not row['at_google']
                   and _value_key(kind, row['value'], region) not in keys]
        unsent = unsent or bool(waiting)
        new[kind] = [value for _, value in ranked] + waiting
    models.write_values(db, contact_id, new['email'], new['phone'])
    _mark_at_google(db, contact_id, person, region)
    if unsent:
        models.mark_sync_pending(db, contact_id, started)


def _google_fields(person: dict, org_name: str) -> list[tuple[str, str]]:
    """The custom fields Google's copy gives a contact."""
    cf: list[tuple[str, str]] = []

    birthdays = person.get('birthdays', [])
    if birthdays:
        bday = birthdays[0].get('date', {})
        month, day = bday.get('month'), bday.get('day')
        # Only store a birthday when month+day are present (don't fabricate
        # Jan 1). Year is optional in the People API — omit it cleanly rather
        # than emit a non-ISO "????-MM-DD".
        if month and day:
            year = bday.get('year')
            value = f'{year:04d}-{month:02d}-{day:02d}' if year else f'{month:02d}-{day:02d}'
            cf.append(('birthday', value))

    addresses = person.get('addresses', [])
    if addresses:
        addr = addresses[0].get('formattedValue', '')
        if addr:
            cf.append(('address', addr))

    if org_name:
        cf.append(('organization', org_name))
    return cf


def _update_google_fields(
    db: sqlite3.Connection, contact_id: int, google: dict[str, str]
) -> list[tuple[str, str]]:
    """Give the contact's standard fields Google's values, each in its place, and
    remove those Google no longer has. Returns the ones still to add. A birthday
    that could never be sent, such as "5 May 1980", stays unless Google has one:
    its absence there says nothing about what the user did (CL-0326)."""
    for row in db.execute(
            'SELECT id, LOWER(field_name) AS field, field_value FROM custom_fields '
            'WHERE contact_id = ?', [contact_id]).fetchall():
        if row['field'] not in models.STANDARD_CUSTOM_FIELDS:
            continue
        value = google.pop(row['field'], None)
        if value is not None:
            db.execute('UPDATE custom_fields SET field_value = ? WHERE id = ?',
                       [value, row['id']])
        elif (row['field'] != 'birthday'
                or _birthday_to_google_date(row['field_value']) is not None):
            db.execute('DELETE FROM custom_fields WHERE id = ?', [row['id']])
    return list(google.items())
