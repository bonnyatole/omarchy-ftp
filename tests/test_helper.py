"""End-to-end tests for ftp_helper.py against a real FTP server (pyftpdlib).

    pip install pyftpdlib pyopenssl
    python3 -m unittest discover -s tests -v
"""

import importlib.util
import json
import os
import posixpath
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler, ThrottledDTPHandler
from pyftpdlib.servers import FTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
HELPER = os.path.join(os.path.dirname(HERE), "ftp_helper.py")
USER, PASSWORD = "tester", "s3cret pass"

import logging
from pyftpdlib.log import config_logging
config_logging(level=logging.ERROR)   # keep the test output readable

spec = importlib.util.spec_from_file_location("ftp_helper", HELPER)
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)


def slurp(path):
    with open(path, "rb") as fh:
        return fh.read()


class Server:
    """A throw-away FTP server on 127.0.0.1 serving a temp directory."""

    def __init__(self, root, mlsd=True, tls_cert=None, throttle=None, timeout=300):
        auth = DummyAuthorizer()
        auth.add_user(USER, PASSWORD, root, perm="elradfmwMT")
        if tls_cert:
            from pyftpdlib.handlers import TLS_FTPHandler
            base = TLS_FTPHandler
        else:
            base = FTPHandler

        class Handler(base):
            pass

        Handler.authorizer = auth
        Handler.timeout = timeout
        if not mlsd:
            Handler.proto_cmds = {k: v for k, v in base.proto_cmds.items()
                                  if k not in ("MLSD", "MLST")}
        if tls_cert:
            Handler.certfile = tls_cert
            Handler.tls_control_required = True
            Handler.tls_data_required = True
        if throttle:
            class Dtp(ThrottledDTPHandler):
                read_limit = throttle
                write_limit = throttle
            Handler.dtp_handler = Dtp
        self.server = FTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.address[1]
        self.thread = threading.Thread(
            target=lambda: self.server.serve_forever(timeout=0.05, blocking=True), daemon=True)
        self.thread.start()

    def close(self):
        self.server.close_all()


class Client:
    """Drives ftp_helper.py as a subprocess, exactly like the QML panel does."""

    def __init__(self):
        self.proc = subprocess.Popen(
            [sys.executable, "-I", "-B", HELPER], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        self.cond = threading.Condition()
        self.replies, self.events, self.raw = {}, [], []
        self.next_id = 1
        threading.Thread(target=self._read, daemon=True).start()
        self.wait_event("ready")

    def _read(self):
        for line in self.proc.stdout:
            self.raw.append(line)
            msg = json.loads(line)            # every line must be valid JSON
            with self.cond:
                if "event" in msg:
                    self.events.append(msg)
                else:
                    self.replies[msg["id"]] = msg
                self.cond.notify_all()

    def wait_event(self, name, timeout=10, predicate=lambda m: True):
        end = time.time() + timeout
        with self.cond:
            while True:
                for m in self.events:
                    if m["event"] == name and predicate(m):
                        self.events.remove(m)
                        return m
                left = end - time.time()
                if left <= 0:
                    raise TimeoutError("no %s event" % name)
                self.cond.wait(left)

    def send(self, cmd, **params):
        rid = self.next_id
        self.next_id += 1
        params.update(id=rid, cmd=cmd)
        self.proc.stdin.write(json.dumps(params) + "\n")
        self.proc.stdin.flush()
        return rid

    def wait(self, rid, timeout=20):
        end = time.time() + timeout
        with self.cond:
            while rid not in self.replies:
                left = end - time.time()
                if left <= 0:
                    raise TimeoutError("no reply to request %d" % rid)
                self.cond.wait(left)
            return self.replies.pop(rid)

    def call(self, cmd, timeout=20, **params):
        return self.wait(self.send(cmd, **params), timeout)

    def ok(self, cmd, **params):
        r = self.call(cmd, **params)
        assert r["ok"], r
        return r["result"]

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=10)
        except Exception:
            self.proc.kill()
        for pipe in (self.proc.stdout, self.proc.stderr):
            try:
                pipe.close()
            except Exception:
                pass


class HelperTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ftptest-")
        self.state = os.path.join(self.tmp, "state")
        os.environ["OMARCHY_FTP_STATE_DIR"] = self.state
        self.srv_dir = os.path.join(self.tmp, "server")
        self.loc = os.path.join(self.tmp, "local")
        os.makedirs(self.srv_dir)
        os.makedirs(self.loc)
        self.servers, self.clients = [], []

    def tearDown(self):
        for c in self.clients:
            c.close()
        for s in self.servers:
            s.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def server(self, **kw):
        s = Server(self.srv_dir, **kw)
        self.servers.append(s)
        return s

    def client(self):
        c = Client()
        self.clients.append(c)
        return c

    def connected(self, security="plain", **server_kw):
        srv = self.server(**server_kw)
        c = self.client()
        r = c.call("connect", host="127.0.0.1", port=srv.port, user=USER,
                   password=PASSWORD, security=security)
        self.assertTrue(r["ok"], r)
        return c, srv

    def write(self, base, rel, data=b"x"):
        p = os.path.join(base, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        return p


class ConnectTimeoutTests(HelperTestCase):
    def test_silent_server_fails_fast(self):
        import socket
        silent = socket.socket()
        silent.bind(("127.0.0.1", 0))
        silent.listen(1)               # accepts connections (backlog) but never speaks
        self.addCleanup(silent.close)
        os.environ["OMARCHY_FTP_CONNECT_TIMEOUT"] = "1"
        self.addCleanup(os.environ.pop, "OMARCHY_FTP_CONNECT_TIMEOUT", None)
        c = self.client()
        start = time.time()
        r = c.call("connect", host="127.0.0.1", port=silent.getsockname()[1], user="u", password="p",
                   security="plain")
        self.assertFalse(r["ok"])
        self.assertEqual(r["code"], "connect_failed")
        self.assertLess(time.time() - start, 5)


class HistoryTests(HelperTestCase):
    def test_successful_connect_is_remembered_without_password(self):
        c, srv = self.connected()
        entries = c.ok("history")["entries"]
        self.assertEqual(entries, [{"host": "127.0.0.1", "port": srv.port, "user": USER, "security": "plain"}])
        raw = slurp(os.path.join(self.state, "connections.json")).decode()
        self.assertNotIn(PASSWORD, raw)
        self.assertEqual(oct(os.stat(os.path.join(self.state, "connections.json")).st_mode & 0o777), "0o600")

    def test_save_fixes_permissions_of_preexisting_tmp_file(self):
        os.makedirs(self.state)
        tmp = os.path.join(self.state, "connections.json.tmp")
        with open(tmp, "w") as fh:
            fh.write("old")
        os.chmod(tmp, 0o644)
        helper.history_remember({"host": "h.example", "port": 21, "user": "u", "security": "ftps"})
        final = os.path.join(self.state, "connections.json")
        self.assertEqual(oct(os.stat(final).st_mode & 0o777), "0o600")

    def test_failed_connect_is_not_remembered(self):
        srv = self.server()
        c = self.client()
        r = c.call("connect", host="127.0.0.1", port=srv.port, user=USER, password="wrong", security="plain")
        self.assertFalse(r["ok"])
        self.assertEqual(c.ok("history")["entries"], [])

    def test_most_recent_first_no_duplicates_and_remove(self):
        c = self.client()
        for host in ("a.example", "b.example", "a.example"):
            history_remember = helper.history_remember
            os.environ["OMARCHY_FTP_STATE_DIR"] = self.state
            history_remember({"host": host, "port": 21, "user": "u", "security": "ftps"})
        hosts = [e["host"] for e in c.ok("history")["entries"]]
        self.assertEqual(hosts, ["a.example", "b.example"])
        left = c.ok("history_remove", host="a.example", port=21, user="u", security="ftps")["entries"]
        self.assertEqual([e["host"] for e in left], ["b.example"])

    def test_corrupt_or_hostile_file_is_ignored(self):
        os.makedirs(self.state)
        with open(os.path.join(self.state, "connections.json"), "w") as fh:
            fh.write('[{"host":"ok.example","port":21,"user":"u","security":"ftps"},'
                     '{"host":"bad host","port":21,"user":"","security":"ftps"},'
                     '{"host":"x","port":99999,"user":"","security":"ftps"},'
                     '{"host":"x","port":21,"user":"","security":"telnet"}, 5, null]')
        c = self.client()
        self.assertEqual([e["host"] for e in c.ok("history")["entries"]], ["ok.example"])
        with open(os.path.join(self.state, "connections.json"), "w") as fh:
            fh.write("not json")
        self.assertEqual(c.ok("history")["entries"], [])


class ConnectionTests(HelperTestCase):
    def test_connect_and_list(self):
        self.write(self.srv_dir, "b.txt", b"hello")
        self.write(self.srv_dir, "A dir/inner.txt")
        self.write(self.srv_dir, ".hidden")
        c, _ = self.connected()
        res = c.ok("list", side="remote", path="/")
        self.assertEqual(res["path"], "/")
        self.assertEqual([(e["name"], e["type"]) for e in res["entries"]],
                         [("A dir", "dir"), ("b.txt", "file")])   # dirs first, hidden filtered
        self.assertEqual(res["entries"][1]["size"], 5)
        self.assertIsInstance(res["entries"][1]["modified"], int)
        res = c.ok("list", side="remote", path="/", hidden=True)
        self.assertIn(".hidden", [e["name"] for e in res["entries"]])
        res = c.ok("list", side="remote", path="/A dir")
        self.assertEqual(res["path"], "/A dir")

    def test_bad_password_and_refused(self):
        srv = self.server()
        c = self.client()
        r = c.call("connect", host="127.0.0.1", port=srv.port, user=USER, password="nope")
        self.assertFalse(r["ok"])
        self.assertEqual(r["code"], "connect_failed")
        self.assertNotIn("nope", json.dumps(r))
        r = c.call("connect", host="127.0.0.1", port=1, user=USER, password=PASSWORD)
        self.assertEqual(r["code"], "connect_failed")
        r = c.call("list", side="remote", path="/")
        self.assertEqual(r["code"], "not_connected")

    def test_input_validation(self):
        c = self.client()
        for bad in ({"host": ""}, {"host": "a b"}, {"host": "x\r\nQUIT"},
                    {"host": "h", "port": 70000}, {"host": "h", "port": "x"},
                    {"host": "h", "security": "weird"},
                    {"host": "h", "user": "a\nb"}, {"host": "h", "password": "p\r\nq"}):
            r = c.call("connect", **bad)
            self.assertFalse(r["ok"], bad)

    def test_protocol_robustness(self):
        c = self.client()
        c.proc.stdin.write("this is not json\n\n[1,2]\n")
        c.proc.stdin.flush()
        c.wait_event("error")
        c.wait_event("error")
        self.assertEqual(c.call("nonsense")["code"], "unknown_command")
        self.assertEqual(c.call("__class__")["code"], "unknown_command")
        self.assertTrue(c.call("list", side="local", path="~")["ok"])

    def test_password_never_echoed(self):
        c, _ = self.connected()
        c.ok("list", side="remote", path="/")
        self.assertFalse(any(PASSWORD in line for line in c.raw))

    def test_disconnect_forgets_and_blocks(self):
        c, _ = self.connected()
        c.ok("disconnect")
        self.assertEqual(c.call("list", side="remote", path="/")["code"], "not_connected")


class FileOperationTests(HelperTestCase):
    def test_remote_mkdir_rename_delete(self):
        c, _ = self.connected()
        c.ok("mkdir", side="remote", dir="/", name="new folder")
        self.assertTrue(os.path.isdir(os.path.join(self.srv_dir, "new folder")))
        self.write(self.srv_dir, "new folder/deep/er/file.txt")
        c.ok("rename", side="remote", dir="/", old="new folder", new="renamed")
        self.assertTrue(os.path.isdir(os.path.join(self.srv_dir, "renamed", "deep")))
        r = c.call("mkdir", side="remote", dir="/", name="renamed")
        self.assertFalse(r["ok"])
        self.write(self.srv_dir, "other.txt")
        r = c.call("rename", side="remote", dir="/", old="other.txt", new="renamed")
        self.assertEqual(r["code"], "exists")
        c.ok("delete", side="remote", dir="/",
             items=[{"name": "renamed", "type": "dir"}, {"name": "other.txt", "type": "file"}])
        self.assertEqual(os.listdir(self.srv_dir), [])

    def test_remote_move(self):
        c, _ = self.connected()
        self.write(self.srv_dir, "src/a.txt", b"A")
        self.write(self.srv_dir, "src/sub/b.txt", b"B")
        os.makedirs(os.path.join(self.srv_dir, "dst"))
        c.ok("move", side="remote", src_dir="/src", dst_dir="/dst",
             items=[{"name": "a.txt", "type": "file"}, {"name": "sub", "type": "dir"}])
        self.assertTrue(os.path.exists(os.path.join(self.srv_dir, "dst", "a.txt")))
        self.assertTrue(os.path.exists(os.path.join(self.srv_dir, "dst", "sub", "b.txt")))
        self.assertEqual(os.listdir(os.path.join(self.srv_dir, "src")), [])
        # conflict, then overwrite
        self.write(self.srv_dir, "src/a.txt", b"NEW")
        r = c.call("move", side="remote", src_dir="/src", dst_dir="/dst",
                   items=[{"name": "a.txt", "type": "file"}])
        self.assertEqual((r["code"], r["conflicts"]), ("exists", ["a.txt"]))
        c.ok("move", side="remote", src_dir="/src", dst_dir="/dst", overwrite=True,
             items=[{"name": "a.txt", "type": "file"}])
        self.assertEqual(slurp(os.path.join(self.srv_dir, "dst", "a.txt")), b"NEW")
        # a folder cannot be moved into itself
        r = c.call("move", side="remote", src_dir="/", dst_dir="/dst/sub",
                   items=[{"name": "dst", "type": "dir"}])
        self.assertEqual(r["code"], "invalid_move")

    def test_remote_copy_is_unsupported(self):
        c, _ = self.connected()
        r = c.call("copy", side="remote", src_dir="/", dst_dir="/",
                   items=[{"name": "x", "type": "file"}])
        self.assertEqual(r["code"], "unsupported")

    def test_local_operations(self):
        c = self.client()
        res = c.ok("list", side="local", path=self.loc)
        self.assertEqual(res["entries"], [])
        c.ok("mkdir", side="local", dir=self.loc, name="d")
        self.write(self.loc, "d/f.txt", b"1")
        c.ok("rename", side="local", dir=self.loc, old="d", new="e")
        self.assertTrue(os.path.exists(os.path.join(self.loc, "e", "f.txt")))
        self.write(self.loc, "taken")
        self.assertEqual(c.call("rename", side="local", dir=self.loc, old="e", new="taken")["code"],
                         "exists")
        # copy and move
        os.makedirs(os.path.join(self.loc, "dest"))
        c.ok("copy", side="local", src_dir=self.loc, dst_dir=os.path.join(self.loc, "dest"),
             items=[{"name": "e", "type": "dir"}, {"name": "taken", "type": "file"}])
        self.assertTrue(os.path.exists(os.path.join(self.loc, "dest", "e", "f.txt")))
        self.assertTrue(os.path.exists(os.path.join(self.loc, "e", "f.txt")))   # still there
        r = c.call("copy", side="local", src_dir=self.loc, dst_dir=os.path.join(self.loc, "dest"),
                   items=[{"name": "taken", "type": "file"}])
        self.assertEqual(r["code"], "exists")
        r = c.call("copy", side="local", src_dir=self.loc, dst_dir=os.path.join(self.loc, "e"),
                   items=[{"name": "e", "type": "dir"}])
        self.assertEqual(r["code"], "invalid_move")
        c.ok("move", side="local", src_dir=self.loc, dst_dir=os.path.join(self.loc, "dest"),
             overwrite=True, items=[{"name": "taken", "type": "file"}])
        self.assertFalse(os.path.exists(os.path.join(self.loc, "taken")))
        c.ok("delete", side="local", dir=self.loc,
             items=[{"name": "e", "type": "dir"}, {"name": "dest", "type": "dir"}])
        self.assertEqual(os.listdir(self.loc), [])

    def test_local_delete_never_follows_symlinks(self):
        c = self.client()
        precious = os.path.join(self.tmp, "precious")
        self.write(precious, "keep.txt")
        os.symlink(precious, os.path.join(self.loc, "link-to-dir"))
        os.makedirs(os.path.join(self.loc, "folder"))
        os.symlink(precious, os.path.join(self.loc, "folder", "inner-link"))
        c.ok("delete", side="local", dir=self.loc,
             items=[{"name": "link-to-dir", "type": "dir"}, {"name": "folder", "type": "dir"}])
        self.assertTrue(os.path.exists(os.path.join(precious, "keep.txt")))
        self.assertEqual(os.listdir(self.loc), [])

    def test_local_list_reports_links_and_hidden(self):
        c = self.client()
        self.write(self.loc, ".dot")
        os.makedirs(os.path.join(self.loc, "real"))
        os.symlink(os.path.join(self.loc, "real"), os.path.join(self.loc, "ln"))
        os.symlink("/nonexistent/target", os.path.join(self.loc, "broken"))
        res = c.ok("list", side="local", path=self.loc)
        by = {e["name"]: e for e in res["entries"]}
        self.assertNotIn(".dot", by)
        self.assertEqual((by["ln"]["type"], by["ln"]["link"]), ("dir", True))
        self.assertEqual(by["real"]["link"], False)
        self.assertIn("broken", by)
        self.assertIn(".dot", [e["name"] for e in c.ok("list", side="local", path=self.loc,
                                                       hidden=True)["entries"]])
        self.assertFalse(c.call("list", side="local", path="/nonexistent")["ok"])


class TransferTests(HelperTestCase):
    def tree(self, base):
        self.write(base, "tree/top.txt", b"top")
        self.write(base, "tree/empty.bin", b"")
        self.write(base, "tree/space dir/nested/deep file.txt", b"deep" * 1000)
        self.write(base, "tree/èà 日本.txt", "unicode ✓".encode())
        self.write(base, "tree/big.bin", os.urandom(1_500_000))
        os.makedirs(os.path.join(base, "tree", "emptydir"))

    def snapshot(self, base):
        out = {}
        for root, dirs, files in os.walk(base):
            for d in dirs:
                out[os.path.relpath(os.path.join(root, d), base) + "/"] = None
            for f in files:
                with open(os.path.join(root, f), "rb") as fh:
                    out[os.path.relpath(os.path.join(root, f), base)] = fh.read()
        return out

    def test_upload_then_download_roundtrip(self):
        c, _ = self.connected()
        self.tree(self.loc)
        r = c.ok("upload", local_dir=self.loc, remote_dir="/", items=[{"name": "tree", "type": "dir"}])
        self.assertEqual(r["files"], 5)
        self.assertEqual(self.snapshot(self.srv_dir), self.snapshot(self.loc))
        prog = [e for e in c.events if e["event"] == "progress"]
        self.assertTrue(prog)
        self.assertEqual(prog[-1]["files_total"], 5)
        self.assertEqual(prog[-1]["bytes_done"], prog[-1]["bytes_total"])
        # download into a fresh folder
        dl = os.path.join(self.tmp, "dl")
        os.makedirs(dl)
        r = c.ok("download", remote_dir="/", local_dir=dl, items=[{"name": "tree", "type": "dir"}])
        self.assertEqual(r["files"], 5)
        self.assertEqual(self.snapshot(dl), self.snapshot(self.loc))
        self.assertFalse([f for _, _, fs in os.walk(dl) for f in fs if f.endswith(".part")])

    def test_conflicts_then_overwrite(self):
        c, _ = self.connected()
        self.write(self.loc, "f.txt", b"local")
        self.write(self.srv_dir, "f.txt", b"remote")
        r = c.call("upload", local_dir=self.loc, remote_dir="/", items=[{"name": "f.txt", "type": "file"}])
        self.assertEqual((r["code"], r["conflicts"]), ("exists", ["f.txt"]))
        self.assertEqual(slurp(os.path.join(self.srv_dir, "f.txt")), b"remote")
        c.ok("upload", local_dir=self.loc, remote_dir="/", overwrite=True,
             items=[{"name": "f.txt", "type": "file"}])
        self.assertEqual(slurp(os.path.join(self.srv_dir, "f.txt")), b"local")
        self.write(self.srv_dir, "g.txt", b"srv")
        self.write(self.loc, "g.txt", b"keep me")
        r = c.call("download", remote_dir="/", local_dir=self.loc, items=[{"name": "g.txt", "type": "file"}])
        self.assertEqual(r["code"], "exists")
        self.assertEqual(slurp(os.path.join(self.loc, "g.txt")), b"keep me")

    def test_upload_skips_symlinks(self):
        c, _ = self.connected()
        secret = self.write(self.tmp, "secret/passwd", b"top secret")
        self.write(self.loc, "d/ok.txt", b"ok")
        os.symlink(os.path.dirname(secret), os.path.join(self.loc, "d", "link"))
        os.symlink(secret, os.path.join(self.loc, "d", "filelink"))
        os.symlink(secret, os.path.join(self.loc, "toplink"))
        r = c.ok("upload", local_dir=self.loc, remote_dir="/",
                 items=[{"name": "d", "type": "dir"}, {"name": "toplink", "type": "file"}])
        self.assertEqual((r["files"], r["skipped"]), (1, 3))
        self.assertEqual(self.snapshot(self.srv_dir), {"d/": None, "d/ok.txt": b"ok"})

    def test_cancel_mid_download_then_connection_still_works(self):
        self.write(self.srv_dir, "big.bin", os.urandom(3_000_000))
        self.write(self.srv_dir, "small.txt", b"small")
        c, _ = self.connected(throttle=400_000)
        rid = c.send("download", remote_dir="/", local_dir=self.loc,
                     items=[{"name": "big.bin", "type": "file", "size": 3_000_000}])
        c.wait_event("progress", predicate=lambda m: m["bytes_done"] > 0)
        c.proc.stdin.write(json.dumps({"cmd": "cancel"}) + "\n")
        c.proc.stdin.flush()
        r = c.wait(rid, timeout=15)
        self.assertEqual((r["ok"], r["code"]), (False, "cancelled"))
        self.assertEqual(os.listdir(self.loc), [])               # no partial file left over
        res = c.ok("list", side="remote", path="/")              # control channel was resynced
        self.assertEqual(len(res["entries"]), 2)
        c.ok("download", remote_dir="/", local_dir=self.loc,
             items=[{"name": "small.txt", "type": "file", "size": 5}])
        self.assertEqual(slurp(os.path.join(self.loc, "small.txt")), b"small")

    def test_cancel_mid_upload_removes_partial_file(self):
        # Big enough that the socket buffers fill up and the slow server
        # throttles the sender; otherwise everything is buffered instantly.
        self.write(self.loc, "big.bin", b"\0" * 64_000_000)
        c, _ = self.connected(throttle=400_000)
        rid = c.send("upload", local_dir=self.loc, remote_dir="/",
                     items=[{"name": "big.bin", "type": "file"}])
        c.wait_event("progress", predicate=lambda m: m["bytes_done"] > 0)
        c.proc.stdin.write(json.dumps({"cmd": "cancel"}) + "\n")
        c.proc.stdin.flush()
        self.assertEqual(c.wait(rid, timeout=15)["code"], "cancelled")
        time.sleep(0.3)
        self.assertEqual(os.listdir(self.srv_dir), [])
        self.assertTrue(c.ok("list", side="remote", path="/")["entries"] == [])

    def test_download_never_touches_preexisting_part_file(self):
        self.write(self.srv_dir, "doc.txt", b"new content")
        self.write(self.loc, "doc.txt.part", b"PRECIOUS")
        outside = self.write(self.tmp, "outside.txt", b"OUTSIDE")
        os.symlink(outside, os.path.join(self.loc, "link.txt.part"))
        self.write(self.srv_dir, "link.txt", b"from server")
        c, _ = self.connected()
        c.ok("download", remote_dir="/", local_dir=self.loc,
             items=[{"name": "doc.txt", "type": "file", "size": 11},
                    {"name": "link.txt", "type": "file", "size": 11}])
        self.assertEqual(slurp(os.path.join(self.loc, "doc.txt")), b"new content")
        self.assertEqual(slurp(os.path.join(self.loc, "doc.txt.part")), b"PRECIOUS")
        self.assertEqual(slurp(outside), b"OUTSIDE")
        self.assertEqual(slurp(os.path.join(self.loc, "link.txt")), b"from server")
        self.assertTrue(os.path.islink(os.path.join(self.loc, "link.txt.part")))
        leftovers = [n for n in os.listdir(self.loc) if n.endswith(".part") and n not in ("doc.txt.part", "link.txt.part")]
        self.assertEqual(leftovers, [])
        mode = os.stat(os.path.join(self.loc, "doc.txt")).st_mode & 0o777
        self.assertNotEqual(mode, 0o600)     # honours the umask, not mkstemp's private mode

    def test_failed_download_leaves_no_temp_file(self):
        c, _ = self.connected()
        r = c.call("download", remote_dir="/", local_dir=self.loc,
                   items=[{"name": "missing.txt", "type": "file", "size": 1}])
        self.assertFalse(r["ok"])
        self.assertEqual(os.listdir(self.loc), [])

    def test_late_cancel_does_not_affect_next_request(self):
        c, _ = self.connected()
        c.ok("list", side="remote", path="/")
        c.proc.stdin.write(json.dumps({"cmd": "cancel"}) + "\n")   # nothing is running
        c.proc.stdin.flush()
        self.write(self.loc, "f.txt", b"abc")
        c.ok("upload", local_dir=self.loc, remote_dir="/", items=[{"name": "f.txt", "type": "file"}])
        self.assertEqual(slurp(os.path.join(self.srv_dir, "f.txt")), b"abc")

    def test_server_without_mlsd_uses_list(self):
        self.write(self.srv_dir, "plain.txt", b"12345")
        self.write(self.srv_dir, "dir/inner.txt", b"in")
        c, _ = self.connected(mlsd=False)
        res = c.ok("list", side="remote", path="/")
        self.assertEqual([(e["name"], e["type"], e["size"]) for e in res["entries"] if e["type"] == "file"],
                         [("plain.txt", "file", 5)])
        self.assertEqual([e["name"] for e in res["entries"] if e["type"] == "dir"], ["dir"])
        dl = os.path.join(self.tmp, "dl")
        os.makedirs(dl)
        c.ok("download", remote_dir="/", local_dir=dl, items=[{"name": "dir", "type": "dir"}])
        self.assertEqual(slurp(os.path.join(dl, "dir", "inner.txt")), b"in")


class TlsTests(HelperTestCase):
    def cert(self):
        path = os.path.join(self.tmp, "cert.pem")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", path,
                        "-out", path, "-days", "1", "-subj", "/CN=localhost"],
                       check=True, capture_output=True)
        return path

    def test_self_signed_is_rejected_unless_explicitly_allowed(self):
        srv = self.server(tls_cert=self.cert())
        c = self.client()
        r = c.call("connect", host="127.0.0.1", port=srv.port, user=USER,
                   password=PASSWORD, security="ftps")
        self.assertEqual((r["ok"], r["code"]), (False, "tls_verify"))
        r = c.call("connect", host="127.0.0.1", port=srv.port, user=USER,
                   password=PASSWORD, security="ftps-insecure")
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["result"]["secure"])
        self.write(self.loc, "enc.txt", b"over tls")
        c.ok("upload", local_dir=self.loc, remote_dir="/", items=[{"name": "enc.txt", "type": "file"}])
        self.assertEqual(slurp(os.path.join(self.srv_dir, "enc.txt")), b"over tls")
        dl = os.path.join(self.tmp, "dl")
        os.makedirs(dl)
        c.ok("download", remote_dir="/", local_dir=dl, items=[{"name": "enc.txt", "type": "file"}])
        self.assertEqual(slurp(os.path.join(dl, "enc.txt")), b"over tls")

    def test_plain_client_cannot_talk_to_tls_only_server(self):
        srv = self.server(tls_cert=self.cert())
        c = self.client()
        r = c.call("connect", host="127.0.0.1", port=srv.port, user=USER,
                   password=PASSWORD, security="plain")
        self.assertFalse(r["ok"])


