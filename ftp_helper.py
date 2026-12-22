#!/usr/bin/env python3
"""ftp_helper.py - FTP/FTPS back end for the Omarchy FTP plugin.

The QML panel starts this script once and talks to it over stdin/stdout, one
JSON object per line. Nothing but protocol messages is ever written to stdout.

  request : {"id": 7, "cmd": "list", ...params}
  reply   : {"id": 7, "ok": true,  "result": {...}}
            {"id": 7, "ok": false, "error": "text", "code": "optional", ...}
  events  : {"event": "ready"}
            {"event": "progress", "id": 7, ...}
            {"event": "disconnected", "reason": "text"}

Past connections (host, port, user, security - never the password) are kept in
$XDG_STATE_HOME/omarchy-ftp/connections.json (mode 0600) so the login screen can
offer them again.

Credentials travel only through stdin (never argv, so they are not visible in
`ps`) and are kept in memory only, so a dropped connection can be re-opened.

Names that come from the server are untrusted: every name is validated
(no "/", no NUL, no CR/LF, not "." or "..") before it is used to build a local
or remote path, and symbolic links are never followed during transfers.
"""

import calendar
import ftplib
import json
import os
import posixpath
import queue
import re
import shutil
import ssl
import stat
import sys
import tempfile
import threading
import time

BLOCK = 64 * 1024          # transfer block size
MAX_DEPTH = 32             # deepest directory tree we will walk
MAX_ENTRIES = 100_000      # most entries we will plan in one operation
MAX_ITEMS = 10_000         # most items in one request
IDLE_PING = 20.0           # seconds of idleness before a NOOP health check
TIMEOUT = 30.0             # network timeout once connected, in seconds
# Waiting for a server to answer at connect time: short, so a wrong address fails fast.
CONNECT_TIMEOUT = float(os.environ.get("OMARCHY_FTP_CONNECT_TIMEOUT") or 10.0)

# Errors that mean "the connection itself is gone" (not "the server said no").
NET_ERRORS = (EOFError, ConnectionError, TimeoutError, ssl.SSLError, ftplib.error_proto)


class HelperError(Exception):
    """An error with a message that is safe to show to the user."""

    def __init__(self, message, code=None, **extra):
        super().__init__(message)
        self.code = code
        self.extra = extra


class Cancelled(Exception):
    pass


# --------------------------------------------------------------------------
# output
# --------------------------------------------------------------------------

_out_lock = threading.Lock()


def emit(obj):
    # ensure_ascii keeps the stream pure ASCII, even for odd file names.
    data = json.dumps(obj, ensure_ascii=True, separators=(",", ":"))
    with _out_lock:
        try:
            sys.stdout.write(data + "\n")
            sys.stdout.flush()
        except (BrokenPipeError, ValueError):
            os._exit(0)  # the panel is gone; nobody is listening


# --------------------------------------------------------------------------
# validation helpers
# --------------------------------------------------------------------------

def safe_name(name):
    """Return `name` if it is a plain single path component, else raise."""
    if (not isinstance(name, str) or not name or name in (".", "..")
            or "/" in name or "\x00" in name or "\r" in name or "\n" in name):
        raise HelperError("invalid file name: %r" % (name,), "invalid_name")
    return name


def check_remote_path(path):
    if (not isinstance(path, str) or not path
            or "\x00" in path or "\r" in path or "\n" in path):
        raise HelperError("invalid remote path", "invalid_path")
    return path


def local_path(path):
    if not isinstance(path, str) or not path or "\x00" in path:
        raise HelperError("invalid local path", "invalid_path")
    return os.path.realpath(os.path.expanduser(path))


def parse_items(raw):
    if not isinstance(raw, list) or not raw:
        raise HelperError("nothing selected", "invalid_items")
    if len(raw) > MAX_ITEMS:
        raise HelperError("too many items selected", "too_many")
    items = []
    for it in raw:
        if not isinstance(it, dict):
            raise HelperError("invalid item", "invalid_items")
        kind = it.get("type", "file")
        if kind not in ("file", "dir", "link", "other"):
            kind = "other"
        try:
            size = max(0, int(it.get("size") or 0))
        except (TypeError, ValueError):
            size = 0
        items.append({"name": safe_name(it.get("name")), "type": kind, "size": size})
    return items


def describe(exc):
    text = getattr(exc, "strerror", None) or str(exc) or exc.__class__.__name__
    return text[:300]


def sort_entries(entries):
    entries.sort(key=lambda e: (e["type"] != "dir", e["name"].lower(), e["name"]))
    return entries


# --------------------------------------------------------------------------
# progress / cancellation
# --------------------------------------------------------------------------

