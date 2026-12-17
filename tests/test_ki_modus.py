import shlex
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ki_modus as km  # noqa: E402


def fake_proc(root: Path, procs: dict[int, tuple[int, list[str]]], fdinfo: dict[int, list[str]] | None = None) -> Path:
    """procs: pid -> (ppid, argv); fdinfo: pid -> texts of its fdinfo files."""
    for pid, (ppid, argv) in procs.items():
        d = root / str(pid)
        (d / "fdinfo").mkdir(parents=True)
        (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")
        (d / "stat").write_text(f"{pid} ({Path(argv[0]).name if argv else 'x'}) S {ppid} 0 0")
        for i, text in enumerate((fdinfo or {}).get(pid, [])):
            (d / "fdinfo" / str(i)).write_text(text)
    return root


class FindRoots(unittest.TestCase):
    def test_root_only_and_never_self(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = fake_proc(Path(tmp), {
                100: (1, ["/opt/app/app"]),
                101: (100, ["/opt/app/app", "--type=gpu-process"]),
                200: (1, ["/usr/bin/zsh", "-c", "pkill -f /opt/app/app"]),
                300: (200, ["/opt/app/app"]),  # this process (a child of the shell) is skipped
                400: (1, ["/usr/bin/other"]),
            })
            self.assertEqual(km.find_roots("/opt/app/app", proc=proc, me=300), [100])

    def test_shell_mentioning_the_path_is_not_a_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = fake_proc(Path(tmp), {500: (1, ["/usr/bin/zsh", "-c", "echo /opt/app/app"])})
            self.assertEqual(km.find_roots("/opt/app/app", proc=proc, me=1), [])

    def test_part_of_a_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = fake_proc(Path(tmp), {600: (1, ["/tmp/.mount_X/usr/lib/messenger/messenger"])})
            self.assertEqual(km.find_roots("lib/messenger/messenger", proc=proc, me=1), [600])


class VramUsers(unittest.TestCase):
    def test_counts_each_client_once_and_only_the_card(self):
        a = "drm-pdev:\t0000:03:00.0\ndrm-client-id:\t7\ndrm-total-vram:\t2097152 KiB\ndrm-resident-vram:\t99999999 KiB\n"
        b = "drm-pdev:\t0000:03:00.0\ndrm-client-id:\t8\ndrm-total-vram:\t1048576 KiB\n"
        igpu = "drm-pdev:\t0000:13:00.0\ndrm-client-id:\t9\ndrm-total-vram:\t4194304 KiB\n"
        with tempfile.TemporaryDirectory() as tmp:
            proc = fake_proc(Path(tmp), {
                10: (1, ["/usr/bin/python3", "/srv/main.py"]),
                20: (1, ["/usr/bin/plasmashell"]),
            }, {10: [a, a], 20: [b, igpu]})
            users = km.vram_users(proc=proc, pdev="0000:03:00.0")
            self.assertEqual(users, [(2048, "python3 main.py", 10), (1024, "Plasma", 20)])


CARD = "drm-pdev:\t0000:03:00.0\ndrm-client-id:\t{cid}\ndrm-total-vram:\t{kib} KiB\n"


class CloseEverything(unittest.TestCase):
    def test_closes_all_gpu_users_but_keep_and_self_topmost_process_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = fake_proc(Path(tmp), {
                10: (1, ["/opt/google/chrome/chrome"]),
                11: (10, ["/opt/google/chrome/chrome --type=gpu-process --foo"]),
                20: (1, ["/usr/bin/kwin_wayland"]),
                30: (1, ["/usr/bin/python3", "/srv/main.py"]),  # ComfyUI by its working folder below
                40: (1, ["/usr/bin/konsole"]),
                41: (40, ["/usr/bin/zsh"]),
                42: (41, ["/usr/bin/python3", "ki_modus.py"]),  # this process: its terminal is skipped
                50: (1, ["/tmp/.mount_abc/usr/bin/messenger"]),
            }, {11: [CARD.format(cid=1, kib=204800)], 20: [CARD.format(cid=2, kib=102400)],
                30: [CARD.format(cid=3, kib=2048000)], 40: [CARD.format(cid=4, kib=51200)],
                50: [CARD.format(cid=5, kib=409600)]})
            (proc / "30" / "cwd").symlink_to(tmp)  # not ComfyUI's folder: renamed below
            comfy = Path(tmp) / "ComfyUI"
            comfy.mkdir()
            (proc / "30" / "cwd").unlink()
            (proc / "30" / "cwd").symlink_to(comfy)
            cfg = km.load_config(Path(tmp) / "none.toml")
            roots = km.gpu_roots(cfg, proc=proc, me=42, pdev="0000:03:00.0")
            self.assertEqual(roots, [(10, "Chrome"), (50, "messenger")])

    def test_reopen_an_appimage_by_its_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = fake_proc(Path(tmp), {50: (1, ["/tmp/.mount_abc/usr/bin/messenger", "--hidden"])})
            (proc / "50" / "environ").write_bytes(b"HOME=/h\0APPIMAGE=/apps/Messenger.AppImage\0")
            (proc / "50" / "cwd").symlink_to(tmp)
            spec = km.reopen_spec(50, proc=proc)
            self.assertEqual(spec, {"argv": ["/apps/Messenger.AppImage", "--hidden"], "cwd": tmp})

    def test_reopen_a_flatpak_by_its_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = fake_proc(Path(tmp), {60: (1, ["/app/bin/discord"])})
            (proc / "60" / "environ").write_bytes(b"FLATPAK_ID=com.discordapp.Discord\0")
            self.assertEqual(km.reopen_spec(60, proc=proc)["argv"], ["flatpak", "run", "com.discordapp.Discord"])


class Config(unittest.TestCase):
    def test_defaults_and_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "c.toml"
            self.assertEqual(km.load_config(p).command, "claude")
            p.write_text('workdir = "/srv"\nservices = []\n[[apps]]\nmatch = "/usr/bin/x"\n')
            cfg = km.load_config(p)
            self.assertEqual((cfg.workdir, cfg.services, [a.name for a in cfg.apps]), ("/srv", [], ["/usr/bin/x"]))

    def test_terminal_line_runs_the_command_after_the_banner(self):
        cfg = km.Config(workdir="/my dir", terminal="konsole --workdir {workdir} -e {command}", command="claude",
                        services=[])
        argv = shlex.split(km.terminal_cmd(cfg))
        self.assertEqual(argv[:5], ["konsole", "--workdir", "/my dir", "-e", "sh"])
        self.assertEqual(argv[5], "-c")
        self.assertIn("; claude; exec", argv[6])


if __name__ == "__main__":
    unittest.main()