class HostileServerTests(unittest.TestCase):
    """The server is untrusted: names it returns must never escape the destination."""

    def test_safe_name(self):
        for bad in ("", ".", "..", "a/b", "../x", "/etc/passwd", "a\x00b", "a\nb", "a\rb", None, 5):
            with self.assertRaises(helper.HelperError, msg=repr(bad)):
                helper.safe_name(bad)
        for good in ("a", "a b", "..hidden", "x.y", "日本", "-rf"):
            self.assertEqual(helper.safe_name(good), good)

    def test_malicious_listing_cannot_escape_destination(self):
        dest = tempfile.mkdtemp(prefix="hostile-")
        try:
            remote = helper.Remote()
            evil = [
                {"name": "../../escape.txt", "type": "file", "size": 1, "modified": None},
                {"name": "a/b", "type": "file", "size": 1, "modified": None},
                {"name": "..", "type": "dir", "size": 0, "modified": None},
                {"name": "ok.txt", "type": "file", "size": 3, "modified": None},
                {"name": "evil\nQUIT", "type": "file", "size": 1, "modified": None},
                {"name": "link", "type": "other", "size": 0, "modified": None},
            ]
            remote.list_dir = lambda path: evil      # what a hostile server could send
            job = helper.Job({"id": 1, "cmd": "download"}, helper.Control())
            tasks = []
            remote.plan_download(job, "/x", dest, tasks, [0])
            self.assertEqual([t[1] for t in tasks], ["/x/ok.txt"])
            self.assertEqual(job.skipped, 5)         # 4 invalid names (incl. "..") + 1 non-file entry
            for t in tasks:
                self.assertTrue(helper.is_inside(t[2], dest))
        finally:
            shutil.rmtree(dest)

    def test_endless_tree_is_bounded(self):
        remote = helper.Remote()
        remote.list_dir = lambda path: [{"name": "d", "type": "dir", "size": 0, "modified": None}]
        job = helper.Job({"id": 1, "cmd": "download"}, helper.Control())
        with self.assertRaises(helper.HelperError) as cm:
            remote.plan_download(job, "/", "/tmp/never", [], [0])
        self.assertEqual(cm.exception.code, "too_deep")

    def test_parse_list_line(self):
        p = helper.parse_list_line
        self.assertEqual(p("-rw-r--r--   1 ftp ftp  1234 Nov 23 14:02 my file.txt")["size"], 1234)
        self.assertEqual(p("drwxr-xr-x   2 ftp ftp  4096 Nov 23  2025 sub dir")["type"], "dir")
        self.assertEqual(p("lrwxrwxrwx   1 ftp ftp     4 Nov 23 14:02 ln -> target")["name"], "ln")
        self.assertEqual(p("11-23-26  02:02PM       <DIR>          Docs")["type"], "dir")
        self.assertEqual(p("11-23-26  02:02PM               555 a b.txt")["size"], 555)
        self.assertIsNone(p("total 12"))