class Control:
    """Cancellation bookkeeping shared by the reader and worker threads.

    A cancel applies to the request running now and to anything already
    queued, but never to requests that arrive afterwards.
    """

    def __init__(self):
        self.lock = threading.Lock()
        self.last_seq = 0
        self.cancel_seq = 0
        self.closing = False

    def next_seq(self):
        with self.lock:
            self.last_seq += 1
            return self.last_seq

    def request_cancel(self):
        with self.lock:
            self.cancel_seq = self.last_seq

    def is_cancelled(self, seq):
        # A job with no sequence number (called directly, not via the queue)
        # can only be stopped by shutdown.
        return self.closing or (seq is not None and seq <= self.cancel_seq)


class Job:
    def __init__(self, req, ctl):
        self.id = req.get("id")
        self.op = req.get("cmd")
        self.seq = req.get("_seq")
        self.ctl = ctl
        self.total_bytes = 0
        self.total_files = 0
        self.done_bytes = 0
        self.done_files = 0
        self.skipped = 0
        self.current = ""
        self.file_done = 0
        self.file_size = 0
        self._last = 0.0

    def check(self):
        if self.ctl.is_cancelled(self.seq):
            raise Cancelled()

    def begin_file(self, name, size):
        self.check()
        self.current, self.file_done, self.file_size = name, 0, size
        self.progress(force=True)

    def end_file(self):
        self.done_files += 1
        self.progress(force=True)

    def add_bytes(self, n):
        self.done_bytes += n
        self.file_done += n
        self.check()
        self.progress()

    def progress(self, force=False):
        now = time.monotonic()
        if not force and now - self._last < 0.1:
            return
        self._last = now
        emit({"event": "progress", "id": self.id, "op": self.op,
              "file": self.current, "file_done": self.file_done,
              "file_size": self.file_size, "bytes_done": self.done_bytes,
              "bytes_total": self.total_bytes, "files_done": self.done_files,
              "files_total": self.total_files})


# --------------------------------------------------------------------------
# directory listing parsers (fallback for servers without MLSD)
# --------------------------------------------------------------------------

_UNIX_RE = re.compile(
    r"^([\-dlbcpsD])[rwxsStTl\-+.@]{9,10}\s+\d+\s+\S+\s+\S+\s+(\d+)\s+"
    r"\w{3}\s+\d{1,2}\s+(?:\d{4}|\d{1,2}:\d{2})\s+(.+)$")
_DOS_RE = re.compile(
    r"^\d{2}-\d{2}-\d{2,4}\s+\d{1,2}:\d{2}\s*[AaPp][Mm]\s+(<DIR>|\d+)\s+(.+)$")


def parse_list_line(line):
    m = _UNIX_RE.match(line)
    if m:
        kind = {"-": "file", "d": "dir", "l": "link"}.get(m.group(1), "other")
        name = m.group(3)
        if kind == "link":
            name = name.split(" -> ")[0]
        return {"name": name, "type": kind, "size": int(m.group(2)), "modified": None}
    m = _DOS_RE.match(line)
    if m:
        is_dir = m.group(1) == "<DIR>"
        return {"name": m.group(2), "type": "dir" if is_dir else "file",
                "size": 0 if is_dir else int(m.group(1)), "modified": None}
    return None


def parse_mlsd_time(value):
    try:
        return calendar.timegm(time.strptime(value[:14], "%Y%m%d%H%M%S"))
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------
# the remote (FTP) side
# --------------------------------------------------------------------------

