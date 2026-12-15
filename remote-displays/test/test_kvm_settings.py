"""Remote Displays' KVM devices (kvm-agent): Add KVM, a KVM's power buttons and power control,
and its picture. What the backend runs (ft-layout is a stand-in: the commands are recorded, and
the password goes on stdin only) and what the page shows for what's wired to a device. kvm-agent's
saved devices are a devices.toml in the temp HOME. Needs PySide6 and Kirigami.

  python3 remote-displays/test/test_kvm_settings.py
"""
import os
import stat
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_app_windows import Base, items, set_hosts, spin  # noqa: E402
import ft_settings  # noqa: E402
from PySide6.QtCore import QMetaObject, QObject  # noqa: E402
from PySide6.QtQml import QQmlApplicationEngine  # noqa: E402

# kvm-agent's devices, in the temp HOME (Frametop's container sets XDG_CONFIG_HOME to the real one).
os.environ["XDG_CONFIG_HOME"] = str(Path(os.environ["HOME"]) / ".config")
AGENT = Path(os.environ["XDG_CONFIG_HOME"]) / "kvm-agent" / "devices.toml"
FT_KVM = Path(os.environ["HOME"]) / "kvm-agent" / "ft-kvm"


def devices(text):
    AGENT.parent.mkdir(parents=True, exist_ok=True)
    AGENT.write_text(text)


def kvm_group(*apps):
    return {"name": "KVM", "address": "kvm", "kind": "kvm",
            "displays": [{"id": f"kvm-{a}", "client": f"kvm-{a}", "app": f"kvm:{a}", "label": a.title(),
                          "size": [1920, 1080], "fps": 60, "bitrate": 0} for a in apps]}


class KvmBackend(Base):
    def setUp(self):
        super().setUp()
        self.stdin = []
        self.b._run = lambda label, *args, stdin=None, then=None: (self.ran.append(args), self.stdin.append(stdin))
        devices('version = 1\n\n'
                '[[device]]\nid = "office"\nname = "Office"\nadapter = "jetkvm"\naddress = "192.0.2.5"\n'
                '[device.options]\npower = "atx-short,atx-long,atx-reset,wol"\nmac = "aa:bb:cc:dd:ee:ff"\n\n'
                '[[device]]\nid = "lab"\nname = "Lab"\nadapter = "nanokvm"\naddress = "192.0.2.6"\n'
                '[device.options]\nquality = 0.5\nfps = 30\n')
        set_hosts(kvm_group("office", "lab"))

    def test_add_sends_the_password_on_stdin_only(self):
        self.b.addKvm("jetkvm", "  Office   PC ", " 192.0.2.9 ", "root", "s3cret", "atx-short,atx-long,atx-reset,wol", "")
        self.assertEqual(self.ran, [("remote", "kvm-add", "jetkvm", "Office PC", "192.0.2.9",
                                     "power=atx-short,atx-long,atx-reset,wol", "mac=", "--password-stdin")])
        self.assertEqual(self.stdin, ["s3cret\n"])
        self.assertFalse(any("s3cret" in a for a in self.ran[0]), "never on the command line")
        self.assertFalse(any(a.startswith("username=") for a in self.ran[0]), "a JetKVM has no user name")

    def test_add_without_a_password_reads_no_stdin(self):
        self.b.addKvm("nanokvm", "Lab", "192.0.2.6", " operator ", "", "wol", "AA-BB-CC-DD-EE-01")
        self.assertEqual(self.ran, [("remote", "kvm-add", "nanokvm", "Lab", "192.0.2.6", "power=wol",
                                     "mac=AA-BB-CC-DD-EE-01", "username=operator")])
        self.assertEqual(self.stdin, [None])

    def test_power_actions_and_power_control(self):
        self.b.kvmPower("kvm-office", "atx-reset", "Office")
        self.b.setKvmPowerControl("kvm-office", "dc,wol", " aa:bb:cc:dd:ee:02 ")
        self.assertEqual(self.ran, [("remote", "kvm-power", "kvm-office", "atx-reset"),
                                    ("remote", "kvm-set", "kvm-office", "power=dc,wol", "mac=aa:bb:cc:dd:ee:02")])

    def test_sign_in(self):
        self.b.setKvmLogin("kvm-lab", "operator", "n3w", True)
        self.b.setKvmLogin("kvm-office", "", "pw2", False)
        self.b.setKvmLogin("kvm-lab", "", "", True)  # back to admin
        self.assertEqual(self.ran, [("remote", "kvm-login", "kvm-lab", "username=operator", "--password-stdin"),
                                    ("remote", "kvm-login", "kvm-office", "--password-stdin"),
                                    ("remote", "kvm-login", "kvm-lab", "username=")])
        self.assertEqual(self.stdin, ["n3w\n", "pw2\n", None])

    def test_a_jetkvm_picture_has_no_rate(self):
        self.b.setKvmPicture("kvm-office", 0.5, 0)
        self.b.setKvmPicture("kvm-lab", 0.3, 60)
        self.assertEqual(self.ran, [("remote", "kvm-set", "kvm-office", "quality=0.5"),
                                    ("remote", "kvm-set", "kvm-lab", "quality=0.3", "fps=60")])

    def test_the_model_reads_the_agents_devices(self):
        h = next(x for x in self.b.hosts if x["name"] == "KVM")
        office, lab = h["displays"]
        self.assertEqual((office["kvmAdapter"], office["kvmPower"], office["kvmMac"], office["kvmQuality"]),
                         ("jetkvm", ["atx-short", "atx-long", "atx-reset", "wol"], "aa:bb:cc:dd:ee:ff", -1.0))
        self.assertEqual((lab["kvmAdapter"], lab["kvmPower"], lab["kvmQuality"], lab["kvmFps"]),
                         ("nanokvm", ["wol"], 0.5, 30), "no power option: kvm-agent's default")
        self.assertEqual((office["kvmUsername"], lab["kvmUsername"]), ("", ""), "admin, the default")


