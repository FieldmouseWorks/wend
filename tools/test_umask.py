"""wend's root_umask() by behaviour: 022 inside, the caller's mask after, also when the walk raises (SPEC "How a hop
runs"). It loads and runs the `wend` it sits next to, so the gate's schema job (which judges a PR with the base
branch's tools and never runs the PR's code) doesn't run it: `wend check` and the client job do.
Also checks the Python sandbox's private work directory and its rejection of unsafe existing paths.
python3 tools/test_umask.py"""
import importlib.machinery
import importlib.util
import os
import sys
import errno
import hashlib
import stat
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
loader = importlib.machinery.SourceFileLoader(
    "wend_entry", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "wend"))
wend = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(wend)
saved, seen = os.umask(0o077), []
try:
    with wend.root_umask():
        seen.append(os.umask(0o022))
    seen.append(os.umask(0o077))
    try:
        with wend.root_umask():
            seen.append(os.umask(0o022))
            raise KeyboardInterrupt
    except KeyboardInterrupt:
        pass
    seen.append(os.umask(0o077))
finally:
    os.umask(saved)
ok = seen == [0o022, 0o077, 0o022, 0o077]
print(("passed  " if ok else f"WRONG   {[oct(m) for m in seen]} ") +
      "root_umask() is 022 inside, the caller's mask after (also on an exception)")
# These checks run without root: only the ownership field is substituted for the happy path.
import sandbox


class WorkDirTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="wend-work-test-")
        self.addCleanup(self.temp.cleanup)
        self.work = os.path.join(self.temp.name, "work")
        self.enterContext(patch.object(sandbox, "WORK", self.work))
        real_lstat = os.lstat

        def root_stat(path):
            fields = list(real_lstat(path))
            fields[4] = 0
            return os.stat_result(fields)

        self.enterContext(patch.object(sandbox.os, "lstat", side_effect=root_stat))

    def test_private_creation_under_replay_umask(self):
        with wend.root_umask():
            sandbox.work_dir()
        self.assertEqual(stat.S_IMODE(os.stat(self.work).st_mode), 0o700)

    def test_creation_under_restrictive_umask(self):
        saved = os.umask(0o777)
        try:
            sandbox.work_dir()
        finally:
            os.umask(saved)
        self.assertEqual(stat.S_IMODE(os.stat(self.work).st_mode), 0o700)

    def test_safe_existing_directory_is_unchanged(self):
        os.mkdir(self.work)
        os.chmod(self.work, 0o755)
        sandbox.work_dir()
        self.assertEqual(stat.S_IMODE(os.stat(self.work).st_mode), 0o755)

    def test_writable_directories_are_rejected_without_chmod(self):
        os.mkdir(self.work)
        for mode in (0o770, 0o707, 0o777):
            os.chmod(self.work, mode)
            with self.assertRaises(RuntimeError):
                sandbox.work_dir()
            self.assertEqual(stat.S_IMODE(os.stat(self.work).st_mode), mode)

    def test_symlink_is_rejected(self):
        os.symlink(self.temp.name, self.work)
        for suffix in ("", "/", "/.", "/./"):
            with self.subTest(suffix=suffix), patch.object(sandbox, "WORK", self.work + suffix):
                with self.assertRaises(RuntimeError):
                    sandbox.work_dir()
                with self.assertRaises(RuntimeError):
                    sandbox.build_box("debian/test", {}, {}, b"box", b"adapter")
                with patch.object(sandbox.urllib.request, "urlopen", side_effect=OSError("not running")):
                    with self.assertRaises(RuntimeError):
                        sandbox.ensure_mirror({"mirror": {"shim": "http://localhost:1234", "probe": "test"}})

    def test_file_is_rejected(self):
        with open(self.work, "w"):
            pass
        with self.assertRaises(RuntimeError):
            sandbox.work_dir()

    def test_other_owner_is_rejected(self):
        os.mkdir(self.work, 0o700)
        fields = list(os.stat(self.work))
        fields[4] = 12345
        with patch.object(sandbox.os, "lstat", return_value=os.stat_result(fields)):
            with self.assertRaises(RuntimeError):
                sandbox.work_dir()

    def test_acls_and_unknown_errors_are_rejected(self):
        os.mkdir(self.work, 0o700)
        for acl in ("system.posix_acl_access", "system.posix_acl_default"):
            def getxattr(path, name, **kwargs):
                if name == acl:
                    return b"acl"
                raise OSError(errno.ENODATA, "no ACL")
            with patch.object(sandbox.os, "getxattr", side_effect=getxattr):
                with self.assertRaises(RuntimeError):
                    sandbox.work_dir()
        with patch.object(sandbox.os, "getxattr", side_effect=OSError(errno.EACCES, "denied")):
            with self.assertRaises(RuntimeError):
                sandbox.work_dir()

    def test_filesystem_without_acls_is_allowed(self):
        with patch.object(sandbox.os, "getxattr", side_effect=OSError(errno.EOPNOTSUPP, "unsupported")):
            sandbox.work_dir()

    def test_cached_box_and_mirror_validate_before_use(self):
        key = hashlib.sha256(b"box" + b"adapter" + sandbox.BUILD_VERSION).hexdigest()[:12]
        root = os.path.join(self.work, "boxes", f"debian_test-{key}")
        os.makedirs(root)
        with open(os.path.join(root, ".wend-ready"), "w"):
            pass
        os.chmod(self.work, 0o777)
        with self.assertRaises(RuntimeError):
            sandbox.build_box("debian/test", {}, {}, b"box", b"adapter")

    def test_no_mirror_does_not_require_work_directory(self):
        with patch.object(sandbox, "work_dir", side_effect=AssertionError("unused work dir")):
            sandbox.ensure_mirror({})

    def test_unprivileged_mirror_start_uses_current_owner(self):
        with patch.object(sandbox.os, "geteuid", return_value=12345), \
                patch.object(sandbox, "work_dir", side_effect=RuntimeError("stop before spawn")) as validate, \
                patch.object(sandbox.urllib.request, "urlopen", side_effect=OSError("not running")):
            with self.assertRaisesRegex(RuntimeError, "stop before spawn"):
                sandbox.ensure_mirror({"mirror": {"shim": "http://localhost:1234", "probe": "test"}})
            validate.assert_called_once_with(owner=12345)

    def test_validated_spelling_is_retained(self):
        with patch.object(sandbox, "WORK", self.work + "/./"):
            sandbox.work_dir()
            self.assertEqual(sandbox.WORK, self.work)

    def test_explicit_unprivileged_owner(self):
        os.mkdir(self.work, 0o700)
        fields = list(os.stat(self.work))
        fields[4] = 12345
        with patch.object(sandbox.os, "lstat", return_value=os.stat_result(fields)):
            sandbox.work_dir(owner=12345)
            with self.assertRaises(RuntimeError):
                sandbox.work_dir()

    def test_unsafe_paths_are_rejected_before_creation(self):
        for name in ("lab area", "lab\tarea", "lab\narea", "lab$HOME", "lab;echo", "lab`id`", "lab*", "lab\\area"):
            path = os.path.join(self.temp.name, name, "work")
            with self.subTest(path=path), patch.object(sandbox, "WORK", path):
                with self.assertRaises(RuntimeError):
                    sandbox.work_dir()
                self.assertFalse(os.path.exists(os.path.dirname(path)))

    def test_unsafe_cwd_and_resolved_ancestor_are_rejected(self):
        unsafe = os.path.join(self.temp.name, "lab area")
        os.mkdir(unsafe)
        with patch.object(sandbox, "WORK", "work"), patch.object(sandbox.os, "getcwd", return_value=unsafe):
            with self.assertRaises(RuntimeError):
                sandbox.work_dir()
        link = os.path.join(self.temp.name, "link")
        os.symlink(unsafe, link)
        with patch.object(sandbox, "WORK", os.path.join(link, "work")):
            with self.assertRaises(RuntimeError):
                sandbox.work_dir()
        self.assertFalse(os.path.exists(os.path.join(unsafe, "work")))

    def test_parent_components_are_rejected(self):
        target = os.path.join(self.temp.name, "releases", "r1")
        os.makedirs(target)
        link = os.path.join(self.temp.name, "link")
        os.symlink(target, link)
        for path in (link + "/../work", "link/../work"):
            with patch.object(sandbox, "WORK", path):
                with self.assertRaises(RuntimeError):
                    sandbox.work_dir()
        self.assertFalse(os.path.exists(os.path.join(self.temp.name, "work")))
        self.assertFalse(os.path.exists(os.path.dirname(target) + "/work"))


class VMWorkDirTests(unittest.TestCase):
    def test_build_initializes_private_storage_before_locking(self):
        import vm
        with tempfile.TemporaryDirectory(prefix="wend-vm-work-") as temp:
            for mask in (0o002, 0o022, 0o077):
                work = os.path.join(temp, str(mask))
                vmwork = os.path.join(work, "vm")

                def install(box_id, box_doc, path):
                    self.assertEqual(stat.S_IMODE(os.stat(work).st_mode), 0o700)
                    os.makedirs(path)
                    with open(os.path.join(path, "base.qcow2"), "w"):
                        pass

                with patch.object(vm, "WORK", vmwork), patch.object(vm, "install", side_effect=install) as installer:
                    saved = os.umask(mask)
                    try:
                        first = vm.build("debian/etch-web")
                        self.assertEqual(vm.build("debian/etch-web"), first)
                    finally:
                        os.umask(saved)
                    installer.assert_called_once()
                    os.chmod(work, 0o775)
                    with self.assertRaises(RuntimeError):
                        vm.build("debian/etch-web")