class IdleReconnectTests(HelperTestCase):
    def test_reconnects_after_server_drops_idle_connection(self):
        self.write(self.srv_dir, "sub/f.txt")
        srv = self.server(timeout=1)               # server kills idle sessions after 1 s
        old = helper.IDLE_PING
        helper.IDLE_PING = 0.5
        self.addCleanup(setattr, helper, "IDLE_PING", old)
        out = []
        orig = helper.emit
        helper.emit = out.append
        self.addCleanup(setattr, helper, "emit", orig)
        app = helper.App(helper.Control())
        self.addCleanup(app.remote.disconnect)
        app.handle({"id": 1, "cmd": "connect", "host": "127.0.0.1", "port": srv.port,
                    "user": USER, "password": PASSWORD})
        app.handle({"id": 2, "cmd": "list", "side": "remote", "path": "/sub"})
        time.sleep(2.5)
        app.handle({"id": 3, "cmd": "list", "side": "remote", "path": "."})
        replies = {m["id"]: m for m in out if "id" in m}
        self.assertTrue(replies[3]["ok"], replies[3])
        self.assertEqual(replies[3]["result"]["path"], "/sub")   # working directory restored

class SymlinkSafetyTests(HelperTestCase):
    """Nothing may ever be written *through* a symlink that sits in the destination."""

    def setUp(self):
        super().setUp()
        self.outside = os.path.join(self.tmp, "outside")
        os.makedirs(self.outside)

    def test_local_copy_does_not_write_through_a_destination_link(self):
        src = os.path.join(self.tmp, "src"); dst = os.path.join(self.tmp, "dst")
        os.makedirs(dst)
        self.write(src, "f.txt", b"NEW")
        victim = self.write(self.outside, "outside.txt", b"OLD")
        os.symlink(victim, os.path.join(dst, "f.txt"))
        c = self.client()
        c.ok("copy", side="local", src_dir=src, dst_dir=dst,
             items=[{"name": "f.txt", "type": "file"}], overwrite=True)
        self.assertEqual(slurp(victim), b"OLD")
        self.assertFalse(os.path.islink(os.path.join(dst, "f.txt")))
        self.assertEqual(slurp(os.path.join(dst, "f.txt")), b"NEW")

    def test_local_copy_of_a_folder_refuses_a_destination_link(self):
        src = os.path.join(self.tmp, "src"); dst = os.path.join(self.tmp, "dst")
        self.write(src, "d/inner.txt", b"NEW")
        os.makedirs(dst)
        os.symlink(self.outside, os.path.join(dst, "d"))
        c = self.client()
        r = c.call("copy", side="local", src_dir=src, dst_dir=dst,
                   items=[{"name": "d", "type": "dir"}], overwrite=True)
        self.assertFalse(r["ok"], r)
        self.assertEqual(os.listdir(self.outside), [])

    def test_local_copy_of_a_tree_does_not_follow_nested_destination_links(self):
        src = os.path.join(self.tmp, "src"); dst = os.path.join(self.tmp, "dst")
        self.write(src, "d/sub/inner.txt", b"NEW")
        self.write(dst, "d/placeholder", b"x")
        os.symlink(self.outside, os.path.join(dst, "d", "sub"))
        c = self.client()
        r = c.call("copy", side="local", src_dir=src, dst_dir=dst,
                   items=[{"name": "d", "type": "dir"}], overwrite=True)
        self.assertFalse(r["ok"], r)
        self.assertEqual(os.listdir(self.outside), [])

    def test_local_copy_still_copies_trees_and_symlinks_as_links(self):
        src = os.path.join(self.tmp, "src"); dst = os.path.join(self.tmp, "dst")
        self.write(src, "d/a.txt", b"A")
        self.write(src, "d/sub/b.txt", b"B")
        os.symlink("a.txt", os.path.join(src, "d", "link"))
        os.makedirs(dst)
        c = self.client()
        c.ok("copy", side="local", src_dir=src, dst_dir=dst, items=[{"name": "d", "type": "dir"}])
        self.assertEqual(slurp(os.path.join(dst, "d", "sub", "b.txt")), b"B")
        self.assertEqual(os.readlink(os.path.join(dst, "d", "link")), "a.txt")

    def test_download_refuses_to_enter_a_linked_folder(self):
        self.write(self.srv_dir, "docs/secret.txt", b"secret")
        os.symlink(self.outside, os.path.join(self.loc, "docs"))
        c, _ = self.connected()
        r = c.call("download", remote_dir="/", local_dir=self.loc, overwrite=True,
                   items=[{"name": "docs", "type": "dir"}])
        self.assertFalse(r["ok"], r)
        self.assertEqual(os.listdir(self.outside), [])

    def test_download_refuses_nested_links(self):
        self.write(self.srv_dir, "docs/sub/secret.txt", b"secret")
        os.makedirs(os.path.join(self.loc, "docs"))
        os.symlink(self.outside, os.path.join(self.loc, "docs", "sub"))
        c, _ = self.connected()
        r = c.call("download", remote_dir="/", local_dir=self.loc, overwrite=True,
                   items=[{"name": "docs", "type": "dir"}])
        self.assertFalse(r["ok"], r)
        self.assertEqual(os.listdir(self.outside), [])

    def test_download_replaces_a_linked_file_instead_of_writing_through_it(self):
        self.write(self.srv_dir, "f.txt", b"from server")
        victim = self.write(self.outside, "victim.txt", b"OLD")
        os.symlink(victim, os.path.join(self.loc, "f.txt"))
        c, _ = self.connected()
        c.ok("download", remote_dir="/", local_dir=self.loc, overwrite=True,
             items=[{"name": "f.txt", "type": "file", "size": 11}])
        self.assertEqual(slurp(victim), b"OLD")
        self.assertEqual(slurp(os.path.join(self.loc, "f.txt")), b"from server")

    def test_local_delete_removes_links_but_not_their_targets(self):
        self.write(self.loc, "tree/a.txt", b"a")
        keep = self.write(self.outside, "keep.txt", b"keep")
        os.symlink(self.outside, os.path.join(self.loc, "tree", "dirlink"))
        os.symlink(keep, os.path.join(self.loc, "tree", "filelink"))
        c = self.client()
        c.ok("delete", side="local", dir=self.loc, items=[{"name": "tree", "type": "dir"}])
        self.assertFalse(os.path.exists(os.path.join(self.loc, "tree")))
        self.assertEqual(slurp(keep), b"keep")