class Remote:
    def __init__(self):
        self.ftp = None
        self.params = None
        self.cwd = "/"
        self.last_used = 0.0
        self.no_mlsd = False

    # -- connection management ------------------------------------------

    def _open(self):
        p = self.params
        if p["security"] == "plain":
            ftp = ftplib.FTP(encoding="utf-8")
        else:
            ctx = ssl.create_default_context()
            if p["security"] == "ftps-insecure":
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
            ftp = ftplib.FTP_TLS(context=ctx, encoding="utf-8")
        try:
            ftp.connect(p["host"], p["port"], timeout=CONNECT_TIMEOUT)
            ftp.login(p["user"], p["password"])
            if p["security"] != "plain":
                ftp.prot_p()
            ftp.timeout = TIMEOUT                 # data connections use this one
            ftp.sock.settimeout(TIMEOUT)          # the control connection, from now on
        except BaseException:
            try:
                ftp.close()
            except Exception:
                pass
            raise
        return ftp

    def connect(self, params):
        self.drop()
        self.params = params
        self.no_mlsd = False
        try:
            self.ftp = self._open()
            self.cwd = self.ftp.pwd()
        except ssl.SSLCertVerificationError as e:
            self.drop()
            raise HelperError(describe(e), "tls_verify")
        except (ftplib.Error, OSError, EOFError) as e:
            self.drop()
            raise HelperError(describe(e), "connect_failed")
        self.touch()
        return self.cwd

    def _close_quiet(self):
        if self.ftp is not None:
            try:
                self.ftp.close()
            except Exception:
                pass
        self.ftp = None

    def drop(self):
        self._close_quiet()

    def disconnect(self):
        if self.ftp is not None:
            try:
                self.ftp.quit()
            except Exception:
                pass
        self._close_quiet()
        self.params = None  # forget the password

    def touch(self):
        self.last_used = time.monotonic()

    def resync(self):
        """Re-open the connection (used after an aborted transfer)."""
        cwd = self.cwd
        self._close_quiet()
        self.ftp = self._open()
        try:
            self.ftp.cwd(cwd)
        except ftplib.all_errors:
            pass
        self.touch()

    def ready(self):
        if self.ftp is None:
            raise HelperError("not connected", "not_connected")
        if time.monotonic() - self.last_used > IDLE_PING:
            try:
                self.ftp.voidcmd("NOOP")
            except ftplib.all_errors:
                try:
                    self.resync()
                except ftplib.all_errors as e:
                    self.drop()
                    raise HelperError("connection lost: " + describe(e), "disconnected")
        self.touch()
        return self

    # -- listing ----------------------------------------------------------

    def list_dir(self, path):
        entries = None
        if not self.no_mlsd:
            try:
                entries = []
                for name, facts in self.ftp.mlsd(path):
                    kind = facts.get("type", "").lower()
                    if kind in ("cdir", "pdir") or name in (".", ".."):
                        continue
                    kind = {"file": "file", "dir": "dir"}.get(kind, "other")
                    try:
                        size = int(facts.get("size") or 0)
                    except ValueError:
                        size = 0
                    entries.append({"name": name, "type": kind, "size": size,
                                    "modified": parse_mlsd_time(facts.get("modify"))})
            except ftplib.error_perm as e:
                if str(e)[:3] not in ("500", "501", "502", "504"):
                    raise
                self.no_mlsd = True  # server does not speak MLSD
                entries = None
        if entries is None:
            lines = []
            self.ftp.retrlines("LIST " + path, lines.append)
            entries = []
            for line in lines:
                e = parse_list_line(line)
                if e and e["name"] not in (".", ".."):
                    entries.append(e)
        return [e for e in entries
                if "/" not in e["name"] and "\x00" not in e["name"]
                and "\r" not in e["name"] and "\n" not in e["name"]]

    # -- recursive helpers --------------------------------------------------

    def plan_download(self, job, src, dst, tasks, counter, depth=0):
        if depth > MAX_DEPTH:
            raise HelperError("directory tree is too deep", "too_deep")
        for e in self.list_dir(src):
            job.check()
            try:
                name = safe_name(e["name"])
            except HelperError:
                job.skipped += 1
                continue
            counter[0] += 1
            if counter[0] > MAX_ENTRIES:
                raise HelperError("too many files in this selection", "too_many")
            s, d = posixpath.join(src, name), os.path.join(dst, name)
            if e["type"] == "dir":
                tasks.append(("dir", d))
                self.plan_download(job, s, d, tasks, counter, depth + 1)
            elif e["type"] == "file":
                tasks.append(("file", s, d, e["size"]))
            else:
                job.skipped += 1

    def rmtree(self, path, job=None, counter=None, depth=0):
        if counter is None:
            counter = [0]
        if depth > MAX_DEPTH:
            raise HelperError("directory tree is too deep", "too_deep")
        for e in self.list_dir(path):
            if job is not None:
                job.check()
            counter[0] += 1
            if counter[0] > MAX_ENTRIES:
                raise HelperError("too many files in this selection", "too_many")
            name = safe_name(e["name"])
            full = posixpath.join(path, name)
            if e["type"] == "dir":
                self.rmtree(full, job, counter, depth + 1)
            else:
                self.ftp.delete(full)   # files and links (the link itself)
        self.ftp.rmd(path)

    def ensure_dir(self, path):
        """Create a folder, or accept it only if a folder of that name already exists.
        Any other refusal (permission, bad name, a file in the way) is an error."""
        try:
            self.ftp.mkd(path)
        except ftplib.error_perm:
            name = posixpath.basename(path.rstrip("/"))
            parent = posixpath.dirname(path.rstrip("/")) or "/"
            try:
                found = [e for e in self.list_dir(parent) if e["name"] == name]
            except ftplib.Error:
                found = []
            if not any(e["type"] == "dir" for e in found):
                raise

    # -- single-file transfers ---------------------------------------------

    def download_file(self, job, src, dst, size):
        job.begin_file(os.path.basename(dst), size)
        # Unique, exclusively created temp file next to the destination: never
        # truncates or follows a pre-existing "<name>.part" (or a symlink).
        fd, part = tempfile.mkstemp(prefix="." + os.path.basename(dst) + ".",
                                    suffix=".part", dir=os.path.dirname(dst) or ".")
        umask = os.umask(0)
        os.umask(umask)
        try:
            os.fchmod(fd, 0o666 & ~umask)
        except OSError:
            pass

        def cleanup():
            try:
                os.remove(part)
            except OSError:
                pass

        received = False
        try:
            with os.fdopen(fd, "wb") as fh:
                def on_block(chunk):
                    fh.write(chunk)
                    job.add_bytes(len(chunk))
                self.ftp.retrbinary("RETR " + src, on_block, BLOCK)
            received = True
            job.check()     # a cancel that arrived after the last byte must not publish the file
            os.replace(part, dst)
        except ftplib.Error:
            cleanup()
            raise
        except BaseException:
            cleanup()
            if not received:    # interrupted mid-transfer: the control channel may be out of step
                try:
                    self.resync()
                except Exception:
                    self.drop()
            raise
        job.end_file()

    def upload_file(self, job, src, dst, size):
        """Upload to a temporary name next to dst, then rename over dst.

        The existing remote file is never touched until the new content has been
        received completely, and a failed or cancelled upload only ever removes the
        temporary file.
        """
        job.begin_file(posixpath.basename(dst), size)
        with open(src, "rb") as fh:          # before any network traffic: nothing to undo
            tmp = posixpath.join(posixpath.dirname(dst) or "/",
                                 ".omarchy-ftp-%s.part" % os.urandom(6).hex())

            def discard():
                try:
                    self.ftp.delete(tmp)
                except Exception:
                    pass

            received = False
            try:
                self.ftp.storbinary("STOR " + tmp, fh, BLOCK,
                                    callback=lambda block: job.add_bytes(len(block)))
                received = True
                job.check()     # cancelled after the last byte: do not replace the old file
                self.publish(tmp, dst)
            except ftplib.Error as e:
                if not getattr(e, "keep_temp", False):
                    discard()
                raise
            except BaseException as e:
                if not received:        # interrupted mid-transfer: the control channel may be out of step
                    try:
                        self.resync()
                    except Exception:
                        pass
                if not getattr(e, "keep_temp", False):
                    discard()
                raise
        job.end_file()

    def publish(self, tmp, dst):
        """Put the fully uploaded temp file in place of dst.

        The old file is never deleted while the new one is not yet in place: if the server
        refuses to rename over an existing file, the old one is first renamed to a backup
        name, and it is renamed back if anything goes wrong. Only when even that fails
        are both files left on the server (the error says where) and `keep_temp` is set,
        so that upload_file() does not remove the temp file.
        """
        try:
            self.ftp.rename(tmp, dst)
            return
        except ftplib.error_perm:
            pass
        name = posixpath.basename(dst)
        found = [e for e in self.list_dir(posixpath.dirname(dst) or "/") if e["name"] == name]
        if not found:
            self.ftp.rename(tmp, dst)        # not a clash: let the real error come out
            return
        if found[0]["type"] not in ("file", "link"):
            raise HelperError("'%s' is a folder on the server; a file cannot replace it" % name,
                              "type_mismatch")
        backup = posixpath.join(posixpath.dirname(dst) or "/",
                                ".omarchy-ftp-%s.bak" % os.urandom(6).hex())
        self.ftp.rename(dst, backup)         # if this fails nothing has changed
        try:
            self.ftp.rename(tmp, dst)
        except BaseException as first:
            try:
                if not isinstance(first, ftplib.Error):
                    self.resync()            # the control connection may be gone
                self.ftp.rename(backup, dst)
            except Exception:
                err = HelperError(
                    "could not put the new file in place and could not restore the old one: "
                    "the old file is kept on the server as %s and the new one as %s"
                    % (posixpath.basename(backup), posixpath.basename(tmp)), "server")
                err.keep_temp = True
                raise err from None
            raise                            # old file restored; report the original failure
        try:
            self.ftp.delete(backup)
        except Exception:
            pass                             # a leftover backup is harmless


