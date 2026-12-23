"""Contact photo storage, validation, and thumbnailing (CL-0026, CL-0035).

Photos are stored as files under ``config['PHOTOS_DIR']`` named
``<contact_id>.<ext>``, with a downscaled 256 px thumbnail alongside as
``<contact_id>_thumb.<ext>`` (CL-0035). Uploads and Google-synced downloads are
validated by **magic bytes** (an allow-list of JPEG/PNG/GIF/WebP) and a size cap
*before* anything else — that magic-byte check remains the gatekeeper. Pillow is
then used only to generate the thumbnail from the already-validated, size-capped
bytes; thumbnail failures are non-fatal (the full-size original is kept and
served). Served same-origin with ``nosniff``, a disguised file can't execute.

DB access (the ``contact_photos`` table) stays in ``models.py``; this module
only touches the filesystem and raw bytes.
"""

from __future__ import annotations

import io
import logging
import os
import tempfile
import threading
from collections.abc import Mapping
from typing import Any

from PIL import Image, ImageOps

from config import ensure_private_dir

log = logging.getLogger(__name__)

# Held for every change to a contact's stored photo, from reading which file the
# database names to removing the old one. A sync and an upload that overlapped
# there each removed the other's file (CL-0294). Never hold it across a
# download, and never take it with a database write open: the holder may be
# waiting for that write to finish.
change_lock = threading.Lock()

# Deliberately below the app-wide MAX_CONTENT_LENGTH (5 MiB, config.py) so an
# oversize upload reaches our friendly ValueError flash instead of Flask's raw
# 413, with headroom for multipart form overhead.
MAX_PHOTO_BYTES = 4 * 1024 * 1024

# CL-0035: the longest edge of a stored thumbnail. Avatars display at ~35 px
# (list) / ~56 px (detail); 256 px stays crisp on those with Retina/zoom
# headroom while turning a multi-MB upload into a ~20-40 KB avatar payload.
THUMBNAIL_MAX_PX = 256

# CL-0135: the largest canvas (width x height) a thumbnail is decoded from. A
# small file can declare a huge canvas: a 164 KB PNG of 13000 x 13000 passes the
# 4 MiB cap, and Pillow only warns until twice its own 89 M px limit. A 4 MiB
# camera photo is well under 40 M px, and at about 4 bytes a pixel this keeps a
# decode under about 160 MB. A larger photo is still stored and served full-size;
# it just gets no thumbnail.
MAX_DECODE_PIXELS = 40_000_000

# The supported formats are listed three times: detect_image_ext (magic bytes),
# _MIME and _PIL_FORMAT. Add a format to all three; a format missing from _MIME
# is served as application/octet-stream.
_MIME = {
    'jpg': 'image/jpeg',
    'png': 'image/png',
    'gif': 'image/gif',
    'webp': 'image/webp',
}

# Stored ext -> Pillow save format. Every ext detect_image_ext can return is a
# key here, so the .get() default is an unreachable defensive branch.
_PIL_FORMAT = {'jpg': 'JPEG', 'png': 'PNG', 'gif': 'GIF', 'webp': 'WEBP'}


def detect_image_ext(data: bytes) -> str | None:
    """Return the file extension for a recognised image, else None.

    Matches leading magic bytes only — never a client-supplied name or
    content-type. SVG and everything else are rejected. Slices past the end of
    a short input simply won't match, so short/empty input returns None.
    """
    if data[:3] == b'\xff\xd8\xff':
        return 'jpg'
    if data[:8] == b'\x89PNG\r\n\x1a\n':
        return 'png'
    if data[:4] == b'GIF8':  # covers GIF87a and GIF89a
        return 'gif'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'webp'
    return None


def mime_for_ext(ext: str) -> str:
    """MIME type for a stored extension (falls back to octet-stream)."""
    return _MIME.get(ext, 'application/octet-stream')