class KvmPage(Base):
    def setUp(self):
        super().setUp()
        FT_KVM.parent.mkdir(parents=True, exist_ok=True)
        FT_KVM.write_text("#!/bin/sh\n")
        FT_KVM.chmod(FT_KVM.stat().st_mode | stat.S_IXUSR)
        os.environ["FT_KVM"] = str(FT_KVM)
        self.addCleanup(os.environ.pop, "FT_KVM", None)
        self.calls = []
        self.b.addKvm = lambda *a: self.calls.append(("addKvm",) + a)
        self.b.kvmPower = lambda *a: self.calls.append(("kvmPower",) + a)
        devices('version = 1\n\n[[device]]\nid = "office"\nname = "Office"\nadapter = "jetkvm"\n'
                'address = "192.0.2.5"\n[device.options]\npower = "atx-short,atx-long,atx-reset,wol"\n')
        set_hosts(kvm_group("office"))
        self.settings = ft_settings.Settings(start="remote-displays", backends={"remote": self.b})
        self.engine = QQmlApplicationEngine()
        self.warnings = []
        self.engine.warnings.connect(lambda ws: self.warnings.extend(w.toString() for w in ws))
        if not ft_settings.load(self.engine, self.settings):
            self.skipTest("main.qml didn't load here (no Kirigami?): " + "; ".join(self.warnings[:3]))
        self.root = self.engine.rootObjects()[0]
        spin(self.app, seconds=0.3)

    def tearDown(self):
        self.engine.deleteLater()
        spin(self.app, seconds=0.05)

    def child(self, name):
        found = self.root.findChild(QObject, name) or next(
            (i for i in items(self.root.contentItem()) if i.objectName() == name), None)
        self.assertIsNotNone(found, f"no {name} on the page")
        return found

    def expand(self):
        btn = next(i for i in items(self.root.contentItem()) if i.property("text") == "Picture settings")
        QMetaObject.invokeMethod(btn, "clicked")
        spin(self.app, seconds=0.2)

    def no_warnings(self):
        self.assertEqual([w for w in self.warnings if "not placed in the graphics scene" not in w], [])

    def test_the_power_buttons_are_what_is_wired(self):
        self.expand()
        shown = {n: self.child(n).property("visible") for n in
                 ("kvmPowerShort", "kvmPowerLong", "kvmPowerReset", "kvmPowerOn", "kvmPowerOff", "kvmPowerWol")}
        self.assertEqual(shown, {"kvmPowerShort": True, "kvmPowerLong": True, "kvmPowerReset": True,
                                 "kvmPowerOn": False, "kvmPowerOff": False, "kvmPowerWol": True})
        self.assertFalse(self.child("kvmPowerWol").property("enabled"), "no MAC: nothing to wake")
        self.assertFalse(self.child("kvmLoginUser").property("visible"), "a JetKVM signs in with a password only")
        self.assertFalse(self.child("kvmLoginSave").property("enabled"), "nothing typed, nothing to save")
        self.child("kvmLoginPassword").setProperty("text", "new")
        self.assertTrue(self.child("kvmLoginSave").property("enabled"))
        self.assertEqual(self.child("kvmPowerHardware").property("currentValue"), "atx-short,atx-long,atx-reset,wol")
        self.no_warnings()

    def test_a_held_power_button_asks_first(self):
        self.expand()
        self.child("kvmPowerShort").clicked.emit()
        self.assertEqual(self.calls, [("kvmPower", "kvm-office", "atx-short", "Office")], "a press needs no asking")
        self.child("kvmPowerLong").clicked.emit()
        confirm = self.child("kvmPowerConfirm")
        self.assertTrue(spin(self.app, lambda: confirm.property("opened")), "Force off asks first")
        self.assertEqual(len(self.calls), 1, "nothing sent before the answer")
        self.assertEqual((confirm.property("action"), confirm.property("title")), ("atx-long", "Force off Office?"))

    def test_add_kvm_dialog(self):
        dialog = self.child("kvmDialog")
        QMetaObject.invokeMethod(dialog, "openNew")
        self.assertTrue(spin(self.app, lambda: dialog.property("opened")))
        self.assertFalse(dialog.property("ok"), "needs a name and an address")
        self.assertFalse(self.child("kvmUsername").property("visible"), "a JetKVM has no user name")
        self.child("kvmName").setProperty("text", "Lab")
        self.child("kvmAddress").setProperty("text", "192.0.2.6")
        self.child("kvmPassword").setProperty("text", "pw")
        self.child("kvmMacNew").setProperty("text", "not a mac")
        self.assertFalse(dialog.property("ok"), "a MAC must be one")
        self.child("kvmMacNew").setProperty("text", "aa:bb:cc:dd:ee:ff")
        self.assertTrue(dialog.property("ok"))
        types = self.child("kvmType")
        types.setProperty("currentIndex", 1)  # NanoKVM: no DC power choice, a user name
        spin(self.app, seconds=0.1)
        self.assertEqual(self.child("kvmPowerNew").property("count"), 2)
        self.assertTrue(self.child("kvmUsername").property("visible"))
        self.child("kvmUsername").setProperty("text", "operator")
        QMetaObject.invokeMethod(dialog, "accept")
        self.assertEqual(self.calls, [("addKvm", "nanokvm", "Lab", "192.0.2.6", "operator", "pw", "wol",
                                       "aa:bb:cc:dd:ee:ff")])
        self.assertEqual(self.child("kvmPassword").property("text"), "", "the dialog forgets the password")


if __name__ == "__main__":
    unittest.main()