# --------------------------------------------------------------------------
# local helpers
# --------------------------------------------------------------------------

def plan_upload(job, src, dst, tasks, counter, depth=0):
    if depth > MAX_DEPTH:
        raise HelperError("directory tree is too deep", "too_deep")
    with os.scandir(src) as it:
        children = sorted(it, key=lambda e: e.name)
    for e in children:
        job.check()
        try:
            name = safe_name(e.name)
        except HelperError:
            job.skipped += 1
            continue
        counter[0] += 1
        if counter[0] > MAX_ENTRIES:
            raise HelperError("too many files in this selection", "too_many")
        if e.is_symlink():
            job.skipped += 1
            continue
        s, d = os.path.join(src, name), posixpath.join(dst, name)
        if e.is_dir(follow_symlinks=False):
            tasks.append(("dir", d))
            plan_upload(job, s, d, tasks, counter, depth + 1)
        elif e.is_file(follow_symlinks=False):
            tasks.append(("file", s, d, e.stat(follow_symlinks=False).st_size))
        else:
            job.skipped += 1


def local_remove(path, job=None, counter=None, depth=0):
    """Delete a file or folder. Links are removed, never followed."""
    if counter is None:
        counter = [0]
    counter[0] += 1
    if counter[0] > MAX_ENTRIES:
        raise HelperError("too many files in this selection", "too_many")
    if job is not None:
        job.check()
    if os.path.islink(path) or not os.path.isdir(path):
        os.remove(path)
        return
    if depth > MAX_DEPTH:
        raise HelperError("directory tree is too deep", "too_deep")
    with os.scandir(path) as it:
        children = [e.path for e in it]
    for child in children:
        local_remove(child, job, counter, depth + 1)
    os.rmdir(path)