class SafeUploadTests(HelperTestCase):
    """An upload must never damage the file it is replacing."""

    def test_overwrite_replaces_content_and_leaves_no_temp_file(self):
        self.write(self.srv_dir, "f.txt", b"OLD")
        self.write(self.loc, "f.txt", b"NEW CONTENT")
        c, _ = self.connected()
        c.ok("upload", local_dir=self.loc, remote_dir="/", overwrite=True,
             items=[{"name": "f.txt", "type": "file"}])
        self.assertEqual(slurp(os.path.join(self.srv_dir, "f.txt")), b"NEW CONTENT")
        self.assertEqual(os.listdir(self.srv_dir), ["f.txt"])

    def test_cancelled_overwrite_keeps_the_original_file(self):
        self.write(self.srv_dir, "big.bin", b"ORIGINAL")
        self.write(self.loc, "big.bin", b"\0" * 64_000_000)
        c, _ = self.connected(throttle=400_000)
        rid = c.send("upload", local_dir=self.loc, remote_dir="/", overwrite=True,
                     items=[{"name": "big.bin", "type": "file"}])
        c.wait_event("progress", predicate=lambda m: m["bytes_done"] > 0)
        c.proc.stdin.write(json.dumps({"cmd": "cancel"}) + "\n")
        c.proc.stdin.flush()
        self.assertEqual(c.wait(rid, timeout=15)["code"], "cancelled")
        time.sleep(0.3)
        self.assertEqual(os.listdir(self.srv_dir), ["big.bin"])
        self.assertEqual(slurp(os.path.join(self.srv_dir, "big.bin")), b"ORIGINAL")

    def test_upload_into_a_new_name_works_and_hides_nothing(self):
        self.write(self.loc, "a/b.txt", b"hello")
        c, _ = self.connected()
        c.ok("upload", local_dir=self.loc, remote_dir="/", items=[{"name": "a", "type": "dir"}])
        self.assertEqual(slurp(os.path.join(self.srv_dir, "a", "b.txt")), b"hello")
        self.assertEqual(os.listdir(os.path.join(self.srv_dir, "a")), ["b.txt"])


