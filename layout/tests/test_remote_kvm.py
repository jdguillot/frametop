"""ft-layout remote kvm-add / kvm-set / kvm-power and removing a KVM display: what goes to
kvm-agent's kvmctl (a stand-in that records), the checks before anything is sent, and the clean-up
when adding fails halfway. No ft-screens, no kvm-agent."""
import importlib.util
import os
import pathlib
import stat
import tempfile
import unittest


def load_layout_module(tmp):
    path = pathlib.Path(__file__).resolve().parents[1] / "ft_layout.py"
    spec = importlib.util.spec_from_file_location("remote_kvm_layout", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.CONF_PATH = str(tmp / "frametop.conf")
    module.LAYOUT_PATH = str(tmp / "layout.json")
    return module


class RemoteKvm(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = pathlib.Path(self.tmp.name)
        self.m = load_layout_module(tmp)
        helper = tmp / "ft-kvm"
        helper.write_text("#!/bin/sh\n")
        helper.chmod(helper.stat().st_mode | stat.S_IXUSR)
        os.environ["FT_KVM"] = str(helper)
        self.addCleanup(os.environ.pop, "FT_KVM", None)
        os.environ["XDG_CONFIG_HOME"] = str(tmp / "config")
        self.addCleanup(os.environ.pop, "XDG_CONFIG_HOME", None)
        self.calls, self.fail = [], {}
        self.state = "connected"

        def fake_kvmctl(*argv, stdin=None, timeout=15):
            self.calls.append((argv, stdin))
            if argv[0] in self.fail:
                raise RuntimeError(f"kvmctl {argv[0]}: {self.fail[argv[0]]}")
            if argv[0] == "add":
                return "office-pc\n"
            if argv[0] == "list":
                return f"# api 0\noffice-pc\tOffice PC\tjetkvm\thttp://x\t{self.state}\tpower=wol\n"
            return ""

        self.m.kvmctl = fake_kvmctl
        self.m.start_remotes_now = lambda layout, ids: None
        self.m.screens_socket = lambda: (_ for _ in ()).throw(RuntimeError("no ft-screens"))
        self.m.time.sleep = lambda s: None
        self.m.save_layout({"hosts": []})

    def tearDown(self):
        self.tmp.cleanup()

    def kvm_displays(self):
        return [d for _, _, d in self.m.remote_displays(self.m.load_layout())]

    def test_add_registers_stores_the_password_and_adds_the_panel(self):
        self.m.kvm_add(["jetkvm", "Office PC", "192.0.2.5", "power=atx-short,atx-long,atx-reset,wol",
                        "mac=AA-BB-CC-DD-EE-FF", "--password-stdin"], "s3cret\nignored\n")
        self.assertEqual(self.calls[0][0], ("add", "--adapter", "jetkvm", "--name", "Office PC", "--address",
                                            "192.0.2.5", "-o", "power=atx-short,atx-long,atx-reset,wol",
                                            "-o", "mac=aa:bb:cc:dd:ee:ff"))
        self.assertEqual(self.calls[1], (("set-password", "office-pc"), "s3cret\n"))
        self.assertFalse(any("s3cret" in a for argv, _ in self.calls for a in argv))
        [d] = self.kvm_displays()
        self.assertEqual((d["app"], d["label"], d["id"]), ("kvm:office-pc", "Office PC", "kvm-office-pc"))

    def test_no_password_no_set_password(self):
        self.m.kvm_add(["nanokvm", "Lab", "192.0.2.6"], "")
        self.assertEqual([argv[0] for argv, _ in self.calls], ["add"])

    def test_bad_input_sends_nothing(self):
        for argv in (["pikvm", "X", "192.0.2.5"], ["jetkvm", " ", "192.0.2.5"], ["jetkvm", "X", "a b"],
                     ["nanokvm", "X", "192.0.2.5", "power=dc,wol"], ["jetkvm", "X", "192.0.2.5", "mac=zz"],
                     ["jetkvm", "X", "192.0.2.5", "power=atx-short,turbo"], ["jetkvm", "X", "192.0.2.5", "quality=1"]):
            with self.subTest(argv=argv), self.assertRaises(RuntimeError):
                self.m.kvm_add(argv, "")
        self.assertEqual(self.calls, [])

    def test_a_nanokvms_user_name(self):
        self.m.kvm_add(["nanokvm", "Lab", "192.0.2.6", "username=operator", "--password-stdin"], "pw\n")
        self.assertEqual(self.calls[0][0][-2:], ("-o", "username=operator"))
        self.calls.clear()
        for argv in (["jetkvm", "X", "192.0.2.5", "username=root"], ["nanokvm", "X", "192.0.2.5", "username=a b"]):
            with self.subTest(argv=argv), self.assertRaises(RuntimeError):
                self.m.kvm_add(argv, "")
        self.assertEqual(self.calls, [])

    def test_login_saves_and_connects_a_device_that_failed(self):
        self.m.kvm_add(["nanokvm", "Lab", "192.0.2.6"], "")
        d = self.kvm_displays()[0]
        self.calls.clear()
        self.state = "error"  # its last try: a wrong password
        self.m.kvm_login(d, ["username=operator", "--password-stdin"], "n3w\n")
        self.assertEqual(self.calls, [(("list",), None), (("set-option", "office-pc", "username=operator"), None),
                                      (("set-password", "office-pc"), "n3w\n"), (("connect", "office-pc"), None)])
        self.calls.clear()
        self.state = "connected"
        self.m.kvm_login(d, ["username="], "")
        self.assertEqual([argv for argv, _ in self.calls],
                         [("list",), ("unset-option", "office-pc", "username"), ("disconnect", "office-pc"),
                          ("connect", "office-pc")])
        with self.assertRaises(RuntimeError):
            self.m.kvm_login(d, [], "")

    def test_a_failed_add_takes_the_device_back_out(self):
        self.fail["set-password"] = "SecretStore"
        with self.assertRaises(RuntimeError):
            self.m.kvm_add(["jetkvm", "Office PC", "192.0.2.5", "--password-stdin"], "pw\n")
        self.assertEqual(self.calls[-1][0], ("remove", "office-pc"))
        self.assertEqual(self.kvm_displays(), [])

    def test_set_applies_options_and_reconnects_a_connected_device(self):
        self.m.kvm_add(["jetkvm", "Office PC", "192.0.2.5"], "")
        self.calls.clear()
        d = self.kvm_displays()[0]
        self.m.kvm_set(d, ["power=dc,wol", "mac="])
        self.assertEqual([argv for argv, _ in self.calls],
                         [("set-option", "office-pc", "power=dc,wol"), ("unset-option", "office-pc", "mac"),
                          ("list",), ("disconnect", "office-pc"), ("connect", "office-pc")])
        self.calls.clear()
        self.state = "disconnected"
        self.m.kvm_set(d, ["quality=0.5"])
        self.assertEqual([argv for argv, _ in self.calls], [("set-option", "office-pc", "quality=0.5"), ("list",)],
                         "an idle device isn't connected just to apply it")

    def test_power(self):
        self.m.kvm_add(["jetkvm", "Office PC", "192.0.2.5"], "")
        d = self.kvm_displays()[0]
        self.m.kvm_power(d, "atx-long")
        self.assertEqual(self.calls[-1][0], ("power", "office-pc", "atx-long"))
        with self.assertRaises(RuntimeError):
            self.m.kvm_power(d, "explode")

    def test_removing_the_last_panel_forgets_the_device(self):
        self.m.kvm_add(["jetkvm", "Office PC", "192.0.2.5"], "")
        self.calls.clear()
        self.m.remote_command(["remove", "kvm-office-pc"])
        self.assertEqual(self.calls[-1][0], ("remove", "office-pc"))
        self.assertEqual(self.kvm_displays(), [])


if __name__ == "__main__":
    unittest.main()