def generate_thumbnail(data: bytes, ext: str) -> bytes:
    """Downscale image ``data`` to fit a THUMBNAIL_MAX_PX box; return the bytes.

    Aspect ratio is preserved and the image is never upscaled (``thumbnail`` only
    shrinks). EXIF orientation is applied so phone photos aren't sideways. The
    result is re-encoded in the original container format (``ext``). Palette/1-bit
    inputs (e.g. GIF) are promoted to RGB(A) so the LANCZOS resample is valid.
    Raises ``ValueError`` if the bytes can't be decoded/encoded — callers treat
    that as "no thumbnail" (non-fatal), never as a hard error.
    """
    try:
        with Image.open(io.BytesIO(data)) as src:
            # open() reads only the header, so this refuses before any decode.
            if src.width * src.height > MAX_DECODE_PIXELS:
                raise ValueError(f'Image of {src.width} x {src.height} is too large to thumbnail')
            img = ImageOps.exif_transpose(src)           # honour phone rotation
            if img.mode in ('P', '1'):
                img = img.convert('RGBA' if 'transparency' in img.info else 'RGB')
            img.thumbnail((THUMBNAIL_MAX_PX, THUMBNAIL_MAX_PX), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            fmt = _PIL_FORMAT.get(ext, 'PNG')
            kwargs = {}
            if fmt in ('JPEG', 'WEBP'):
                kwargs['quality'] = 85
            if fmt in ('JPEG', 'PNG'):
                kwargs['optimize'] = True
            img.save(out, format=fmt, **kwargs)
            return out.getvalue()
    except Exception as exc:
        # Decode/encode of untrusted image bytes is a trust boundary: Pillow can
        # raise OSError, ValueError, Image.DecompressionBombError (a direct
        # Exception subclass — NOT OSError/ValueError), SyntaxError, EOFError, etc.
        # depending on the codec and the malformation. We can't enumerate them,
        # and the whole contract here is "any failure -> no thumbnail", so we
        # catch broadly at this one boundary and normalise to a single ValueError
        # that call-sites catch (the project "specific-exceptions" rule holds
        # everywhere except this documented boundary).
        raise ValueError(f'Cannot generate thumbnail: {exc}') from exc


def _photo_path(config: Mapping[str, Any], contact_id: int, ext: str) -> str:
    # int() on the id + an allow-listed ext means no request string reaches the
    # path — no traversal vector.
    return os.path.join(config['PHOTOS_DIR'], f'{int(contact_id)}.{ext}')


def photo_stamp(
    config: Mapping[str, Any], contact_id: int, ext: str | None,
) -> tuple[str, int, int] | None:
    """What identifies the stored photo file: it differs after every save, even
    one of the same type. None when there is no photo; zeros when its file is
    gone, so that removing the photo still differs."""
    if not ext:
        return None
    try:
        st = os.stat(_photo_path(config, contact_id, ext))
    except OSError:
        return ext, 0, 0
    return ext, st.st_mtime_ns, st.st_ino


def photo_file_exists(config: Mapping[str, Any], contact_id: int, ext: str) -> bool:
    """Whether the stored original is on disk (CL-0088's skip needs the file,
    not just the DB row)."""
    return os.path.isfile(_photo_path(config, contact_id, ext))


def _thumb_path(config: Mapping[str, Any], contact_id: int, ext: str) -> str:
    # Same traversal guarantee as _photo_path: int id + allow-listed ext + a
    # fixed literal suffix.
    return os.path.join(config['PHOTOS_DIR'], f'{int(contact_id)}_thumb.{ext}')


def _remove_quietly(path: str) -> None:
    """Remove ``path`` if present; a file that is already gone is not an error."""
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def _atomic_write(directory: str, prefix: str, final: str, data: bytes) -> None:
    """Write ``data`` to ``final`` through a temp file, so a reader never sees a
    torn file. Raises ``OSError`` on failure, leaving no temp file behind.

    A per-PROCESS temp name was not unique enough: the server serves on a
    long-lived background thread, so two concurrent GETs for the same missing
    avatar both lazily regenerate it and shared one path -- one truncating while
    the other sat between write and replace, promoting a half-written file that
    then persisted, because the existence check never regenerates (CL-0071).
    mkstemp gives each writer its own name, in the same directory so the replace
    stays atomic. The thumbnail writer swallows the error; save_photo raises it.
    """
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=prefix, suffix='.tmp')
    try:
        with os.fdopen(fd, 'wb') as fh:
            fh.write(data)
        os.replace(tmp, final)
    except OSError:
        _remove_quietly(tmp)
        raise