class StubUploadTests(unittest.TestCase):
    """upload_file against a stub FTP object (no network)."""

    class StubFtp:
        def __init__(self, mode):
            self.mode, self.calls = mode, []

        def storbinary(self, cmd, fh, blocksize, callback=None):
            self.calls.append(("STOR", cmd.split(" ", 1)[1]))
            if self.mode in ("stor_fails_midway", "stor_refused"):
                if self.mode == "stor_fails_midway":
                    callback(fh.read(5))
                raise helper.ftplib.error_temp("451 disk full")
            callback(fh.read())

        def rename(self, a, b):
            self.calls.append(("RENAME", a, b))
            if self.mode == "rename_fails_once" and not any(c[0] == "DELETE" for c in self.calls):
                raise helper.ftplib.error_perm("550 exists")

        def delete(self, path):
            self.calls.append(("DELETE", path))

        def nlst(self, *a):
            return []

    def run_upload(self, mode, create_src=True):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        src = os.path.join(tmp, "f.bin")
        if create_src:
            with open(src, "wb") as fh:
                fh.write(b"0123456789")
        remote = helper.Remote.__new__(helper.Remote)
        remote.ftp = self.StubFtp(mode)
        remote.list_dir = lambda path: [{"name": "f.bin", "type": "file", "size": 3}]
        remote.resync = lambda: None
        job = helper.Job({"id": 1, "cmd": "upload", "_seq": 1}, helper.Control())
        job.progress = lambda force=False: None
        try:
            remote.upload_file(job, src, "/d/f.bin", 10)
            err = None
        except Exception as e:     # noqa: BLE001
            err = e
        return remote.ftp.calls, err

    def stored_to(self, calls):
        return [c[1] for c in calls if c[0] == "STOR"]

    def test_missing_local_file_touches_nothing_on_the_server(self):
        calls, err = self.run_upload("ok", create_src=False)
        self.assertIsInstance(err, OSError)
        self.assertEqual(calls, [])

    def test_data_goes_to_a_temp_name_and_is_renamed_over_the_target(self):
        calls, err = self.run_upload("ok")
        self.assertIsNone(err)
        tmp = self.stored_to(calls)[0]
        self.assertNotEqual(tmp, "/d/f.bin")
        self.assertTrue(tmp.startswith("/d/") and tmp.endswith(".part"))
        self.assertIn(("RENAME", tmp, "/d/f.bin"), calls)
        self.assertNotIn(("DELETE", "/d/f.bin"), calls)

    def test_failed_transfer_deletes_only_the_temp_file(self):
        for mode in ("stor_fails_midway", "stor_refused"):
            calls, err = self.run_upload(mode)
            self.assertIsInstance(err, helper.ftplib.Error)
            tmp = self.stored_to(calls)[0]
            self.assertNotIn(("DELETE", "/d/f.bin"), calls, mode)
            self.assertNotIn("RENAME", [c[0] for c in calls], mode)
            self.assertIn(("DELETE", tmp), calls, mode)