class ResolverTests(unittest.TestCase):
    def test_plan_lends_dns_to_packages_but_not_network_conversion(self):
        import tomllib
        import walk
        repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(repo + "/adapters/el.toml", "rb") as f:
            adapter = tomllib.load(f)
        w = walk.Walk.__new__(walk.Walk)
        w.adapter = adapter
        steps = [{"op": "net.ifcfg-to-keyfile"}, {"op": "install", "packages": ["NetworkManager"]}]
        downloads = w.download_commands("alma10", [{"post": steps}])
        self.assertNotIn(walk.check.compile_step(steps[0], adapter, "alma10"), downloads)
        self.assertIn(walk.check.compile_step(steps[1], adapter, "alma10"), downloads)

    def test_download_classification_matches_default_and_override_hops(self):
        import copy
        import tomllib
        import walk
        repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(repo + "/adapters/debian.toml", "rb") as f:
            adapter = tomllib.load(f)
        for entry in (None, "default", {}, {"upgrade": ["echo override"]}):
            with self.subTest(entry=entry):
                w = walk.Walk.__new__(walk.Walk)
                w.adapter = copy.deepcopy(adapter)
                if entry is None:
                    w.adapter["releases"].pop("lenny", None)
                else:
                    w.adapter["releases"]["lenny"] = entry
                commands = w.hop_cmds("lenny", [])
                downloads = w.download_commands("lenny", [])
                expected = entry["upgrade"] if isinstance(entry, dict) and "upgrade" in entry else adapter["hop"]["upgrade"]
                variables = walk.backends.of(w.adapter).hop_vars(w.adapter, "lenny")
                for c in expected:
                    compiled = walk.fill(c, variables)
                    self.assertIn(compiled, commands)
                    self.assertIn(compiled, downloads)

    def test_symlinks_and_command_replacements_allow_later_commands(self):
        with tempfile.TemporaryDirectory() as root:
            os.mkdir(root + "/etc")
            path = root + "/etc/resolv.conf"
            box = sandbox.Box(root)
            for target in ("../run/resolv.conf", "/run/resolv.conf", "missing"):
                for created_by_command in (False, True):
                    with self.subTest(target=target, created=created_by_command):
                        if os.path.lexists(path):
                            os.unlink(path)
                        if created_by_command:
                            with open(path, "wb") as f:
                                f.write(sandbox.RESOLV_CONF)
                            with box.resolver(downloads=True):
                                os.unlink(path)
                                os.symlink(target, path)
                        else:
                            os.symlink(target, path)
                        with patch.object(sandbox.Path, "read_bytes", side_effect=AssertionError("resolver read")), \
                                patch.object(box, "_run", return_value=(0, "ran")) as run:
                            self.assertEqual(box.run("check"), (0, "ran"))
                            self.assertEqual(box.run("packages", downloads=True), (0, "ran"))
                            self.assertEqual(run.call_count, 2)
                        self.assertEqual(os.readlink(path), target)

    def test_only_downloads_borrow_host_dns_and_restore_on_failure(self):
        with tempfile.TemporaryDirectory() as root:
            os.mkdir(root + "/etc")
            path = root + "/etc/resolv.conf"
            with open(path, "wb") as f:
                f.write(sandbox.RESOLV_CONF)
            box = sandbox.Box(root)
            for host in (b"nameserver ::1\n", b"nameserver 127.0.0.53\nsearch .\n"):
                real_open = open
                real_read_bytes = sandbox.Path.read_bytes
                def read_bytes(p):
                    if p == sandbox.Path("/etc/resolv.conf"):
                        return host
                    return real_read_bytes(p)
                def command(*args):
                    self.assertEqual(real_open(path, "rb").read(), sandbox.RESOLV_CONF)
                    return 0, ""
                with patch.object(sandbox.Path, "read_bytes", autospec=True, side_effect=read_bytes), patch.object(box, "_run", side_effect=command):
                    box.run("network conversion")
                with patch.object(sandbox.Path, "read_bytes", autospec=True, side_effect=read_bytes):
                    with self.assertRaises(TimeoutError):
                        with box.resolver(downloads=True):
                            self.assertEqual(real_open(path, "rb").read(), host)
                            raise TimeoutError()
                self.assertEqual(real_open(path, "rb").read(), sandbox.RESOLV_CONF)

    def test_box_changes_and_symlinks_are_preserved(self):
        with tempfile.TemporaryDirectory() as root:
            os.mkdir(root + "/etc")
            path = root + "/etc/resolv.conf"
            box = sandbox.Box(root)
            with box.resolver(downloads=True):
                with open(path, "wb") as f:
                    f.write(b"nameserver 10.0.0.53\n")
            self.assertEqual(open(path, "rb").read(), b"nameserver 10.0.0.53\n")
            os.unlink(path)
            os.symlink("/etc/resolv.conf", path)
            with patch.object(sandbox.Path, "read_bytes", side_effect=AssertionError("read through symlink")):
                with box.resolver(downloads=True):
                    self.assertTrue(os.path.islink(path))


result = unittest.TextTestRunner().run(unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(c) for c in (WorkDirTests, VMWorkDirTests, ResolverTests)))
sys.exit(0 if ok and result.wasSuccessful() else 1)