def _write_thumbnail(config: Mapping[str, Any], contact_id: int, ext: str, data: bytes) -> bool:
    """Generate + atomically write a contact's thumbnail. Return success.

    Returns ``True`` when a thumbnail was written, ``False`` on any swallowed
    failure -- an undecodable body (``generate_thumbnail`` raising
    ``ValueError``) or a filesystem error (``OSError``: disk full, permission,
    an unmakeable folder, cross-device ``os.replace``). Either way any existing
    thumbnail is removed, since it belongs to the photo being replaced
    (CL-0165); one that cannot be is skipped by ``avatar_filename`` for its
    age. The caller falls back to the full-size original. Swallowing every
    ``OSError`` is what keeps the lazy serve path (which writes on a GET) from ever 500-ing where
    the old read-only route could not.
    """
    final = _thumb_path(config, contact_id, ext)
    try:
        thumb_bytes = generate_thumbnail(data, ext)
        ensure_private_dir(config['PHOTOS_DIR'])
        _atomic_write(config['PHOTOS_DIR'], f'{int(contact_id)}_thumb.', final, thumb_bytes)
        return True
    except (ValueError, OSError):
        try:
            _remove_quietly(final)
        except OSError:
            pass
        return False


def save_photo(config: Mapping[str, Any], contact_id: int, data: bytes) -> str:
    """Validate ``data`` and store it as ``<contact_id>.<ext>``. Return the ext.

    Checks size first (so an oversize non-image is reported as oversize), then
    magic bytes. Raises ``ValueError`` on either reject.

    The extension can change across a replacement (png -> jpg), so the old photo
    is then a separate file, and this leaves it in place. The caller removes it
    with ``discard_photo`` once the database names the new one: removed sooner, a
    failed write left the database naming a file that was gone (CL-0071, CL-0166).
    """
    if len(data) > MAX_PHOTO_BYTES:
        raise ValueError('Photo exceeds the size limit')
    ext = detect_image_ext(data)
    if ext is None:
        raise ValueError('Unsupported image type')

    ensure_private_dir(config['PHOTOS_DIR'])
    final = _photo_path(config, contact_id, ext)
    _atomic_write(config['PHOTOS_DIR'], f'{int(contact_id)}.', final, data)

    # Eager thumbnail (CL-0035): the common upload/sync case has its avatar ready
    # before the first request. Non-fatal — the original is the source of truth.
    _write_thumbnail(config, contact_id, ext, data)
    return ext


def _thumbnail_is_current(config: Mapping[str, Any], contact_id: int, ext: str) -> bool:
    try:
        made = os.path.getmtime(_thumb_path(config, contact_id, ext))
    except OSError:
        return False
    try:
        return made >= os.path.getmtime(_photo_path(config, contact_id, ext))
    except OSError:
        return True     # no original to be older than


def avatar_filename(config: Mapping[str, Any], contact_id: int, ext: str) -> str:
    """Return the basename to serve for a contact's avatar (CL-0035).

    Prefer the cached ``<id>_thumb.<ext>``, unless it is older than the original:
    then it shows a replaced photo and could not be removed (a locked file,
    CL-0165). If it is missing or old (a photo saved before thumbnails existed, or
    a cleared cache) regenerate it lazily from the stored original —
    self-healing. If the original is unreadable or Pillow can't decode it, fall
    back to the original basename so the avatar still renders (the pre-CL-0035
    behaviour). Always a basename, never a path, so ``send_from_directory``'s
    traversal/404 guarantees are preserved.
    """
    thumb_name = f'{int(contact_id)}_thumb.{ext}'
    if _thumbnail_is_current(config, contact_id, ext):
        return thumb_name
    orig_name = f'{int(contact_id)}.{ext}'
    # An upload or a restore between the read and the write would be left with the
    # old photo's thumbnail (CL-0344). While one runs, the original will do.
    if not change_lock.acquire(timeout=1):
        return orig_name
    try:
        with open(_photo_path(config, contact_id, ext), 'rb') as fh:
            data = fh.read()
        if _write_thumbnail(config, contact_id, ext, data):
            return thumb_name
    except OSError:
        pass                             # original gone — let send_from_directory 404
    finally:
        change_lock.release()
    return orig_name                     # undecodable original — serve it full-size


def delete_photo(config: Mapping[str, Any], contact_id: int, ext: str | None) -> None:
    """Remove a contact's photo file and its thumbnail. No-op if ``ext`` is falsy
    or the files are absent."""
    if not ext:
        return
    for path in (_thumb_path(config, contact_id, ext), _photo_path(config, contact_id, ext)):
        _remove_quietly(path)


def discard_photo(config: Mapping[str, Any], contact_id: int, ext: str | None) -> None:
    """``delete_photo`` for a file the database no longer names: a file that
    cannot be removed is logged, because the user's change is already saved
    (CL-0164)."""
    try:
        delete_photo(config, contact_id, ext)
    except OSError:
        log.warning('Could not remove the old photo of contact %s', contact_id, exc_info=True)