class FakeServer:
    """A tiny in-memory FTP server for upload_file: it refuses to rename over an existing
    file (like some real servers) and can be told to fail specific renames."""

    def __init__(self, files, fail=lambda a, b, n: False, refuse_overwrite=True, dirs=()):
        self.files = dict(files)
        self.dirs = set(dirs)           # names in `files` that are folders
        self.fail = fail
        self.refuse_overwrite = refuse_overwrite
        self.renames = 0
        self.log = []

    def storbinary(self, cmd, fh, blocksize, callback=None):
        name = cmd.split(" ", 1)[1]
        data = fh.read()
        callback(data)
        self.files[name] = data
        self.log.append(("STOR", name))

    def rename(self, a, b):
        self.renames += 1
        self.log.append(("RENAME", a, b))
        if self.fail(a, b, self.renames):
            raise helper.ftplib.error_perm("550 no")
        if self.refuse_overwrite and b in self.files:
            raise helper.ftplib.error_perm("550 exists")
        self.files[b] = self.files.pop(a)

    def delete(self, path):
        self.log.append(("DELETE", path))
        if path not in self.files:
            raise helper.ftplib.error_perm("550 no such file")
        del self.files[path]


class PublishSafetyTests(unittest.TestCase):
    def upload(self, server):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        src = os.path.join(tmp, "f.bin")
        with open(src, "wb") as fh:
            fh.write(b"NEW")
        remote = helper.Remote.__new__(helper.Remote)
        remote.ftp = server
        remote.list_dir = lambda path: [{"name": posixpath.basename(n),
                                         "type": "dir" if n in server.dirs else "file", "size": 1}
                                        for n in server.files if posixpath.dirname(n) == path]
        remote.resync = lambda: None
        job = helper.Job({"id": 1, "cmd": "upload", "_seq": 1}, helper.Control())
        job.progress = lambda force=False: None
        try:
            remote.upload_file(job, src, "/d/f.bin", 3)
            return None
        except Exception as e:      # noqa: BLE001
            return e

    def test_server_refusing_overwrite_still_ends_with_the_new_content_and_no_leftovers(self):
        srv = FakeServer({"/d/f.bin": b"OLD"})
        self.assertIsNone(self.upload(srv))
        self.assertEqual(srv.files, {"/d/f.bin": b"NEW"})
        self.assertNotIn(("DELETE", "/d/f.bin"), srv.log)     # the old file is never deleted directly

    def test_failed_replacement_restores_the_old_file(self):
        # 1: tmp->dst refused (exists), 2: dst->backup ok, 3: tmp->dst fails, 4: backup->dst ok
        srv = FakeServer({"/d/f.bin": b"OLD"}, fail=lambda a, b, n: n == 3)
        err = self.upload(srv)
        self.assertIsNotNone(err)
        self.assertEqual(srv.files, {"/d/f.bin": b"OLD"})      # old file back, temp file removed

    def test_unrecoverable_failure_keeps_both_files_and_says_where(self):
        # the second tmp->dst fails AND restoring the backup fails: nothing may be deleted
        srv = FakeServer({"/d/f.bin": b"OLD"},
                         fail=lambda a, b, n: n == 3 or (b == "/d/f.bin" and a.endswith(".bak")))
        err = self.upload(srv)
        self.assertIsInstance(err, helper.HelperError)
        self.assertEqual(sorted(srv.files.values()), [b"NEW", b"OLD"])
        self.assertTrue(all(op[0] != "DELETE" for op in srv.log), srv.log)
        names = " ".join(srv.files)
        self.assertTrue(".bak" in names and ".part" in names, names)
        for n in srv.files:
            self.assertIn(posixpath.basename(n), str(err))

    def test_connection_lost_between_the_two_renames_keeps_the_old_file_recoverable(self):
        class Dropped(OSError):
            pass

        def fail(a, b, n):
            if n == 3:
                raise Dropped("connection lost")
            return False
        srv = FakeServer({"/d/f.bin": b"OLD"}, fail=fail)
        err = self.upload(srv)
        self.assertIsNotNone(err)
        self.assertEqual(srv.files, {"/d/f.bin": b"OLD"})

    def test_failure_to_move_the_old_file_aside_changes_nothing(self):
        srv = FakeServer({"/d/f.bin": b"OLD"}, fail=lambda a, b, n: n == 2)
        self.assertIsNotNone(self.upload(srv))
        self.assertEqual(srv.files, {"/d/f.bin": b"OLD"})

    def test_a_folder_in_the_way_is_never_moved_aside(self):
        srv = FakeServer({"/d/f.bin": b"DIR"}, dirs={"/d/f.bin"})
        err = self.upload(srv)
        self.assertIsNotNone(err)
        self.assertEqual(srv.files, {"/d/f.bin": b"DIR"})         # folder untouched, temp file removed
        self.assertFalse(any(op[0] == "RENAME" and op[1] == "/d/f.bin" for op in srv.log), srv.log)
        self.assertIn("folder", str(err))

    def test_a_link_in_the_way_is_replaced_like_a_file(self):
        class LinkServer(FakeServer):
            pass
        srv = LinkServer({"/d/f.bin": b"LINK"})
        remote_types = {"/d/f.bin": "link"}
        srv.dirs = set()
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        src = os.path.join(tmp, "f.bin")
        with open(src, "wb") as fh:
            fh.write(b"NEW")
        remote = helper.Remote.__new__(helper.Remote)
        remote.ftp = srv
        remote.list_dir = lambda path: [{"name": "f.bin", "type": "link", "size": 1}]
        remote.resync = lambda: None
        job = helper.Job({"id": 1, "cmd": "upload", "_seq": 1}, helper.Control())
        job.progress = lambda force=False: None
        remote.upload_file(job, src, "/d/f.bin", 3)
        self.assertEqual(srv.files, {"/d/f.bin": b"NEW"})