def ensure_plain_path(base, path):
    """Refuse a destination whose path below `base` goes through a symbolic link."""
    rel = os.path.relpath(path, base)
    if rel == ".." or rel.startswith(".." + os.sep):
        raise HelperError("destination is outside the target folder", "invalid_path")
    current = base
    for part in rel.split(os.sep):
        if part in ("", "."):
            continue
        current = os.path.join(current, part)
        try:
            if stat.S_ISLNK(os.lstat(current).st_mode):
                raise HelperError("'%s' is a symbolic link; refusing to write through it" % part,
                                  "symlink")
        except FileNotFoundError:
            return


def make_local_dir(base, path):
    ensure_plain_path(base, path)
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        os.mkdir(path)
        return
    if not stat.S_ISDIR(st.st_mode):
        raise HelperError("'%s' exists and is not a folder" % os.path.basename(path), "exists")


def copy_file_safely(src, dst):
    """Copy via a temp file in the same folder and rename over dst: an existing dst (even a
    symbolic link) is replaced, never written through. A source link is copied as a link."""
    folder = os.path.dirname(dst)
    if not os.path.islink(src) and not stat.S_ISREG(os.lstat(src).st_mode):
        raise HelperError("'%s' is not a regular file" % os.path.basename(src), "unsupported")
    if os.path.islink(src):
        tmp = os.path.join(folder, ".omarchy-ftp-%s.part" % os.urandom(6).hex())
        os.symlink(os.readlink(src), tmp)
    else:
        fd, tmp = tempfile.mkstemp(prefix=".omarchy-ftp-", suffix=".part", dir=folder)
        try:
            with os.fdopen(fd, "wb") as out, open(src, "rb") as inp:
                shutil.copyfileobj(inp, out, BLOCK)
            shutil.copystat(src, tmp)
        except BaseException:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise
    try:
        os.replace(tmp, dst)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def copy_tree_safely(job, src, dst, base, counter, depth=0):
    if depth > MAX_DEPTH:
        raise HelperError("directory tree is too deep", "too_deep")
    make_local_dir(base, dst)
    with os.scandir(src) as it:
        children = sorted(it, key=lambda e: e.name)
    for e in children:
        job.check()
        counter[0] += 1
        if counter[0] > MAX_ENTRIES:
            raise HelperError("too many files in this selection", "too_many")
        s, d = e.path, os.path.join(dst, e.name)
        if e.is_dir(follow_symlinks=False):
            copy_tree_safely(job, s, d, base, counter, depth + 1)
        elif e.is_symlink() or e.is_file(follow_symlinks=False):
            ensure_plain_path(base, dst)
            copy_file_safely(s, d)
        else:
            job.skipped += 1
    try:
        shutil.copystat(src, dst)
    except OSError:
        pass


def is_inside(path, parent):
    path, parent = os.path.realpath(path), os.path.realpath(parent)
    return path == parent or path.startswith(parent.rstrip(os.sep) + os.sep)


# --------------------------------------------------------------------------
# command handlers
# --------------------------------------------------------------------------

# --------------------------------------------------------------------------
# connection history (never stores passwords)
# --------------------------------------------------------------------------

HISTORY_MAX = 20
SECURITY_MODES = ("plain", "ftps", "ftps-insecure")


def history_path():
    base = os.environ.get("OMARCHY_FTP_STATE_DIR")
    if not base:
        state = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
        base = os.path.join(state, "omarchy-ftp")
    return os.path.join(base, "connections.json")


def _clean_entry(e):
    """A history entry from disk (untrusted), or None if it is not usable."""
    if not isinstance(e, dict):
        return None
    host, user, security, port = e.get("host"), e.get("user", ""), e.get("security"), e.get("port")
    if (not isinstance(host, str) or not host or len(host) > 255 or re.search(r"[\s\x00-\x1f]", host)
            or not isinstance(user, str) or len(user) > 255 or re.search(r"[\x00-\x1f]", user)
            or security not in SECURITY_MODES
            or not isinstance(port, int) or isinstance(port, bool) or not 0 < port < 65536):
        return None
    return {"host": host, "port": port, "user": user, "security": security}