class EnsureDirTests(unittest.TestCase):
    def remote(self, mkd_error, listing):
        class Ftp:
            def mkd(self, path):
                if mkd_error:
                    raise helper.ftplib.error_perm(mkd_error)
        r = helper.Remote.__new__(helper.Remote)
        r.ftp = Ftp()
        r.list_dir = lambda path: listing
        return r

    def test_created_folder_is_fine(self):
        self.remote(None, []).ensure_dir("/a/b")

    def test_existing_folder_is_fine(self):
        self.remote("550 exists", [{"name": "b", "type": "dir", "size": 0}]).ensure_dir("/a/b")

    def test_refused_creation_is_an_error_not_a_success(self):
        with self.assertRaises(helper.ftplib.error_perm):
            self.remote("550 permission denied", []).ensure_dir("/a/b")

    def test_a_file_with_that_name_is_an_error(self):
        with self.assertRaises(helper.ftplib.error_perm):
            self.remote("550 exists", [{"name": "b", "type": "file", "size": 1}]).ensure_dir("/a/b")


class UploadTypeClashTests(HelperTestCase):
    def test_file_over_a_remote_folder_is_refused_and_the_folder_untouched(self):
        self.write(self.srv_dir, "project/file1.txt", b"1")
        self.write(self.loc, "project", b"I am a file")
        c, _ = self.connected()
        r = c.call("upload", local_dir=self.loc, remote_dir="/", overwrite=True,
                   items=[{"name": "project", "type": "file"}])
        self.assertFalse(r["ok"], r)
        self.assertEqual(r["code"], "type_mismatch")
        self.assertEqual(os.listdir(self.srv_dir), ["project"])
        self.assertEqual(os.listdir(os.path.join(self.srv_dir, "project")), ["file1.txt"])

    def test_folder_over_a_remote_file_is_refused_even_when_empty(self):
        self.write(self.srv_dir, "docs", b"file on the server")
        os.makedirs(os.path.join(self.loc, "docs"))
        c, _ = self.connected()
        r = c.call("upload", local_dir=self.loc, remote_dir="/", overwrite=True,
                   items=[{"name": "docs", "type": "dir"}])
        self.assertFalse(r["ok"], r)
        self.assertEqual(r["code"], "type_mismatch")
        self.assertEqual(slurp(os.path.join(self.srv_dir, "docs")), b"file on the server")


class CancelBeforePublishTests(unittest.TestCase):
    def job(self):
        ctl = helper.Control()
        seq = ctl.next_seq()
        job = helper.Job({"id": 1, "cmd": "x", "_seq": seq}, ctl)
        job.progress = lambda force=False: None
        return ctl, job

    def test_download_cancelled_after_the_last_byte_publishes_nothing(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        ctl, job = self.job()

        class Ftp:
            def retrbinary(self, cmd, cb, blocksize):
                ctl.request_cancel()        # empty file: no block, so no cancel check inside
        remote = helper.Remote.__new__(helper.Remote)
        remote.ftp = Ftp()
        dst = os.path.join(tmp, "empty.txt")
        with open(dst, "wb") as fh:
            fh.write(b"PREVIOUS")
        resynced = []
        remote.resync = lambda: resynced.append(1)
        with self.assertRaises(helper.Cancelled):
            remote.download_file(job, "/empty.txt", dst, 0)
        with open(dst, "rb") as fh:
            self.assertEqual(fh.read(), b"PREVIOUS")
        self.assertEqual(os.listdir(tmp), ["empty.txt"])
        self.assertEqual(resynced, [])      # the control channel was fine: no reconnect

    def test_upload_cancelled_after_the_last_byte_publishes_nothing(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        src = os.path.join(tmp, "f.bin")
        with open(src, "wb") as fh:
            pass
        ctl, job = self.job()

        class Srv(FakeServer):
            def storbinary(self, cmd, fh, blocksize, callback=None):
                super().storbinary(cmd, fh, blocksize, callback=lambda b: None)
                ctl.request_cancel()
        srv = Srv({"/d/f.bin": b"PREVIOUS"})
        remote = helper.Remote.__new__(helper.Remote)
        remote.ftp = srv
        remote.list_dir = lambda path: [{"name": "f.bin", "type": "file", "size": 8}]
        remote.resync = lambda: None
        with self.assertRaises(helper.Cancelled):
            remote.upload_file(job, src, "/d/f.bin", 0)
        self.assertEqual(srv.files, {"/d/f.bin": b"PREVIOUS"})
        self.assertFalse(any(op[0] == "RENAME" for op in srv.log), srv.log)


class BoundedWalkTests(unittest.TestCase):
    def test_remote_rmtree_honours_entry_limit_and_cancel(self):
        remote = helper.Remote.__new__(helper.Remote)
        deleted = []
        remote.ftp = type("F", (), {"delete": lambda s, p: deleted.append(p), "rmd": lambda s, p: None})()
        remote.list_dir = lambda path: [{"name": "f%d" % i, "type": "file", "size": 1} for i in range(10)]
        old = helper.MAX_ENTRIES
        helper.MAX_ENTRIES = 5
        try:
            with self.assertRaises(helper.HelperError) as cm:
                remote.rmtree("/x", job=None)
        finally:
            helper.MAX_ENTRIES = old
        self.assertEqual(cm.exception.code, "too_many")
        self.assertLessEqual(len(deleted), 5)

        class Job:
            n = 0
            def check(self):
                Job.n += 1
                if Job.n > 3:
                    raise helper.Cancelled()
        with self.assertRaises(helper.Cancelled):
            remote.rmtree("/x", job=Job())

    def test_local_remove_honours_entry_limit_and_cancel(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        for i in range(10):
            open(os.path.join(tmp, "f%d" % i), "w").close()
        old = helper.MAX_ENTRIES
        helper.MAX_ENTRIES = 5
        try:
            with self.assertRaises(helper.HelperError):
                helper.local_remove(tmp)
        finally:
            helper.MAX_ENTRIES = old

        class Job:
            n = 0
            def check(self):
                Job.n += 1
                if Job.n > 2:
                    raise helper.Cancelled()
        with self.assertRaises(helper.Cancelled):
            helper.local_remove(tmp, Job())



if __name__ == "__main__":
    unittest.main()