def history_load():
    try:
        with open(history_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return []
    out = []
    for e in data if isinstance(data, list) else []:
        c = _clean_entry(e)
        if c and c not in out:
            out.append(c)
    return out[:HISTORY_MAX]


def history_save(entries):
    path = history_path()
    folder = os.path.dirname(path)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
    os.fchmod(fd, 0o600)    # O_CREAT's mode is ignored if the file already existed
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(entries[:HISTORY_MAX], fh)
    os.replace(tmp, path)


def history_remember(entry):
    """Put `entry` first (most recent), dropping an older identical one. Best effort."""
    try:
        history_save([entry] + [e for e in history_load() if e != entry])
    except OSError:
        pass


class App:
    def __init__(self, ctl):
        self.ctl = ctl
        self.remote = Remote()

    # -- dispatch -------------------------------------------------------------

    def handle(self, req):
        rid = req.get("id")
        cmd = req.get("cmd")
        fn = getattr(self, "cmd_" + cmd, None) if (
            isinstance(cmd, str) and re.fullmatch(r"[a-z_]+", cmd)) else None
        try:
            if fn is None:
                raise HelperError("unknown command", "unknown_command")
            result = fn(Job(req, self.ctl), req)
            emit({"id": rid, "ok": True, "result": result or {}})
        except Cancelled:
            emit({"id": rid, "ok": False, "error": "cancelled", "code": "cancelled"})
        except HelperError as e:
            msg = {"id": rid, "ok": False, "error": str(e), "code": e.code}
            msg.update(e.extra)
            emit(msg)
            if e.code == "disconnected":
                emit({"event": "disconnected", "reason": str(e)})
        except NET_ERRORS as e:
            self.remote.drop()
            emit({"id": rid, "ok": False, "error": "connection lost: " + describe(e),
                  "code": "disconnected"})
            emit({"event": "disconnected", "reason": describe(e)})
        except ftplib.Error as e:
            emit({"id": rid, "ok": False, "error": describe(e), "code": "server"})
        except OSError as e:
            emit({"id": rid, "ok": False, "error": describe(e), "code": "os"})
        except Exception as e:  # a bug; report it rather than die
            emit({"id": rid, "ok": False,
                  "error": "internal error: %s: %s" % (e.__class__.__name__, e),
                  "code": "internal"})

    # -- connection -------------------------------------------------------------

    def cmd_connect(self, job, req):
        host = req.get("host")
        if (not isinstance(host, str) or not host.strip()
                or re.search(r"[\s\x00-\x1f]", host)):
            raise HelperError("invalid host", "invalid_host")
        try:
            port = int(req.get("port") or 21)
        except (TypeError, ValueError):
            port = 0
        if not 0 < port < 65536:
            raise HelperError("invalid port", "invalid_port")
        security = req.get("security", "plain")
        if security not in ("plain", "ftps", "ftps-insecure"):
            raise HelperError("invalid security mode", "invalid_security")
        user, password = req.get("user") or "", req.get("password") or ""
        for value in (user, password):
            if not isinstance(value, str) or "\r" in value or "\n" in value:
                raise HelperError("invalid credentials", "invalid_credentials")
        cwd = self.remote.connect({"host": host.strip(), "port": port, "user": user,
                                   "password": password, "security": security})
        history_remember({"host": host.strip(), "port": port, "user": user, "security": security})
        return {"cwd": cwd, "secure": security != "plain"}

    def cmd_history(self, job, req):
        return {"entries": history_load()}

    def cmd_history_remove(self, job, req):
        victim = _clean_entry({"host": req.get("host"), "port": req.get("port"),
                               "user": req.get("user", ""), "security": req.get("security")})
        if victim:
            try:
                history_save([e for e in history_load() if e != victim])
            except OSError as e:
                raise HelperError(describe(e), "os")
        return {"entries": history_load()}

    def cmd_disconnect(self, job, req):
        self.remote.disconnect()
        return {}

    # -- listing ------------------------------------------------------------------

    def cmd_list(self, job, req):
        side = req.get("side")
        hidden = bool(req.get("hidden"))
        if side == "local":
            base = local_path(req.get("path"))
            entries = []
            try:
                with os.scandir(base) as it:
                    for e in it:
                        if not hidden and e.name.startswith("."):
                            continue
                        try:
                            st = e.stat()                       # follows links
                        except OSError:
                            try:
                                st = e.stat(follow_symlinks=False)  # broken link
                            except OSError:
                                continue
                        kind = ("dir" if stat.S_ISDIR(st.st_mode) else
                                "file" if stat.S_ISREG(st.st_mode) else "other")
                        entries.append({"name": e.name, "type": kind, "size": st.st_size,
                                        "modified": int(st.st_mtime),
                                        "link": e.is_symlink()})
            except OSError as e:
                raise HelperError(describe(e), "os")
            return {"path": base, "entries": sort_entries(entries)}
        if side == "remote":
            r = self.remote.ready()
            r.ftp.cwd(check_remote_path(req.get("path")))
            cwd = r.ftp.pwd()
            r.cwd = cwd
            entries = r.list_dir(cwd)
            if not hidden:
                entries = [e for e in entries if not e["name"].startswith(".")]
            return {"path": cwd, "entries": sort_entries(entries)}
        raise HelperError("invalid side", "invalid_side")

    # -- simple file operations ----------------------------------------------------

    def _existing(self, side, directory):
        if side == "local":
            return set(os.listdir(local_path(directory)))
        return {e["name"] for e in self.remote.ready().list_dir(check_remote_path(directory))}

    @staticmethod
    def _conflicts(items, existing, overwrite):
        found = [it["name"] for it in items if it["name"] in existing]
        if found and not overwrite:
            raise HelperError("%d item(s) already exist" % len(found), "exists",
                              conflicts=found[:50])

    def cmd_mkdir(self, job, req):
        name, side = safe_name(req.get("name")), req.get("side")
        if side == "local":
            os.mkdir(os.path.join(local_path(req.get("dir")), name))
        elif side == "remote":
            r = self.remote.ready()
            r.ftp.mkd(posixpath.join(check_remote_path(req.get("dir")), name))
        else:
            raise HelperError("invalid side", "invalid_side")
        return {}

    def cmd_rename(self, job, req):
        old, new, side = safe_name(req.get("old")), safe_name(req.get("new")), req.get("side")
        if old == new:
            return {}
        if side not in ("local", "remote"):
            raise HelperError("invalid side", "invalid_side")
        directory = req.get("dir")
        if new in self._existing(side, directory):
            raise HelperError("'%s' already exists" % new, "exists", conflicts=[new])
        if side == "local":
            base = local_path(directory)
            os.rename(os.path.join(base, old), os.path.join(base, new))
        else:
            base = check_remote_path(directory)
            self.remote.ready().ftp.rename(posixpath.join(base, old), posixpath.join(base, new))
        return {}

    def cmd_delete(self, job, req):
        side, items = req.get("side"), parse_items(req.get("items"))
        if side == "local":
            base = local_path(req.get("dir"))
            for it in items:
                job.check()
                local_remove(os.path.join(base, it["name"]), job)
        elif side == "remote":
            r = self.remote.ready()
            base = check_remote_path(req.get("dir"))
            for it in items:
                job.check()
                full = posixpath.join(base, it["name"])
                if it["type"] == "dir":
                    r.rmtree(full, job)
                else:
                    r.ftp.delete(full)
        else:
            raise HelperError("invalid side", "invalid_side")
        return {"deleted": len(items)}

    def cmd_move(self, job, req):
        """Move/rename items to another directory on the same side."""
        side, items = req.get("side"), parse_items(req.get("items"))
        overwrite = bool(req.get("overwrite"))
        src_dir, dst_dir = req.get("src_dir"), req.get("dst_dir")
        if side not in ("local", "remote"):
            raise HelperError("invalid side", "invalid_side")
        self._conflicts(items, self._existing(side, dst_dir), overwrite)
        existing = self._existing(side, dst_dir) if overwrite else set()
        if side == "local":
            src, dst = local_path(src_dir), local_path(dst_dir)
            for it in items:
                job.check()
                s, d = os.path.join(src, it["name"]), os.path.join(dst, it["name"])
                if it["type"] == "dir" and is_inside(dst, s):
                    raise HelperError("cannot move a folder into itself", "invalid_move")
                if it["name"] in existing:
                    if os.path.isdir(d) and not os.path.islink(d):
                        raise HelperError("cannot overwrite folder '%s'" % it["name"], "exists")
                    os.remove(d)
                shutil.move(s, d)
        else:
            r = self.remote.ready()
            src, dst = check_remote_path(src_dir), check_remote_path(dst_dir)
            for it in items:
                job.check()
                s, d = posixpath.join(src, it["name"]), posixpath.join(dst, it["name"])
                if it["type"] == "dir" and (dst + "/").startswith(s.rstrip("/") + "/"):
                    raise HelperError("cannot move a folder into itself", "invalid_move")
                if it["name"] in existing:
                    if it["type"] == "dir":
                        raise HelperError("cannot overwrite folder '%s'" % it["name"], "exists")
                    r.ftp.delete(d)
                r.ftp.rename(s, d)
        return {"moved": len(items)}

    def cmd_copy(self, job, req):
        """Copy items to another directory (local side only; FTP has no COPY)."""
        if req.get("side") != "local":
            raise HelperError("FTP cannot copy inside the server; use Move",
                              "unsupported")
        items = parse_items(req.get("items"))
        src, dst = local_path(req.get("src_dir")), local_path(req.get("dst_dir"))
        overwrite = bool(req.get("overwrite"))
        self._conflicts(items, set(os.listdir(dst)), overwrite)
        for it in items:
            job.check()
            s, d = os.path.join(src, it["name"]), os.path.join(dst, it["name"])
            if os.path.isdir(s) and not os.path.islink(s):
                if is_inside(dst, s):
                    raise HelperError("cannot copy a folder into itself", "invalid_move")
                copy_tree_safely(job, s, d, dst, [0])
            else:
                copy_file_safely(s, d)
        return {"copied": len(items)}

    # -- transfers --------------------------------------------------------------------

    def _run_tasks(self, job, tasks, make_dir, transfer):
        job.total_files = sum(1 for t in tasks if t[0] == "file")
        job.total_bytes = sum(t[3] for t in tasks if t[0] == "file")
        job.progress(force=True)
        for t in tasks:
            job.check()
            if t[0] == "dir":
                make_dir(t[1])
            else:
                transfer(job, t[1], t[2], t[3])
        return {"files": job.done_files, "bytes": job.done_bytes, "skipped": job.skipped}

    def cmd_download(self, job, req):
        r = self.remote.ready()
        rdir = check_remote_path(req.get("remote_dir"))
        ldir = local_path(req.get("local_dir"))
        if not os.path.isdir(ldir):
            raise HelperError("destination is not a folder", "invalid_path")
        items = parse_items(req.get("items"))
        if not req.get("overwrite"):
            clash = [it["name"] for it in items
                     if os.path.lexists(os.path.join(ldir, it["name"]))]
            if clash:
                raise HelperError("%d item(s) already exist" % len(clash), "exists",
                                  conflicts=clash[:50])
        tasks, counter = [], [0]
        for it in items:
            s, d = posixpath.join(rdir, it["name"]), os.path.join(ldir, it["name"])
            if it["type"] == "dir":
                tasks.append(("dir", d))
                r.plan_download(job, s, d, tasks, counter)
            elif it["type"] == "file":
                tasks.append(("file", s, d, it["size"]))
            else:
                job.skipped += 1
        def make_dir(path):
            make_local_dir(ldir, path)

        def fetch(job_, src, dst, size):
            ensure_plain_path(ldir, os.path.dirname(dst))
            r.download_file(job_, src, dst, size)

        return self._run_tasks(job, tasks, make_dir, fetch)

    def cmd_upload(self, job, req):
        r = self.remote.ready()
        ldir = local_path(req.get("local_dir"))
        rdir = check_remote_path(req.get("remote_dir"))
        items = parse_items(req.get("items"))
        remote_types = {e["name"]: e["type"] for e in r.list_dir(rdir)}
        for it in items:        # a file never replaces a folder, nor a folder a file
            there = remote_types.get(it["name"])
            if there is None:
                continue
            if it["type"] == "file" and there == "dir":
                raise HelperError("'%s' is a folder on the server; a file cannot replace it" % it["name"],
                                  "type_mismatch")
            if it["type"] == "dir" and there != "dir":
                raise HelperError("'%s' is not a folder on the server; a folder cannot replace it" % it["name"],
                                  "type_mismatch")
        self._conflicts(items, set(remote_types), bool(req.get("overwrite")))
        tasks, counter = [], [0]
        for it in items:
            s, d = os.path.join(ldir, it["name"]), posixpath.join(rdir, it["name"])
            st = os.lstat(s)
            if stat.S_ISLNK(st.st_mode):
                job.skipped += 1
            elif stat.S_ISDIR(st.st_mode):
                tasks.append(("dir", d))
                plan_upload(job, s, d, tasks, counter)
            elif stat.S_ISREG(st.st_mode):
                tasks.append(("file", s, d, st.st_size))
            else:
                job.skipped += 1
        return self._run_tasks(job, tasks, r.ensure_dir, r.upload_file)


# --------------------------------------------------------------------------
# main loop
# --------------------------------------------------------------------------

def reader(ctl, work):
    """Read requests from stdin. `cancel` is handled here, immediately."""
    try:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
                if not isinstance(req, dict):
                    raise ValueError("request must be an object")
            except ValueError:
                emit({"event": "error", "error": "malformed request"})
                continue
            cmd = req.get("cmd")
            if cmd == "cancel":
                ctl.request_cancel()
            elif cmd == "quit":
                break
            else:
                req["_seq"] = ctl.next_seq()
                work.put(req)
    finally:
        ctl.closing = True      # stdin closed: stop whatever is running
        work.put(None)


def main():
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    ctl, work = Control(), queue.Queue()
    app = App(ctl)
    threading.Thread(target=reader, args=(ctl, work), daemon=True).start()
    emit({"event": "ready", "version": 1})
    while True:
        req = work.get()
        if req is None:
            break
        app.handle(req)
    app.remote.disconnect()


if __name__ == "__main__":
    main()
